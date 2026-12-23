#!/usr/bin/env python3
"""Audit GN250 and optionally add an immutable source snapshot to PostGIS."""
import argparse
import gzip
import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

from audit_admin import REFERENCE_SQL, VALIDATION_SQL
from import_addresses_osm import sha256
from audit_districts import write_json

CONFIG=Path(__file__).resolve().parents[2]/"config/adressen/gn250.json"
KINDS=("points","bbox")


def archive_info(archive, expected_sha, config):
    digest=sha256(archive)
    if digest!=expected_sha.lower() or not re.fullmatch(r"[a-fA-F0-9]{64}",expected_sha):
        raise ValueError("GN250 ZIP SHA-256 mismatch")
    with ZipFile(archive) as z:
        names=z.namelist()
        if len(set(names))!=len(names):
            raise ValueError("Duplicate archive member")
        required=["dokumentation/aktualitaet.txt","dokumentation/gn250.pdf",
                  "dokumentation/nutzungsbedingungen_gn250.pdf","dokumentation/datenquellen_gn250.pdf"]
        for member in config["layers"].values():
            required += [member[:-4]+suffix for suffix in (".shp",".shx",".dbf",".prj",".cpg")]
        if not set(required).issubset(names):
            raise ValueError("Incomplete GN250 archive")
        date=datetime.strptime(z.read("dokumentation/aktualitaet.txt").decode("utf-8-sig").strip(),"%d.%m.%Y").date().isoformat()
        docs={n:hashlib.sha256(z.read(n)).hexdigest() for n in required if n.startswith("dokumentation/")}
    return dict(source_sha256=digest,source_zip=str(archive),source_bytes=archive.stat().st_size,
                datenstand=date,documentation_sha256=docs)


def prepare(archive, folder, expected_sha, config, gdal_python):
    report=archive_info(archive,expected_sha,config)
    report.update(config,generated_at=datetime.now(timezone.utc).isoformat(),
                  status="preparing",applied=False,layers={})
    write_json(folder/"quality-gn250.json",report)
    for kind in KINDS:
        print("Native Geometrien und Attribute lesen:",kind,flush=True)
        dst=folder/(kind+".jsonl.gz")
        result=subprocess.check_output([gdal_python,str(Path(__file__).with_name("gn250_extract.py")),
                                       str(archive),config["layers"][kind],str(dst),kind],text=True)
        report["layers"][kind]=dict(json.loads(result),sha256=sha256(dst),file=dst.name)
        write_json(folder/"quality-gn250.json",report)
    if sha256(archive)!=expected_sha.lower():
        raise ValueError("GN250 ZIP changed during extraction")
    return report


def stage(conn,folder,kind,meta):
    from psycopg.types.json import Jsonb
    table="gn250_stage_"+kind
    path=folder/meta["file"]
    if sha256(path)!=meta["sha256"]:
        raise ValueError("Extract checksum mismatch")
    conn.execute(f"""CREATE TEMP TABLE {table} (
        source_fid bigint, properties jsonb NOT NULL, wkb text,
        nnid text, geom geometry(Geometry,25832)) ON COMMIT DROP""")
    with conn.cursor().copy(f"COPY {table} (source_fid,properties,wkb) FROM STDIN") as copy, gzip.open(path,"rt",encoding="utf-8") as src:
        for line in src:
            fid,attrs,wkb=json.loads(line)
            copy.write_row((fid,Jsonb(attrs),wkb))
    if sha256(path)!=meta["sha256"]:
        raise ValueError("Extract changed while staging")
    conn.execute(f"""UPDATE {table} SET nnid=properties->>'NNID',
        geom=ST_GeomFromWKB(decode(wkb,'hex'),25832)""")
    types="'ST_Point'" if kind=="points" else "'ST_Polygon','ST_MultiPolygon'"
    quality=dict(conn.execute(f"""SELECT count(*) AS objects,
        count(DISTINCT source_fid) AS unique_fid,count(DISTINCT nnid) AS unique_nnid,
        count(*) FILTER(WHERE nnid IS NULL OR btrim(nnid)='') AS missing_nnid,
        count(*) FILTER(WHERE geom IS NULL OR ST_IsEmpty(geom) OR NOT ST_IsValid(geom)
            OR ST_NDims(geom)<>2 OR ST_GeometryType(geom) NOT IN ({types})) AS invalid_geom,
        count(*) FILTER(WHERE properties->>'GEMTEIL'='Ja') AS districts,
        count(*) FILTER(WHERE properties->>'GEMTEIL'='Ja' AND
            (coalesce(properties->>'AGS','') !~ '^[0-9]{{8}}$' OR
             coalesce(properties->>'ARS','') !~ '^[0-9]{{12}}$')) AS incomplete_district_keys,
        count(*) FILTER(WHERE properties->>'GEMTEIL'='Ja' AND
             (coalesce(properties->>'NAME','')='' OR coalesce(properties->>'GEMEINDE','')='')) AS incomplete_district_names
        FROM {table}""").fetchone())
    return quality


