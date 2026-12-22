#!/usr/bin/env python3
"""Read-only integration check against real place-address references."""
import argparse
import json
from behoerden_finder.address_search_osm import search_osm_place
from behoerden_finder.address_text import search_text_with_osm
from behoerden_finder.address_suggest import suggest

SAMPLE_SQL="""
WITH keys AS (
    SELECT lower(btrim(lookup_city)) AS city,place_key,house_number,suffix_key
    FROM behoerden.adressen_osm_place_current GROUP BY 1,2,3,4 HAVING count(*)=1
)
SELECT a.source_id,a.lookup_city,a.locality_class,o.addr_place,
       a.house_number,a.suffix_key,o.plz
FROM behoerden.adressen_osm_place_current a
JOIN keys k ON k.city=lower(btrim(a.lookup_city)) AND k.place_key=a.place_key
     AND k.house_number=a.house_number AND k.suffix_key=a.suffix_key
JOIN behoerden.adressen_osm o USING(source_id,quellregion)
WHERE left(a.ags,2)=%s AND a.locality_class=%s
  AND length(a.lookup_city)>=3 AND length(o.addr_place)>=3
  AND o.addr_place NOT LIKE '%%,%%'
ORDER BY (o.plz IS NOT NULL) DESC,a.source_id LIMIT %s
"""
AMBIGUOUS_SQL="""
SELECT min(lookup_city) AS city,min(o.addr_place) AS place,a.house_number,a.suffix_key,count(*) AS n
FROM behoerden.adressen_osm_place_current a
JOIN behoerden.adressen_osm o USING(source_id,quellregion)
GROUP BY lower(btrim(lookup_city)),place_key,a.house_number,a.suffix_key
HAVING count(*)>1 AND count(*)<=1000 ORDER BY count(*),min(a.source_id) LIMIT 1
"""


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--sample",type=int,default=40)
    args=parser.parse_args()
    if not 1<=args.sample<=100:
        parser.error("--sample must be 1..100")
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for state,cls in (("09","source_city"),("08","geographic_municipality")):
            print("Prüfe",state,cls,flush=True)
            skips={}
            for r in conn.execute(SAMPLE_SQL,(state,cls,args.sample)).fetchall():
                place=r["addr_place"]
                number=r["house_number"]+r["suffix_key"]
                city=(r["plz"]+" " if r["plz"] else "")+r["lookup_city"]
                query=f"{place} {number}, {city}"
                try:
                    hit=search_text_with_osm(conn,query)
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
                proposals=suggest(conn,query)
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
        r=conn.execute(AMBIGUOUS_SQL).fetchone()
        if not r:
            raise RuntimeError("No ambiguous reference found")
        hit=search_osm_place(conn,r["city"],r["place"],r["house_number"],r["suffix_key"])
        if hit["status"]!="ambiguous_match":
            raise RuntimeError("Ambiguous place key unexpectedly resolved")
        print(json.dumps(dict(status="ok",test="ambiguous_text_key",candidates=r["n"]),ensure_ascii=False))
if __name__=="__main__":
    main()
