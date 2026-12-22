#!/usr/bin/env python3
"""Read-only diagnostic of OSM addr:place addresses, distinct from street names."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_osm_localities import collect
from enrich_osm_localities import check_audit

# A place can serve as the address designator when no street is provided.
# Keep addr:place and addr:city separate. Even where they are identical,
# the municipality must never be copied into the original postal city.
PLACE_SQL = """
CREATE TEMP TABLE place_audit_candidates ON COMMIT DROP AS
SELECT source_id,quellregion,ags,ars,municipality_name,ort,addr_place,
       hausnummer,hausnummerzusatz,plz,matches,
       CASE
         WHEN hausnummer IS NULL THEN 'nonstandard_number'
         WHEN matches<>1 THEN 'unresolved_municipality'
         WHEN ort IS NOT NULL THEN 'source_city'
         WHEN municipality_name IS NOT NULL THEN 'geographic_municipality'
         ELSE 'missing_locality'
       END AS locality_class,
       CASE WHEN matches=1 AND hausnummer IS NOT NULL
            THEN lower(btrim(coalesce(ort,municipality_name))) END AS city_key,
       lower(btrim(addr_place)) AS place_key,
       lower(btrim(coalesce(hausnummerzusatz,''))) AS suffix_key
FROM locality_candidates
WHERE strasse IS NULL AND addr_place IS NOT NULL
"""

# Keys intentionally omit PLZ and state: the same query may have candidates
# in distinct municipalities or across different sources. Do not equate
# different OSM identities even when these four text fields coincide.
KEY_SQL = """
CREATE TEMP TABLE place_audit_keys ON COMMIT DROP AS
SELECT city_key,place_key,hausnummer,suffix_key,count(*) AS n
FROM place_audit_candidates
WHERE locality_class IN ('source_city','geographic_municipality')
GROUP BY city_key,place_key,hausnummer,suffix_key
"""
COUNTS_SQL = """
SELECT coalesce(left(p.ags,2),'unassigned') AS state,
       count(*) AS examined,
       count(*) FILTER(WHERE p.hausnummer IS NOT NULL) AS normalized_house_number,
       count(*) FILTER(WHERE locality_class='nonstandard_number') AS nonstandard_number,
       count(*) FILTER(WHERE locality_class='unresolved_municipality') AS unresolved_municipality,
       count(*) FILTER(WHERE locality_class='missing_locality') AS missing_locality,
       count(*) FILTER(WHERE locality_class='source_city') AS source_city_candidates,
       count(*) FILTER(WHERE locality_class='geographic_municipality') AS geographic_candidates,
       count(*) FILTER(WHERE k.n IS NOT NULL) AS eligible_candidates,
       count(*) FILTER(WHERE k.n=1) AS unique_text_key_objects,
       count(*) FILTER(WHERE k.n>1) AS ambiguous_text_key_objects,
       count(*) FILTER(WHERE k.n IS NOT NULL AND p.plz IS NOT NULL) AS eligible_with_source_plz,
       count(*) FILTER(WHERE k.n IS NOT NULL AND p.plz IS NULL) AS eligible_without_source_plz,
       count(*) FILTER(WHERE k.n IS NOT NULL AND p.city_key=p.place_key) AS place_equals_lookup_city,
       count(*) FILTER(WHERE k.n IS NOT NULL AND p.city_key<>p.place_key) AS place_differs_from_lookup_city
FROM place_audit_candidates p
LEFT JOIN place_audit_keys k USING (city_key,place_key,hausnummer,suffix_key)
GROUP BY 1 ORDER BY 1
"""


def summarize(rows, original):
    totals = {}
    for row in rows:
        for key,value in row.items():
            if key!="state":
                totals[key]=totals.get(key,0)+value
        if row["examined"]!=sum(row[k] for k in (
                "nonstandard_number","unresolved_municipality","missing_locality",
                "source_city_candidates","geographic_candidates")):
            raise ValueError("Place locality class accounting mismatch")
        if row["normalized_house_number"] != row["examined"]-row["nonstandard_number"]:
            raise ValueError("Place house number accounting mismatch")
        eligible=row["eligible_candidates"]
        if (eligible!=row["source_city_candidates"]+row["geographic_candidates"]
                or eligible!=row["unique_text_key_objects"]+row["ambiguous_text_key_objects"]
                or eligible!=row["eligible_with_source_plz"]+row["eligible_without_source_plz"]
                or eligible!=row["place_equals_lookup_city"]+row["place_differs_from_lookup_city"]):
            raise ValueError("Place key accounting mismatch")
    if totals.get("normalized_house_number",0)!=original["place_number_without_street"]:
        raise ValueError("Place count differs from locality audit")
    return totals


def collect_places(conn, previous):
    """Build temporary place-address staging in the caller's transaction."""
    current=collect(conn)
    check_audit(previous,current)
    print("addr:place ohne addr:street separat klassifizieren",flush=True)
    conn.execute(PLACE_SQL)
    conn.execute(KEY_SQL)
    conn.execute("""CREATE UNIQUE INDEX ON place_audit_keys
                  (city_key,place_key,hausnummer,suffix_key)""")
    conn.execute("ANALYZE place_audit_keys")
    rows=[dict(r) for r in conn.execute(COUNTS_SQL)]
    totals=summarize(rows,current["totals"])
    keys=dict(conn.execute("""SELECT count(*) AS distinct_text_keys,
                   count(*) FILTER(WHERE n>1) AS ambiguous_text_keys,
                   coalesce(sum(n),0)::bigint AS objects FROM place_audit_keys""").fetchone())
    if keys["objects"]!=totals.get("eligible_candidates",0):
        raise ValueError("Global place key count mismatch")
    for r in rows:
        print(json.dumps(r,ensure_ascii=False),flush=True)
    return dict(generated_at=datetime.now(timezone.utc).isoformat(),
                locality_audit_generated_at=previous["generated_at"],
                sources=current["sources"],vg25_run_id=current["vg25_run_id"],
                states=rows,totals=totals,keys=keys,source_table_unchanged=True,
                notes=[
                    "Only canonical nonconflicting OSM objects with addr:place and missing addr:street.",
                    "Source city and geographic municipality are different provenance classes.",
                    "A geographic municipality is not a postal locality.",
                    "Unique text keys are diagnostic, not proof of distinct real-world addresses.",
                    "Keys omit PLZ and state so ambiguity is detected nationwide.",
                    "No match against the official inventory is claimed; regular street search retains priority.",
                    "No persistent tables or search behavior changed."])


def audit(previous, dsn=None):
    from behoerden_resolver.db import connect
    conn=connect(dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return collect_places(conn,previous)
    finally:
        conn.rollback()
        conn.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--audit",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    previous=json.loads(args.audit.read_text(encoding="utf-8"))
    report=audit(previous,args.dsn)
    part=args.output.with_suffix(args.output.suffix+".part")
    part.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    part.replace(args.output)
    print("Bundesweit:",json.dumps(report["totals"],ensure_ascii=False),flush=True)
    print("Textschlüssel:",json.dumps(report["keys"],ensure_ascii=False),flush=True)
    print("Bericht:",args.output,flush=True)


if __name__=="__main__":
    main()
