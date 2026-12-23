#!/usr/bin/env python3
"""Measure municipality overlap from an existing, verified district audit."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from audit_districts import classify, write_json, rows
from import_addresses_osm import REGIONS, sha256
from audit_admin import REFERENCE_SQL, VALIDATION_SQL

THRESHOLDS = (0.90, 0.95, 0.99)
EPS = 1e-8
# Topology stays in the already validated WGS84 CRS. Densify long planar
# edges before ellipsoidal area measurement to reduce edge partition effects.
AREA_SQL = "ST_Area(ST_Segmentize({geom}, 0.01)::geography, true)"


def assess(candidates, threshold=0.95, name_ags=(), geometry_issues=()):
    """Shares are fractions of the entire district, not of its intersection."""
    if geometry_issues:
        return "geometry_review_required", None
    ranked = sorted(candidates, key=lambda x: (-x["share"], x["ags"]))
    if not ranked:
        return "no_overlap", None
    if any(not 0<c["share"]<=1.001 for c in ranked) or sum(c["share"] for c in ranked) > 1.001:
        return "overlap_sum_conflict", None
    winner = ranked[0]
    runner = ranked[1]["share"] if len(ranked)>1 else 0
    if winner["share"]+EPS < threshold or runner > 1-threshold+EPS:
        return "no_dominant_municipality", None
    if name_ags and set(name_ags) != {winner["ags"]}:
        return "name_point_conflict", None
    return "dominant_candidate", winner["ags"]


def load_audit(conn, folder, report):
    manifests = {m["region"]: m for m in report["regions"]}
    if report["status"]!="audited" or set(manifests)!=set(REGIONS) or len(report["regions"])!=16:
        raise ValueError("Completed 16-region audit required")
    conn.execute("""CREATE TEMP TABLE weighted_raw (
      region text,source_id text,kind text,name text,tags jsonb,geom geometry(Geometry,4326),
      PRIMARY KEY(region,source_id,kind)) ON COMMIT DROP""")
    for region in REGIONS:
        manifest = manifests[region]
        path = folder / region / "districts.geojsonseq"
        if sha256(path)!=manifest["export_sha256"]:
            raise ValueError(f"{region}: export checksum mismatch")
        data = []
        counts = Counter()
        seen = set()
        with path.open(encoding="utf-8") as src:
            for line in src:
                f = json.loads(line.lstrip("\x1e"))
                p,g = f["properties"],f["geometry"]
                kind = classify(p,g["type"])
                if not kind:
                    continue
                counts[kind]+=1
                identity = (f'{p["@type"]}/{p["@id"]}',kind)
                if identity in seen:
                    raise ValueError(f"{region}: repeated identity {identity}")
                seen.add(identity)
                # Retain place objects for exactly matching named point evidence.
                data.append((region,*identity,p["name"].strip(),json.dumps(p),json.dumps(g)))
        if sha256(path)!=manifest["export_sha256"]:
            raise ValueError(f"{region}: export changed during reading")
        expected = {k:v for k,v in manifest["counts"].items() if k.startswith(("admin_","place_"))}
        if dict(counts)!=expected:
            raise ValueError(f"{region}: exported object count mismatch")
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO weighted_raw VALUES (%s,%s,%s,%s,%s::jsonb,
                ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",data)
        print("Geprüft:",region,len(data),flush=True)
    conn.execute("""CREATE TEMP TABLE weighted_identity ON COMMIT DROP AS
      SELECT source_id,kind,count(DISTINCT ROW(tags,ST_AsEWKB(geom)))>1 AS conflict,min(region) AS region
      FROM weighted_raw GROUP BY source_id,kind""")
    conn.execute("""CREATE TEMP TABLE weighted_valid ON COMMIT DROP AS
      SELECT r.* FROM weighted_raw r JOIN weighted_identity i USING(source_id,kind,region)
      WHERE NOT i.conflict AND ST_IsValid(r.geom) AND NOT ST_IsEmpty(r.geom) AND ST_SRID(r.geom)=4326""")
    actual = {r["kind"]:r["n"] for r in conn.execute(
        "SELECT kind,count(*) AS n FROM weighted_valid GROUP BY kind")}
    if actual!={r["kind"]:r["valid_unique"] for r in report["valid"]}:
        raise ValueError("Valid identity counts differ from first audit")
    return actual


def compute(conn, folder, report):
    conn.execute(REFERENCE_SQL)
    ref = dict(conn.execute(VALIDATION_SQL).fetchone())
    if ref["invalid"] or ref["objects"]!=ref["unique_ags"] or ref["objects"]!=ref["unique_ars"]:
        raise ValueError("Invalid VG25 reference")
    runs = rows(conn,"SELECT DISTINCT run_id::text AS run_id FROM behoerden.boundaries WHERE source_id='vg25_gem'")
    if len(runs)!=1 or runs!=report["vg25_runs"] or ref!=report["vg25_reference"]:
        raise ValueError("VG25 differs from previous audit; rerun phase 1")
    actual = load_audit(conn,folder,report)
    print("Validierte Originalgeometrien EPSG:4326 vorbereiten",flush=True)
    conn.execute("""CREATE TEMP TABLE weighted_gem ON COMMIT DROP AS
      SELECT ags,ars,municipality_name,geom FROM address_admin_ref""")
    conn.execute("""CREATE TEMP TABLE weighted_poly ON COMMIT DROP AS
      SELECT source_id,kind,name,geom AS original_geom,geom
      FROM weighted_valid WHERE kind IN ('admin_9','admin_10')""")
    for table in ("weighted_gem","weighted_poly"):
        if conn.execute(f"""SELECT count(*) AS n FROM {table}
            WHERE NOT ST_IsValid(geom) OR ST_IsEmpty(geom)
            OR ST_GeometryType(geom) NOT IN ('ST_Polygon','ST_MultiPolygon')
            OR ST_Area(geom)<=0""").fetchone()["n"]:
            raise ValueError("Invalid source polygon: "+table)
        conn.execute(f"CREATE INDEX ON {table} USING gist(geom)")
        conn.execute(f"ANALYZE {table}")
    print("Ellipsoidische Grundflächen berechnen",flush=True)
    conn.execute("ALTER TABLE weighted_poly ADD COLUMN area_m2 double precision")
    conn.execute("UPDATE weighted_poly SET area_m2="+AREA_SQL.format(geom="geom"))
    if conn.execute("SELECT count(*) AS n FROM weighted_poly WHERE area_m2 IS NULL OR area_m2<=0").fetchone()["n"]:
        raise ValueError("Nonpositive ellipsoidal district area")
    print("Schnittflächen in EPSG:4326 bilden",flush=True)
    conn.execute("""CREATE TEMP TABLE weighted_intersection_geoms ON COMMIT DROP AS
       SELECT p.source_id,p.kind,g.ags,g.ars,g.municipality_name,
         ST_CollectionExtract(ST_Intersection(p.geom,g.geom),3) AS overlap_geom,
         p.area_m2 AS district_m2
       FROM weighted_poly p JOIN weighted_gem g ON p.geom && g.geom
       AND ST_Relate(p.geom,g.geom,'2********')""")
    print("Schnittflächen ellipsoidisch in Quadratmetern messen",flush=True)
    area=AREA_SQL.format(geom="overlap_geom")
    conn.execute(f"""CREATE TEMP TABLE weighted_intersections ON COMMIT DROP AS
       SELECT source_id,kind,ags,ars,municipality_name,district_m2,
         CASE WHEN ST_IsValid(overlap_geom) AND NOT ST_IsEmpty(overlap_geom)
               THEN {area} END AS overlap_m2,
         CASE WHEN ST_IsEmpty(overlap_geom) THEN 'empty_polygon_intersection'
              WHEN NOT ST_IsValid(overlap_geom) THEN ST_IsValidReason(overlap_geom)
         END AS geometry_issue
       FROM weighted_intersection_geoms""")
    geometry_issues = {}
    for r in conn.execute("""SELECT source_id,kind,ags,coalesce(geometry_issue,
         'nonpositive_intersection_area') AS reason FROM weighted_intersections
         WHERE overlap_m2 IS NULL OR overlap_m2<=0 ORDER BY source_id,kind,ags"""):
        geometry_issues.setdefault((r["source_id"],r["kind"]),[]).append(
            {"ags":r["ags"],"reason":r["reason"]})
    print("Geometrische Prüffälle:",len(geometry_issues),flush=True)
    # Independent name evidence: point of the same (case-insensitive) name inside
    # the OSM polygon, with its own VG25 municipality match. No nearest-neighbour guess.
    conn.execute("CREATE INDEX ON weighted_valid USING gist(geom)")
    conn.execute("CREATE INDEX ON address_admin_ref USING gist(geom)")
    conn.execute("ANALYZE weighted_valid")
    print("Namenspunkt-Evidenz prüfen",flush=True)
    evidence = {}
    for r in conn.execute("""SELECT p.source_id,p.kind,array_agg(DISTINCT g.ags ORDER BY g.ags) AS ags
      FROM weighted_poly p JOIN weighted_valid n ON n.geom && p.original_geom
        AND ST_Dimension(n.geom)=0 AND lower(n.name)=lower(p.name)
        AND ST_Covers(p.original_geom,n.geom)
      JOIN address_admin_ref g ON g.geom && n.geom AND ST_Covers(g.geom,n.geom)
      GROUP BY p.source_id,p.kind"""):
        evidence[(r["source_id"],r["kind"])]=r["ags"]
    hit_map = {}
    for r in conn.execute("""SELECT source_id,kind,ags,ars,municipality_name,overlap_m2,
           overlap_m2/district_m2 AS share FROM weighted_intersections WHERE overlap_m2>0
      ORDER BY source_id,kind,overlap_m2 DESC,ags"""):
        hit_map.setdefault((r["source_id"],r["kind"]),[]).append(
            {k:v for k,v in dict(r).items() if k not in ("source_id","kind")})
    results=[]
    summary={str(t):Counter() for t in THRESHOLDS}
    for r in conn.execute("SELECT source_id,kind,name,area_m2 FROM weighted_poly ORDER BY kind,source_id"):
        key=(r["source_id"],r["kind"])
        candidates=hit_map.get(key,[])
        name_ags=evidence.get(key,[])
        issues=geometry_issues.get(key,[])
        for t in THRESHOLDS:
            status,_=assess(candidates,t,name_ags,issues)
            summary[str(t)][status]+=1
        status,ags=assess(candidates,0.95,name_ags,issues)
        results.append(dict(r, status=status, candidate_ags=ags, name_point_ags=name_ags,
                            candidates=candidates, geometry_issues=issues,
                            overlap_sum=sum(c["share"] for c in candidates)))
    if len(results)!=actual["admin_9"]+actual["admin_10"]:
        raise ValueError("District count mismatch")
    state_summary={}
    for r in results:
        if r["candidate_ags"]:
            state=r["candidate_ags"][:2]
            s=state_summary.setdefault(state,dict(candidate_polygons=0,municipalities=set()))
            s["candidate_polygons"]+=1
            s["municipalities"].add(r["candidate_ags"])
    return results,dict(vg25_runs=runs,vg25_reference=ref,thresholds={k:dict(v) for k,v in summary.items()},
        examined=len(results),geometry_review_districts=len(geometry_issues),state_summary={k:dict(candidate_polygons=v["candidate_polygons"],
            municipalities=len(v["municipalities"])) for k,v in sorted(state_summary.items())},
        ebersheim=[r for r in results if r["name"].casefold() in ("ebersheim","mainz-ebersheim")])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-dir",type=Path,required=True)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--dsn")
    args=parser.parse_args()
    args.output_dir.mkdir(parents=True,exist_ok=False)
    source=args.audit_dir/"quality-districts.json"
    digest=sha256(source)
    previous=json.loads(source.read_text())
    from behoerden_resolver.db import connect
    conn=connect(args.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        data,summary=compute(conn,args.audit_dir,previous)
    finally:
        conn.rollback()
        conn.close()
    if sha256(source)!=digest:
        raise ValueError("Prior audit report changed")
    path=args.output_dir/"district-municipality-candidates.jsonl"
    part=path.with_suffix(".jsonl.part")
    with part.open("w",encoding="utf-8") as f:
        for record in data:
            f.write(json.dumps(record,ensure_ascii=False)+"\n")
    part.replace(path)
    summary.update(generated_at=datetime.now(timezone.utc).isoformat(),status="audited",
        prior_audit_sha256=digest,prior_audit=str(source),candidate_file_sha256=sha256(path),
        method="wgs84_topology_ellipsoidal_area",topology_crs="EPSG:4326",area_unit="m2",area_segment_max_degrees=0.01,default_threshold=0.95,source_tables_unchanged=True,
        search_integration=False,license="ODbL-1.0",notes=[
            "Candidates only, not verified legal or postal municipality assignments.",
            "Area shares use the entire district; overlap sums may differ from 1.",
            "Intersections use original valid EPSG:4326 polygons; areas are ellipsoidal after densification.",
            "Unmeasurable intersections block the entire district candidate; no repair or silent omission.",
            "Thresholds are sensitivity analysis, not a measured precision guarantee.",
            "Same-name OSM points can block a contradictory assignment but do not prove one.",
            "OSM-derived records remain separate; VG25 reference run recorded."])
    write_json(args.output_dir/"quality-districts-weighted.json",summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)


if __name__=="__main__":
    main()
