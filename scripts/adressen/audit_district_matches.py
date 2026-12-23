#!/usr/bin/env python3
"""Compare immutable GN250 district names and the audited OSM district inventory."""
import argparse
import json
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from audit_admin import REFERENCE_SQL, VALIDATION_SQL
from audit_districts import rows, write_json
from audit_districts_weighted import assess, load_audit
from import_addresses_osm import sha256

DISTANCE_M = 500
THRESHOLD = .95
POINT_KINDS = ("place_suburb", "place_quarter", "place_neighbourhood",
               "place_village", "place_hamlet", "place_isolated_dwelling")


def name_key(name):
    # No removal of meaningful name parts, no transliteration or fuzzy matching.
    return unicodedata.normalize("NFC", " ".join((name or "").split()).casefold())


def classify_match(gn, candidates):
    if not gn["vg25_ok"]:
        return "E_gn250_vg25_conflict", None
    polygons = [c for c in candidates if c["kind"].startswith("admin_")]
    points = [c for c in candidates if not c["kind"].startswith("admin_")]
    good_poly = [c for c in polygons if c["covers"] and c["same_ags"]]
    # A same-name polygon containing the GN point but assigned elsewhere, or
    # not assignable, must not be hidden by a plausible fellow candidate.
    if any(c["covers"] and not c["same_ags"] for c in polygons):
        return "E_polygon_municipality_conflict", None
    if len(good_poly) > 1:
        return "E_multiple_polygons", None
    if good_poly:
        return "A_polygon_match", good_poly[0]
    if polygons:
        return "E_polygon_not_covering", None
    near = [c for c in points if c["distance_m"] <= DISTANCE_M]
    if any(not c["same_ags"] for c in near):
        return "E_point_municipality_conflict", None
    if len(near) > 1:
        return "E_multiple_points", None
    if near:
        return "B_point_match", near[0]
    if points:
        return "E_point_too_far", None
    return "C_gn250_only", None


def resolve_reused_candidates(records):
    """Do not declare a one-to-one match if a chosen OSM identity is reused."""
    used = defaultdict(list)
    for r in records:
        if r["selected"]:
            c = r["selected"]
            used[(c["source_id"], c["kind"])].append(r)
    for group in used.values():
        if len(group) > 1:
            for r in group:
                r["status"] = "E_osm_identity_reused"
                r["selected"] = None


def load_weighted(conn, data, report):
    conn.execute("""CREATE TEMP TABLE match_weighted (
      source_id text, kind text, name text, status text, ags text,
      share double precision, overlap_ags text[], PRIMARY KEY(source_id,kind))
      ON COMMIT DROP""")
    counts = Counter()
    with conn.cursor() as cur, cur.copy("COPY match_weighted FROM STDIN") as copy:
        for line in data.open(encoding="utf-8"):
            r = json.loads(line)
            status, ags = assess(r["candidates"], THRESHOLD,
                                 r["name_point_ags"], r["geometry_issues"])
            if (r["status"], r["candidate_ags"]) != (status, ags):
                raise ValueError("Inconsistent weighted classification")
            share = next((c["share"] for c in r["candidates"] if c["ags"] == ags), None)
            copy.write_row((r["source_id"], r["kind"], r["name"], status, ags,
                            share, [c["ags"] for c in r["candidates"]]))
            counts[status] += 1
    if sum(counts.values()) != report["examined"] or dict(counts) != report["thresholds"]["0.95"]:
        raise ValueError("Weighted count mismatch")
    mismatch = conn.execute("""SELECT count(*) AS n FROM match_weighted w
      FULL JOIN (SELECT source_id,kind,name FROM weighted_valid
                 WHERE kind IN ('admin_9','admin_10')) v USING(source_id,kind)
      WHERE w.name IS DISTINCT FROM v.name""").fetchone()["n"]
    if mismatch:
        raise ValueError("Weighted polygon identity/name mismatch")


def add_keys(conn, table, ident):
    # Separate temporary key table; never change the original name fields.
    conn.execute(f"CREATE TEMP TABLE {table}_keys (id text, kind text, key text) ON COMMIT DROP")
    data = rows(conn, f"SELECT {ident} AS id, kind, name FROM {table}")
    with conn.cursor() as cur, cur.copy(f"COPY {table}_keys FROM STDIN") as copy:
        for r in data:
            key = name_key(r["name"])
            if not key:
                raise ValueError("Empty name key")
            copy.write_row((r["id"], r["kind"], key))
    conn.execute(f"CREATE INDEX ON {table}_keys(key)")
    conn.execute(f"ANALYZE {table}_keys")