def structural_ok(stats, expected):
    return (expected>0 and stats["objects"]==expected==stats["unique_fid"]==stats["unique_nnid"]
            and not stats["missing_nnid"] and not stats["invalid_geom"])


def audit_staged(conn,report,expected_objects,expected_districts):
    q=report["quality"]
    for kind in KINDS:
        stats=q[kind]
        if not structural_ok(stats,report["layers"][kind]["count"]):
            raise ValueError(f"Structural validation failed: {kind}: {stats}")
        if expected_objects is not None and stats["objects"]!=expected_objects:
            raise ValueError(f"Unexpected object count: {kind}")
        if expected_districts is not None and stats["districts"]!=expected_districts:
            raise ValueError(f"Unexpected district count: {kind}")
        conn.execute(f"CREATE UNIQUE INDEX ON gn250_stage_{kind}(nnid)")
        conn.execute(f"ANALYZE gn250_stage_{kind}")
    q["pairs"]=dict(conn.execute("""SELECT count(*) FILTER(WHERE p.nnid IS NULL) AS bbox_only,
      count(*) FILTER(WHERE b.nnid IS NULL) AS points_only,
      count(*) FILTER(WHERE p.nnid IS NOT NULL AND b.nnid IS NOT NULL) AS paired,
      count(*) FILTER(WHERE p.nnid IS NOT NULL AND b.nnid IS NOT NULL
                  AND NOT ST_Covers(b.geom,p.geom)) AS point_outside_bbox,
      count(*) FILTER(WHERE p.nnid IS NOT NULL AND b.nnid IS NOT NULL
                  AND NOT ST_DWithin(b.geom,p.geom,0.01)) AS point_outside_bbox_over_1cm,
      count(*) FILTER(WHERE p.nnid IS NOT NULL AND b.nnid IS NOT NULL AND
                  (p.properties->'NAME' IS DISTINCT FROM b.properties->'NAME'
                   OR p.properties->'AGS' IS DISTINCT FROM b.properties->'AGS'
                   OR p.properties->'ARS' IS DISTINCT FROM b.properties->'ARS'
                   OR p.properties->'GEMTEIL' IS DISTINCT FROM b.properties->'GEMTEIL')) AS core_attribute_conflicts
      FROM gn250_stage_points p FULL JOIN gn250_stage_bbox b USING(nnid)""").fetchone())
    if q["pairs"]["bbox_only"] or q["pairs"]["points_only"]:
        raise ValueError("GN250 point and bbox identity sets differ")
    conn.execute(REFERENCE_SQL)
    ref=dict(conn.execute(VALIDATION_SQL).fetchone())
    if not ref["objects"] or ref["invalid"] or ref["objects"]!=ref["unique_ags"] or ref["objects"]!=ref["unique_ars"]:
        raise ValueError("Invalid VG25 reference")
    q["vg25_reference"]=ref
    runs=[r["run_id"] for r in conn.execute("SELECT DISTINCT run_id::text AS run_id FROM behoerden.boundaries WHERE source_id='vg25_gem'")]
    if len(runs)!=1 or not runs[0]:
        raise ValueError("Expected one VG25 run")
    q["vg25_run_id"]=runs[0]
    conn.execute("CREATE UNIQUE INDEX ON address_admin_ref(ags)")
    conn.execute("CREATE INDEX ON address_admin_ref USING gist(geom)")
    conn.execute("ANALYZE address_admin_ref")
    print("Gemeindeteile: AGS/ARS und Punktlage mit VG25 vergleichen",flush=True)
    conn.execute("""CREATE TEMP TABLE gn250_district_review ON COMMIT DROP AS
      SELECT p.nnid,p.properties->>'NAME' AS name,p.properties->>'BUNDESLAND' AS state,
        p.properties->>'GEMEINDE' AS municipality,p.properties->>'AGS' AS ags,
        p.properties->>'ARS' AS ars,r.municipality_name AS vg25_name,r.ars AS vg25_ars,
        CASE WHEN r.ags IS NULL THEN 'ags_not_found'
             WHEN r.ars IS DISTINCT FROM p.properties->>'ARS' THEN 'ars_conflict'
             ELSE 'keys_match' END AS key_status,
        hit.ags_candidates,
        CASE WHEN cardinality(hit.ags_candidates)=1 AND hit.ags_candidates[1]=p.properties->>'AGS' THEN 'spatial_match'
             WHEN cardinality(hit.ags_candidates)>1 THEN 'spatial_ambiguous'
             WHEN hit.ags_candidates IS NULL THEN 'no_spatial_match'
             ELSE 'spatial_conflict' END AS spatial_status
      FROM gn250_stage_points p
      LEFT JOIN address_admin_ref r ON r.ags=p.properties->>'AGS'
      LEFT JOIN LATERAL (
          SELECT array_agg(g.ags ORDER BY g.ags) AS ags_candidates
          FROM address_admin_ref g
          WHERE g.geom && ST_Transform(p.geom,4326) AND ST_Covers(g.geom,ST_Transform(p.geom,4326))
      ) hit ON true
      WHERE p.properties->>'GEMTEIL'='Ja'""")
    q["districts_by_state"]=[dict(r) for r in conn.execute("""SELECT state,count(*) AS districts
          FROM gn250_district_review GROUP BY state ORDER BY state""")]
    q["district_vg25"]=[dict(r) for r in conn.execute("""SELECT key_status,spatial_status,count(*) AS n
          FROM gn250_district_review GROUP BY key_status,spatial_status ORDER BY 1,2""")]
    q["municipalities"]=conn.execute("SELECT count(DISTINCT ags) AS n FROM gn250_district_review").fetchone()["n"]
    q["ebersheim"]=[dict(r) for r in conn.execute("SELECT * FROM gn250_district_review WHERE lower(name)='ebersheim'")]
    if sum(r["n"] for r in q["district_vg25"])!=q["points"]["districts"]:
        raise ValueError("District review accounting mismatch")


