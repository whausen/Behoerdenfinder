#!/usr/bin/env python3
"""Materialize verified class-A address references, without modifying original addresses."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_admin import REFERENCE_SQL, VALIDATION_SQL
from audit_districts import rows, write_json
from build_district_reference import snapshots, coverage, ACCEPTED

LAND = "adressen_de_ortsteil_ref"
OSM = "adressen_osm_ortsteil_ref"


def validate_counts(previous, land, osm):
    for name, result in (("land",land),("osm",osm)):
        expected=previous["coverage"][name]
        for field in ("records","classes","unique_assignments","by_region","by_district"):
            if result[field]!=expected[field]:
                raise ValueError(f"{name}: coverage changed ({field}); rerun reference audit")
    if osm["identity_accounting"]!=previous["coverage"]["osm"]["identity_accounting"]:
        raise ValueError("OSM identity accounting changed")


def alias_names(name, municipality):
    """Only indexed search terms, never replacement place names."""
    name=(name or "").strip()
    municipality=(municipality or "").strip()
    if not name or not municipality:
        raise ValueError("Missing source name")
    if name.casefold()==municipality.casefold() or name.casefold().startswith(municipality.casefold()+"-"):
        return [name]
    return [name, municipality+"-"+name]


def load_reference(conn, expected):
    conn.execute(REFERENCE_SQL)
    ref=dict(conn.execute(VALIDATION_SQL).fetchone())
    if not ref["objects"] or ref["invalid"] or ref["objects"]!=ref["unique_ags"] or ref["objects"]!=ref["unique_ars"]:
        raise ValueError("Invalid VG25 reference")
    conn.execute("""CREATE TEMP TABLE district_ref_stage ON COMMIT DROP AS
      SELECT r.reference_id,r.nnid,r.name,r.ags,r.ars,
        g.municipality_name AS municipality,r.geom
      FROM behoerden.ortsteile_ref_current r JOIN address_admin_ref g
        ON g.ags=r.ags AND g.ars=r.ars WHERE r.quality_class='A'""")
    info=dict(conn.execute("""SELECT count(*) AS n,count(DISTINCT reference_id) AS versions,
      min(reference_id) AS reference_id,count(DISTINCT nnid) AS nnids
      FROM district_ref_stage""").fetchone())
    if info["n"]!=expected or info["versions"]!=1 or info["nnids"]!=expected:
        raise ValueError("Expected one current complete reference snapshot")
    old=conn.execute("SELECT metadata FROM behoerden.ortsteile_ref_imports WHERE reference_id=%s",(info["reference_id"],)).fetchone()["metadata"]
    if old["status"]!="imported" or old["reference_objects"]!=expected:
        raise ValueError("Unexpected reference metadata")
    land,osm=snapshots(conn)
    if old["land_sources"]!=land or old["osm_sources"]!=osm:
        raise ValueError("Address source snapshots changed; previous audit cannot be reused")
    conn.execute("CREATE UNIQUE INDEX ON district_ref_stage(nnid)")
    conn.execute("""CREATE TEMP TABLE district_ref_parts ON COMMIT DROP AS
      SELECT nnid,ST_Subdivide(geom,256) AS geom FROM district_ref_stage""")
    conn.execute("CREATE INDEX ON district_ref_parts USING gist(geom)")
    conn.execute("ANALYZE district_ref_parts")
    conn.execute("""CREATE TEMP TABLE district_gem_parts ON COMMIT DROP AS
      SELECT ags,ST_Subdivide(geom,256) AS geom FROM address_admin_ref""")
    conn.execute("CREATE INDEX ON district_gem_parts USING gist(geom)")
    conn.execute("ANALYZE district_gem_parts")
    return info["reference_id"],old,land,osm


def stage(conn, land, osm):
    # Reuse the audited coverage algorithm, including OSM identity checking.
    # Preserve all accepted copies in separate rows so that source IDs remain resolvable.
    for inv,table,region in (("land","adressen_de","bundesland"),("osm","adressen_osm","quellregion")):
        print(inv+": separate Adressreferenzen vorbereiten",flush=True)
        condition="" if inv=="land" else """AND (d.source_id IS NULL OR
            (d.copies=d.expected_copies AND d.accepted_copies=d.copies AND d.districts=1 AND d.identical))"""
        join="" if inv=="land" else "LEFT JOIN district_osm_repeated_review d ON d.source_id=c.source_id"
        street="a.strasse" if inv=="land" else "coalesce(a.strasse,a.addr_place)"
        conn.execute(f"""CREATE TEMP TABLE {inv}_alias_stage ON COMMIT DROP AS
          SELECT c.region,c.source_id,c.nnid,c.status,
            lower(btrim({street})) AS street_key,lower(btrim(a.hausnummer)) AS number_key,
            lower(btrim(coalesce(a.hausnummerzusatz,''))) AS suffix_key
          FROM {inv}_district_coverage c JOIN behoerden.{table} a
            ON a.{region}=c.region AND a.source_id=c.source_id
          {join}
          WHERE c.status=ANY(%s) {condition}""",(list(ACCEPTED),))
        conn.execute(f"CREATE UNIQUE INDEX ON {inv}_alias_stage(region,source_id)")
    counts={}
    for inv in ("land","osm"):
        counts[inv]=dict(conn.execute(f"""SELECT count(*) AS records,
          count(*) FILTER(WHERE street_key IS NOT NULL AND street_key<>'' AND number_key IS NOT NULL AND number_key<>'') AS searchable_raw
          FROM {inv}_alias_stage""").fetchone())
    eligible_repeated_rows=conn.execute("""SELECT coalesce(sum(copies),0)::bigint AS n
      FROM district_osm_repeated_review WHERE copies=expected_copies AND accepted_copies=copies
        AND districts=1 AND identical""").fetchone()["n"]
    if counts["osm"]["records"]!=osm["identity_accounting"]["accepted_single_copy_identities"]+eligible_repeated_rows:
        raise ValueError("OSM accepted source-row count mismatch")
    counts["osm"]["identities"]=conn.execute("SELECT count(DISTINCT source_id) AS n FROM osm_alias_stage").fetchone()["n"]
    if counts["land"]["records"]!=land["unique_assignments"] or counts["osm"]["identities"]!=osm["identity_accounting"]["unique_accepted_identities"]:
        raise ValueError("Address reference count mismatch")
    counts["ebersheim"]=rows(conn,"""SELECT a.source_id,a.ort,a.strasse,a.hausnummer,r.name AS ortsteil,r.ags
        FROM land_alias_stage s JOIN behoerden.adressen_de a ON a.bundesland=s.region AND a.source_id=s.source_id
        JOIN district_ref_stage r USING(nnid)
        WHERE s.region='07' AND a.ort='Mainz' AND a.strasse='Lorenz-Schneider-Straße' AND a.hausnummer='24'""")
    return counts


def publish(conn, report):
    from psycopg.types.json import Jsonb
    reference=report["reference_id"]
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.ortsteil_adressref'))")
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.ortsteil_adressref_imports(
        reference_id text PRIMARY KEY REFERENCES behoerden.ortsteile_ref_imports(reference_id),
        metadata jsonb NOT NULL)""")
    if conn.execute("SELECT 1 FROM behoerden.ortsteil_adressref_imports WHERE reference_id=%s",(reference,)).fetchone():
        raise ValueError("Already published; immutable reference snapshot")
    conn.execute("INSERT INTO behoerden.ortsteil_adressref_imports VALUES (%s,%s)",(reference,Jsonb(report)))
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.ortsteil_suchnamen(
        reference_id text NOT NULL REFERENCES behoerden.ortsteil_adressref_imports(reference_id),
        nnid text NOT NULL,alias text NOT NULL,alias_key text NOT NULL,
        PRIMARY KEY(reference_id,nnid,alias_key),
        FOREIGN KEY(reference_id,nnid) REFERENCES behoerden.ortsteile_ref(reference_id,nnid))""")
    names=rows(conn,"SELECT nnid,name,municipality FROM district_ref_stage ORDER BY nnid")
    with conn.cursor() as cur, cur.copy("COPY behoerden.ortsteil_suchnamen FROM STDIN") as cp:
        for r in names:
            for alias in alias_names(r["name"],r["municipality"]):
                cp.write_row((reference,r["nnid"],alias,alias.lower()))
    conn.execute("CREATE INDEX IF NOT EXISTS ortsteil_suchnamen_key_idx ON behoerden.ortsteil_suchnamen(reference_id,alias_key text_pattern_ops)")
    for inv,table,region in (("land",LAND,"bundesland"),("osm",OSM,"quellregion")):
        conn.execute(f"""CREATE TABLE IF NOT EXISTS behoerden.{table}(
            reference_id text NOT NULL REFERENCES behoerden.ortsteil_adressref_imports(reference_id),
            {region} text NOT NULL,source_id text NOT NULL,nnid text NOT NULL,status text NOT NULL,
            street_key text,number_key text,suffix_key text NOT NULL,
            PRIMARY KEY(reference_id,{region},source_id),
            FOREIGN KEY(reference_id,nnid) REFERENCES behoerden.ortsteile_ref(reference_id,nnid))""")
        n=conn.execute(f"""INSERT INTO behoerden.{table}
          SELECT %s,region,source_id,nnid,status,street_key,number_key,suffix_key FROM {inv}_alias_stage""",(reference,)).rowcount
        if n!=report["counts"][inv]["records"]:
            raise ValueError("Published count mismatch")
        conn.execute(f"""CREATE INDEX IF NOT EXISTS {table}_lookup_idx
          ON behoerden.{table}(reference_id,nnid,street_key text_pattern_ops,number_key text_pattern_ops,suffix_key)""")
        conn.execute(f"ANALYZE behoerden.{table}")
    # No stale aliases if either snapshot or geographic reference changes.
    conn.execute("""CREATE OR REPLACE VIEW behoerden.ortsteil_adressref_current_run AS
      SELECT i.reference_id FROM behoerden.ortsteil_adressref_imports i
      WHERE i.reference_id=(SELECT reference_id FROM behoerden.ortsteile_ref_current LIMIT 1)
      AND i.metadata->'land_sources'=(SELECT jsonb_object_agg(bundesland,jsonb_build_object(
        'sha256',metadata->>'sha256','imported_at',metadata->>'imported_at')) FROM behoerden.adressen_de_import)
      AND i.metadata->'osm_sources'=(SELECT jsonb_object_agg(quellregion,jsonb_build_object(
        'sha256',metadata->>'source_pbf_sha256','imported_at',metadata->>'imported_at','snapshot',metadata->>'snapshot'))
        FROM behoerden.adressen_osm_import)""")
    conn.execute("""CREATE OR REPLACE VIEW behoerden.ortsteil_suchnamen_current AS
       SELECT a.* FROM behoerden.ortsteil_suchnamen a JOIN behoerden.ortsteil_adressref_current_run i USING(reference_id)""")
    for table in (LAND,OSM):
        conn.execute(f"""CREATE OR REPLACE VIEW behoerden.{table}_current AS
          SELECT a.* FROM behoerden.{table} a JOIN behoerden.ortsteil_adressref_current_run i USING(reference_id)""")
    if not conn.execute("SELECT 1 FROM behoerden.ortsteil_adressref_current_run WHERE reference_id=%s",(reference,)).fetchone():
        raise ValueError("Published reference not current")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-A",type=int,required=True,dest="expected_a")
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--dsn")
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    args.output_dir.mkdir(parents=True,exist_ok=False)
    from behoerden_resolver.db import connect
    conn=connect(args.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        refid,old,land_sources,osm_sources=load_reference(conn,args.expected_a)
        if args.apply and conn.execute("SELECT to_regclass('behoerden.ortsteil_adressref_imports') AS t").fetchone()["t"]:
            if conn.execute("SELECT 1 FROM behoerden.ortsteil_adressref_imports WHERE reference_id=%s",(refid,)).fetchone():
                raise ValueError("Already published")
        land=coverage(conn,"land")
        osm=coverage(conn,"osm")
        validate_counts(old,land,osm)
        counts=stage(conn,land,osm)
        report=dict(generated_at=datetime.now(timezone.utc).isoformat(),
            reference_id=refid,vg25_run_id=old["vg25_run_id"],land_sources=land_sources,osm_sources=osm_sources,
            reference_objects=args.expected_a,counts=counts,applied=args.apply,
            source_tables_unchanged=True,search_integration=False,
            postal_authoritative=False,method="verified_class_A_district_search_alias",
            licenses={"district_geometry":"ODbL-1.0","gn250":"dl-de/by-2-0","vg25":"CC-BY-4.0"})
        if args.apply:
            print("Separate Referenzen und Suchindizes speichern",flush=True)
            publish(conn,report)
            conn.commit()
        else:
            conn.rollback()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    write_json(args.output_dir/"quality-district-address-aliases.json",report)
    print(json.dumps(counts,ensure_ascii=False),flush=True)
    print("Bericht:",args.output_dir/"quality-district-address-aliases.json",flush=True)


if __name__=="__main__":
    main()
