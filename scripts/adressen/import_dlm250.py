#!/usr/bin/env python3
"""Audit and optionally archive DLM250 settlement objects and GN250 CSV links.
No address, search, or administrative reference tables are modified.
"""
import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

LAYERS = {"sie01_f": ("52001", 20122), "sie01_p": ("52001", 26894),
          "sie02_f": ("41010", 20447)}
DOC = "dokumentation/aktualitaet.txt"
BASE_DLM = "https://daten.gdz.bkg.bund.de/produkte/dlm/dlm250/aktuell/dlm250.utm32s.shape.ebenen.zip"
BASE_GN = "https://daten.gdz.bkg.bund.de/produkte/sonstige/gn250/aktuell/gn250.utm32s.csv.zip"


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_json(path, data):
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str)+"\n", encoding="utf-8")
    tmp.replace(path)


def archive_meta(path, expected, kind):
    digest = sha256(path)
    if not re.fullmatch(r"[a-fA-F0-9]{64}", expected) or digest != expected.lower():
        raise ValueError(f"{kind}: ZIP SHA-256 mismatch")
    with ZipFile(path) as z:
        names = z.namelist()
        if len(set(names)) != len(names):
            raise ValueError("Duplicate ZIP member")
        required = {DOC}
        if kind == "dlm":
            for layer in LAYERS:
                required.update(f"dlm250_ebenen/{layer}.{suffix}"
                                for suffix in ("shp", "shx", "dbf", "prj", "cpg"))
            required.update(("dokumentation/dlm250.pdf", "dokumentation/nutzungsbedingungen_dlm250.pdf"))
        else:
            required.update(("gn250/GN250.csv", "gn250/GN_DLMLink.csv",
                             "dokumentation/gn250.pdf", "dokumentation/nutzungsbedingungen_gn250.pdf"))
        if not required.issubset(names):
            raise ValueError(f"{kind}: incomplete archive: {sorted(required-set(names))}")
        bad = z.testzip()
        if bad:
            raise ValueError(f"Corrupt ZIP member: {bad}")
        raw = z.read(DOC).decode("utf-8-sig").strip()
        date = datetime.strptime(raw, "%Y-%m" if kind=="dlm" else "%d.%m.%Y")
        stand = date.strftime("%Y-%m" if kind=="dlm" else "%Y-%m-%d")
        docs = {n:hashlib.sha256(z.read(n)).hexdigest() for n in names
                if n.startswith("dokumentation/") and not n.endswith("/")}
    return dict(source_sha256=digest, source_zip=str(path), source_bytes=path.stat().st_size,
                datenstand=stand, source_url=BASE_DLM if kind=="dlm" else BASE_GN,
                documentation_sha256=docs, source="BKG", license="dl-de/by-2-0",
                license_url="https://www.govdata.de/dl-de/by-2-0",
                attribution=("© GeoBasis-DE / BKG (Jahr des letzten Datenbezugs), dl-de/by-2-0"
                             if kind=="dlm" else "© BKG (Jahr des letzten Datenbezugs), dl-de/by-2-0"),
                scope=(
                    "Selected native DLM250 layers; not administrative boundaries" if kind=="dlm"
                    else "GN250 CSV names and complete original DLM link table"))


def csv_rows(z, name):
    raw = z.read(name)
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("cp1252")
    reader = csv.DictReader(io.StringIO(content), delimiter=";")
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError(f"Invalid CSV header: {name}")
    for row in reader:
        if None in row or any(v is None for v in row.values()):
            raise ValueError(f"Malformed CSV row: {name}")
        yield row


def extract(archive, output, layer_name):
    from osgeo import ogr, gdal, osr
    gdal.UseExceptions()
    ogr.UseExceptions()
    code, _ = LAYERS[layer_name]
    ds = ogr.Open(f"/vsizip/{archive.resolve()}/dlm250_ebenen/{layer_name}.shp", 0)
    if ds is None or ds.GetLayerCount()!=1:
        raise ValueError("Cannot open DLM250 layer")
    layer = ds.GetLayer(0)
    expected = osr.SpatialReference()
    expected.ImportFromEPSG(25832)
    expected.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    crs = layer.GetSpatialRef()
    if crs is None or not crs.IsSame(expected):
        raise ValueError("Unexpected CRS")
    fields = [f.GetName() for f in layer.schema]
    if not {"OBJID","OBJART","NAM"}.issubset(fields):
        raise ValueError("Unexpected attributes")
    layer.SetAttributeFilter(f"OBJART = '{code}'")
    n = layer.GetFeatureCount(1)
    count = 0
    with gzip.open(output, "wt", encoding="utf-8") as sink:
        for f in layer:
            geom = f.GetGeometryRef()
            attrs = {key:f.GetField(key) for key in fields}
            if attrs["OBJART"] != code:
                raise ValueError("Unexpected object type")
            wkb = bytes(geom.ExportToWkb()).hex() if geom is not None else None
            sink.write(json.dumps([f.GetFID(),attrs,wkb], ensure_ascii=False, allow_nan=False)+"\n")
            geom = None
            f = None
            count += 1
    layer = None
    ds = None
    if not count or count != n:
        raise ValueError("Extraction count mismatch")
    return dict(count=count, fields=fields, crs=25832, gdal=gdal.VersionInfo("--version"))


