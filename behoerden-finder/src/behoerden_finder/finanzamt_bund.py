"""DEV national finance district export. Partial coverage is explicitly reported."""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

DISCLAIMER = ("Bundesweiter Datenbestand mit möglichen Abdeckungslücken; "
              "allgemeine räumliche Zuordnung, keine Einzelfallzuständigkeit. "
              "Amtliche und abgeleitete Geometrien sind getrennt gekennzeichnet.")
DOWNLOAD = "/api/geodaten/finanzamtsgebiete.geojson"
METADATA = "/api/geodaten/finanzamtsgebiete.json"
PUBLIC_BASE = "https://behoerdenfinder-dev.hack4gdi.de"


def export_directory():
    import os
    return Path(os.environ.get("FINANZAMT_BUND_DIR",
                               "/opt/behoerdenfinder-dev/geodaten/deutschland"))


def dataset_info():
    folder = export_directory()
    try:
        meta = json.loads((folder / "finanzamtsgebiete.json").read_text())
        if not (folder / "finanzamtsgebiete.geojson").is_file():
            return None
        return {**meta, "download_url": PUBLIC_BASE + DOWNLOAD,
                "metadata_url": PUBLIC_BASE + METADATA}
    except (OSError, ValueError):
        return None


def build(dsn=None):
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    folder = export_directory()
    folder.mkdir(parents=True, exist_ok=True)
    with connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('finanzamt_bund_dev'))")
        conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.finanzamt_bund_dev (
          id text PRIMARY KEY, bufa_nr text, name text NOT NULL, source_id text NOT NULL,
          geometry_status text NOT NULL, geom geometry(MultiPolygon,4326) NOT NULL,
          metadata jsonb NOT NULL, CHECK(ST_IsValid(geom) AND NOT ST_IsEmpty(geom)))""")
        conn.execute("""CREATE INDEX IF NOT EXISTS finanzamt_bund_dev_gix
          ON behoerden.finanzamt_bund_dev USING gist(geom)""")
        conn.execute("""CREATE TEMP TABLE fa_input (
          id text, bufa_nr text, name text, source_id text, geometry_status text,
          priority integer, g geometry, metadata jsonb) ON COMMIT DROP""")
        # Work in the common European equal-area CRS. Source metadata survives.
        conn.execute("""INSERT INTO fa_input
          SELECT a.source_id||':'||a.source_key,
            CASE WHEN a.source_id='gemfa_vg25' AND a.properties->'gemfa_office'->>'BuFaNr' ~ '^[0-9]{4}$'
                 THEN a.properties->'gemfa_office'->>'BuFaNr' ELSE NULL END,
            a.authority_name,a.source_id,
            CASE WHEN a.source_id='gemfa_vg25' THEN 'municipality_assignment' ELSE 'official' END,
            CASE WHEN a.source_id='gemfa_vg25' THEN 3 ELSE 1 END,
            ST_ReducePrecision(ST_Transform(a.geom,3035),0.01),
            jsonb_build_object('source_key',a.source_key,'source_date',a.source_date,
              'evidence_url',a.evidence_url,'license',i.manifest->'source'->>'license',
              'license_url',i.manifest->'source'->>'license_url',
              'attribution',i.manifest->'source'->>'attribution')
          FROM behoerden.authorities a JOIN behoerden.import_runs i ON i.run_id=a.run_id
          WHERE a.category='finanzamt' AND a.source_id IN ('by_finanzamt','hh_finanzamt','gemfa_vg25')""")
        if conn.execute("SELECT to_regclass('behoerden.gemfa_derived_dev') AS t").fetchone()["t"]:
            conn.execute("""INSERT INTO fa_input
              SELECT 'derived:'||ags||':'||bufa_nr,bufa_nr,name,'gemfa_adresspunkte_derived',
                'derived',2,ST_ReducePrecision(ST_Transform(geom,3035),0.01),metadata
              FROM behoerden.gemfa_derived_dev
              WHERE metadata->>'coverage_mode'='full_municipality'""")
        counts = conn.execute("SELECT source_id,count(*) AS n FROM fa_input GROUP BY source_id").fetchall()
        print("Quellen:",counts,flush=True)
        if not counts:
            raise ValueError("Keine Finanzamtsgeometrien vorhanden")
        conn.execute("""CREATE TEMP TABLE fa_masks ON COMMIT DROP AS
          SELECT priority, ST_Union(g,0.01) AS g FROM fa_input GROUP BY priority""")
        # Priority is source-level, never arbitrary within one source tier.
        # Official geometry remains unchanged apart from precision/CRS;
        # lower priority fallback is clipped only in covered areas.
        conn.execute("""CREATE TEMP TABLE fa_parts ON COMMIT DROP AS
          SELECT a.id,a.bufa_nr,a.name,a.source_id,a.geometry_status,a.metadata,
            ST_CollectionExtract(CASE WHEN h.g IS NULL THEN a.g
              ELSE ST_Difference(a.g,h.g,0.01) END,3) AS g
          FROM fa_input a LEFT JOIN LATERAL
            (SELECT ST_Union(m.g,0.01) AS g FROM fa_masks m WHERE m.priority<a.priority) h ON true""")
        conn.execute("DELETE FROM behoerden.finanzamt_bund_dev")
        # Only proven BuFaNr values are merged. Regional IDs remain source-qualified.
        conn.execute("""INSERT INTO behoerden.finanzamt_bund_dev
          SELECT COALESCE('bufa:'||bufa_nr,id),bufa_nr,min(name),
            CASE WHEN count(DISTINCT source_id)=1 THEN min(source_id) ELSE 'mixed' END,
            CASE WHEN count(DISTINCT geometry_status)=1 THEN min(geometry_status) ELSE 'mixed' END,
            ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Transform(ST_Union(g,0.01),4326)),3)),
            jsonb_build_object('parts',jsonb_agg(jsonb_build_object('source_id',source_id,
              'name',name,'geometry_status',geometry_status,'metadata',metadata)),
              'case_competence_verified',false)
          FROM fa_parts WHERE NOT ST_IsEmpty(g)
          GROUP BY COALESCE('bufa:'||bufa_nr,id),bufa_nr""")
        # Quantify coverage against VG25 rather than claiming completeness.
        quality = dict(conn.execute("""WITH ref AS (
            SELECT ST_Union(ST_ReducePrecision(ST_Transform(geom,3035),0.01),0.01) AS g
            FROM behoerden.boundaries WHERE source_id='vg25_gem'
          ), parts AS (
            SELECT ST_ReducePrecision(ST_Transform(geom,3035),0.01) AS g
            FROM behoerden.finanzamt_bund_dev
          ), merged AS (
            SELECT count(*) AS n, sum(ST_Area(g)) AS sum_m2,ST_Union(g,0.01) AS g FROM parts
          )
          SELECT n,ST_Area(ref.g) AS reference_m2,ST_Area(ST_Intersection(ref.g,merged.g,0.01)) AS covered_m2,
            ST_Area(ST_Difference(ref.g,merged.g,0.01)) AS gap_m2,
            ST_Area(ST_Difference(merged.g,ref.g,0.01)) AS outside_m2,
            greatest(0,sum_m2-ST_Area(merged.g)) AS overlap_m2
          FROM ref CROSS JOIN merged""").fetchone())
        if not quality["reference_m2"] or not quality["n"]:
            raise ValueError("Keine belastbare Referenzfläche oder keine Ergebnisgeometrien")
        quality["coverage_percent"] = 100*quality["covered_m2"]/quality["reference_m2"]
        print("Qualität:",json.dumps(quality),flush=True)
        rows = conn.execute("""SELECT id,bufa_nr,name,source_id,geometry_status,metadata,
          ST_AsGeoJSON(geom,15)::jsonb AS geometry FROM behoerden.finanzamt_bund_dev ORDER BY id""").fetchall()
        gaps = conn.execute("""SELECT DISTINCT b.properties->>'ags' AS ags,b.area_name
          FROM behoerden.boundaries b WHERE b.source_id='vg25_gem'
          AND NOT EXISTS (SELECT 1 FROM behoerden.finanzamt_bund_dev f
            WHERE f.geom && b.geom AND ST_Covers(f.geom,ST_PointOnSurface(b.geom)))
          ORDER BY ags""").fetchall()
        features = [{"type":"Feature","id":r["id"],"geometry":r["geometry"],
                     "properties":{k:v for k,v in r.items() if k not in ("id","geometry")}} for r in rows]
        meta = {"title":"Finanzamtszuständigkeitsgebiete Deutschland (DEV)",
                "built_at":datetime.now(timezone.utc).isoformat(),"version":"0.6.0",
                "quality":quality,"source_counts":counts,"municipalities_without_point_coverage":gaps,
                "municipality_gap_check":"point-on-surface diagnostic, not full area check",
                "identifier_policy":"merge only proven BuFaNr; otherwise source-qualified IDs",
                "disclaimer":DISCLAIMER,"complete":False}
        # Export before commit to temporary files; publish after transaction.
        (folder/"finanzamtsgebiete.geojson.tmp").write_text(json.dumps(
            {"type":"FeatureCollection","features":features},ensure_ascii=False),encoding="utf-8")
        (folder/"finanzamtsgebiete.json.tmp").write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
    (folder/"finanzamtsgebiete.geojson.tmp").replace(folder/"finanzamtsgebiete.geojson")
    (folder/"finanzamtsgebiete.json.tmp").replace(folder/"finanzamtsgebiete.json")
    print("Export:",folder,flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    build(parser.parse_args().dsn)