def compute(conn, folder, phase1, weighted, data, digest):
    conn.execute(REFERENCE_SQL)
    ref = dict(conn.execute(VALIDATION_SQL).fetchone())
    runs = rows(conn, "SELECT DISTINCT run_id::text AS run_id FROM behoerden.boundaries WHERE source_id='vg25_gem'")
    if (len(runs) != 1 or not runs[0]["run_id"] or not ref["objects"] or ref["invalid"]
            or ref["objects"] != ref["unique_ags"] or ref["objects"] != ref["unique_ars"]
            or any(r["vg25_runs"] != runs or r["vg25_reference"] != ref for r in (phase1, weighted))):
        raise ValueError("VG25 reference changed or invalid")
    conn.execute("CREATE UNIQUE INDEX ON address_admin_ref(ags)")
    conn.execute("CREATE INDEX ON address_admin_ref USING gist(geom)")
    conn.execute("ANALYZE address_admin_ref")
    meta_row = conn.execute("SELECT metadata FROM behoerden.gn250_imports WHERE source_sha256=%s", (digest,)).fetchone()
    if not meta_row:
        raise ValueError("GN250 snapshot not imported")
    meta = meta_row["metadata"]
    q = meta["quality"]
    if (meta["status"] != "imported" or not meta["applied"] or meta["source_sha256"] != digest
            or q["vg25_run_id"] != runs[0]["run_id"] or q["vg25_reference"] != ref):
        raise ValueError("GN250 snapshot or VG25 reference mismatch")
    actual_sources = {r["quellregion"]: r["metadata"] for r in conn.execute(
        "SELECT quellregion,metadata FROM behoerden.adressen_osm_import")}
    if set(actual_sources) != {m["region"] for m in phase1["regions"]} or any(
        actual_sources[m["region"]]["source_pbf_sha256"] != m["source_pbf_sha256"]
        or actual_sources[m["region"]]["snapshot"] != m["snapshot"]
        or actual_sources[m["region"]]["status"] != "imported" for m in phase1["regions"]):
        raise ValueError("OSM data changed; repeat district audit")
    for kind in ("points", "bbox"):
        n = conn.execute(f"SELECT count(*) AS n FROM behoerden.gn250_{kind} WHERE source_sha256=%s",
                         (digest,)).fetchone()["n"]
        if n != q[kind]["objects"]:
            raise ValueError("GN250 snapshot count mismatch")
    print("GN250-Gemeindeteile und VG25-Zuordnung prüfen", flush=True)
    conn.execute("""CREATE TEMP TABLE match_gn ON COMMIT DROP AS
      SELECT p.nnid,'gn'::text AS kind,p.properties->>'NAME' AS name,
        p.properties->>'AGS' AS ags,p.properties->>'ARS' AS ars,
        p.properties->>'GEMEINDE' AS municipality, ST_Transform(p.geom,4326) AS geom
      FROM behoerden.gn250_points p WHERE p.source_sha256=%s
        AND p.properties->>'GEMTEIL'='Ja'""", (digest,))
    conn.execute("""ALTER TABLE match_gn ADD COLUMN vg25_ok boolean,
      ADD COLUMN spatial_ags text[]""")
    conn.execute("""UPDATE match_gn p SET spatial_ags=(
      SELECT array_agg(g.ags ORDER BY g.ags) FROM address_admin_ref g
      WHERE g.geom && p.geom AND ST_Covers(g.geom,p.geom))""")
    conn.execute("""UPDATE match_gn p SET vg25_ok=coalesce(
      p.spatial_ags=ARRAY[p.ags] AND EXISTS(SELECT 1 FROM address_admin_ref g
      WHERE g.ags=p.ags AND g.ars=p.ars),false)""")
    conn.execute("CREATE UNIQUE INDEX ON match_gn(nnid)")
    gn = rows(conn, """SELECT nnid,name,ags,ars,municipality,vg25_ok,spatial_ags
        FROM match_gn ORDER BY nnid""")
    if len(gn) != q["points"]["districts"] or sum(r["vg25_ok"] for r in gn) != sum(
            r["n"] for r in q["district_vg25"] if r["key_status"]=="keys_match" and r["spatial_status"]=="spatial_match"):
        raise ValueError("GN250 district quality differs from import")
    print("OSM-Auditartefakte validieren", flush=True)
    valid = load_audit(conn, folder, phase1)
    load_weighted(conn, data, weighted)
    print("OSM-Polygone und Siedlungsnamenspunkte vorbereiten", flush=True)
    conn.execute("""CREATE TEMP TABLE match_osm ON COMMIT DROP AS
      SELECT v.source_id,v.kind,v.name,v.geom,w.ags,w.status,w.share,w.overlap_ags
      FROM weighted_valid v JOIN match_weighted w USING(source_id,kind)
      UNION ALL
      SELECT v.source_id,v.kind,v.name,v.geom,
        CASE WHEN cardinality(hit.ags)=1 THEN hit.ags[1] END,
        CASE WHEN cardinality(hit.ags)=1 THEN 'unique_point_municipality'
            ELSE 'unresolved_point_municipality' END,NULL::double precision,hit.ags
      FROM weighted_valid v
      LEFT JOIN LATERAL (
        SELECT array_agg(g.ags ORDER BY g.ags) AS ags FROM address_admin_ref g
        WHERE g.geom && v.geom AND ST_Covers(g.geom,v.geom)
      ) hit ON true
      WHERE v.kind=ANY(%s) AND ST_GeometryType(v.geom)='ST_Point'""", (list(POINT_KINDS),))
    conn.execute("CREATE UNIQUE INDEX ON match_osm(source_id,kind)")
    conn.execute("ANALYZE match_osm")
    add_keys(conn, "match_gn", "nnid")
    add_keys(conn, "match_osm", "source_id")
    print("Namensgleichheit, Gemeinde und Geometrie abgleichen", flush=True)
    # Restrict far-away homonyms to the same municipality. Nearby/covering
    # homonyms across a municipal border are kept as conflict evidence.
    sql = """SELECT g.nnid,o.source_id,o.kind,o.name,o.ags AS osm_ags,o.status AS osm_status,
        o.share,coalesce(o.ags=g.ags,false) AS same_ags,
        ST_Covers(o.geom,g.geom) AS covers,NULL::double precision AS distance_m
      FROM match_gn_keys k JOIN match_osm_keys j USING(key)
      JOIN match_gn g ON g.nnid=k.id JOIN match_osm o ON o.source_id=j.id AND o.kind=j.kind
      WHERE o.kind IN ('admin_9','admin_10')
        AND (g.ags=ANY(o.overlap_ags) OR ST_Covers(o.geom,g.geom))
      UNION ALL
      SELECT g.nnid,o.source_id,o.kind,o.name,o.ags,o.status,o.share,
        coalesce(o.ags=g.ags,false),false,ST_Distance(o.geom::geography,g.geom::geography)
      FROM match_gn_keys k JOIN match_osm_keys j USING(key)
      JOIN match_gn g ON g.nnid=k.id JOIN match_osm o ON o.source_id=j.id AND o.kind=j.kind
      WHERE o.kind NOT IN ('admin_9','admin_10') AND
        (g.ags=ANY(o.overlap_ags) OR ST_DWithin(o.geom::geography,g.geom::geography,%s))
      ORDER BY nnid,kind,source_id"""
    candidates = defaultdict(list)
    for row in conn.execute(sql, (DISTANCE_M,)):
        r = dict(row)
        candidates[r.pop("nnid")].append(r)
    for r in gn:
        r["candidates"] = candidates[r["nnid"]]
        r["status"], r["selected"] = classify_match(r, r["candidates"])
    resolve_reused_candidates(gn)
    reverse = defaultdict(list)
    selected = defaultdict(list)
    for r in gn:
        for c in r["candidates"]:
            reverse[(c["source_id"],c["kind"])].append(r["nnid"])
        if r["selected"]:
            c = r["selected"]
            selected[(c["source_id"],c["kind"])].append(r["nnid"])
    osm = rows(conn, "SELECT source_id,kind,name,ags,status AS municipality_status,share FROM match_osm ORDER BY kind,source_id")
    for r in osm:
        key = (r["source_id"],r["kind"])
        r["gn_candidates"] = reverse[key]
        r["gn_selected"] = selected[key]
        r["status"] = ("matched" if selected[key] else "review_or_supporting_candidate" if reverse[key]
                       else "D_osm_only_in_comparison" if r["ags"] else "unresolved_municipality")
    states = defaultdict(Counter)
    for r in gn:
        states[(r["ags"] or "??")[:2]][r["status"]] += 1
    osm_kinds = defaultdict(Counter)
    for r in osm:
        osm_kinds[r["kind"]][r["status"]] += 1
    return gn, osm, dict(gn250_source_sha256=digest,gn250_datenstand=meta["datenstand"],
        vg25_runs=runs,vg25_reference=ref,osm_regions=phase1["regions"],
        osm_valid_unique=valid,gn250_count=len(gn),osm_compared_count=len(osm),
        osm_valid_not_compared=sum(valid.values())-len(osm),
        gn250_classes=dict(Counter(r["status"] for r in gn)),
        gn250_by_state={k:dict(v) for k,v in sorted(states.items())},
        osm_by_kind={k:dict(v) for k,v in sorted(osm_kinds.items())},
        ebersheim=[r for r in gn if name_key(r["name"])=="ebersheim"])


