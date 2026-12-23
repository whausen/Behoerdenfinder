#!/usr/bin/env python3
"""Nationwide exact-key ambiguity audit for A/S aliases; never publish or merge."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_districts import rows, write_json
from audit_dlm250_reference import require
from build_district_address_aliases import load_reference, validate_counts, stage, alias_names
from build_district_reference import coverage

LIMIT_M = 10.0


def pair_status(same_district, distance_m, land_plz, osm_plz):
    if not same_district:
        return "district_conflict"
    if distance_m is None or distance_m > LIMIT_M:
        return "distance_over_limit"
    if not land_plz or not osm_plz:
        return "postal_unresolved"
    if land_plz != osm_plz:
        return "postal_conflict"
    return "one_to_one_duplicate_candidate"


def classify_key(members, paired_osm_members):
    require(members > 0 and 0 <= paired_osm_members <= members//2,"Invalid key accounting")
    remaining=members-paired_osm_members
    return ("unique_identity" if members==1 else
            "unique_after_candidate_grouping" if remaining==1 else "multiple_remaining")


def ready(conn, view):
    return conn.execute("SELECT to_regclass(%s) IS NOT NULL AS ready",("behoerden."+view,)).fetchone()["ready"]


def get_s(conn, refid, expected, land_sources, osm_sources):
    require(ready(conn,"siedlungsref_current_run"),"Class-S current view missing")
    current=rows(conn,"""SELECT i.* FROM behoerden.siedlungsref_imports i
      JOIN behoerden.siedlungsref_current_run c USING(reference_id)""")
    require(len(current)==1,"No unique current class-S reference")
    meta=current[0]["metadata"]
    require(meta["status"]=="imported" and meta["applied"] and meta["quality_class"]=="S"
        and current[0]["class_a_reference_id"]==refid
        and meta["land_sources"]==land_sources and meta["osm_sources"]==osm_sources
        and meta["counts"]["reference_objects"]==expected,"Class S snapshot mismatch")
    require(conn.execute("SELECT count(*) AS n FROM behoerden.siedlungsref_current").fetchone()["n"]==expected,
            "Class S polygon count mismatch")
    require(not conn.execute("""SELECT 1 FROM district_ref_stage a
        JOIN behoerden.siedlungsref_current s USING(nnid) LIMIT 1""").fetchone(),"A/S NNID overlap")
    return meta


def prepare_a(conn, old, refid):
    # Existing A address aliases are optional. If never materialized, reproduce
    # their coverage and aliases in temporary tables, preserving all A data.
    if ready(conn,"ortsteil_adressref_current_run"):
        current=rows(conn,"""SELECT i.metadata FROM behoerden.ortsteil_adressref_imports i
            JOIN behoerden.ortsteil_adressref_current_run c USING(reference_id)""")
        if current:
            require(len(current)==1 and current[0]["metadata"]["reference_id"]==refid
                    and current[0]["metadata"]["applied"],"Class A alias snapshot mismatch")
            return "materialized",current[0]["metadata"]["counts"]
    print("Keine aktuelle A-Adressaliasreferenz: temporär reproduzieren",flush=True)
    land=coverage(conn,"land")
    osm=coverage(conn,"osm")
    validate_counts(old,land,osm)
    counts=stage(conn,land,osm)
    return "reproduced",counts


def prepare_members(conn, old, s, a_mode, a_counts):
    conn.execute("""CREATE TEMP TABLE as_district ON COMMIT DROP AS
      SELECT 'A'::text AS quality_class,nnid,ags,ars,name,municipality FROM district_ref_stage
      UNION ALL SELECT 'S',nnid,ags,ars,name,municipality FROM behoerden.siedlungsref_current""")
    conn.execute("CREATE UNIQUE INDEX ON as_district(nnid)")
    conn.execute("""CREATE TEMP TABLE as_names(nnid text,alias_key text,
      PRIMARY KEY(nnid,alias_key)) ON COMMIT DROP""")
    if a_mode=="materialized":
        conn.execute("""INSERT INTO as_names SELECT nnid,alias_key
            FROM behoerden.ortsteil_suchnamen_current""")
    else:
        with conn.cursor().copy("COPY as_names FROM STDIN") as cp:
            for r in rows(conn,"SELECT nnid,name,municipality FROM district_ref_stage"):
                for alias in alias_names(r["name"],r["municipality"]):
                    cp.write_row((r["nnid"],alias.lower()))
    n=conn.execute("""INSERT INTO as_names SELECT nnid,alias_key
        FROM behoerden.siedlungsref_suchnamen_current""").rowcount
    require(n==s["counts"]["search_names"],"S name count mismatch")
    require(not conn.execute("""SELECT 1 FROM as_names n LEFT JOIN as_district d USING(nnid)
         WHERE d.nnid IS NULL OR n.alias_key='' LIMIT 1""").fetchone(),"Invalid search name reference")
    require(not conn.execute("""SELECT 1 FROM as_district d
        WHERE NOT EXISTS(SELECT 1 FROM as_names n WHERE n.nnid=d.nnid) LIMIT 1""").fetchone(),
        "District without alias")
    conn.execute("""CREATE TEMP TABLE as_members(
      quality_class text,inventory text,region text,source_id text,nnid text,
      street_key text,number_key text,suffix_key text,status text) ON COMMIT DROP""")
    for inv,region in (("land","bundesland"),("osm","quellregion")):
        pref="de" if inv=="land" else "osm"
        for cls,table,reg in (
            ("A",f"behoerden.adressen_{pref}_ortsteil_ref_current" if a_mode=="materialized"
                  else f"{inv}_alias_stage",region if a_mode=="materialized" else "region"),
            ("S",f"behoerden.adressen_{pref}_siedlungsref_current",region),
        ):
            n=conn.execute(f"""INSERT INTO as_members SELECT %s,%s,{reg},source_id,nnid,
              street_key,number_key,suffix_key,status FROM {table}""",(cls,inv)).rowcount
            expected=a_counts[inv]["records"] if cls=="A" else s["counts"][inv]["rows"]
            require(n==expected,f"{cls}/{inv}: alias row count mismatch")
    conn.execute("CREATE UNIQUE INDEX ON as_members(inventory,region,source_id)")
    require(not conn.execute("""SELECT 1 FROM as_members m LEFT JOIN as_district d USING(nnid)
        WHERE d.nnid IS NULL OR d.quality_class<>m.quality_class OR m.suffix_key IS NULL
          OR m.status NOT IN ('unique','unique_spatial_no_source_ags') LIMIT 1""").fetchone(),
            "Invalid class or address assignment")
    # Identical extract copies were verified in the materialization audits.
    # An identity cannot occur in both classes or disagree on assignment/keys.
    conflicts=conn.execute("""SELECT count(*) AS n FROM (
      SELECT source_id FROM as_members WHERE inventory='osm' GROUP BY source_id
      HAVING count(DISTINCT (quality_class,nnid,street_key,number_key,suffix_key,status))>1
      ) c""").fetchone()["n"]
    require(conflicts==0,f"Conflicting OSM identities across A/S: {conflicts}")
    conn.execute("""CREATE TEMP TABLE as_units ON COMMIT DROP AS
      SELECT row_number() OVER () AS id,u.*,d.ags,d.ars FROM (
        SELECT * FROM as_members WHERE inventory='land'
        UNION ALL (SELECT DISTINCT ON(source_id) * FROM as_members WHERE inventory='osm'
                   ORDER BY source_id,region)
      ) u JOIN as_district d USING(nnid)""")
    conn.execute("CREATE UNIQUE INDEX ON as_units(id)")
    summary=rows(conn,"""SELECT quality_class,inventory,count(*) AS units,
      count(*) FILTER(WHERE coalesce(street_key,'')<>'' AND coalesce(number_key,'')<>'') AS searchable_raw
      FROM as_units GROUP BY 1,2 ORDER BY 1,2""")
    expected={("A","land"):old["coverage"]["land"]["unique_assignments"],
             ("A","osm"):old["coverage"]["osm"]["identity_accounting"]["unique_accepted_identities"],
             ("S","land"):s["counts"]["land"]["units"],("S","osm"):s["counts"]["osm"]["units"]}
    require({(r["quality_class"],r["inventory"]):r["units"] for r in summary}==expected,
            "A/S identity counts differ from materialization audit")
    for r in summary:
        if r["quality_class"]=="S":
            require(r["searchable_raw"]==s["counts"][r["inventory"]]["searchable_raw"],
                    "S raw key count mismatch")
    conn.execute("""CREATE TEMP TABLE as_search ON COMMIT DROP AS SELECT * FROM as_units
      WHERE coalesce(street_key,'')<>'' AND coalesce(number_key,'')<>''""")
    conn.execute("CREATE UNIQUE INDEX ON as_search(id)")
    conn.execute("ANALYZE as_search")
    return summary


def audit_scoped(conn):
    print("Exakte Schlüssel innerhalb der Gemeinde gruppieren",flush=True)
    conn.execute("""CREATE TEMP TABLE as_scoped ON COMMIT DROP AS
      SELECT ags,ars,street_key,number_key,suffix_key,count(*) AS members,
        count(*) FILTER(WHERE inventory='land') AS land_n,
        count(*) FILTER(WHERE inventory='osm') AS osm_n,
        min(id) FILTER(WHERE inventory='land') AS land_id,
        min(id) FILTER(WHERE inventory='osm') AS osm_id,
        count(DISTINCT nnid) AS districts,
        bool_or(quality_class='A') AS has_a,bool_or(quality_class='S') AS has_s
      FROM as_search GROUP BY 1,2,3,4,5""")
    summary=rows(conn,"""SELECT CASE
        WHEN members=1 THEN 'single_identity'
        WHEN land_n=1 AND osm_n=1 THEN 'cross_inventory_one_to_one'
        WHEN land_n>0 AND osm_n>0 THEN 'cross_inventory_multiple'
        ELSE 'within_inventory_multiple' END AS status,
        has_a,has_s,count(*) AS keys,sum(members)::bigint AS memberships,
        count(*) FILTER(WHERE districts>1) AS multi_district_keys
      FROM as_scoped GROUP BY 1,2,3 ORDER BY 1,2,3""")
    require(sum(r["memberships"] for r in summary)==conn.execute(
        "SELECT count(*) AS n FROM as_search").fetchone()["n"],"Scoped key accounting mismatch")
    # One-to-one only: avoid quadratic comparisons and arbitrary nearest-neighbour choices.
    print("1:1-Dublettenkandidaten räumlich prüfen",flush=True)
    conn.execute("""CREATE TEMP TABLE as_pairs_geom ON COMMIT DROP AS
      SELECT k.land_id,k.osm_id,l.quality_class AS land_class,o.quality_class AS osm_class,
        l.nnid=o.nnid AS same_district,
        a.geom AS land_geom,b.geom AS osm_geom,a.plz AS land_source_plz,b.plz AS osm_source_plz,
        CASE WHEN l.nnid=o.nnid THEN ST_Distance(a.geom::geography,b.geom::geography) END AS distance_m
      FROM as_scoped k JOIN as_search l ON l.id=k.land_id AND l.inventory='land'
      JOIN as_search o ON o.id=k.osm_id AND o.inventory='osm'
      JOIN behoerden.adressen_de a ON a.bundesland=l.region AND a.source_id=l.source_id
      JOIN behoerden.adressen_osm b ON b.quellregion=o.region AND b.source_id=o.source_id
      WHERE k.land_n=1 AND k.osm_n=1""")
    require(conn.execute("SELECT count(*) AS n FROM as_pairs_geom").fetchone()["n"]==
            sum(r["keys"] for r in summary if r["status"]=="cross_inventory_one_to_one"),
            "Missing source address geometry in pair audit")
    # Source postcode wins, only absent source postcode may use a unique OSM polygon.
    # Restrict potentially expensive point-in-polygon lookups to near, same-district pairs.
    print("PLZ-Evidenz für nahe 1:1-Paare prüfen",flush=True)
    conn.execute("""CREATE TEMP TABLE as_pairs_postal ON COMMIT DROP AS
      SELECT p.land_id,p.osm_id,p.land_class,p.osm_class,p.distance_m,
        CASE WHEN p.land_source_plz ~ '^[0-9]{5}$' THEN p.land_source_plz
             WHEN coalesce(p.land_source_plz,'')='' AND lp.n=1 THEN lp.plz END AS land_plz,
        CASE WHEN p.osm_source_plz ~ '^[0-9]{5}$' THEN p.osm_source_plz
             WHEN coalesce(p.osm_source_plz,'')='' AND op.n=1 THEN op.plz END AS osm_plz
      FROM (SELECT * FROM as_pairs_geom WHERE same_district AND distance_m<=%s OFFSET 0) p
      LEFT JOIN LATERAL (SELECT count(*) AS n,min(z.plz) AS plz
          FROM behoerden.plz_gebiete_osm z WHERE coalesce(p.land_source_plz,'')=''
          AND z.geom && p.land_geom AND ST_Covers(z.geom,p.land_geom)) lp ON true
      LEFT JOIN LATERAL (SELECT count(*) AS n,min(z.plz) AS plz
          FROM behoerden.plz_gebiete_osm z WHERE coalesce(p.osm_source_plz,'')=''
          AND z.geom && p.osm_geom AND ST_Covers(z.geom,p.osm_geom)) op ON true""",(LIMIT_M,))
    conn.execute("CREATE UNIQUE INDEX ON as_pairs_postal(land_id)")
    conn.execute("""CREATE TEMP TABLE as_pairs ON COMMIT DROP AS
      SELECT g.land_id,g.osm_id,g.land_class,g.osm_class,g.distance_m,
      CASE WHEN NOT g.same_district THEN 'district_conflict'
        WHEN g.distance_m IS NULL OR g.distance_m>%s THEN 'distance_over_limit'
        WHEN p.land_plz IS NULL OR p.osm_plz IS NULL THEN 'postal_unresolved'
        WHEN p.land_plz<>p.osm_plz THEN 'postal_conflict'
        ELSE 'one_to_one_duplicate_candidate' END AS status
      FROM as_pairs_geom g LEFT JOIN as_pairs_postal p USING(land_id,osm_id)""",(LIMIT_M,))
    conn.execute("CREATE UNIQUE INDEX ON as_pairs(land_id)")
    conn.execute("CREATE UNIQUE INDEX ON as_pairs(osm_id)")
    results=rows(conn,"""SELECT land_class,osm_class,status,count(*) AS pairs
       FROM as_pairs GROUP BY 1,2,3 ORDER BY 1,2,3""")
    require(sum(r["pairs"] for r in results)==sum(r["keys"] for r in summary
            if r["status"]=="cross_inventory_one_to_one"),"Pair accounting mismatch")
    return summary,results


def audit_text(conn):
    print("Bundesweite exakte Ortsteil-Suchschlüssel gruppieren",flush=True)
    # Both members of a verified pair have the same NNID and exact key.
    # Thus they share every district alias; subtract only its OSM member.
    conn.execute("""CREATE TEMP TABLE as_text ON COMMIT DROP AS
      SELECT n.alias_key,u.street_key,u.number_key,u.suffix_key,count(*) AS members,
        count(*) FILTER(WHERE p.osm_id IS NOT NULL) AS paired_osm_members,
        bool_or(u.quality_class='A') AS has_a,bool_or(u.quality_class='S') AS has_s,
        count(DISTINCT u.nnid) AS districts,count(DISTINCT u.ags) AS municipalities
      FROM as_search u JOIN as_names n USING(nnid)
      LEFT JOIN as_pairs p ON p.osm_id=u.id AND p.status='one_to_one_duplicate_candidate'
      GROUP BY 1,2,3,4""")
    require(not conn.execute("""SELECT 1 FROM as_text WHERE paired_osm_members>members/2 LIMIT 1""").fetchone(),
            "Invalid pair accounting in alias key")
    result=rows(conn,"""SELECT CASE WHEN members=1 THEN 'unique_identity'
      WHEN members-paired_osm_members=1 THEN 'unique_after_candidate_grouping'
      ELSE 'multiple_remaining' END AS status,has_a,has_s,count(*) AS keys,
      sum(members)::bigint AS memberships,sum(members-paired_osm_members)::bigint AS remaining_memberships,
      count(*) FILTER(WHERE districts>1) AS multi_district_keys,
      count(*) FILTER(WHERE municipalities>1) AS multi_municipality_keys
      FROM as_text GROUP BY 1,2,3 ORDER BY 1,2,3""")
    # A query without address variants or PLZ; no claim about the full live geocoder.
    expect=conn.execute("""WITH u AS (SELECT nnid,count(*) AS n FROM as_search GROUP BY nnid),
        a AS (SELECT nnid,count(*) AS n FROM as_names GROUP BY nnid)
      SELECT coalesce(sum(u.n*a.n),0)::bigint AS n FROM u JOIN a USING(nnid)""").fetchone()["n"]
    require(sum(r["memberships"] for r in result)==expect,"Text alias membership accounting mismatch")
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-A",type=int,required=True,dest="expected_a")
    parser.add_argument("--expected-S",type=int,required=True,dest="expected_s")
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--dsn")
    a=parser.parse_args()
    a.output_dir.mkdir(parents=True,exist_ok=False)
    from behoerden_resolver.db import connect
    conn=connect(a.dsn)
    try:
        # Temporary writes only, rolled back even on success.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        refid,old,land_sources,osm_sources=load_reference(conn,a.expected_a)
        s=get_s(conn,refid,a.expected_s,land_sources,osm_sources)
        postal=conn.execute("SELECT metadata FROM behoerden.plz_gebiete_osm_import WHERE singleton").fetchone()
        require(postal and postal["metadata"]["complete"] and postal["metadata"]["license"]=="ODbL-1.0",
                "Complete postal reference required")
        mode,a_counts=prepare_a(conn,old,refid)
        units=prepare_members(conn,old,s,mode,a_counts)
        scoped,pairs=audit_scoped(conn)
        by_state=rows(conn,"""SELECT left(u.ags,2) AS state,p.land_class,p.osm_class,p.status,count(*) AS pairs
          FROM as_pairs p JOIN as_search u ON u.id=p.land_id GROUP BY 1,2,3,4 ORDER BY 1,2,3,4""")
        require(sum(r["pairs"] for r in by_state)==sum(r["pairs"] for r in pairs),
                "State pair accounting mismatch")
        keys=audit_text(conn)
        totals=dict(
            source_units=sum(r["units"] for r in units),
            searchable_raw_units=sum(r["searchable_raw"] for r in units),
            scoped_keys=sum(r["keys"] for r in scoped),
            cross_inventory_duplicate_candidates=sum(r["pairs"] for r in pairs
                if r["status"]=="one_to_one_duplicate_candidate"),
            text_keys=sum(r["keys"] for r in keys),
            text_unique_identity_keys=sum(r["keys"] for r in keys if r["status"]=="unique_identity"),
            text_unique_after_candidate_grouping_keys=sum(r["keys"] for r in keys
                if r["status"]=="unique_after_candidate_grouping"),
            text_multiple_remaining_keys=sum(r["keys"] for r in keys if r["status"]=="multiple_remaining"))
        report=dict(status="audited",generated_at=datetime.now(timezone.utc).isoformat(),
            class_a_reference_id=refid,class_s_reference_id=s["reference_id"],class_a_alias_mode=mode,
            vg25_run_id=old["vg25_run_id"],land_sources=land_sources,osm_sources=osm_sources,
            plz_reference={k:postal["metadata"].get(k) for k in ("sha256","version","license")},
            threshold_m=LIMIT_M,totals=totals,counts=units,scoped_keys=scoped,pair_results=pairs,
            pair_results_by_state=by_state,text_keys=keys,
            source_tables_unchanged=True,search_integration=False,
            notes=["Only exact stored lower/btrim district search aliases and raw street/number/suffix keys.",
                   "Only validated A/S assignments, not the full baseline address inventory.",
                   "OSM identical extract copies collapsed by identity; land rows retained independently.",
                   "Only one-to-one scoped cross-inventory pairs, same NNID, distance <=10m, same resolved PLZ.",
                   "No fuzzy names, related-place rules, postal-qualified text keys or runtime parse simulation.",
                   "Pairs are conservative presentation candidates, not proof of building or postal identity.",
                   "Text key ambiguity is measured without postal filter; unique after hypothetical grouping only.",
                   "No original data changed, no actual grouping, no service restart."])
    finally:
        conn.rollback()
        conn.close()
    write_json(a.output_dir/"quality-district-duplicates.json",report)
    for key in ("totals","counts","scoped_keys","pair_results","text_keys"):
        print(key+": "+json.dumps(report[key],ensure_ascii=False),flush=True)
    print("Bericht:",a.output_dir/"quality-district-duplicates.json",flush=True)


if __name__=="__main__":
    main()
