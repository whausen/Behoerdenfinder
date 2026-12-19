#!/usr/bin/env python3
"""Compare OSM postal areas with source address PLZ; aggregate only, no durable DB writes."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

AUDIT_SQL = """
SELECT count(*) AS addresses,
       count(*) FILTER (WHERE a.plz IS NOT NULL) AS source_plz,
       count(*) FILTER (WHERE a.plz IS NULL) AS missing_source_plz,
       count(*) FILTER (WHERE a.plz IS NOT NULL AND h.n=1 AND h.candidate=a.plz) AS known_agree,
       count(*) FILTER (WHERE a.plz IS NOT NULL AND h.n=1 AND h.candidate<>a.plz) AS known_conflict,
       count(*) FILTER (WHERE a.plz IS NOT NULL AND h.n=0) AS known_no_match,
       count(*) FILTER (WHERE a.plz IS NOT NULL AND h.n>1) AS known_ambiguous,
       count(*) FILTER (WHERE a.plz IS NOT NULL AND h.n>1 AND h.source_in_candidates) AS known_ambiguous_includes_source,
       count(*) FILTER (WHERE a.plz IS NULL AND h.n=1) AS missing_unique_candidate,
       count(*) FILTER (WHERE a.plz IS NULL AND h.n=0) AS missing_no_match,
       count(*) FILTER (WHERE a.plz IS NULL AND h.n>1) AS missing_ambiguous
FROM behoerden.adressen_de a
CROSS JOIN LATERAL (
    SELECT count(DISTINCT p.plz) AS n, min(p.plz) AS candidate,
           bool_or(p.plz=a.plz) AS source_in_candidates
    FROM osm_plz_parts p
    WHERE p.geom && a.geom AND ST_Covers(p.geom,a.geom)
) h
WHERE a.bundesland=%s
"""

def verify_counts(row, expected):
    if (row["addresses"] != expected
        or row["addresses"] != row["source_plz"] + row["missing_source_plz"]
        or row["source_plz"] != sum(row[k] for k in ("known_agree","known_conflict","known_no_match","known_ambiguous"))
        or row["missing_source_plz"] != sum(row[k] for k in ("missing_unique_candidate","missing_no_match","missing_ambiguous"))
        or row["known_ambiguous_includes_source"] > row["known_ambiguous"]):
        raise ValueError("Audit accounting mismatch: " + str(row))

def audit(dsn=None):
    from behoerden_resolver.db import connect
    conn = connect(dsn)
    try:
        # Temporary index only; rollback explicitly even on success.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        ref = conn.execute("SELECT metadata FROM behoerden.plz_gebiete_osm_import WHERE singleton").fetchone()
        if not ref or not ref["metadata"].get("complete"):
            raise ValueError("No complete PLZ import metadata")
        ref = ref["metadata"]
        count = conn.execute("SELECT count(*) AS n FROM behoerden.plz_gebiete_osm").fetchone()["n"]
        if count != ref["expected"] or ref["license"] != "ODbL-1.0":
            raise ValueError("PLZ reference snapshot mismatch")
        snapshots = [dict(r) for r in conn.execute("""
            SELECT bundesland, metadata->>'sha256' AS sha256,
                metadata->>'imported_at' AS imported_at,
                (metadata->'counts'->>'accepted')::bigint AS expected
            FROM behoerden.adressen_de_import ORDER BY bundesland
        """).fetchall()]
        if [r["bundesland"] for r in snapshots] != [f"{i:02}" for i in range(1,17)] or any(
                not r["sha256"] or not r["imported_at"] or not r["expected"] for r in snapshots):
            raise ValueError("Expected 16 complete address import snapshots")
        print("PLZ-Geometrien unterteilen und temporär indizieren", flush=True)
        conn.execute("""CREATE TEMP TABLE osm_plz_parts ON COMMIT DROP AS
            SELECT plz, ST_Subdivide(geom,256) AS geom FROM behoerden.plz_gebiete_osm""")
        conn.execute("CREATE INDEX ON osm_plz_parts USING gist(geom)")
        conn.execute("ANALYZE osm_plz_parts")
        parts = conn.execute("SELECT count(*) AS n FROM osm_plz_parts").fetchone()["n"]
        print("Teilflächen:", parts, flush=True)
        rows = []
        for snap in snapshots:
            land = snap["bundesland"]
            print("Prüfe Bundesland:", land, flush=True)
            row = dict(conn.execute(AUDIT_SQL, (land,)).fetchone())
            verify_counts(row, snap["expected"])
            rows.append(dict(bundesland=land, **row))
            print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
        totals = {k:sum(r[k] for r in rows) for k in rows[0] if k!="bundesland"}
        verify_counts(totals, sum(s["expected"] for s in snapshots))
        total_db = conn.execute("SELECT count(*) AS n FROM behoerden.adressen_de").fetchone()["n"]
        if total_db != totals["addresses"]:
            raise ValueError("Address inventory count mismatch")
        return dict(generated_at=datetime.now(timezone.utc).isoformat(),
                    plz_reference=ref, address_snapshots=snapshots, subdivided_parts=parts,
                    states=rows, totals=totals, persistent_database_unchanged=True,
                    notes=[
                        "ST_Covers on subdivided polygons; repeated hits of the same PLZ are counted once.",
                        "Matches indicate agreement with source PLZ, not independent postal ground truth.",
                        "No match or conflicting/ambiguous candidate is not automatically corrected.",
                        "The audit measures ambiguity at address points, not full polygon topology.",
                        "No per-address joined data are stored or exported."])
    finally:
        conn.rollback()
        conn.close()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.dsn)
    tmp = args.output.with_suffix(args.output.suffix + ".part")
    tmp.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n", encoding="utf-8")
    tmp.replace(args.output)
    print("=== BUNDESWEIT ===")
    print(json.dumps(report["totals"],indent=2,ensure_ascii=False))
    print("Bericht:",args.output)

if __name__ == "__main__":
    main()
