"""Read-only diagnostic of nationwide finance district gaps and overlaps."""
import argparse
import json
from pathlib import Path
from .gemfa_flaechen import BuildProgress
from .finanzamt_bund import export_directory


def audit(dsn=None):
    from behoerden_resolver.db import connect
    progress = BuildProgress()
    progress.worker.start()
    try:
        with connect(dsn) as conn:
            conn.execute("SET LOCAL max_parallel_workers_per_gather=0")
            progress.stage("[1/5] Gemeinde- und Finanzamtsgeometrien vorbereiten")
            conn.execute("""CREATE TEMP TABLE audit_ref ON COMMIT DROP AS
                SELECT properties->>'ags' AS ags, min(area_name) AS name,
                ST_Union(ST_ReducePrecision(ST_CollectionExtract(ST_MakeValid(
                ST_Transform(geom,3035)),3),0.01),0.01) AS g
                FROM behoerden.boundaries WHERE source_id='vg25_gem'
                GROUP BY properties->>'ags'""")
            conn.execute("""CREATE TEMP TABLE audit_fa ON COMMIT DROP AS
                SELECT id,bufa_nr,name,source_id,geometry_status,
                ST_ReducePrecision(ST_CollectionExtract(ST_MakeValid(
                ST_Transform(geom,3035)),3),0.01) AS g
                FROM behoerden.finanzamt_bund_dev""")
            conn.execute("CREATE INDEX audit_ref_gix ON audit_ref USING gist(g)")
            conn.execute("CREATE INDEX audit_fa_gix ON audit_fa USING gist(g)")
            conn.execute("ANALYZE audit_ref")
            conn.execute("ANALYZE audit_fa")
            progress.stage("[2/5] Finanzamtsgebiete räumlich unterteilen")
            conn.execute("""CREATE TEMP TABLE audit_tiles ON COMMIT DROP AS
                SELECT id, ST_CollectionExtract(ST_Subdivide(g,256,0.01),3) AS g FROM audit_fa""")
            conn.execute("CREATE INDEX audit_tiles_gix ON audit_tiles USING gist(g)")
            conn.execute("ANALYZE audit_tiles")
            progress.stage("[3/5] Flächenlücken je Gemeinde messen")
            gaps = conn.execute("""WITH measured AS (
              SELECT r.ags,r.name,ST_Area(r.g) AS area_m2,
                ST_Area(CASE WHEN h.g IS NULL THEN r.g
                  ELSE ST_Difference(ST_CollectionExtract(r.g,3),h.g,0.01) END) AS gap_m2
              FROM audit_ref r LEFT JOIN LATERAL (
                SELECT ST_CollectionExtract(ST_Union(ST_CollectionExtract(ST_Intersection(t.g,r.g,0.01),3),0.01),3) AS g
                FROM audit_tiles t WHERE t.g && r.g AND ST_Intersects(t.g,r.g)
              ) h ON true
            ) SELECT *,100*gap_m2/NULLIF(area_m2,0) AS gap_percent
              FROM measured WHERE gap_m2>1 ORDER BY gap_m2 DESC""").fetchall()
            print("Gemeinden mit Lücken > 1 m²:",len(gaps),flush=True)
            print("Größte Lücken:",json.dumps(gaps[:30],ensure_ascii=False),flush=True)
            progress.stage("[4/5] Überlappungen nach Quellpaar untersuchen")
            overlaps = conn.execute("""WITH pairs AS (
              SELECT a.id AS id_a,b.id AS id_b,a.name AS name_a,b.name AS name_b,
                a.source_id AS source_a,b.source_id AS source_b,
                ST_Area(ST_CollectionExtract(ST_Intersection(a.g,b.g,0.01),3)) AS overlap_m2
              FROM audit_fa a JOIN audit_fa b ON a.id<b.id AND a.g && b.g
                AND ST_Intersects(a.g,b.g)
            ) SELECT * FROM pairs WHERE overlap_m2>1 ORDER BY overlap_m2 DESC""").fetchall()
            print("Größte Überlappungen:",json.dumps(overlaps[:20],ensure_ascii=False),flush=True)
            from collections import defaultdict
            state = defaultdict(float)
            for row in gaps:
                state[(row["ags"] or "??")[:2]] += row["gap_m2"]
            source = defaultdict(float)
            for row in overlaps:
                key = " / ".join(sorted([row["source_a"],row["source_b"]]))
                source[key] += row["overlap_m2"]
            result = {"gap_by_state_m2":dict(sorted(state.items())),
                      "pairwise_overlap_by_source_m2":dict(source),
                      "municipality_gaps":gaps,"overlap_pairs":overlaps,
                      "note":"Pairwise overlaps may count multiply-covered areas more than once. Municipality gaps >1 m²; not a new national union measure."}
            progress.stage("[5/5] Diagnose exportieren")
            out = export_directory()/"finanzamtsgebiete-audit.json"
            out.parent.mkdir(parents=True,exist_ok=True)
            out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
            print("Lücken je Bundesland (km²):",json.dumps({k:round(v/1e6,4) for k,v in state.items()}),flush=True)
            print("Paarweise Überlappungen je Quellpaar (km²):",json.dumps({k:round(v/1e6,4) for k,v in source.items()}),flush=True)
            print("Export:",out,flush=True)
    finally:
        progress.stop.set()
        progress.worker.join()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    audit(parser.parse_args().dsn)
