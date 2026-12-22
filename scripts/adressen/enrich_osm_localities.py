#!/usr/bin/env python3
"""Materialize audited OSM municipality search aliases separately from source addresses."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_osm_localities import collect

AUDIT_KEYS = ("raw_regions", "identities", "sources", "vg25_reference",
              "vg25_run_id", "states", "totals")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_osm_locality_alias (
        source_id text PRIMARY KEY, quellregion text NOT NULL,
        ags text NOT NULL, ars text NOT NULL, municipality_name text NOT NULL,
        street_key text NOT NULL, house_number text NOT NULL, suffix_key text NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_osm_locality_snapshot (
        singleton boolean PRIMARY KEY CHECK (singleton),
        sources jsonb NOT NULL, vg25_run_id text NOT NULL,
        generated_at text NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS adressen_osm_locality_exact_idx
        ON behoerden.adressen_osm_locality_alias
        (lower(btrim(municipality_name)),street_key,house_number,suffix_key)""",
)

# All 16 source snapshots are checked together: changing even one extract may
# introduce a conflicting copy of a previously unique identity.
# This view exposes aliases only, never a replacement for addr:city.
VIEW_SQL = """
CREATE OR REPLACE VIEW behoerden.adressen_osm_locality_current AS
WITH current_sources AS (
    SELECT jsonb_object_agg(quellregion, jsonb_build_object(
        'snapshot',metadata->>'snapshot',
        'sha256',metadata->>'source_pbf_sha256',
        'imported_at',metadata->>'imported_at')) AS sources
    FROM behoerden.adressen_osm_import
), current_vg25 AS (
    SELECT run_id::text AS run_id FROM behoerden.import_runs
    WHERE source_id='vg25_gem' ORDER BY run_id DESC LIMIT 1
)
SELECT a.*, s.vg25_run_id, s.generated_at AS alias_generated_at
FROM behoerden.adressen_osm_locality_alias a
CROSS JOIN behoerden.adressen_osm_locality_snapshot s
CROSS JOIN current_sources c
CROSS JOIN current_vg25 v
WHERE s.singleton AND s.sources=c.sources AND s.vg25_run_id=v.run_id
"""

INSERT_SQL = """
INSERT INTO behoerden.adressen_osm_locality_alias
    (source_id,quellregion,ags,ars,municipality_name,street_key,house_number,suffix_key)
SELECT source_id,quellregion,ags,ars,municipality_name,
       lower(btrim(strasse)),hausnummer,lower(btrim(coalesce(hausnummerzusatz,'')))
FROM locality_candidates
WHERE ort IS NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL
  AND matches=1 AND municipality_name IS NOT NULL
"""


def check_audit(previous, current):
    for key in AUDIT_KEYS:
        if key not in previous or previous[key] != current[key]:
            raise ValueError("Audit differs for " + key + "; rerun locality audit")
    if previous.get("source_table_unchanged") is not True:
        raise ValueError("Missing audit source preservation confirmation")


def expected_counts(report):
    return {r["state"]: r["municipality_alias_candidates"]
            for r in report["states"] if r["municipality_alias_candidates"] > 0}


def verify_counts(expected, rows, expected_total):
    actual = {r["state"]: r["n"] for r in rows}
    if expected != actual or sum(actual.values()) != expected_total:
        raise ValueError("Alias counts differ from validated audit")
    return actual


def apply(previous, dsn=None):
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        # Prevent source replacements during the consistent staging transaction.
        # Fail rather than wait indefinitely if another import is running.
        conn.execute("SET LOCAL lock_timeout = '10s'")
        conn.execute("""LOCK TABLE behoerden.adressen_osm, behoerden.adressen_osm_import,
                     behoerden.boundaries, behoerden.import_runs IN SHARE MODE""")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_osm_locality_enrichment'))")
        print("Audit reproduzieren und alle Quellversionen vergleichen", flush=True)
        current = collect(conn)
        check_audit(previous, current)
        total = current["totals"]["municipality_alias_candidates"]
        if not total:
            raise ValueError("No eligible aliases; refusing replacement")
        print("Separate Ortsreferenz transaktional speichern:", total, flush=True)
        for sql in SCHEMA:
            conn.execute(sql)
        conn.execute("DELETE FROM behoerden.adressen_osm_locality_alias")
        conn.execute("DELETE FROM behoerden.adressen_osm_locality_snapshot")
        if conn.execute(INSERT_SQL).rowcount != total:
            raise ValueError("Alias insert count mismatch")
        generated = datetime.now(timezone.utc).isoformat()
        conn.execute("""INSERT INTO behoerden.adressen_osm_locality_snapshot
                      (singleton,sources,vg25_run_id,generated_at)
                      VALUES (true,%s,%s,%s)""",
                     (Jsonb(current["sources"]), current["vg25_run_id"], generated))
        conn.execute(VIEW_SQL)
        conn.execute("ANALYZE behoerden.adressen_osm_locality_alias")
        rows = conn.execute("""SELECT left(ags,2) AS state,count(*) AS n
            FROM behoerden.adressen_osm_locality_current GROUP BY 1 ORDER BY 1""").fetchall()
        counts = verify_counts(expected_counts(current), rows, total)
        # Verify reference to the canonical raw row and the unchanged source city.
        validation = conn.execute("""SELECT count(*) AS orphan_or_invalid
            FROM behoerden.adressen_osm_locality_alias a
            LEFT JOIN behoerden.adressen_osm o
              ON o.source_id=a.source_id AND o.quellregion=a.quellregion
            WHERE o.source_id IS NULL OR o.ort IS NOT NULL
              OR lower(btrim(o.strasse)) IS DISTINCT FROM a.street_key
              OR o.hausnummer IS DISTINCT FROM a.house_number
              OR lower(btrim(coalesce(o.hausnummerzusatz,''))) IS DISTINCT FROM a.suffix_key
            """).fetchone()["orphan_or_invalid"]
        if validation:
            raise ValueError("Invalid source linkage")
        print("Referenztabelle und aktuelle Sicht geprüft", flush=True)
        return dict(generated_at=generated, audit_generated_at=previous["generated_at"],
                    sources=current["sources"], vg25_run_id=current["vg25_run_id"],
                    aliases=total, aliases_by_state=counts,
                    orphan_or_invalid=validation, source_table_unchanged=True,
                    table="behoerden.adressen_osm_locality_alias",
                    view="behoerden.adressen_osm_locality_current",
                    method="vg25_municipality_search_alias",
                    postal_authoritative=False,
                    search_integration=False,
                    notes=["Separate geographic search alias; never replaces addr:city.",
                           "OSM-derived search keys retain source provenance; VG25 version recorded.",
                           "View exposes no aliases when any OSM snapshot or VG25 run differs.",
                           "Existing search remains unchanged until explicit integration."])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--apply", required=True, action="store_true")
    args = parser.parse_args()
    previous = json.loads(args.audit.read_text(encoding="utf-8"))
    report = apply(previous, args.dsn)
    part = args.output.with_suffix(args.output.suffix+".part")
    part.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    part.replace(args.output)
    print("Bundesweit:", json.dumps(report, ensure_ascii=False), flush=True)
    print("Bericht:", args.output, flush=True)


if __name__ == "__main__":
    main()