def write_jsonl(path, records):
    part = path.with_suffix(".jsonl.part")
    with part.open("w",encoding="utf-8") as file:
        for record in records:
            file.write(json.dumps(record,ensure_ascii=False)+"\n")
    part.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-dir",type=Path,required=True)
    parser.add_argument("--weighted-dir",type=Path,required=True)
    parser.add_argument("--gn250-sha256",required=True)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--dsn")
    a = parser.parse_args()
    a.output_dir.mkdir(parents=True,exist_ok=False)
    phase1_file = a.audit_dir/"quality-districts.json"
    weighted_file = a.weighted_dir/"quality-districts-weighted.json"
    candidate_file = a.weighted_dir/"district-municipality-candidates.jsonl"
    files = {p:sha256(p) for p in (phase1_file,weighted_file,candidate_file)}
    phase1,weighted = (json.loads(p.read_text(encoding="utf-8")) for p in (phase1_file,weighted_file))
    if (phase1["status"]!="audited" or weighted["status"]!="audited"
            or weighted["method"]!="wgs84_topology_ellipsoidal_area"
            or weighted["default_threshold"]!=THRESHOLD
            or weighted["prior_audit_sha256"]!=files[phase1_file]
            or weighted["candidate_file_sha256"]!=files[candidate_file]):
        raise ValueError("Incompatible or changed audit artifacts")
    from behoerden_resolver.db import connect
    conn = connect(a.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        gn,osm,report = compute(conn,a.audit_dir,phase1,weighted,candidate_file,a.gn250_sha256)
    finally:
        conn.rollback()
        conn.close()
    if any(sha256(p)!=h for p,h in files.items()):
        raise ValueError("Input changed during audit")
    outputs = {"gn250-osm-matches.jsonl":gn,"osm-gn250-matches.jsonl":osm}
    for name,data in outputs.items():
        write_jsonl(a.output_dir/name,data)
    report.update(status="audited", generated_at=datetime.now(timezone.utc).isoformat(),
        input_sha256={str(p):h for p,h in files.items()},
        output_sha256={name:sha256(a.output_dir/name) for name in outputs},
        threshold=THRESHOLD,point_radius_m=DISTANCE_M,
        name_method="primary_name_nfc_casefold_whitespace",
        source_tables_unchanged=True,search_integration=False,
        sources_licenses={"GN250":"dl-de/by-2-0","VG25":"CC-BY-4.0","OSM":"ODbL-1.0"},
        notes=["A/B are evidence classes, not legal or postal confirmation.",
               "GN250 bounding boxes are not boundaries and are not used in matching.",
               "Only primary names; no fuzzy matching or alternative name expansion.",
               "Only OSM admin 9/10 polygons and selected residential place points are compared.",
               "D means no candidate under these rules, not absent from GN250.",
               "OSM-derived output separate; retain attribution and upstream license obligations."])
    write_json(a.output_dir/"quality-district-matches.json",report)
    for k in ("gn250_count","osm_compared_count","gn250_classes","gn250_by_state","osm_by_kind","ebersheim"):
        print(k+": "+json.dumps(report[k],ensure_ascii=False),flush=True)
    print("Bericht:",a.output_dir/"quality-district-matches.json",flush=True)


if __name__ == "__main__":
    main()
