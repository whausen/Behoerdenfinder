#!/usr/bin/env python3
"""Read-only live smoke test for geographic OSM aliases and suggestions."""
import argparse
import json
from collections import Counter

from behoerden_finder.address_text import search_text_with_osm
from behoerden_finder.address_suggest import suggest

METHOD = "vg25_municipality_search_alias"
SQL = """
SELECT a.source_id,a.municipality_name,o.strasse,o.hausnummer,
       coalesce(o.hausnummerzusatz,'') AS suffix,o.plz
FROM behoerden.adressen_osm_locality_current a
JOIN behoerden.adressen_osm o USING (source_id,quellregion)
WHERE left(a.ags,2)=%s AND o.plz IS NOT NULL AND o.ort IS NULL
ORDER BY a.source_id LIMIT %s
"""


def smoke(conn, state, sample):
    rows = conn.execute(SQL,(state,sample)).fetchall()
    counts = Counter()
    for row in rows:
        text = f"{row['strasse']} {row['hausnummer']}{row['suffix']}, {row['plz']} {row['municipality_name']}"
        try:
            result = search_text_with_osm(conn,text)
        except ValueError:
            counts["unsupported_parse"] += 1
            continue
        if result["status"] != "unique_match" or len(result["matches"]) != 1:
            counts[result["status"]] += 1
            continue
        match = result["matches"][0]
        if match.get("ort_method") != METHOD:
            counts["higher_priority_match"] += 1
            continue
        if (match["source_id"] != row["source_id"] or match.get("source_ort") is not None
                or match.get("ort_postal_authoritative") is not False):
            raise ValueError("Unexpected identity or locality provenance")
        suggestions = suggest(conn,text)
        accepted = [item for item in suggestions
                    if item["text"] == text and item.get("ort_method") == METHOD]
        if not accepted:
            counts["alias_not_suggested"] += 1
            continue
        return dict(state=state,status="ok",query=text,source_id=row["source_id"],
                    locality_method=match["ort_method"],postal_method=match["postal"]["plz_method"],
                    ags=match["ags"],ars=match["ars"],suggestion=accepted[0],
                    earlier_samples=dict(counts))
    return dict(state=state,status="no_verified_example_in_sample",sampled=len(rows),
                reasons=dict(counts))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--state",action="append",choices=[f"{n:02}" for n in range(1,17)])
    parser.add_argument("--sample",type=int,default=40)
    args=parser.parse_args()
    if not 1<=args.sample<=100:
        parser.error("--sample must be 1..100")
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        reports=[]
        for state in args.state or ["03","09"]:
            print("Prüfe Bundesland:",state,flush=True)
            result=smoke(conn,state,args.sample)
            reports.append(result)
            print(json.dumps(result,ensure_ascii=False),flush=True)
    # An inconclusive sample is not a successful live test.
    if not all(r["status"]=="ok" for r in reports):
        raise SystemExit(1)


if __name__=="__main__":
    main()
