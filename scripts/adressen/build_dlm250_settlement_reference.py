#!/usr/bin/env python3
"""Materialize separately versioned class-S reference; no geocoder integration."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_dlm250_address_coverage import reproduce
from audit_dlm250_reference import require, sha256, write_json
from audit_districts import rows
from build_district_address_aliases import alias_names

IMPORTS = "siedlungsref_imports"
REF = "siedlungsref"
NAMES = "siedlungsref_suchnamen"
TABLES = (
    ("land","adressen_de","bundesland","adressen_de_siedlungsref"),
    ("osm","adressen_osm","quellregion","adressen_osm_siedlungsref"),
)


def verify_coverage(previous, current):
    require(previous["status"]=="audited" and previous["source_tables_unchanged"]
            and not previous["search_integration"], "Completed coverage audit required")
    for field in ("reference_id","dlm_sha256","gn_csv_sha256","vg25_run_id",
                  "land_sources","osm_sources","existing_A","additional_candidates","coverage"):
        require(previous[field]==current[field],f"Coverage audit changed: {field}")
    require(sorted(previous["input_sha256"].values())==sorted(current["input_sha256"].values()),
            "Coverage audit input checksums differ")


def stage_aliases(conn, report):
    # Use the same validated geometry and identities, not another nearest-neighbour join.
    conn.execute("""CREATE TEMP TABLE settlement_ref_stage ON COMMIT DROP AS
      SELECT p.nnid,p.name,p.ags,p.ars,g.municipality_name AS municipality,
        v.layer,v.objid,v.dlm_class,p.geom
      FROM dlm_address_ref p JOIN dlm_valid v USING(nnid)
      JOIN address_admin_ref g ON g.ags=p.ags AND g.ars=p.ars""")
    conn.execute("CREATE UNIQUE INDEX ON settlement_ref_stage(nnid)")
    conn.execute("CREATE UNIQUE INDEX ON settlement_ref_stage(layer,objid)")
    require(conn.execute("SELECT count(*) AS n FROM settlement_ref_stage").fetchone()["n"]
            == report["additional_candidates"], "Settlement reference count mismatch")
    require(not conn.execute("""SELECT 1 FROM settlement_ref_stage s
      JOIN district_ref_stage a USING(nnid) LIMIT 1""").fetchone(), "Class A NNID overlap")
    conn.execute("""CREATE TEMP TABLE settlement_names_stage(
      nnid text,alias text,alias_key text,PRIMARY KEY(nnid,alias_key)) ON COMMIT DROP""")
    names=rows(conn,"SELECT nnid,name,municipality FROM settlement_ref_stage ORDER BY nnid")
    with conn.cursor().copy("COPY settlement_names_stage FROM STDIN") as cp:
        for r in names:
            for alias in alias_names(r["name"],r["municipality"]):
                cp.write_row((r["nnid"],alias,alias.lower()))
    result={"reference_objects":len(names),"search_names":
        conn.execute("SELECT count(*) AS n FROM settlement_names_stage").fetchone()["n"]}
    for inv,table,region,target in TABLES:
        print(inv+": Klasse-S-Adressreferenzen und Suchschlüssel vorbereiten",flush=True)
        street="a.strasse" if inv=="land" else "coalesce(a.strasse,a.addr_place)"
        conn.execute(f"""CREATE TEMP TABLE s_{inv}_alias_stage ON COMMIT DROP AS
          SELECT c.region,c.source_id,c.nnid,c.status,
            lower(btrim({street})) AS street_key,lower(btrim(a.hausnummer)) AS number_key,
            lower(btrim(coalesce(a.hausnummerzusatz,''))) AS suffix_key
          FROM {inv}_district_coverage_eligible c JOIN behoerden.{table} a
            ON a.{region}=c.region AND a.source_id=c.source_id
          JOIN settlement_ref_stage r USING(nnid)""")
        conn.execute(f"CREATE UNIQUE INDEX ON s_{inv}_alias_stage(region,source_id)")
        unit="count(*)" if inv=="land" else "count(DISTINCT source_id)"
        counts=dict(conn.execute(f"""SELECT count(*) AS rows,{unit} AS units,
          {unit} FILTER(WHERE coalesce(street_key,'')<>'' AND coalesce(number_key,'')<>'') AS searchable_raw
          FROM s_{inv}_alias_stage""").fetchone())
        expect=report["coverage"][inv]
        require(counts["units"]==expect["additional_units"] and
                counts["searchable_raw"]==expect["searchable_raw_units"],
                f"{inv}: materialized alias totals differ from audit")
        if inv=="osm":
            expected_rows=expect["identity_accounting"]["accepted_single_copy_identities"]
            expected_rows+=conn.execute("""SELECT coalesce(sum(copies),0)::bigint AS n
                FROM district_osm_repeated_review WHERE copies=expected_copies AND accepted_copies=copies
                  AND districts=1 AND identical""").fetchone()["n"]
            require(counts["rows"]==expected_rows,"OSM eligible copy rows differ")
        else:
            require(counts["rows"]==expect["additional_units"], "Land alias row count differs")
        result[inv]=counts
    return result


def publish(conn, report):
    from psycopg.types.json import Jsonb
    reference=report["reference_id"]
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.siedlungsref'))")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS behoerden.{IMPORTS}(
      reference_id text PRIMARY KEY,
      class_a_reference_id text NOT NULL REFERENCES behoerden.ortsteile_ref_imports(reference_id),
      dlm_sha256 text NOT NULL REFERENCES behoerden.dlm250_imports(source_sha256),
      gn_csv_sha256 text NOT NULL REFERENCES behoerden.gn250_csv_imports(source_sha256),
      gn_shape_sha256 text NOT NULL REFERENCES behoerden.gn250_imports(source_sha256),
      metadata jsonb NOT NULL,
      UNIQUE(reference_id,dlm_sha256,gn_shape_sha256))""")
    require(not conn.execute(f"SELECT 1 FROM behoerden.{IMPORTS} WHERE reference_id=%s",(reference,)).fetchone(),
            "Snapshot already published; immutable reference")
    conn.execute(f"""INSERT INTO behoerden.{IMPORTS}
      (reference_id,class_a_reference_id,dlm_sha256,gn_csv_sha256,gn_shape_sha256,metadata)
      VALUES (%s,%s,%s,%s,%s,%s)""",(reference,report["class_a_reference_id"],report["dlm_sha256"],
        report["gn_csv_sha256"],report["gn_shape_sha256"],Jsonb(report)))
    conn.execute(f"""CREATE TABLE IF NOT EXISTS behoerden.{REF}(
      reference_id text NOT NULL,nnid text NOT NULL,name text NOT NULL,
      ags text NOT NULL,ars text NOT NULL,municipality text NOT NULL,
      dlm_sha256 text NOT NULL,gn_shape_sha256 text NOT NULL,
      layer text NOT NULL CHECK(layer IN ('sie01_f','sie02_f')),objid text NOT NULL,
      dlm_class text NOT NULL,quality_class text NOT NULL CHECK(quality_class='S'),
      geom geometry(Geometry,4326) NOT NULL,
      PRIMARY KEY(reference_id,nnid),UNIQUE(reference_id,layer,objid),
      FOREIGN KEY(reference_id,dlm_sha256,gn_shape_sha256)
        REFERENCES behoerden.{IMPORTS}(reference_id,dlm_sha256,gn_shape_sha256),
      FOREIGN KEY(dlm_sha256,layer,objid) REFERENCES behoerden.dlm250_objects(source_sha256,layer,objid),
      FOREIGN KEY(gn_shape_sha256,nnid) REFERENCES behoerden.gn250_points(source_sha256,nnid))""")
    n=conn.execute(f"""INSERT INTO behoerden.{REF}
      (reference_id,nnid,name,ags,ars,municipality,dlm_sha256,gn_shape_sha256,layer,objid,
       dlm_class,quality_class,geom)
      SELECT %s,nnid,name,ags,ars,municipality,%s,%s,layer,objid,dlm_class,'S',geom
      FROM settlement_ref_stage""",(reference,report["dlm_sha256"],report["gn_shape_sha256"])).rowcount
    require(n==report["counts"]["reference_objects"],"Published S polygon count mismatch")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {REF}_geom_idx ON behoerden.{REF} USING gist(geom)")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS behoerden.{NAMES}(
      reference_id text NOT NULL,nnid text NOT NULL,alias text NOT NULL,alias_key text NOT NULL,
      PRIMARY KEY(reference_id,nnid,alias_key),
      FOREIGN KEY(reference_id,nnid) REFERENCES behoerden.{REF}(reference_id,nnid))""")
    n=conn.execute(f"""INSERT INTO behoerden.{NAMES}
      SELECT %s,nnid,alias,alias_key FROM settlement_names_stage""",(reference,)).rowcount
    require(n==report["counts"]["search_names"],"Published name count mismatch")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {NAMES}_key_idx ON behoerden.{NAMES}(reference_id,alias_key text_pattern_ops)")
    for inv,_,region,target in TABLES:
        conn.execute(f"""CREATE TABLE IF NOT EXISTS behoerden.{target}(
          reference_id text NOT NULL,{region} text NOT NULL,source_id text NOT NULL,
          nnid text NOT NULL,status text NOT NULL
            CHECK(status IN ('unique','unique_spatial_no_source_ags')),
          street_key text,number_key text,suffix_key text NOT NULL,
          PRIMARY KEY(reference_id,{region},source_id),
          FOREIGN KEY(reference_id,nnid) REFERENCES behoerden.{REF}(reference_id,nnid))""")
        n=conn.execute(f"""INSERT INTO behoerden.{target}
          SELECT %s,region,source_id,nnid,status,street_key,number_key,suffix_key
          FROM s_{inv}_alias_stage""",(reference,)).rowcount
        require(n==report["counts"][inv]["rows"],f"{inv}: published row count mismatch")
        conn.execute(f"""CREATE INDEX IF NOT EXISTS {target}_lookup_idx ON behoerden.{target}
          (reference_id,nnid,street_key text_pattern_ops,number_key text_pattern_ops,suffix_key)""")
        conn.execute(f"ANALYZE behoerden.{target}")
    # Fail closed when any active parent reference or address source version changes.
    # DLM/GN are immutable archives, not mutable 'latest' inventories.
    conn.execute(f"""CREATE OR REPLACE VIEW behoerden.siedlungsref_current_run AS
      SELECT i.reference_id FROM behoerden.{IMPORTS} i
      WHERE i.class_a_reference_id=(SELECT reference_id FROM behoerden.ortsteile_ref_current LIMIT 1)
      AND i.metadata->'land_sources'=(SELECT jsonb_object_agg(bundesland,jsonb_build_object(
        'sha256',metadata->>'sha256','imported_at',metadata->>'imported_at')) FROM behoerden.adressen_de_import)
      AND i.metadata->'osm_sources'=(SELECT jsonb_object_agg(quellregion,jsonb_build_object(
        'sha256',metadata->>'source_pbf_sha256','imported_at',metadata->>'imported_at','snapshot',metadata->>'snapshot'))
        FROM behoerden.adressen_osm_import)
      ORDER BY i.metadata->>'generated_at' DESC,i.reference_id DESC LIMIT 1""")
    for table in (REF,NAMES,*(r[3] for r in TABLES)):
        conn.execute(f"""CREATE OR REPLACE VIEW behoerden.{table}_current AS
          SELECT s.* FROM behoerden.{table} s JOIN behoerden.siedlungsref_current_run i USING(reference_id)""")
    require(conn.execute("SELECT 1 FROM behoerden.siedlungsref_current_run WHERE reference_id=%s",
                         (reference,)).fetchone(),"Published S reference not current in transaction")
    for table,num in ((REF,report["counts"]["reference_objects"]),(NAMES,report["counts"]["search_names"]),
                      *((r[3],report["counts"][r[0]]["rows"]) for r in TABLES)):
        require(conn.execute(f"SELECT count(*) AS n FROM behoerden.{table}_current").fetchone()["n"]==num,
                f"{table}: current count mismatch")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("import-dir","matching-dir","reference-audit-dir","coverage-audit-dir","output-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--expected-A",type=int,required=True,dest="expected_a")
    parser.add_argument("--expected-additional",type=int,required=True)
    parser.add_argument("--apply",action="store_true",help="Publish new immutable S snapshot; default audit only")
    parser.add_argument("--dsn")
    a=parser.parse_args()
    a.output_dir.mkdir(parents=True,exist_ok=False)
    path=a.coverage_audit_dir/"quality-dlm250-address-coverage.json"
    previous_sha=sha256(path)
    previous=json.loads(path.read_text(encoding="utf-8"))
    from behoerden_resolver.db import connect
    conn=connect(a.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        if a.apply and conn.execute(f"SELECT to_regclass('behoerden.{IMPORTS}') AS t").fetchone()["t"]:
            require(not conn.execute(f"SELECT 1 FROM behoerden.{IMPORTS} WHERE reference_id=%s",
                    (previous_sha,)).fetchone(), "Snapshot already published")
        audit,hashes=reproduce(conn,a)
        verify_coverage(previous,audit)
        counts=stage_aliases(conn,audit)
        require(sha256(path)==previous_sha and all(sha256(p)==h for p,h in hashes.items()),
                "Input changed during staging")
        prior=json.loads((a.reference_audit_dir/"quality-dlm250-reference.json").read_text(encoding="utf-8"))
        report=dict(generated_at=datetime.now(timezone.utc).isoformat(),
            status="imported" if a.apply else "audited",applied=a.apply,quality_class="S",
            reference_id=previous_sha,class_a_reference_id=audit["reference_id"],
            coverage_audit_sha256=previous_sha,input_sha256=audit["input_sha256"],
            vg25_run_id=audit["vg25_run_id"],dlm_sha256=audit["dlm_sha256"],
            gn_csv_sha256=audit["gn_csv_sha256"],gn_shape_sha256=prior["gn_shape_sha256"],
            land_sources=audit["land_sources"],osm_sources=audit["osm_sources"],counts=counts,
            coverage=audit["coverage"],source_tables_unchanged=True,search_integration=False,
            postal_authoritative=False,administrative_boundary=False,
            geometry_semantics="DLM250 settlement extent, not administrative district boundary",
            method="verified_class_S_settlement_search_alias",
            licenses={"DLM250":"dl-de/by-2-0","GN250":"dl-de/by-2-0","VG25":"CC-BY-4.0",
                      "OSM":"ODbL-1.0"})
        if a.apply:
            print("Klasse S separat und transaktional speichern",flush=True)
            publish(conn,report)
            require(sha256(path)==previous_sha and all(sha256(p)==h for p,h in hashes.items()),
                    "Input changed before commit")
            conn.commit()
        else:
            conn.rollback()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    write_json(a.output_dir/"quality-dlm250-settlement-reference.json",report)
    print("Klasse S:",json.dumps(counts,ensure_ascii=False),"Status:",report["status"],flush=True)
    print("Bericht:",a.output_dir/"quality-dlm250-settlement-reference.json",flush=True)


if __name__=="__main__":
    main()
