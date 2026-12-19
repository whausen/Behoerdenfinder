#!/usr/bin/env python3
"""Materialize separately versioned VG25 administrative enrichment; preserve source rows."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_admin import (
    REFERENCE_SQL, VALIDATION_SQL, KEY_AUDIT_SQL, PARTS_SQL,
    CANDIDATES_SQL, SPATIAL_AUDIT_SQL,
)

SCHEMA_SQL = (
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_de_admin_ref (
        ags text PRIMARY KEY, ars text NOT NULL UNIQUE,
        municipality_name text, reference_id text, vg25_run_id text NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_de_admin_spatial (
        bundesland text NOT NULL, source_id text NOT NULL, ags text NOT NULL,
        PRIMARY KEY (bundesland, source_id))""",
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_de_admin_spatial_snapshot (
        bundesland text PRIMARY KEY, source_sha256 text NOT NULL,
        source_imported_at text NOT NULL, vg25_run_id text NOT NULL)""",
)
VIEW_SQL = """
CREATE OR REPLACE VIEW behoerden.adressen_de_admin_effective AS
WITH current_vg25 AS (
    SELECT (SELECT run_id::text FROM behoerden.import_runs
            WHERE source_id='vg25_gem' ORDER BY run_id DESC LIMIT 1) AS run_id
)
SELECT a.*,
       COALESCE(a.ags, p.ags) AS ags_effective,
       COALESCE(a.ars, r.ars) AS ars_effective,
       r.municipality_name AS vg25_municipality_name,
       CASE WHEN a.ags IS NOT NULL THEN 'source'
            WHEN p.ags IS NOT NULL THEN 'vg25_spatial_unique' END AS ags_method,
       CASE WHEN a.ars IS NOT NULL THEN 'source'
            WHEN r.ars IS NOT NULL AND a.ags IS NOT NULL THEN 'vg25_from_source_ags'
            WHEN r.ars IS NOT NULL AND p.ags IS NOT NULL THEN 'vg25_spatial_unique' END AS ars_method,
       r.reference_id AS vg25_reference_id, r.vg25_run_id
FROM behoerden.adressen_de a
CROSS JOIN current_vg25 v
LEFT JOIN behoerden.adressen_de_import i ON i.bundesland=a.bundesland
LEFT JOIN behoerden.adressen_de_admin_spatial_snapshot s
       ON s.bundesland=a.bundesland AND s.vg25_run_id=v.run_id
       AND s.source_sha256=i.metadata->>'sha256'
       AND s.source_imported_at=i.metadata->>'imported_at'
LEFT JOIN behoerden.adressen_de_admin_spatial p
       ON p.bundesland=s.bundesland AND p.source_id=a.source_id AND a.ags IS NULL
LEFT JOIN behoerden.adressen_de_admin_ref r
       ON r.ags=COALESCE(a.ags,p.ags) AND r.vg25_run_id=v.run_id
"""
CHECK_SQL = """
SELECT count(*) AS addresses,
       count(*) FILTER (WHERE ags_effective IS NULL) AS missing_ags,
       count(*) FILTER (WHERE ars_effective IS NULL) AS missing_ars,
       count(*) FILTER (WHERE ags IS NULL AND ags_effective IS NOT NULL) AS derived_ags,
       count(*) FILTER (WHERE ars IS NULL AND ars_effective IS NOT NULL) AS derived_ars