def stage_geometry(conn, folder, args, report):
    from psycopg.types.json import Jsonb
    conn.execute("""CREATE TEMP TABLE dlm_stage(
      layer text NOT NULL, source_fid bigint NOT NULL, objid text,
      properties jsonb NOT NULL, wkb text, geom geometry(Geometry,25832)) ON COMMIT DROP""")
    for layer, (code, expected) in LAYERS.items():
        print("Native Geometrien lesen:", layer, flush=True)
        dst = folder/(layer+".jsonl.gz")
        meta = json.loads(subprocess.check_output(
            [args.gdal_python, str(Path(__file__).resolve()), "_extract", str(args.dlm_zip), str(dst), layer],
            text=True))
        meta.update(file=dst.name, sha256=sha256(dst))
        report["layers"][layer]=meta
        with conn.cursor().copy("COPY dlm_stage(layer,source_fid,objid,properties,wkb) FROM STDIN") as copy, gzip.open(dst,"rt",encoding="utf-8") as f:
            for line in f:
                fid, attrs, wkb = json.loads(line)
                copy.write_row((layer,fid,attrs.get("OBJID"),Jsonb(attrs),wkb))
        if sha256(dst)!=meta["sha256"]:
            raise ValueError("Extract changed while staging")
    conn.execute("UPDATE dlm_stage SET geom=ST_GeomFromWKB(decode(wkb,'hex'),25832)")
    results = [dict(r) for r in conn.execute("""SELECT layer,count(*) AS objects,
      count(DISTINCT source_fid) AS unique_fid,count(DISTINCT objid) AS unique_objid,
      count(*) FILTER(WHERE objid IS NULL OR btrim(objid)='') AS missing_id,
      count(*) FILTER(WHERE coalesce(btrim(properties->>'NAM'),'')='') AS missing_name,
      count(*) FILTER(WHERE geom IS NULL OR ST_IsEmpty(geom) OR NOT ST_IsValid(geom)
        OR ST_NDims(geom)<>2 OR (CASE WHEN layer='sie01_p' THEN ST_GeometryType(geom)<>'ST_Point'
        ELSE ST_GeometryType(geom) NOT IN ('ST_Polygon','ST_MultiPolygon') END)) AS invalid_geom
      FROM dlm_stage GROUP BY layer ORDER BY layer""")]
    report["geometry_quality"]=results
    if {r["layer"] for r in results}!=set(LAYERS):
        raise ValueError("Missing layer")
    for r in results:
        n = r["objects"]
        if not (n==r["unique_fid"]==r["unique_objid"]==report["layers"][r["layer"]]["count"]
                and not r["missing_id"] and not r["invalid_geom"]):
            raise ValueError(f"Invalid geometry inventory: {r}")
        if args.expect_current_counts and (n!=LAYERS[r["layer"]][1] or (r["layer"]=="sie02_f" and r["missing_name"])):
            raise ValueError(f"Unexpected snapshot count: {r}")
    conn.execute("CREATE UNIQUE INDEX ON dlm_stage(layer,objid)")
    conn.execute("CREATE INDEX ON dlm_stage(objid)")