def publish(conn, report):
    from psycopg.types.json import Jsonb
    digest=report["source_sha256"]
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.gn250_imports'))")
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.gn250_imports(
        source_sha256 text PRIMARY KEY, metadata jsonb NOT NULL)""")
    if conn.execute("SELECT 1 FROM behoerden.gn250_imports WHERE source_sha256=%s",(digest,)).fetchone():
        raise ValueError("This GN250 snapshot has already been imported; existing data unchanged")
    report.update(status="imported",applied=True,imported_at=datetime.now(timezone.utc).isoformat())
    conn.execute("INSERT INTO behoerden.gn250_imports VALUES (%s,%s)",(digest,Jsonb(report)))
    for kind in KINDS:
        table="gn250_"+kind
        conn.execute(f"""CREATE TABLE IF NOT EXISTS behoerden.{table}(
            source_sha256 text REFERENCES behoerden.gn250_imports(source_sha256),
            nnid text NOT NULL, source_fid bigint NOT NULL, properties jsonb NOT NULL,
            geom geometry(Geometry,25832) NOT NULL,
            PRIMARY KEY(source_sha256,nnid))""")
        result=conn.execute(f"""INSERT INTO behoerden.{table}
          SELECT %s,nnid,source_fid,properties,geom FROM gn250_stage_{kind}""",(digest,))
        if result.rowcount!=report["quality"][kind]["objects"]:
            raise ValueError(f"Imported row count mismatch: {kind}")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_geom_idx ON behoerden.{table} USING gist(geom)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_ags_idx ON behoerden.{table} ((properties->>'AGS'))")
        conn.execute(f"ANALYZE behoerden.{table}")


def run(args):
    from behoerden_resolver.db import connect
    config=json.loads(CONFIG.read_text())
    folder=args.output_dir
    folder.mkdir(parents=True,exist_ok=False)
    report={"status":"preparing","applied":False}
    try:
        report=prepare(args.zip.resolve(strict=True),folder,args.sha256,config,args.gdal_python)
        report["quality"]={}
        report["notes"]=["Original decoded attributes and native CRS retained; ZIP remains authoritative raw archive.",
                         "Bounding boxes are not administrative boundaries.",
                         "VG25 and point/bbox conflicts are reported, not silently corrected; original snapshot only, no search integration.",
                         "Each imported SHA-256 is immutable; earlier snapshots retained."]
        with connect(args.dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            for kind in KINDS:
                report["quality"][kind]=stage(conn,folder,kind,report["layers"][kind])
            audit_staged(conn,report,args.expected_objects,args.expected_districts)
            # Archive review records, including disagreements, independently of the DB.
            path=folder/"district-vg25-review.jsonl"
            with path.open("w",encoding="utf-8") as f:
                for row in conn.execute("SELECT * FROM gn250_district_review ORDER BY nnid"):
                    f.write(json.dumps(dict(row),ensure_ascii=False)+"\n")
            report["review_sha256"]=sha256(path)
            report["status"]="audited"
            if sha256(args.zip)!=report["source_sha256"]:
                raise ValueError("ZIP changed before publication")
            if args.apply:
                publish(conn,report)
            else:
                conn.rollback()
        # success only after DB transaction has exited
    except Exception as exc:
        report.update(status="failed",applied=False,error=str(exc))
        write_json(folder/"quality-gn250.json",report)
        raise
    write_json(folder/"quality-gn250.json",report)
    print(json.dumps({k:v for k,v in report.items() if k!="layers"},ensure_ascii=False,indent=2))
    print("Bericht:",folder/"quality-gn250.json")


def main(audit_only=False):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip",type=Path,required=True)
    parser.add_argument("--sha256",required=True)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--expected-objects",type=int)
    parser.add_argument("--expected-districts",type=int)
    parser.add_argument("--gdal-python",default="/usr/bin/python3")
    parser.add_argument("--dsn")
    if not audit_only:
        parser.add_argument("--apply",action="store_true",help="Publish validated source snapshot; default audit only")
    else:
        parser.set_defaults(apply=False)
    run(parser.parse_args())


if __name__=="__main__":
    main()