FROM behoerden.adressen_de_admin_effective
"""

def expected_effective(rows, spatial):
    direct = sum(r["ars_candidates_from_ags"] for r in rows)
    # This audited snapshot has no source ARS on Bavaria's AGS-less records.
    matched = spatial["unique_match"]
    return dict(addresses=sum(r["addresses"] for r in rows),
                missing_ags=sum(r["missing_ags"] for r in rows)-matched,
                missing_ars=sum(r["missing_ars"] for r in rows)-direct-matched,
                derived_ags=matched, derived_ars=direct+matched)

def apply(audit, dsn=None):
    from behoerden_resolver.db import connect
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_de_admin_enrichment'))")
        print("VG25 und Quellbestand erneut prüfen", flush=True)
        conn.execute(REFERENCE_SQL)
        ref = dict(conn.execute(VALIDATION_SQL).fetchone())
        if (ref != audit["reference"] or ref["invalid"] or
                not ref["objects"] or ref["objects"] != ref["unique_ags"]
                or ref["objects"] != ref["unique_ars"]):
            raise ValueError(f"VG25 reference changed or invalid: {ref}")
        runs = conn.execute("SELECT DISTINCT run_id::text AS run_id FROM behoerden.boundaries WHERE source_id='vg25_gem'").fetchall()
        current = conn.execute("SELECT run_id::text AS run_id FROM behoerden.import_runs WHERE source_id='vg25_gem' ORDER BY run_id DESC LIMIT 1").fetchone()
        if len(runs)!=1 or not current or runs[0]["run_id"]!=current["run_id"]:
            raise ValueError("No single current VG25 reference run")
        run_id = current["run_id"]
        snapshot = conn.execute("""
            SELECT metadata->>'sha256' AS sha256, metadata->>'imported_at' AS imported_at
            FROM behoerden.adressen_de_import WHERE bundesland='09'
        """).fetchone()
        if not snapshot or not snapshot["sha256"] or not snapshot["imported_at"]:
            raise ValueError("Missing Bavaria source snapshot")
        conn.execute("CREATE UNIQUE INDEX ON address_admin_ref (ags)")
        conn.execute("ANALYZE address_admin_ref")
        rows = [dict(row) for row in conn.execute(KEY_AUDIT_SQL).fetchall()]
        if rows != audit["states"]:
            raise ValueError("Address key statistics changed since audit; rerun audit")
        if any(r["existing_ars_conflicts"] for r in rows):
            raise ValueError("Existing ARS conflicts require review")
        if conn.execute("SELECT EXISTS(SELECT 1 FROM behoerden.adressen_de WHERE bundesland='09' AND ags IS NULL AND ars IS NOT NULL) AS conflict").fetchone()["conflict"]:
            raise ValueError("Bavaria source ARS without AGS requires review")
        print("Bayern: räumliche Kandidaten erneut bestimmen", flush=True)
        conn.execute(PARTS_SQL)
        conn.execute("CREATE INDEX ON address_admin_by_parts USING gist(geom)")
        conn.execute("ANALYZE address_admin_by_parts")
        conn.execute(CANDIDATES_SQL)
        spatial = dict(conn.execute(SPATIAL_AUDIT_SQL).fetchone())
        if spatial != audit["bavaria_spatial"]:
            raise ValueError("Spatial results changed since audit; rerun audit")
        if spatial["examined"]!=sum(spatial[k] for k in ("no_match","unique_match","ambiguous_match")):
            raise ValueError("Spatial accounting mismatch")
        print("Separate Anreicherung speichern", flush=True)
        for sql in SCHEMA_SQL:
            conn.execute(sql)
        for table in ("adressen_de_admin_ref","adressen_de_admin_spatial","adressen_de_admin_spatial_snapshot"):
            conn.execute("DELETE FROM behoerden."+table)
        conn.execute("""INSERT INTO behoerden.adressen_de_admin_ref
            SELECT ags,ars,municipality_name,reference_id,%s FROM address_admin_ref""",(run_id,))
        result = conn.execute("""INSERT INTO behoerden.adressen_de_admin_spatial
            SELECT '09',source_id,ags_candidates[1] FROM address_admin_by_candidates
            WHERE cardinality(ags_candidates)=1""")
        if result.rowcount != spatial["unique_match"]:
            raise ValueError("Spatial insert count mismatch")
        conn.execute("""INSERT INTO behoerden.adressen_de_admin_spatial_snapshot
            VALUES ('09',%s,%s,%s)""",(snapshot["sha256"],snapshot["imported_at"],run_id))
        conn.execute("ANALYZE behoerden.adressen_de_admin_ref")
        conn.execute("ANALYZE behoerden.adressen_de_admin_spatial")
        conn.execute(VIEW_SQL)
        print("Effektive Sicht prüfen",flush=True)
        effective = dict(conn.execute(CHECK_SQL).fetchone())
        expected = expected_effective(rows, spatial)
        if effective != expected:
            raise ValueError(f"Effective inventory mismatch: actual={effective}, expected={expected}")
        report=dict(generated_at=datetime.now(timezone.utc).isoformat(),
                    reference_source="vg25_gem",vg25_run_id=run_id,
                    bavaria_snapshot=dict(snapshot),reference=ref,bavaria_spatial=spatial,
                    effective=effective,source_table_unchanged=True,
                    view="behoerden.adressen_de_admin_effective")
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--audit",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--apply",action="store_true",required=True)
    args=parser.parse_args()
    audit=json.loads(args.audit.read_text(encoding="utf-8"))
    report=apply(audit,args.dsn)
    tmp=args.output.with_suffix(args.output.suffix+".part")
    tmp.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    tmp.replace(args.output)
    print(json.dumps(report,indent=2,ensure_ascii=False))

if __name__=="__main__":
    main()