def stage_csv(conn, args, report):
    from psycopg.types.json import Jsonb
    conn.execute("""CREATE TEMP TABLE gn_csv_stage(
      source_row bigint PRIMARY KEY,nnid text NOT NULL UNIQUE,properties jsonb NOT NULL) ON COMMIT DROP""")
    conn.execute("""CREATE TEMP TABLE gn_link_stage(
      source_row bigint PRIMARY KEY,nnid text NOT NULL,ui_id text NOT NULL) ON COMMIT DROP""")
    with ZipFile(args.gn_csv_zip) as z:
        with conn.cursor().copy("COPY gn_csv_stage FROM STDIN") as copy:
            for i,r in enumerate(csv_rows(z,"gn250/GN250.csv"),1):
                if not r["NNID"].strip():
                    raise ValueError("Empty GN250 identity")
                copy.write_row((i,r["NNID"],Jsonb(r)))
        with conn.cursor().copy("COPY gn_link_stage FROM STDIN") as copy:
            for i,r in enumerate(csv_rows(z,"gn250/GN_DLMLink.csv"),1):
                if set(r)!={"NNID","UI_ID"} or not r["NNID"].strip() or not r["UI_ID"].strip():
                    raise ValueError("Invalid GN link row")
                copy.write_row((i,r["NNID"],r["UI_ID"]))
    conn.execute("CREATE INDEX ON gn_link_stage(nnid)")
    q = dict(conn.execute("""SELECT count(*) AS rows,count(DISTINCT(nnid,ui_id)) AS distinct_links,
      count(*) FILTER(WHERE NOT EXISTS(SELECT 1 FROM gn_csv_stage n WHERE n.nnid=l.nnid)) AS orphan_rows
      FROM gn_link_stage l""").fetchone())
    q["names"]=conn.execute("SELECT count(*) AS n FROM gn_csv_stage").fetchone()["n"]
    q["districts"]=conn.execute("SELECT count(*) AS n FROM gn_csv_stage WHERE properties->>'GEMTEIL'='Ja'").fetchone()["n"]
    report["csv_quality"]=q
    if not q["rows"] or not q["names"] or not q["districts"]:
        raise ValueError("Empty CSV inventory")
    if args.expect_current_counts and (q["districts"]!=36070 or q["distinct_links"]!=314341):
        raise ValueError("Unexpected GN CSV snapshot count")
    source = conn.execute("SELECT metadata FROM behoerden.gn250_imports WHERE source_sha256=%s",(args.gn_shape_sha256,)).fetchone()
    if not source or not source["metadata"]["applied"] or source["metadata"]["datenstand"]!=report["gn_csv"]["datenstand"]:
        raise ValueError("Missing or incompatible GN250 shape import")
    mismatch=conn.execute("""WITH c AS (SELECT * FROM gn_csv_stage WHERE properties->>'GEMTEIL'='Ja'),
      s AS (SELECT nnid,properties FROM behoerden.gn250_points WHERE source_sha256=%s
        AND properties->>'GEMTEIL'='Ja')
      SELECT count(*) AS n FROM c FULL JOIN s USING(nnid)
      WHERE c.nnid IS NULL OR s.nnid IS NULL OR c.properties->>'NAME' IS DISTINCT FROM s.properties->>'NAME'
        OR c.properties->>'AGS' IS DISTINCT FROM s.properties->>'AGS'
        OR c.properties->>'ARS' IS DISTINCT FROM s.properties->>'ARS'""",(args.gn_shape_sha256,)).fetchone()["n"]
    if mismatch:
        raise ValueError(f"GN CSV/shape district conflict: {mismatch}")
    print("GN CSV and shape district identities match", flush=True)


def audit_links(conn, folder, report):
    # All rows are retained; only exact link identities are deduplicated for analysis.
    conn.execute("""CREATE TEMP TABLE dlm_review ON COMMIT DROP AS
      WITH matches AS (
        SELECT l.nnid,d.layer,d.objid FROM (SELECT DISTINCT nnid,ui_id FROM gn_link_stage) l
        JOIN dlm_stage d ON l.ui_id=d.objid
      ), counts AS (
        SELECT nnid,array_agg(objid ORDER BY objid) FILTER(WHERE layer='sie01_f') AS a,
          array_agg(objid ORDER BY objid) FILTER(WHERE layer='sie02_f') AS b,
          array_agg(objid ORDER BY objid) FILTER(WHERE layer='sie01_p') AS p
        FROM matches GROUP BY nnid)
      SELECT n.nnid,n.properties->>'NAME' AS name,n.properties->>'AGS' AS ags,
        n.properties->>'ARS' AS ars,coalesce(a,ARRAY[]::text[]) AS ortslagen,
        coalesce(b,ARRAY[]::text[]) AS siedlungen,coalesce(p,ARRAY[]::text[]) AS punkte,
        CASE WHEN cardinality(a)>1 OR cardinality(b)>1 THEN 'D5_mehrere_flaechen'
          WHEN cardinality(a)=1 AND cardinality(b)=1 THEN
            CASE WHEN ST_Equals(ga.geom,gb.geom) THEN 'D3_geometrisch_identisch'
                 ELSE 'D4_geometrisch_unterschiedlich' END
          WHEN cardinality(a)=1 THEN 'D1_nur_ortslage'
          WHEN cardinality(b)=1 THEN 'D2_nur_siedlungsflaeche'
          WHEN cardinality(p)>0 THEN 'D6_nur_punktreferenz'
          WHEN EXISTS(SELECT 1 FROM gn_link_stage l WHERE l.nnid=n.nnid) THEN 'D7_keine_passende_ortslage'
          ELSE 'D7_keine_dlm_verknuepfung' END AS status
      FROM gn_csv_stage n LEFT JOIN counts c USING(nnid)
      LEFT JOIN dlm_stage ga ON ga.layer='sie01_f' AND ga.objid=a[1]
      LEFT JOIN dlm_stage gb ON gb.layer='sie02_f' AND gb.objid=b[1]
      WHERE n.properties->>'GEMTEIL'='Ja'""")
    counts=Counter()
    path=folder/"gn250-dlm250-review.jsonl"
    with path.open("w",encoding="utf-8") as f:
        for row in conn.execute("SELECT * FROM dlm_review ORDER BY nnid"):
            r=dict(row)
            counts[r["status"]]+=1
            f.write(json.dumps(r,ensure_ascii=False)+"\n")
    if sum(counts.values())!=report["csv_quality"]["districts"]:
        raise ValueError("Review accounting mismatch")
    report.update(classes=dict(counts),review_sha256=sha256(path))
    print("DLM classes:",json.dumps(counts,ensure_ascii=False),flush=True)


