#!/usr/bin/env python3
"""Build a versioned class-A district reference and audit nationwide address coverage."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from audit_district_matches import compute, THRESHOLD
from audit_districts import rows, write_json
from import_addresses_osm import sha256, REGIONS

A = "A_polygon_match"
STATES = {f"{i:02}" for i in range(1,17)}


def signature(r):
    s = r["selected"]
    return (r["nnid"], r["status"], r["name"], r["ags"], r["ars"],
            (s["source_id"], s["kind"]) if s else None)


def verify_matches(archived, computed, expected):
    a = [signature(r) for r in archived]
    b = [signature(r) for r in computed]
    if len(set(r[0] for r in a)) != len(a) or sorted(a) != sorted(b):
        raise ValueError("Recomputed GN250 matches differ from archived audit")
    count = sum(r["status"] == A for r in computed)
    if count != expected or not count:
        raise ValueError(f"Expected {expected} class-A matches, got {count}")
    return count


def classify_hit(n, inside, spatial_ags, district_ags, source_ags=None, source_ars=None, district_ars=None, state=None):
    """Same priority as the SQL CASE below; pure testable coverage semantics."""
    if n == 0:
        return "no_A_polygon"
    if n > 1:
        return "multiple_A_polygons"
    if not inside:
        return "boundary_only"
    if spatial_ags != [district_ags]:
        return "vg25_conflict"
    if ((source_ags is not None and source_ags != district_ags)
            or (source_ars is not None and source_ars != district_ars)
            or (state is not None and state != district_ags[:2])):
        return "source_admin_conflict"
    if state is not None and source_ags is None:
        return "unique_spatial_no_source_ags"
    return "unique"


ACCEPTED = ("unique", "unique_spatial_no_source_ags")


def snapshots(conn):
    land = {r["bundesland"]:r["metadata"] for r in conn.execute(
        "SELECT bundesland,metadata FROM behoerden.adressen_de_import")}
    osm = {r["quellregion"]:r["metadata"] for r in conn.execute(
        "SELECT quellregion,metadata FROM behoerden.adressen_osm_import")}
    if set(land) != STATES or set(osm)!=set(REGIONS):
        raise ValueError("All 16 land and OSM inventories required")
    for data, key in ((land,"sha256"),(osm,"source_pbf_sha256")):
        if any(not m.get(key) or not m.get("imported_at") for m in data.values()):
            raise ValueError("Incomplete source metadata")
    if any(m.get("status")!="imported" for m in osm.values()):
        raise ValueError("OSM import is not complete")
    return ({k:{"sha256":v["sha256"],"imported_at":v["imported_at"]} for k,v in land.items()},
            {k:{"sha256":v["source_pbf_sha256"],"imported_at":v["imported_at"],"snapshot":v["snapshot"]}
             for k,v in osm.items()})


def stage_reference(conn, gn, expected):
    conn.execute("""CREATE TEMP TABLE district_selected(
      nnid text PRIMARY KEY, source_id text,kind text,UNIQUE(source_id,kind)) ON COMMIT DROP""")
    with conn.cursor() as cur, cur.copy("COPY district_selected FROM STDIN") as cp:
        for r in gn:
            if r["status"] == A:
                s=r["selected"]
                cp.write_row((r["nnid"],s["source_id"],s["kind"]))
    conn.execute("""CREATE TEMP TABLE district_ref_stage ON COMMIT DROP AS
      SELECT g.nnid,g.name,g.ags,g.ars,g.municipality,g.geom AS name_geom,
        o.source_id,o.kind,o.name AS osm_name,o.share,o.geom,v.tags
      FROM district_selected s JOIN match_gn g USING(nnid)
      JOIN match_osm o ON o.source_id=s.source_id AND o.kind=s.kind
      JOIN weighted_valid v ON v.source_id=s.source_id AND v.kind=s.kind
      WHERE g.vg25_ok AND o.ags=g.ags AND o.status='dominant_candidate'
        AND o.share>=0.95-1e-8 AND ST_Covers(o.geom,g.geom)
        AND o.kind IN ('admin_9','admin_10') AND ST_IsValid(o.geom)
        AND ST_GeometryType(o.geom) IN ('ST_Polygon','ST_MultiPolygon')""")
    n=conn.execute("SELECT count(*) AS n FROM district_ref_stage").fetchone()["n"]
    if n!=expected:
        raise ValueError(f"Reference geometry validation mismatch: {n} != {expected}")
    conn.execute("CREATE UNIQUE INDEX ON district_ref_stage(nnid)")
    conn.execute("""CREATE TEMP TABLE district_ref_parts ON COMMIT DROP AS
      SELECT nnid,ST_Subdivide(geom,256) AS geom FROM district_ref_stage""")
    conn.execute("CREATE INDEX ON district_ref_parts USING gist(geom)")
    conn.execute("ANALYZE district_ref_parts")
    conn.execute("""CREATE TEMP TABLE district_gem_parts ON COMMIT DROP AS
      SELECT ags,ST_Subdivide(geom,256) AS geom FROM address_admin_ref""")
    conn.execute("CREATE INDEX ON district_gem_parts USING gist(geom)")
    conn.execute("ANALYZE district_gem_parts")


def coverage(conn, inventory):
    table,region = ("adressen_de","bundesland") if inventory=="land" else ("adressen_osm","quellregion")
    out = inventory+"_district_coverage"
    source_check = ("""WHEN (a.ags IS NOT NULL AND a.ags<>r.ags)
                           OR (a.ars IS NOT NULL AND a.ars<>r.ars)
                           OR a.bundesland<>left(r.ags,2) THEN 'source_admin_conflict'
                         WHEN a.ags IS NULL THEN 'unique_spatial_no_source_ags'"""
                    if inventory=="land" else "")
    print(f"{inventory}: Grundgesamtheit je Quellregion",flush=True)
    total=rows(conn,f"SELECT {region} AS region,count(*) AS records FROM behoerden.{table} GROUP BY 1 ORDER BY 1")
    if inventory=="osm":
        expected={r["quellregion"]:r["metadata"]["db_rows"] for r in conn.execute("SELECT quellregion,metadata FROM behoerden.adressen_osm_import")}
        if {r["region"]:r["records"] for r in total}!=expected:
            raise ValueError("OSM address counts differ from manifests")
    elif {r["region"] for r in total}!=STATES:
        raise ValueError("Land address inventory missing states")
    print(f"{inventory}: Adresspunkte in A-Polygonen ermitteln",flush=True)
    # Subdivision boundaries can produce several hits for a single district.
    # Count distinct district NNIDs; no automatic choice between overlapping levels.
    conn.execute(f"""CREATE TEMP TABLE {out}_hits ON COMMIT DROP AS
      SELECT a.{region} AS region,a.source_id,count(DISTINCT p.nnid) AS n,
        min(p.nnid) AS nnid,bool_or(ST_Contains(p.geom,a.geom)) AS inside_part
      FROM district_ref_parts p JOIN behoerden.{table} a
        ON a.geom && p.geom AND ST_Covers(p.geom,a.geom)
      GROUP BY a.{region},a.source_id""")
    conn.execute(f"CREATE UNIQUE INDEX ON {out}_hits(region,source_id)")
    conn.execute(f"ANALYZE {out}_hits")
    print(f"{inventory}: Eindeutigkeit, Originalpolygon und VG25 prüfen",flush=True)
    conn.execute(f"""CREATE TEMP TABLE {out} ON COMMIT DROP AS
      SELECT h.region,h.source_id,h.nnid,h.n,
        CASE WHEN h.n>1 THEN 'multiple_A_polygons'
          WHEN NOT (h.inside_part OR ST_Contains(r.geom,a.geom)) THEN 'boundary_only'
          WHEN adm.ags IS DISTINCT FROM ARRAY[r.ags] THEN 'vg25_conflict'
          {source_check}
          ELSE 'unique' END AS status
      FROM {out}_hits h JOIN behoerden.{table} a
        ON a.{region}=h.region AND a.source_id=h.source_id
      JOIN district_ref_stage r USING(nnid)
      LEFT JOIN LATERAL (
          SELECT array_agg(DISTINCT g.ags ORDER BY g.ags) AS ags
          FROM district_gem_parts g
          WHERE h.n=1 AND g.geom && a.geom AND ST_Covers(g.geom,a.geom)
      ) adm ON true""")
    conn.execute(f"CREATE UNIQUE INDEX ON {out}(region,source_id)")
    if inventory=="osm":
        conn.execute(f"CREATE INDEX ON {out}(source_id) WHERE status='unique'")
    conn.execute(f"ANALYZE {out}")
    counts=rows(conn,f"SELECT region,status,count(*) AS n FROM {out} GROUP BY 1,2 ORDER BY 1,2")
    per_region={r["region"]:{"records":r["records"],"classes":{}} for r in total}
    for r in counts:
        per_region[r["region"]]["classes"][r["status"]]=r["n"]
    combined=Counter()
    for r in per_region.values():
        c=r["classes"]
        c["no_A_polygon"]=r["records"]-sum(c.values())
        if c["no_A_polygon"]<0:
            raise ValueError("Coverage accounting mismatch")
        r["unique_assignments"]=sum(c.get(s,0) for s in ACCEPTED)
        combined.update(c)
    by_district=rows(conn,f"""SELECT nnid,count(*) FILTER(WHERE status=ANY(%s)) AS accepted,
        count(*) FILTER(WHERE status='unique_spatial_no_source_ags') AS spatial_only
      FROM {out} WHERE n=1 GROUP BY nnid ORDER BY nnid""",list(ACCEPTED))
    accepted=sum(combined.get(s,0) for s in ACCEPTED)
    if sum(r["accepted"] for r in by_district)!=accepted:
        raise ValueError("District count mismatch")
    by_state=rows(conn,f"""SELECT left(r.ags,2) AS state,count(*) AS accepted
       FROM {out} c JOIN district_ref_stage r USING(nnid)
       WHERE c.status=ANY(%s) GROUP BY 1 ORDER BY 1""",list(ACCEPTED))
    result=dict(records=sum(combined.values()),classes=dict(combined),
                accepted_by_vg25_state=by_state,region_semantics="state" if inventory=="land" else "OSM extract region",
                unique_assignments=accepted,by_region=per_region,by_district=by_district)
    if inventory=="land":
        result["ebersheim_address"]=rows(conn,"""SELECT a.source_id,a.ort,a.strasse,a.hausnummer,
          c.status,r.nnid,r.name,r.ags FROM behoerden.adressen_de a
          LEFT JOIN land_district_coverage c ON c.region=a.bundesland AND c.source_id=a.source_id
          LEFT JOIN district_ref_stage r ON r.nnid=c.nnid AND c.n=1
          WHERE a.bundesland='07' AND a.ort='Mainz' AND a.strasse='Lorenz-Schneider-Straße'
            AND a.hausnummer='24'""")
    else:
        result["identity_accounting"]=osm_identities(conn,result)
    print(inventory+": "+json.dumps({k:v for k,v in result.items() if k not in ("by_district","by_region")},ensure_ascii=False),flush=True)
    return result


def osm_identities(conn,result):
    print("osm: Auszugsüberlappungen und Identitätskonflikte prüfen",flush=True)
    # Only repeated identities need an expensive geometry/tag copy comparison.
    conn.execute("""CREATE TEMP TABLE district_osm_repeated ON COMMIT DROP AS
      SELECT source_id,count(*) AS copies,min(quellregion) AS representative
      FROM behoerden.adressen_osm GROUP BY source_id HAVING count(*)>1""")
    conn.execute("CREATE UNIQUE INDEX ON district_osm_repeated(source_id)")
    conn.execute("ANALYZE district_osm_repeated")
    repeated=dict(conn.execute("""SELECT count(*) AS identities,
      coalesce(sum(copies-1),0)::bigint AS extra_rows FROM district_osm_repeated""").fetchone())
    # Examine ALL copies of any repeated identity with at least one accepted row.
    # Even a differing copy outside every class-A polygon blocks its identity.
    conn.execute("""CREATE TEMP TABLE district_osm_repeated_review ON COMMIT DROP AS
      SELECT d.source_id,count(*) AS copies,d.copies AS expected_copies,
        count(*) FILTER(WHERE c.status='unique') AS accepted_copies,
        count(DISTINCT c.nnid) FILTER(WHERE c.status='unique') AS districts,
        bool_and(ROW(o.ort,o.strasse,o.addr_place,o.hausnummer_raw,o.hausnummer,
                     o.hausnummerzusatz,o.plz,o.geometriemethode,o.addr_tags)
                  IS NOT DISTINCT FROM
                 ROW(p.ort,p.strasse,p.addr_place,p.hausnummer_raw,p.hausnummer,
                     p.hausnummerzusatz,p.plz,p.geometriemethode,p.addr_tags)
                 AND ST_Equals(o.geom,p.geom)) AS identical
      FROM district_osm_repeated d
      JOIN behoerden.adressen_osm p ON p.source_id=d.source_id AND p.quellregion=d.representative
      JOIN behoerden.adressen_osm o ON o.source_id=d.source_id
      LEFT JOIN osm_district_coverage c ON c.region=o.quellregion AND c.source_id=o.source_id
      WHERE EXISTS(SELECT 1 FROM osm_district_coverage h WHERE h.source_id=d.source_id AND h.status='unique')
      GROUP BY d.source_id,d.copies""")
    summary=dict(conn.execute("""SELECT count(*) AS examined,
      count(*) FILTER(WHERE copies=expected_copies AND accepted_copies=copies AND districts=1 AND identical) AS accepted,
      count(*) FILTER(WHERE NOT identical) AS differing_source_copies,
      count(*) FILTER(WHERE accepted_copies<>copies OR districts<>1) AS differing_assignments,
      count(*) FILTER(WHERE copies<>expected_copies) AS count_mismatch,
      coalesce(sum(accepted_copies),0)::bigint AS accepted_rows
      FROM district_osm_repeated_review""").fetchone())
    if summary["count_mismatch"] or summary["accepted_rows"]>result["unique_assignments"]:
        raise ValueError("OSM copy accounting mismatch")
    single=result["unique_assignments"]-summary["accepted_rows"]
    return dict(total_identities=result["records"]-repeated["extra_rows"],
        repeated_identities=repeated["identities"],extra_extract_rows=repeated["extra_rows"],
        accepted_single_copy_identities=single,accepted_repeated_identities=summary["accepted"],
        unique_accepted_identities=single+summary["accepted"],
        repeated_review=summary)


def publish(conn, report, ref_id):
    from psycopg.types.json import Jsonb
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.ortsteile_ref'))")
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.ortsteile_ref_imports(
        reference_id text PRIMARY KEY,metadata jsonb NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.ortsteile_osm(
      reference_id text REFERENCES behoerden.ortsteile_ref_imports(reference_id),
      source_id text,kind text,name text NOT NULL,tags jsonb NOT NULL,
      geom geometry(Geometry,4326) NOT NULL,PRIMARY KEY(reference_id,source_id,kind))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.ortsteile_ref(
      reference_id text REFERENCES behoerden.ortsteile_ref_imports(reference_id),
      nnid text,name text NOT NULL,ags text NOT NULL,ars text NOT NULL,
      municipality text,source_id text NOT NULL,kind text NOT NULL,
      area_share double precision NOT NULL,quality_class text NOT NULL CHECK(quality_class='A'),
      PRIMARY KEY(reference_id,nnid),UNIQUE(reference_id,source_id,kind),
      FOREIGN KEY(reference_id,source_id,kind) REFERENCES behoerden.ortsteile_osm(reference_id,source_id,kind))""")
    if conn.execute("SELECT 1 FROM behoerden.ortsteile_ref_imports WHERE reference_id=%s",(ref_id,)).fetchone():
        raise ValueError("Reference snapshot already exists; existing snapshots are immutable")
    conn.execute("INSERT INTO behoerden.ortsteile_ref_imports VALUES (%s,%s)",(ref_id,Jsonb(report)))
    for sql in ("""INSERT INTO behoerden.ortsteile_osm
                    SELECT %s,source_id,kind,osm_name,tags,geom FROM district_ref_stage""",
                """INSERT INTO behoerden.ortsteile_ref
                    SELECT %s,nnid,name,ags,ars,municipality,source_id,kind,share,'A' FROM district_ref_stage"""):
        if conn.execute(sql,(ref_id,)).rowcount!=report["reference_objects"]:
            raise ValueError("Published count mismatch")
    conn.execute("CREATE INDEX IF NOT EXISTS ortsteile_osm_geom_idx ON behoerden.ortsteile_osm USING gist(geom)")
    conn.execute("CREATE INDEX IF NOT EXISTS ortsteile_ref_ags_idx ON behoerden.ortsteile_ref(ags)")
    # A reference becomes stale when ANY OSM snapshot or the VG25 run differs.
    # Land snapshot versions are part of the coverage report, not of polygon validity.
    conn.execute("""CREATE OR REPLACE VIEW behoerden.ortsteile_ref_current AS
      SELECT r.*,o.geom FROM behoerden.ortsteile_ref r
      JOIN behoerden.ortsteile_osm o USING(reference_id,source_id,kind)
      JOIN behoerden.ortsteile_ref_imports i USING(reference_id)
      WHERE i.metadata->>'vg25_run_id'=(SELECT CASE WHEN count(DISTINCT run_id)=1 THEN min(run_id::text) END
           FROM behoerden.boundaries WHERE source_id='vg25_gem')
        AND i.metadata->'osm_sources'=(SELECT jsonb_object_agg(quellregion,jsonb_build_object(
            'sha256',metadata->>'source_pbf_sha256','imported_at',metadata->>'imported_at',
            'snapshot',metadata->>'snapshot')) FROM behoerden.adressen_osm_import)
        AND EXISTS(SELECT 1 FROM behoerden.gn250_imports g
          WHERE g.source_sha256=i.metadata->>'gn250_source_sha256')
        AND r.reference_id=(SELECT j.reference_id FROM behoerden.ortsteile_ref_imports j
          WHERE j.metadata->>'vg25_run_id'=i.metadata->>'vg25_run_id'
            AND j.metadata->'osm_sources'=i.metadata->'osm_sources'
          ORDER BY j.metadata->>'generated_at' DESC,j.reference_id DESC LIMIT 1)""")
    if conn.execute("SELECT count(*) AS n FROM behoerden.ortsteile_ref_current WHERE reference_id=%s",(ref_id,)).fetchone()["n"]!=report["reference_objects"]:
        raise ValueError("Current reference validation failed")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("audit-dir","weighted-dir","matching-dir","output-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--expected-A",type=int,required=True,dest="expected_a")
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--dsn")
    a=parser.parse_args()
    a.output_dir.mkdir(parents=True,exist_ok=False)
    phase=a.audit_dir/"quality-districts.json"
    weighted=a.weighted_dir/"quality-districts-weighted.json"
    candidates=a.weighted_dir/"district-municipality-candidates.jsonl"
    matching=a.matching_dir/"quality-district-matches.json"
    gn_file=a.matching_dir/"gn250-osm-matches.jsonl"
    osm_file=a.matching_dir/"osm-gn250-matches.jsonl"
    hashes={p:sha256(p) for p in (phase,weighted,candidates,matching,gn_file,osm_file)}
    p,w,m=(json.loads(f.read_text(encoding="utf-8")) for f in (phase,weighted,matching))
    if (any(r["status"]!="audited" for r in (p,w,m))
        or w["prior_audit_sha256"]!=hashes[phase] or w["candidate_file_sha256"]!=hashes[candidates]
        or w["default_threshold"]!=THRESHOLD or w["method"]!="wgs84_topology_ellipsoidal_area"
        or sorted(m["input_sha256"].values())!=sorted(hashes[f] for f in (phase,weighted,candidates))
        or m["output_sha256"]!={f.name:hashes[f] for f in (gn_file,osm_file)}
        or m["gn250_classes"].get(A)!=a.expected_a):
        raise ValueError("Reports or checksums incompatible")
    archived=[json.loads(line) for line in gn_file.open(encoding="utf-8")]
    from behoerden_resolver.db import connect
    conn=connect(a.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        # No writes to source tables, no address alias publication. The snapshot
        # and current view protect against source replacement during the audit.
        if a.apply and conn.execute("SELECT to_regclass('behoerden.ortsteile_ref_imports') AS t").fetchone()["t"]:
            if conn.execute("SELECT 1 FROM behoerden.ortsteile_ref_imports WHERE reference_id=%s",(hashes[matching],)).fetchone():
                raise ValueError("Reference already imported; use audit-only for a new coverage report")
        land_sources,osm_sources=snapshots(conn)
        print("GN250-OSM-Abgleich reproduzieren",flush=True)
        gn,osm,computed=compute(conn,a.audit_dir,p,w,candidates,m["gn250_source_sha256"])
        n=verify_matches(archived,gn,a.expected_a)
        if computed["gn250_classes"]!=m["gn250_classes"] or computed["vg25_runs"]!=m["vg25_runs"]:
            raise ValueError("Matching summary changed")
        print(f"Klasse-A-Referenz validiert: {n}",flush=True)
        stage_reference(conn,gn,n)
        land=coverage(conn,"land")
        osm=coverage(conn,"osm")
        if any(sha256(f)!=h for f,h in hashes.items()):
            raise ValueError("Audit artifacts changed")
        report=dict(generated_at=datetime.now(timezone.utc).isoformat(),
          status="imported" if a.apply else "audited",applied=a.apply,
          reference_id=hashes[matching],reference_objects=n,vg25_run_id=computed["vg25_runs"][0]["run_id"],
          gn250_source_sha256=m["gn250_source_sha256"],gn250_datenstand=m["gn250_datenstand"],
          land_sources=land_sources,osm_sources=osm_sources,input_sha256={str(f):h for f,h in hashes.items()},
          coverage={"land":land,"osm":osm},source_tables_unchanged=True,search_integration=False,
          method="class_A_unique_interior_vg25_consistent",
          notes=["Only class-A polygons are compared; multiple class-A levels are not ranked.",
                 "Land rows with missing source AGS are separately counted; unique VG25 spatial assignment required.",
                 "OSM row totals include extract copies; identity totals require identical copies and matching district.",
                 "Counts are address records/OSM identities, not deduplicated postal addresses or buildings.",
                 "OSM-derived geometry: ODbL-1.0; GN250: dl-de/by-2-0; VG25: CC-BY-4.0.",
                 "No persistent address-to-district alias table created; coverage audit only."])
        if a.apply:
            print("Separate Ortsteilreferenz transaktional speichern",flush=True)
            publish(conn,report,hashes[matching])
            conn.commit()
        else:
            conn.rollback()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    write_json(a.output_dir/"quality-district-reference.json",report)
    print("Referenz:",report["reference_objects"],"Status:",report["status"],flush=True)
    print("Bericht:",a.output_dir/"quality-district-reference.json",flush=True)


if __name__=="__main__":
    main()
