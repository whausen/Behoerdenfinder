#!/usr/bin/env python3
"""Audit administrative enrichment candidates without changing persistent tables."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

REFERENCE_SQL = """
CREATE TEMP TABLE address_admin_ref ON COMMIT DROP AS
SELECT properties->>'ags' AS ags, properties->>'ars' AS ars,
       properties->>'gen' AS municipality_name,
       properties->>'objid' AS reference_id, geom
FROM behoerden.boundaries WHERE source_id='vg25_gem'
"""
VALIDATION_SQL = """
SELECT count(*) AS objects, count(DISTINCT ags) AS unique_ags,
       count(DISTINCT ars) AS unique_ars,
       count(*) FILTER (WHERE ags IS NULL OR ags !~ '^[0-9]{8}$'
           OR ars IS NULL OR ars !~ '^[0-9]{12}$'
           OR left(ags,2) <> left(ars,2) OR geom IS NULL
           OR ST_IsEmpty(geom) OR ST_SRID(geom) <> 4326
           OR NOT ST_IsValid(geom)) AS invalid
FROM address_admin_ref
"""
KEY_AUDIT_SQL = """
SELECT a.bundesland, count(*) AS addresses,
       count(*) FILTER (WHERE a.ags IS NULL) AS missing_ags,
       count(*) FILTER (WHERE a.ags IS NOT NULL AND r.ags IS NULL) AS ags_not_in_vg25,
       count(*) FILTER (WHERE a.ars IS NULL) AS missing_ars,
       count(*) FILTER (WHERE a.ars IS NULL AND r.ags IS NOT NULL) AS ars_candidates_from_ags,
       count(*) FILTER (WHERE a.ars IS NOT NULL AND r.ars IS NOT NULL
                            AND a.ars <> r.ars) AS existing_ars_conflicts,
       count(*) FILTER (WHERE a.ort IS NULL AND r.ags IS NOT NULL
                            AND r.municipality_name IS NOT NULL) AS missing_ort_with_municipality
FROM behoerden.adressen_de a
LEFT JOIN address_admin_ref r ON r.ags=a.ags
GROUP BY a.bundesland ORDER BY a.bundesland
"""
PARTS_SQL = """
CREATE TEMP TABLE address_admin_by_parts ON COMMIT DROP AS
SELECT ags, ST_Subdivide(geom, 256) AS geom
FROM address_admin_ref WHERE left(ags,2)='09'
"""
CANDIDATES_SQL = """
CREATE TEMP TABLE address_admin_by_candidates ON COMMIT DROP AS
SELECT a.source_id, a.ort, hit.ags_candidates
FROM behoerden.adressen_de a
LEFT JOIN LATERAL (
    SELECT array_agg(DISTINCT p.ags ORDER BY p.ags) AS ags_candidates
    FROM address_admin_by_parts p
    WHERE p.geom && a.geom AND ST_Covers(p.geom,a.geom)
) hit ON true
WHERE a.bundesland='09' AND a.ags IS NULL
"""
SPATIAL_AUDIT_SQL = """
SELECT count(*) AS examined,
       count(*) FILTER (WHERE ags_candidates IS NULL) AS no_match,
       count(*) FILTER (WHERE cardinality(ags_candidates)=1) AS unique_match,
       count(*) FILTER (WHERE cardinality(ags_candidates)>1) AS ambiguous_match
FROM address_admin_by_candidates
"""

def audit(dsn=None):
    from behoerden_resolver.db import connect
    conn = connect(dsn)
    try:
        # Temporary tables and indexes only; no durable DDL or DML.
        # Roll back explicitly even if the audit succeeds.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        print("VG25-Referenz prüfen", flush=True)
        conn.execute(REFERENCE_SQL)
        ref = dict(conn.execute(VALIDATION_SQL).fetchone())
        if (not ref["objects"] or ref["invalid"] or
                ref["objects"] != ref["unique_ags"] or
                ref["objects"] != ref["unique_ars"]):
            raise ValueError(f"VG25 is not a valid unique reference: {ref}")
        conn.execute("CREATE UNIQUE INDEX ON address_admin_ref (ags)")
        conn.execute("ANALYZE address_admin_ref")
        print("AGS/ARS-Zuordnung bundesweit prüfen", flush=True)
        rows = [dict(row) for row in conn.execute(KEY_AUDIT_SQL).fetchall()]
        print("Bayern: Gemeindegeometrien unterteilen und indizieren", flush=True)
        conn.execute(PARTS_SQL)
        conn.execute("CREATE INDEX ON address_admin_by_parts USING gist(geom)")
        conn.execute("ANALYZE address_admin_by_parts")
        print("Bayern: räumliche Zuordnung der Adresspunkte prüfen", flush=True)
        conn.execute(CANDIDATES_SQL)
        spatial = dict(conn.execute(SPATIAL_AUDIT_SQL).fetchone())
        if spatial["examined"] != sum(spatial[k] for k in ("no_match","unique_match","ambiguous_match")):
            raise ValueError("Spatial candidate accounting mismatch")
        if spatial["examined"] != next(row["missing_ags"] for row in rows if row["bundesland"]=="09"):
            raise ValueError("Bavaria source count mismatch")
        # No raw address details are exported by default; only candidate IDs for review.
        examples = [dict(row) for row in conn.execute("""
            SELECT source_id, ags_candidates FROM address_admin_by_candidates
            WHERE ags_candidates IS NULL OR cardinality(ags_candidates)>1
            ORDER BY source_id LIMIT 10
        """).fetchall()]
        report = {"generated_at":datetime.now(timezone.utc).isoformat(),
                  "reference_source":"vg25_gem", "reference":ref,
                  "states":rows, "bavaria_spatial":spatial,
                  "bavaria_problem_examples":examples,
                  "notes":["ARS candidates use the stored source AGS and the current VG25 reference.",
                           "Bavaria uses ST_Covers with unique distinct municipality code only.",
                           "An unmatched code can reflect different data vintages; never replace source codes silently.",
                           "Municipality name is not necessarily a postal or locality name.",
                           "No persistent database modifications."]}
        return report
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
    tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(args.output)
    print("VG25:",json.dumps(report["reference"],ensure_ascii=False))
    print("Land | AGS fehlt | AGS nicht in VG25 | ARS fehlt | ARS aus AGS | ARS Konflikte | Ort fehlt, Gemeinde vorhanden")
    for row in report["states"]:
        print(" | ".join(str(row[k]) for k in ("bundesland","missing_ags","ags_not_in_vg25","missing_ars","ars_candidates_from_ags","existing_ars_conflicts","missing_ort_with_municipality")))
    print("Bayern:",json.dumps(report["bavaria_spatial"],ensure_ascii=False))
    print("Bericht:",args.output)

if __name__=="__main__":
    main()