def publish(conn, report, args):
    from psycopg.types.json import Jsonb
    d=report["dlm"]["source_sha256"]
    g=report["gn_csv"]["source_sha256"]
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.dlm250_source_import'))")
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.dlm250_imports(
        source_sha256 text PRIMARY KEY,metadata jsonb NOT NULL);
      CREATE TABLE IF NOT EXISTS behoerden.dlm250_objects(
        source_sha256 text REFERENCES behoerden.dlm250_imports(source_sha256),
        layer text NOT NULL, objid text NOT NULL, source_fid bigint NOT NULL,
        properties jsonb NOT NULL,geom geometry(Geometry,25832) NOT NULL,
        PRIMARY KEY(source_sha256,layer,objid));
      CREATE TABLE IF NOT EXISTS behoerden.gn250_csv_imports(
        source_sha256 text PRIMARY KEY,metadata jsonb NOT NULL);
      CREATE TABLE IF NOT EXISTS behoerden.gn250_csv_names(
        source_sha256 text REFERENCES behoerden.gn250_csv_imports(source_sha256),
        source_row bigint NOT NULL,nnid text NOT NULL,properties jsonb NOT NULL,
        PRIMARY KEY(source_sha256,nnid), UNIQUE(source_sha256,source_row));
      CREATE TABLE IF NOT EXISTS behoerden.gn250_dlm_links(
        source_sha256 text REFERENCES behoerden.gn250_csv_imports(source_sha256),
        source_row bigint NOT NULL,nnid text NOT NULL,ui_id text NOT NULL,
        PRIMARY KEY(source_sha256,source_row));""")
    # No replacement of published snapshots. A reused source must match staged content.
    existing=conn.execute("SELECT 1 FROM behoerden.dlm250_imports WHERE source_sha256=%s",(d,)).fetchone()
    if existing:
        diff=conn.execute("""SELECT count(*) AS n FROM dlm_stage s FULL JOIN
          (SELECT * FROM behoerden.dlm250_objects WHERE source_sha256=%s) p USING(layer,objid)
          WHERE s.objid IS NULL OR p.objid IS NULL OR s.source_fid<>p.source_fid
          OR s.properties IS DISTINCT FROM p.properties OR ST_AsBinary(s.geom)<>ST_AsBinary(p.geom)""",(d,)).fetchone()["n"]
        if diff:
            raise ValueError("Stored DLM snapshot differs from source")
    else:
        conn.execute("INSERT INTO behoerden.dlm250_imports VALUES (%s,%s)",(d,Jsonb(dict(report["dlm"],geometry_quality=report["geometry_quality"],
                imported_at=datetime.now(timezone.utc).isoformat()))))
        n=conn.execute("""INSERT INTO behoerden.dlm250_objects
          SELECT %s,layer,objid,source_fid,properties,geom FROM dlm_stage""",(d,)).rowcount
        if n!=sum(r["objects"] for r in report["geometry_quality"]):
            raise ValueError("DLM import count mismatch")
    existing=conn.execute("SELECT 1 FROM behoerden.gn250_csv_imports WHERE source_sha256=%s",(g,)).fetchone()
    if existing:
        diff=conn.execute("""SELECT count(*) AS n FROM gn_csv_stage s FULL JOIN
          (SELECT * FROM behoerden.gn250_csv_names WHERE source_sha256=%s) p USING(nnid)
          WHERE s.nnid IS NULL OR p.nnid IS NULL OR s.source_row<>p.source_row
          OR s.properties IS DISTINCT FROM p.properties""",(g,)).fetchone()["n"]
        diff+=conn.execute("""SELECT count(*) AS n FROM gn_link_stage s FULL JOIN
          (SELECT * FROM behoerden.gn250_dlm_links WHERE source_sha256=%s) p USING(source_row)
          WHERE s.source_row IS NULL OR p.source_row IS NULL OR s.nnid<>p.nnid OR s.ui_id<>p.ui_id""",(g,)).fetchone()["n"]
        if diff:
            raise ValueError("Stored CSV snapshot differs from source")
    else:
        conn.execute("INSERT INTO behoerden.gn250_csv_imports VALUES (%s,%s)",(g,Jsonb(dict(report["gn_csv"],csv_quality=report["csv_quality"],
                imported_at=datetime.now(timezone.utc).isoformat()))))
        if conn.execute("INSERT INTO behoerden.gn250_csv_names SELECT %s,source_row,nnid,properties FROM gn_csv_stage",(g,)).rowcount!=report["csv_quality"]["names"]:
            raise ValueError("GN names import count mismatch")
        if conn.execute("INSERT INTO behoerden.gn250_dlm_links SELECT %s,source_row,nnid,ui_id FROM gn_link_stage",(g,)).rowcount!=report["csv_quality"]["rows"]:
            raise ValueError("GN links import count mismatch")
    conn.execute("CREATE INDEX IF NOT EXISTS dlm250_objects_geom_idx ON behoerden.dlm250_objects USING gist(geom)")
    conn.execute("CREATE INDEX IF NOT EXISTS gn250_dlm_links_nn_idx ON behoerden.gn250_dlm_links(source_sha256,nnid)")


def run(args):
    from behoerden_resolver.db import connect
    folder=args.output_dir
    folder.mkdir(parents=True,exist_ok=False)
    report=dict(status="preparing",applied=False,search_integration=False,
                generated_at=datetime.now(timezone.utc).isoformat(),
                gn_shape_sha256=args.gn_shape_sha256,layers={},
                notes=["Native source geometries, properties, and complete raw CSV link rows retained.",
                       "DLM250 geometries are not administrative boundaries; no validated district/addresses released.",
                       "Different source dates explicitly recorded. No existing source snapshot overwritten."])
    try:
        report["dlm"]=archive_meta(args.dlm_zip,args.dlm_sha256,"dlm")
        report["gn_csv"]=archive_meta(args.gn_csv_zip,args.gn_csv_sha256,"gn")
        with connect(args.dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            stage_geometry(conn,folder,args,report)
            stage_csv(conn,args,report)
            audit_links(conn,folder,report)
            if args.expect_current_counts and report["classes"]!={"D1_nur_ortslage":233,"D2_nur_siedlungsflaeche":6,"D3_geometrisch_identisch":10705,"D4_geometrisch_unterschiedlich":1864,"D5_mehrere_flaechen":240,"D6_nur_punktreferenz":23012,"D7_keine_passende_ortslage":10}:
                raise ValueError("Classification differs from measured snapshot")
            if sha256(args.dlm_zip)!=report["dlm"]["source_sha256"] or sha256(args.gn_csv_zip)!=report["gn_csv"]["source_sha256"]:
                raise ValueError("Source archive changed")
            if args.apply:
                publish(conn,report,args)
            else:
                conn.rollback()
        report.update(status="imported" if args.apply else "audited",applied=args.apply)
    except Exception as exc:
        report.update(status="failed",applied=False,error=str(exc))
        write_json(folder/"quality-dlm250.json",report)
        raise
    write_json(folder/"quality-dlm250.json",report)
    print("Bericht:",folder/"quality-dlm250.json",flush=True)


def main():
    if len(sys.argv)>1 and sys.argv[1]=="_extract":
        _,_,archive,output,layer=sys.argv
        print(json.dumps(extract(Path(archive),Path(output),layer)))
        return
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("dlm-zip","gn-csv-zip","output-dir"):
        p.add_argument("--"+name,type=Path,required=True)
    for name in ("dlm-sha256","gn-csv-sha256","gn-shape-sha256"):
        p.add_argument("--"+name,required=True)
    p.add_argument("--gdal-python",default="/usr/bin/python3")
    p.add_argument("--dsn")
    p.add_argument("--expect-current-counts",action="store_true",help="Require observed 2024/2025 snapshot counts/classes")
    p.add_argument("--apply",action="store_true",help="Append validated source snapshots; default rollback")
    run(p.parse_args())


if __name__=="__main__":
    main()
