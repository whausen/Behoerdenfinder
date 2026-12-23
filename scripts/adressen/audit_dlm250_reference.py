#!/usr/bin/env python3
"""Audit DLM settlement areas as additional district-search evidence (no publication)."""
import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from audit_admin import REFERENCE_SQL, VALIDATION_SQL
from audit_districts_weighted import AREA_SQL, assess
from audit_district_matches import write_jsonl
from import_dlm250 import audit_links, sha256, write_json

SIMPLE = {"D1_nur_ortslage", "D2_nur_siedlungsflaeche", "D3_geometrisch_identisch"}
THRESHOLD = 0.95


def classify(row, overlaps, issues):
    if row["dlm_class"] not in SIMPLE:
        return "not_simple_area"
    if row["shared"]:
        return "review_shared_dlm_object"
    if not row["vg25_ok"]:
        return "review_gn_vg25_conflict"
    if not row["valid_polygon"] or not row["point_covered"]:
        return "review_geometry_or_name_point"
    status, winner = assess(overlaps, THRESHOLD, [row["ags"]], issues)
    if status != "dominant_candidate":
        return "review_" + status
    if winner != row["ags"]:
        return "review_municipality_conflict"
    if row["osm_status"] == "A_polygon_match":
        return "existing_A_with_dlm_evidence"
    if row["osm_status"] in ("B_point_match", "C_gn250_only"):
        return "additional_settlement_candidate"
    return "review_osm_conflict"


