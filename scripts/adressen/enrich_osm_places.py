#!/usr/bin/env python3
"""Materialize separately version-bound OSM place-address search references."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_osm_places import collect_places

AUDIT_KEYS=("locality_audit_generated_at","sources","vg25_run_id","states","totals","keys")
SCHEMA=(
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_osm_place_ref (
        source_id text PRIMARY KEY, quellregion text NOT NULL,
        ags text NOT NULL, ars text NOT NULL, municipality_name text,
        lookup_city text NOT NULL, locality_class text NOT NULL
           CHECK(locality_class IN ('source_city','geographic_municipality')),
        place_key text NOT NULL, house_number text NOT NULL, suffix_key text NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_osm_place_snapshot (
        singleton boolean PRIMARY KEY CHECK(singleton), sources jsonb NOT NULL,
        vg25_run_id text NOT NULL, generated_at text NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS adressen_osm_place_exact_idx
        ON behoerden.adressen_osm_place_ref
        (lower(btrim(lookup_city)),place_key,house_number,suffix_key)""",
)
INSERT_SQL="""
INSERT INTO behoerden.adressen_osm_place_ref
 (source_id,quellregion,ags,ars,municipality_name,lookup_city,locality_class,
  place_key,house_number,suffix_key)
SELECT source_id,quellregion,ags,ars,municipality_name,
       coalesce(ort,municipality_name),locality_class,place_key,hausnummer,suffix_key
FROM place_audit_candidates
WHERE locality_class IN ('source_city','geographic_municipality')
"""
VIEW_SQL="""
CREATE OR REPLACE VIEW behoerden.adressen_osm_place_current AS
WITH current_sources AS (
    SELECT jsonb_object_agg(quellregion,jsonb_build_object(
        'snapshot',metadata->>'snapshot','sha256',metadata->>'source_pbf_sha256',
        'imported_at',metadata->>'imported_at')) AS sources
    FROM behoerden.adressen_osm_import
), current_vg25 AS (
    SELECT run_id::text AS run_id FROM behoerden.import_runs
    WHERE source_id='vg25_gem' ORDER BY run_id DESC LIMIT 1
)
SELECT a.*,s.vg25_run_id,s.generated_at AS reference_generated_at
FROM behoerden.adressen_osm_place_ref a
CROSS JOIN behoerden.adressen_osm_place_snapshot s
CROSS JOIN current_sources c CROSS JOIN current_vg25 v
WHERE s.singleton AND s.sources=c.sources AND s.vg25_run_id=v.run_id
"""


def check_place_audit(previous,current):
    for key in AUDIT_KEYS:
        if key not in previous or previous[key]!=current[key]:
            raise ValueError("Place audit differs for "+key+"; rerun audit")
    if previous.get("source_table_unchanged") is not True:
        raise ValueError("Missing source preservation confirmation")


def verify_state_counts(report,rows):
    expected={r["state"]:(r["source_city_candidates"],r["geographic_candidates"])
              for r in report["states"] if r["eligible_candidates"]}
    actual={r["state"]:(r["source_city_candidates"],r["geographic_candidates"]) for r in rows}
    if expected!=actual or sum(sum(v) for v in actual.values())!=report["totals"]["eligible_candidates"]:
        raise ValueError("Place reference state counts differ from audit")
    return actual


