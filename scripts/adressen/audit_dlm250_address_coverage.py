#!/usr/bin/env python3
"""Measure additional address coverage from DLM settlement areas; never publish."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from audit_dlm250_reference import compute, read_rows, require, sha256, write_json
from audit_districts import rows
from build_district_address_aliases import load_reference
from build_district_reference import ACCEPTED, osm_identities

ADDITIONAL = "additional_settlement_candidate"


def candidate_signature(row):
    return tuple(row.get(k) for k in (
        "nnid","name","ags","ars","dlm_class","osm_status","layer","objid","status"))


def verify_audit(previous, computed, expected):
    require(len(previous) == len(computed) and
            {candidate_signature(r) for r in previous.values()} ==
            {candidate_signature(r) for r in computed},
            "DLM candidate audit differs from recomputation")
    selected = [r for r in computed if r["status"] == ADDITIONAL]
    require(len(selected) == expected and expected > 0, "Candidate count mismatch")
    return selected


def status_for(existing_a, n, inside, spatial_ok, source_ok=True, missing_ags=False):
    if existing_a:
        return "protected_A_area"
    if n > 1:
        return "multiple_DLM_polygons"
    if not inside:
        return "boundary_only"
    if not spatial_ok:
        return "vg25_conflict"
    if not source_ok:
        return "source_admin_conflict"
    return "unique_spatial_no_source_ags" if missing_ags else "unique"


def stage(conn, selected):
    conn.execute("""CREATE TEMP TABLE dlm_selected(nnid text PRIMARY KEY) ON COMMIT DROP""")
    with conn.cursor().copy("COPY dlm_selected FROM STDIN") as cp:
        for r in selected:
            cp.write_row((r["nnid"],))
    conn.execute("""CREATE TEMP TABLE dlm_address_ref ON COMMIT DROP AS
      SELECT p.nnid,p.ags,p.ars,p.geom,n.name
      FROM dlm_valid p JOIN dlm_selected s USING(nnid) JOIN dlm_gn n USING(nnid)""")
    require(conn.execute("SELECT count(*) AS n FROM dlm_address_ref").fetchone()["n"]
            == len(selected), "Missing selected geometry")
    conn.execute("CREATE UNIQUE INDEX ON dlm_address_ref(nnid)")
    conn.execute("""CREATE TEMP TABLE dlm_address_parts ON COMMIT DROP AS
      SELECT nnid,ST_Subdivide(geom,256) AS geom FROM dlm_address_ref""")
    conn.execute("CREATE INDEX ON dlm_address_parts USING gist(geom)")
    conn.execute("ANALYZE dlm_address_parts")


def coverage(conn, inventory, previous):
    land = inventory == "land"
    table,region = ("adressen_de","bundesland") if land else ("adressen_osm","quellregion")
    out = inventory+"_district_coverage"  # compatible with audited OSM identity accounting
    source_check = ("""WHEN (a.ags IS NOT NULL AND a.ags<>r.ags)
        OR (a.ars IS NOT NULL AND a.ars<>r.ars)
        OR a.bundesland<>left(r.ags,2) THEN 'source_admin_conflict'
        WHEN a.ags IS NULL THEN 'unique_spatial_no_source_ags'""" if land else "")
    street = "a.strasse" if land else "coalesce(a.strasse,a.addr_place)"
    print(inventory+": Adresspunkte in zusätzlichen DLM-Flächen",flush=True)
    total=rows(conn,f"SELECT {region} AS region,count(*) AS records FROM behoerden.{table} GROUP BY 1 ORDER BY 1")
    require({r["region"]:r["records"] for r in total} ==
            {k:v["records"] for k,v in previous["by_region"].items()},
            "Address inventory count differs from existing A audit")
    conn.execute(f"""CREATE TEMP TABLE {out}_hits ON COMMIT DROP AS
      SELECT a.{region} AS region,a.source_id,count(DISTINCT p.nnid) AS n,
        min(p.nnid) AS nnid,bool_or(ST_Contains(p.geom,a.geom)) AS inside_part
      FROM dlm_address_parts p JOIN behoerden.{table} a
        ON a.geom && p.geom AND ST_Covers(p.geom,a.geom)
      GROUP BY a.{region},a.source_id""")
    conn.execute(f"CREATE UNIQUE INDEX ON {out}_hits(region,source_id)")
    conn.execute(f"ANALYZE {out}_hits")
    print(inventory+": Klasse A schützen, Mehrdeutigkeiten und Gemeindezuordnung prüfen",flush=True)
    conn.execute(f"""CREATE TEMP TABLE {out} ON COMMIT DROP AS
      SELECT h.region,h.source_id,h.nnid,h.n,
        CASE WHEN EXISTS(SELECT 1 FROM district_ref_parts p
            WHERE p.geom && a.geom AND ST_Covers(p.geom,a.geom)) THEN 'protected_A_area'
          WHEN h.n>1 THEN 'multiple_DLM_polygons'
          WHEN NOT (h.inside_part OR ST_Contains(r.geom,a.geom)) THEN 'boundary_only'
          WHEN adm.ags IS DISTINCT FROM ARRAY[r.ags] THEN 'vg25_conflict'
          {source_check}
          ELSE 'unique' END AS status,
        (coalesce(btrim({street}),'')<>'' AND coalesce(btrim(a.hausnummer),'')<>'') AS searchable_raw
      FROM {out}_hits h JOIN behoerden.{table} a
        ON a.{region}=h.region AND a.source_id=h.source_id
      JOIN dlm_address_ref r USING(nnid)
      LEFT JOIN LATERAL (
          SELECT array_agg(DISTINCT g.ags ORDER BY g.ags) AS ags
          FROM district_gem_parts g
          WHERE h.n=1 AND g.geom && a.geom AND ST_Covers(g.geom,a.geom)
      ) adm ON true""")
    conn.execute(f"CREATE UNIQUE INDEX ON {out}(region,source_id)")
    if not land:
        conn.execute(f"CREATE INDEX ON {out}(source_id) WHERE status='unique'")
    conn.execute(f"ANALYZE {out}")
    counts=Counter({r["status"]:r["n"] for r in conn.execute(
        f"SELECT status,count(*) AS n FROM {out} GROUP BY status")})
    records=sum(r["records"] for r in total)
    require(sum(counts.values())<=records, "Coverage exceeds inventory")
    counts["no_additional_DLM_polygon"]=records-sum(counts.values())
    accepted=sum(counts[s] for s in ACCEPTED)
    result=dict(records=records,classes=dict(counts),unique_assignments=accepted)
    if not land:
        result["identity_accounting"]=osm_identities(conn,result)
        # Repeated extract copies can contribute only as identical, unanimous identities.
        conn.execute(f"""CREATE TEMP TABLE {out}_eligible ON COMMIT DROP AS
          SELECT c.* FROM {out} c LEFT JOIN district_osm_repeated_review d USING(source_id)
          WHERE c.status='unique' AND (d.source_id IS NULL OR
            (d.copies=d.expected_copies AND d.accepted_copies=d.copies AND d.districts=1 AND d.identical))""")
    else:
        conn.execute(f"""CREATE TEMP TABLE {out}_eligible ON COMMIT DROP AS
          SELECT * FROM {out} WHERE status=ANY(%s)""",(list(ACCEPTED),))
    unit="count(*)" if land else "count(DISTINCT c.source_id)"
    result["by_district"]=rows(conn,f"""SELECT c.nnid,r.name,r.ags,{unit} AS accepted,
      {unit} FILTER(WHERE c.searchable_raw) AS searchable_raw
      FROM {out}_eligible c JOIN dlm_address_ref r USING(nnid) GROUP BY 1,2,3 ORDER BY 1""")
    result["by_state"]=rows(conn,f"""SELECT left(r.ags,2) AS state,{unit} AS accepted,
      {unit} FILTER(WHERE c.searchable_raw) AS searchable_raw
      FROM {out}_eligible c JOIN dlm_address_ref r USING(nnid) GROUP BY 1 ORDER BY 1""")
    result["additional_units"]=sum(r["accepted"] for r in result["by_district"])
    result["searchable_raw_units"]=sum(r["searchable_raw"] for r in result["by_district"])
    require(result["additional_units"]==(accepted if land else
            result["identity_accounting"]["unique_accepted_identities"]), "Additional unit mismatch")
    require(sum(r["accepted"] for r in result["by_state"])==result["additional_units"],
            "State accounting mismatch")
    result["districts_with_additional_units"]=len(result["by_district"])
    result["unit"]="land source records" if land else "distinct OSM identities"
    print(inventory+": "+json.dumps({k:v for k,v in result.items() if k not in ("by_district","by_state")},
                                   ensure_ascii=False),flush=True)
    return result


def reproduce(conn, a):
    """Reproduce the audited temporary stages in the caller's transaction."""
    ip,mp=a.import_dir/"quality-dlm250.json",a.matching_dir/"quality-district-matches.json"
    dp,op=a.import_dir/"gn250-dlm250-review.jsonl",a.matching_dir/"gn250-osm-matches.jsonl"
    ap=a.reference_audit_dir/"quality-dlm250-reference.json"
    cp=a.reference_audit_dir/"dlm250-reference-candidates.jsonl"
    hashes={p:sha256(p) for p in (ip,mp,dp,op,ap,cp)}
    i,m,prior=(json.loads(p.read_text(encoding="utf-8")) for p in (ip,mp,ap))
    require(i["status"]=="imported" and i["applied"] and m["status"]=="audited"
        and prior["status"]=="audited" and i["review_sha256"]==hashes[dp]
        and m["output_sha256"][op.name]==hashes[op]
        and prior["candidate_sha256"]==hashes[cp]
        and sorted(prior["input_sha256"].values())==sorted(hashes[p] for p in (ip,mp,dp,op)),
        "Input audit files or checksums incompatible")
    computed,ref,runs=compute(conn,a.output_dir,i,m,read_rows(dp),read_rows(op))
    require(Counter(r["status"] for r in computed)==prior["classes"]
            and ref==prior["vg25_reference"] and runs==prior["vg25_runs"],
            "Recomputed DLM audit summary changed")
    selected=verify_audit(read_rows(cp),computed,a.expected_additional)
    print(f"Zusätzliche DLM-Flächen validiert: {len(selected)}",flush=True)
    stage(conn,selected)
    # load_reference builds its own VG25 temp table and existing class-A indexes.
    conn.execute("DROP TABLE pg_temp.address_admin_ref")
    refid,old,land_sources,osm_sources=load_reference(conn,a.expected_a)
    require(refid==hashes[mp] and old["gn250_source_sha256"]==prior["gn_shape_sha256"]
        and old["vg25_run_id"]==runs[0]["run_id"], "Existing A reference is incompatible")
    land=coverage(conn,"land",old["coverage"]["land"])
    osm=coverage(conn,"osm",old["coverage"]["osm"])
    require(all(sha256(p)==h for p,h in hashes.items()),"Input changed during audit")
    report=dict(status="audited",generated_at=datetime.now(timezone.utc).isoformat(),
        input_sha256={str(p):h for p,h in hashes.items()},reference_id=refid,
        dlm_sha256=prior["dlm_sha256"],gn_csv_sha256=prior["gn_csv_sha256"],
        vg25_run_id=runs[0]["run_id"],land_sources=land_sources,osm_sources=osm_sources,
        existing_A=a.expected_a,additional_candidates=len(selected),coverage={"land":land,"osm":osm},
        source_tables_unchanged=True,search_integration=False,
        notes=["Every address touching an existing class-A polygon is protected, including ambiguous/boundary hits.",
               "Only the 4368 (snapshot-specific) accepted additional candidates are compared, not all DLM geometries.",
               "Raw searchability checks only nonempty number and street/place; not proof of unique textual search.",
               "Source records and OSM identities are separate counts, not deduplicated postal addresses.",
               "DLM settlement extent is not an administrative or postal boundary."])
    return report, hashes


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("import-dir","matching-dir","reference-audit-dir","output-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--expected-A",type=int,required=True,dest="expected_a")
    parser.add_argument("--expected-additional",type=int,required=True)
    parser.add_argument("--dsn")
    a=parser.parse_args()
    a.output_dir.mkdir(parents=True,exist_ok=False)
    from behoerden_resolver.db import connect
    conn=connect(a.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        report, _ = reproduce(conn,a)
    finally:
        conn.rollback()
        conn.close()
    write_json(a.output_dir/"quality-dlm250-address-coverage.json",report)
    print("Bericht:",a.output_dir/"quality-dlm250-address-coverage.json",flush=True)



if __name__=="__main__":
    main()