def read_rows(path):
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if not r["nnid"] or r["nnid"] in result:
            raise ValueError(f"Duplicate or empty NNID: {path}")
        result[r["nnid"]] = r
    return result


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compute(conn, folder, imported, matching, previous, osm):
    d, c, g = (imported["dlm"]["source_sha256"], imported["gn_csv"]["source_sha256"],
               imported["gn_shape_sha256"])
    require(g == matching["gn250_source_sha256"], "GN250 sources differ")
    for table, digest, key, expected in (
        ("dlm250_imports", d, "geometry_quality", imported["geometry_quality"]),
        ("gn250_csv_imports", c, "csv_quality", imported["csv_quality"]),
    ):
        r = conn.execute(f"SELECT metadata FROM behoerden.{table} WHERE source_sha256=%s",
                         (digest,)).fetchone()
        require(r and r["metadata"][key] == expected, f"Source metadata mismatch: {table}")
    meta = conn.execute("SELECT metadata FROM behoerden.gn250_imports WHERE source_sha256=%s",
                        (g,)).fetchone()
    require(meta and meta["metadata"]["applied"], "GN250 shape snapshot absent")
    conn.execute(REFERENCE_SQL)
    ref = dict(conn.execute(VALIDATION_SQL).fetchone())
    runs = [dict(r) for r in conn.execute(
        "SELECT DISTINCT run_id::text AS run_id FROM behoerden.boundaries WHERE source_id='vg25_gem'")]
    require(ref["objects"] and not ref["invalid"] and ref["objects"] == ref["unique_ags"]
            == ref["unique_ars"] and len(runs) == 1 and runs == matching["vg25_runs"]
            and ref == matching["vg25_reference"]
            and runs[0]["run_id"] == meta["metadata"]["quality"]["vg25_run_id"],
            "VG25 reference changed or invalid")
    sources = {r["quellregion"]: r["metadata"] for r in conn.execute(
        "SELECT quellregion,metadata FROM behoerden.adressen_osm_import")}
    require(set(sources) == {m["region"] for m in matching["osm_regions"]} and all(
        sources[m["region"]]["source_pbf_sha256"] == m["source_pbf_sha256"]
        and sources[m["region"]]["snapshot"] == m["snapshot"]
        and sources[m["region"]]["status"] == "imported" for m in matching["osm_regions"]),
        "OSM source snapshot changed")
    conn.execute("CREATE UNIQUE INDEX ON address_admin_ref(ags)")
    conn.execute("CREATE INDEX ON address_admin_ref USING gist(geom)")
    conn.execute("ANALYZE address_admin_ref")
    print("DLM-Verknüpfungen aus PostGIS reproduzieren", flush=True)
    for temp, source, digest in (
        ("dlm_stage", "dlm250_objects", d),
        ("gn_csv_stage", "gn250_csv_names", c),
        ("gn_link_stage", "gn250_dlm_links", c),
    ):
        conn.execute(f"""CREATE TEMP TABLE {temp} ON COMMIT DROP AS
                     SELECT * FROM behoerden.{source} WHERE source_sha256=%s""", (digest,))
    actual = {r["layer"]:r["n"] for r in conn.execute("SELECT layer,count(*) AS n FROM dlm_stage GROUP BY layer")}
    require(actual == {r["layer"]:r["objects"] for r in imported["geometry_quality"]}, "DLM count mismatch")
    for table,key in (("gn_csv_stage","names"),("gn_link_stage","rows")):
        require(conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
                == imported["csv_quality"][key], f"{table} count mismatch")
    conn.execute("CREATE INDEX ON dlm_stage(objid)")
    conn.execute("CREATE INDEX ON gn_link_stage(nnid)")
    reproduced = {"csv_quality":imported["csv_quality"]}
    audit_links(conn, folder, reproduced)
    require(reproduced["classes"] == imported["classes"] and
            read_rows(folder/"gn250-dlm250-review.jsonl") == previous,
            "DLM link audit differs from prior import")
    require(set(previous) == set(osm) and Counter(r["status"] for r in osm.values()) ==
            matching["gn250_classes"], "OSM audit identity mismatch")
    for nnid,r in previous.items():
        require(all(r[k] == osm[nnid][k] for k in ("name","ags","ars")), "GN identity conflict")

    conn.execute("""CREATE TEMP TABLE dlm_gn ON COMMIT DROP AS
        SELECT nnid,properties->>'NAME' AS name,properties->>'AGS' AS ags,
         properties->>'ARS' AS ars,ST_Transform(geom,4326) AS geom
        FROM behoerden.gn250_points WHERE source_sha256=%s
         AND properties->>'GEMTEIL'='Ja'""", (g,))
    shape = {r["nnid"]: dict(r) for r in conn.execute("SELECT nnid,name,ags,ars FROM dlm_gn")}
    require(set(shape) == set(previous) and all(
        all(shape[n][k] == previous[n][k] for k in ("name","ags","ars")) for n in shape),
        "GN shape identity mismatch")
    conn.execute("CREATE UNIQUE INDEX ON dlm_gn(nnid)")
    print("Eindeutige DLM-Flächen und GN-Namenspunkte prüfen", flush=True)
    # A polygon linked to several district identities is never automatically eligible.
    conn.execute("""CREATE TEMP TABLE dlm_candidates ON COMMIT DROP AS
      WITH uses AS (
        SELECT nnid,'sie01_f' AS layer,unnest(ortslagen) AS objid FROM dlm_review
        UNION ALL SELECT nnid,'sie02_f',unnest(siedlungen) FROM dlm_review
      ), used AS (
        SELECT layer,objid FROM uses GROUP BY layer,objid HAVING count(DISTINCT nnid)>1
      ), shared AS (
        SELECT DISTINCT nnid FROM uses JOIN used USING(layer,objid)
      )
      SELECT r.nnid,r.ags,r.ars,r.status AS dlm_class,
        d.layer,d.objid,ST_Transform(d.geom,4326) AS geom,
        EXISTS(SELECT 1 FROM shared s WHERE s.nnid=r.nnid) AS shared
      FROM dlm_review r JOIN dlm_stage d ON
        (cardinality(r.ortslagen)=1 AND d.layer='sie01_f' AND d.objid=r.ortslagen[1])
        OR (cardinality(r.ortslagen)=0 AND d.layer='sie02_f' AND d.objid=r.siedlungen[1])
      WHERE r.status=ANY(%s)""", (sorted(SIMPLE),))
    conn.execute("CREATE UNIQUE INDEX ON dlm_candidates(nnid)")
    conn.execute("ALTER TABLE dlm_candidates ADD COLUMN valid_polygon boolean, ADD COLUMN area_m2 double precision")
    conn.execute("""UPDATE dlm_candidates SET valid_polygon=coalesce(
      ST_IsValid(geom) AND NOT ST_IsEmpty(geom) AND ST_Area(geom)>0 AND
      ST_GeometryType(geom) IN ('ST_Polygon','ST_MultiPolygon'),false)""")
    conn.execute("UPDATE dlm_candidates SET area_m2="+AREA_SQL.format(geom="geom")+" WHERE valid_polygon")
    conn.execute("UPDATE dlm_candidates SET valid_polygon=false WHERE area_m2 IS NULL OR area_m2<=0")
    conn.execute("""CREATE TEMP TABLE dlm_valid ON COMMIT DROP AS
      SELECT * FROM dlm_candidates WHERE valid_polygon""")
    conn.execute("CREATE INDEX ON dlm_valid USING gist(geom)")
    conn.execute("ANALYZE dlm_valid")
    print("Flächenanteile an VG25-Gemeinden berechnen", flush=True)
    conn.execute("""CREATE TEMP TABLE dlm_intersections ON COMMIT DROP AS
      SELECT p.nnid,g.ags,g.ars,p.area_m2,
        ST_CollectionExtract(ST_Intersection(p.geom,g.geom),3) AS overlap_geom
      FROM dlm_valid p JOIN address_admin_ref g ON p.geom && g.geom
       AND ST_Relate(p.geom,g.geom,'2********')""")
    overlaps, issues = defaultdict(list), defaultdict(list)
    for r in conn.execute(f"""SELECT nnid,ags,ars,area_m2,
      CASE WHEN NOT ST_IsEmpty(overlap_geom) AND ST_IsValid(overlap_geom)
      THEN {AREA_SQL.format(geom="overlap_geom")} END AS overlap_m2
      FROM dlm_intersections ORDER BY nnid,ags"""):
        if r["overlap_m2"] is None or r["overlap_m2"] <= 0:
            issues[r["nnid"]].append(r["ags"])
        else:
            overlaps[r["nnid"]].append(dict(ags=r["ags"],ars=r["ars"],
                share=r["overlap_m2"]/r["area_m2"],overlap_m2=r["overlap_m2"]))
    candidates = {}
    for r in conn.execute("""SELECT p.nnid,p.layer,p.objid,p.shared,p.valid_polygon,p.area_m2,
      CASE WHEN p.valid_polygon THEN ST_Covers(p.geom,n.geom) ELSE false END AS point_covered,
      coalesce((SELECT array_agg(g.ags ORDER BY g.ags) FROM address_admin_ref g
        WHERE g.geom && n.geom AND ST_Covers(g.geom,n.geom))=ARRAY[n.ags]
        AND EXISTS(SELECT 1 FROM address_admin_ref g WHERE g.ags=n.ags AND g.ars=n.ars),false) AS vg25_ok
      FROM dlm_candidates p JOIN dlm_gn n USING(nnid)"""):
        candidates[r["nnid"]] = dict(r)
    require(len(candidates) == sum(r["status"] in SIMPLE for r in previous.values()),
            "Simple DLM candidate accounting mismatch")
    out = []
    for nnid,r in sorted(previous.items()):
        row = dict(nnid=nnid,name=r["name"],ags=r["ags"],ars=r["ars"],
                   dlm_class=r["status"],osm_status=osm[nnid]["status"])
        row.update(candidates.get(nnid,{}))
        row["overlaps"],row["geometry_issues"] = overlaps[nnid],issues[nnid]
        row["status"] = classify(row,row["overlaps"],row["geometry_issues"])
        out.append(row)
    return out,ref,runs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("import-dir","matching-dir","output-dir"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--dsn")
    a = p.parse_args()
    a.output_dir.mkdir(parents=True,exist_ok=False)
    ip,mp = a.import_dir/"quality-dlm250.json",a.matching_dir/"quality-district-matches.json"
    dp,op = a.import_dir/"gn250-dlm250-review.jsonl",a.matching_dir/"gn250-osm-matches.jsonl"
    hashes = {f:sha256(f) for f in (ip,mp,dp,op)}
    i,m = (json.loads(f.read_text(encoding="utf-8")) for f in (ip,mp))
    require(i["status"] == "imported" and i["applied"] and m["status"] == "audited"
            and i["review_sha256"] == hashes[dp] and
            m["output_sha256"][op.name] == hashes[op], "Incomplete or changed input artifacts")
    from behoerden_resolver.db import connect
    conn = connect(a.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        out,ref,runs = compute(conn,a.output_dir,i,m,read_rows(dp),read_rows(op))
    finally:
        conn.rollback()
        conn.close()
    require(all(sha256(f)==h for f,h in hashes.items()), "Input changed during audit")
    path = a.output_dir/"dlm250-reference-candidates.jsonl"
    write_jsonl(path,out)
    counts = Counter(r["status"] for r in out)
    by_state = defaultdict(Counter)
    for r in out:
        by_state[r["ags"][:2]][r["status"]] += 1
    report = dict(status="audited",generated_at=datetime.now(timezone.utc).isoformat(),
        input_sha256={str(f):h for f,h in hashes.items()},candidate_sha256=sha256(path),
        dlm_sha256=i["dlm"]["source_sha256"],gn_csv_sha256=i["gn_csv"]["source_sha256"],
        gn_shape_sha256=i["gn_shape_sha256"],vg25_reference=ref,vg25_runs=runs,
        threshold=THRESHOLD,examined=len(out),classes=dict(counts),by_state=by_state,
        ebersheim=[r for r in out if r["name"].casefold()=="ebersheim"],
        source_tables_unchanged=True,search_integration=False,
        notes=["Only D1-D3 evaluated as simple polygons; D4/D5 remain review.",
               "DLM settlement extent is not an administrative district boundary.",
               "OSM A remains unchanged; only B/C considered additional candidates.",
               "No address assignments, publication or postal name changes."])
    write_json(a.output_dir/"quality-dlm250-reference.json",report)
    print("Bundesweit:",json.dumps(counts,ensure_ascii=False),flush=True)
    print("Ebersheim:",json.dumps(report["ebersheim"],ensure_ascii=False),flush=True)
    print("Bericht:",a.output_dir/"quality-dlm250-reference.json",flush=True)


if __name__ == "__main__":
    main()