def apply(locality_audit,place_audit,dsn=None):
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL lock_timeout = '10s'")
        conn.execute("""LOCK TABLE behoerden.adressen_osm, behoerden.adressen_osm_import,
                       behoerden.boundaries, behoerden.import_runs IN SHARE MODE""")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_osm_place_enrichment'))")
        print("Orts- und addr:place-Audit erneut prüfen",flush=True)
        current=collect_places(conn,locality_audit)
        check_place_audit(place_audit,current)
        total=current["totals"]["eligible_candidates"]
        if not total:
            raise ValueError("No eligible place references; refusing replacement")
        print("Separate addr:place-Referenz speichern:",total,flush=True)
        for sql in SCHEMA:
            conn.execute(sql)
        conn.execute("DELETE FROM behoerden.adressen_osm_place_ref")
        conn.execute("DELETE FROM behoerden.adressen_osm_place_snapshot")
        if conn.execute(INSERT_SQL).rowcount!=total:
            raise ValueError("Place insert count mismatch")
        generated=datetime.now(timezone.utc).isoformat()
        conn.execute("""INSERT INTO behoerden.adressen_osm_place_snapshot
                     (singleton,sources,vg25_run_id,generated_at)
                     VALUES (true,%s,%s,%s)""",
                     (Jsonb(current["sources"]),current["vg25_run_id"],generated))
        conn.execute(VIEW_SQL)
        conn.execute("ANALYZE behoerden.adressen_osm_place_ref")
        rows=conn.execute("""SELECT left(ags,2) AS state,
            count(*) FILTER(WHERE locality_class='source_city') AS source_city_candidates,
            count(*) FILTER(WHERE locality_class='geographic_municipality') AS geographic_candidates
            FROM behoerden.adressen_osm_place_current GROUP BY 1 ORDER BY 1""").fetchall()
        counts=verify_state_counts(current,rows)
        raw_check=conn.execute("""SELECT count(*) AS orphan_or_invalid
            FROM behoerden.adressen_osm_place_ref a
            LEFT JOIN behoerden.adressen_osm o
              ON a.source_id=o.source_id AND a.quellregion=o.quellregion
            WHERE o.source_id IS NULL OR o.strasse IS NOT NULL OR o.addr_place IS NULL
              OR lower(btrim(o.addr_place)) IS DISTINCT FROM a.place_key
              OR o.hausnummer IS DISTINCT FROM a.house_number
              OR lower(btrim(coalesce(o.hausnummerzusatz,''))) IS DISTINCT FROM a.suffix_key
              OR (a.locality_class='source_city' AND o.ort IS DISTINCT FROM a.lookup_city)
              OR (a.locality_class='geographic_municipality' AND
                 (o.ort IS NOT NULL OR a.municipality_name IS DISTINCT FROM a.lookup_city))
            """).fetchone()["orphan_or_invalid"]
        if raw_check:
            raise ValueError("Invalid source linkage")
        keys=dict(conn.execute("""WITH k AS (
            SELECT lower(btrim(lookup_city)),place_key,house_number,suffix_key,count(*) AS n
            FROM behoerden.adressen_osm_place_current GROUP BY 1,2,3,4
        ) SELECT count(*) AS distinct_text_keys,
                 count(*) FILTER(WHERE n>1) AS ambiguous_text_keys,
                 coalesce(sum(n),0)::bigint AS objects FROM k""").fetchone())
        if keys!=current["keys"]:
            raise ValueError("Place reference key totals differ from audit")
        print("Ortsreferenz und Mehrdeutigkeiten geprüft",flush=True)
        return dict(generated_at=generated,place_audit_generated_at=place_audit["generated_at"],
                    locality_audit_generated_at=locality_audit["generated_at"],
                    vg25_run_id=current["vg25_run_id"],sources=current["sources"],
                    references=total,references_by_state={k:{"source_city":v[0],
                         "geographic_municipality":v[1]} for k,v in counts.items()},
                    keys=keys,ambiguous_text_key_objects=current["totals"]["ambiguous_text_key_objects"],
                    orphan_or_invalid=raw_check,source_table_unchanged=True,
                    table="behoerden.adressen_osm_place_ref",view="behoerden.adressen_osm_place_current",
                    search_integration=False,
                    notes=["addr:place remains distinct from addr:street.",
                           "Keep every eligible identity, including ambiguous text keys.",
                           "Geographic municipality aliases are not postal localities.",
                           "Reference becomes unavailable if any source snapshot or VG25 run differs."])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--locality-audit",required=True,type=Path)
    parser.add_argument("--audit",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--apply",required=True,action="store_true")
    args=parser.parse_args()
    locality=json.loads(args.locality_audit.read_text(encoding="utf-8"))
    place=json.loads(args.audit.read_text(encoding="utf-8"))
    report=apply(locality,place,args.dsn)
    part=args.output.with_suffix(args.output.suffix+".part")
    part.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    part.replace(args.output)
    print("Bundesweit:",json.dumps(report,ensure_ascii=False),flush=True)
    print("Bericht:",args.output,flush=True)


if __name__=="__main__":
    main()
