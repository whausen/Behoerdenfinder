#!/usr/bin/env python3
"""Read-only integration check against real place-address references."""
import argparse
import json
from behoerden_finder.address_search_osm import search_osm_place
from behoerden_finder.address_text import search_text_with_osm
from behoerden_finder.address_suggest import suggest

# Limit reference rows BEFORE touching the 21-million-row raw OSM table.
# OFFSET 0 retains a parameterized lookup for each selected identity.
# Direct place resolution below verifies ambiguity; no global raw-table join.
SAMPLE_SQL="""
WITH sample AS MATERIALIZED (
    SELECT source_id,quellregion,lookup_city,locality_class,house_number,suffix_key
    FROM behoerden.adressen_osm_place_current
    WHERE left(ags,2)=%s AND locality_class=%s
      AND length(lookup_city)>=3 AND length(place_key)>=3
      AND place_key NOT LIKE '%%,%%'
    ORDER BY source_id LIMIT %s
)
SELECT a.source_id,a.lookup_city,a.locality_class,o.addr_place,
       a.house_number,a.suffix_key,o.plz
FROM sample a
CROSS JOIN LATERAL (
    SELECT o.addr_place,o.plz FROM behoerden.adressen_osm o
    WHERE o.source_id=a.source_id AND o.quellregion=a.quellregion
    OFFSET 0
) o
ORDER BY (o.plz IS NOT NULL) DESC,a.source_id
"""
# Ambiguous keys can be found entirely in the compact reference (198688 rows).
# place_key is already the exact case-folded lookup value.
AMBIGUOUS_SQL="""
SELECT min(lookup_city) AS city,place_key AS place,house_number,suffix_key,count(*) AS n
FROM behoerden.adressen_osm_place_current
GROUP BY lower(btrim(lookup_city)),place_key,house_number,suffix_key
HAVING count(*)>1 AND count(*)<=1000 ORDER BY count(*),min(source_id) LIMIT 1
"""


def timed(label, call):
    from time import perf_counter
    from psycopg.errors import QueryCanceled
    print(label+" ...",flush=True)
    t=perf_counter()
    try:
        result=call()
    except QueryCanceled as exc:
        raise RuntimeError(f"SQL-Zeitlimit in {label} nach {perf_counter()-t:.2f} s") from exc
    print(f"{label}: {perf_counter()-t:.3f} s",flush=True)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--sample",type=int,default=40)
    parser.add_argument("--statement-timeout",type=int,default=15,help="SQL statement timeout in seconds (1..120)")
    args=parser.parse_args()
    if not 1<=args.sample<=100:
        parser.error("--sample must be 1..100")
    if not 1<=args.statement_timeout<=120:
        parser.error("--statement-timeout must be 1..120")
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SELECT set_config('statement_timeout',%s,true)",(f"{args.statement_timeout}s",))
        for state,cls in (("09","source_city"),("08","geographic_municipality")):
            print("Prüfe",state,cls,flush=True)
            skips={}
            rows=timed("Stichprobe laden",lambda: conn.execute(SAMPLE_SQL,(state,cls,args.sample)).fetchall())
            print("Stichprobenobjekte:",len(rows),flush=True)
            for i,r in enumerate(rows,1):
                place=r["addr_place"]
                number=r["house_number"]+r["suffix_key"]
                city=(r["plz"]+" " if r["plz"] else "")+r["lookup_city"]
                query=f"{place} {number}, {city}"
                print(f"[{i}/{len(rows)}] {query}",flush=True)
                direct=timed("Direkte Place-Suche",lambda: search_osm_place(conn,r["lookup_city"],place,r["house_number"],r["suffix_key"],r["plz"]))
                if direct["status"]!="unique_match" or direct["matches"][0]["source_id"]!=r["source_id"]:
                    k="direct_"+direct["status"]
                    skips[k]=skips.get(k,0)+1
                    continue
                try:
                    hit=timed("Vollständige Adresssuche",lambda: search_text_with_osm(conn,query))
                except ValueError:
                    skips["unparsed"]=skips.get("unparsed",0)+1
                    continue
                matches=hit["matches"]
                if hit["status"]!="unique_match" or not matches or matches[0].get("address_designator")!="addr:place":
                    k=hit["status"] if hit["status"]!="unique_match" else "higher_priority_match"
                    skips[k]=skips.get(k,0)+1
                    continue
                m=matches[0]
                if m["source_id"]!=r["source_id"] or m["strasse"] is not None or m["addr_place"]!=place:
                    raise RuntimeError("Unexpected address identity or semantic change")
                proposals=timed("Adressvorschläge",lambda: suggest(conn,query))
                matching=[p for p in proposals if p.get("address_designator")=="addr:place"
                          and p["text"].casefold()==query.casefold()]
                if not matching:
                    skips["missing_suggestion"]=skips.get("missing_suggestion",0)+1
                    continue
                print(json.dumps(dict(status="ok",state=state,locality_class=cls,query=query,
                    source_id=m["source_id"],addr_place=m["addr_place"],strasse=m["strasse"],
                    ort_method=m["ort_method"],suggestion=matching[0],earlier_samples=skips),
                    ensure_ascii=False),flush=True)
                break
            else:
                raise RuntimeError(f"No end-to-end place example found: {state} {cls} {skips}")
        r=timed("Mehrdeutigen Schlüssel aus Referenz wählen",lambda: conn.execute(AMBIGUOUS_SQL).fetchone())
        if not r:
            raise RuntimeError("No ambiguous reference found")
        hit=timed("Mehrdeutigkeit prüfen",lambda: search_osm_place(conn,r["city"],r["place"],r["house_number"],r["suffix_key"]))
        if hit["status"]!="ambiguous_match":
            raise RuntimeError("Ambiguous place key unexpectedly resolved")
        print(json.dumps(dict(status="ok",test="ambiguous_text_key",candidates=r["n"]),ensure_ascii=False))
if __name__=="__main__":
    main()
