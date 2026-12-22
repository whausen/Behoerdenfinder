#!/usr/bin/env python3
"""Nationwide comparison, unique OSM IDs assigned to VG25 states; temporary tables only."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

STATES = {"01":"sh","02":"hh","03":"ni","04":"hb","05":"nw","06":"he","07":"rp","08":"bw",
          "09":"by","10":"sl","11":"be","12":"bb","13":"mv","14":"sn","15":"st","16":"th"}

COMPARE = """
WITH classified AS (
    SELECT o.source_id, lower(btrim(o.ort)) AS city_key,
           lower(btrim(o.strasse)) AS street_key, o.hausnummer,
           lower(btrim(coalesce(o.hausnummerzusatz, ''))) AS suffix_key,
           CASE
             WHEN o.ort IS NULL OR o.strasse IS NULL OR o.hausnummer IS NULL
               THEN 'incomplete'
             WHEN e.n > 0 AND e.nearby THEN 'exact_key_within_100m'
             WHEN e.n > 0 THEN 'exact_key_only_beyond_100m'
             WHEN EXISTS (
               SELECT 1 FROM audit_official a
               WHERE a.bundesland = %(state)s
                 AND ST_DWithin(a.geom, o.geom, 0.002)
                 AND ST_DWithin(a.geom::geography, o.geom::geography, 100)
                 AND lower(btrim(a.hausnummer)) = lower(btrim(o.hausnummer))
                 AND lower(btrim(coalesce(a.hausnummerzusatz,''))) =
                     lower(btrim(coalesce(o.hausnummerzusatz,'')))
                 AND regexp_replace(replace(lower(btrim(a.strasse)), 'ß', 'ss'),
                                    '[^[:alnum:]]', '', 'g') =
                     regexp_replace(replace(lower(btrim(o.strasse)), 'ß', 'ss'),
                                    '[^[:alnum:]]', '', 'g')
             ) THEN 'nearby_street_number_variant'
             ELSE 'potential_addition'
           END AS classification,
           e.n AS exact_candidates
    FROM audit_osm_points o
    LEFT JOIN LATERAL (
        SELECT count(*) AS n,
               bool_or(ST_DWithin(a.geom::geography, o.geom::geography, 100)) AS nearby
        FROM audit_official a
        WHERE a.bundesland = %(state)s
          AND a.ort IS NOT NULL AND a.strasse IS NOT NULL AND a.hausnummer IS NOT NULL
          AND lower(btrim(a.ort)) = lower(btrim(o.ort))
          AND lower(btrim(a.strasse)) = lower(btrim(o.strasse))
          AND lower(btrim(a.hausnummer)) = lower(btrim(o.hausnummer))
          AND lower(btrim(coalesce(a.hausnummerzusatz,''))) =
              lower(btrim(coalesce(o.hausnummerzusatz,'')))
    ) e ON o.ort IS NOT NULL AND o.strasse IS NOT NULL AND o.hausnummer IS NOT NULL
    WHERE o.bundesland = %(state)s
)
SELECT classification, count(*) AS osm_objects,
       count(*) FILTER (WHERE exact_candidates > 1) AS multiple_exact_candidates,
       count(DISTINCT (city_key,street_key,hausnummer,suffix_key))
          FILTER (WHERE classification <> 'incomplete') AS distinct_text_keys
FROM classified
GROUP BY classification ORDER BY classification
"""

def one(conn,sql,params=None):
    return dict(conn.execute(sql,params).fetchone())

def audit(dsn=None):
    from behoerden_resolver.db import connect
    conn=connect(dsn)
    try:
        # Temporary staging only; explicit rollback on success and failure.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        osm={r["quellregion"]:r["metadata"] for r in conn.execute(
            "SELECT quellregion,metadata FROM behoerden.adressen_osm_import")}
        official={r["bundesland"]:r["metadata"] for r in conn.execute(
            "SELECT bundesland,metadata FROM behoerden.adressen_de_import")}
        if set(osm)!=set(STATES.values()) or set(official)!=set(STATES):
            raise ValueError("Both inventories must contain all 16 source regions/states")
        actual={r["quellregion"]:r["n"] for r in conn.execute(
            "SELECT quellregion,count(*) AS n FROM behoerden.adressen_osm GROUP BY quellregion")}
        if actual!={k:v["db_rows"] for k,v in osm.items()}:
            raise ValueError("OSM database counts differ from import manifests")
        print("OSM-Identitäten in überlappenden Extrakten prüfen",flush=True)
        conn.execute("""CREATE TEMP TABLE audit_duplicate_ids ON COMMIT DROP AS
            SELECT source_id,count(*) AS n FROM behoerden.adressen_osm
            GROUP BY source_id HAVING count(*)>1""")
        conn.execute("CREATE UNIQUE INDEX ON audit_duplicate_ids(source_id)")
        conn.execute("ANALYZE audit_duplicate_ids")
        conn.execute("""CREATE TEMP TABLE audit_overlap ON COMMIT DROP AS
            SELECT o.source_id,count(*) AS copies,
                (array_agg(o.quellregion ORDER BY o.datenstand DESC,o.quellregion DESC))[1] AS preferred,
                count(DISTINCT ROW(o.ort,o.strasse,o.addr_place,o.hausnummer_raw,o.hausnummer,
                  o.hausnummerzusatz,o.plz,o.geometriemethode,o.addr_tags,ST_AsEWKB(o.geom)))>1 AS conflict
            FROM audit_duplicate_ids d JOIN behoerden.adressen_osm o USING(source_id)
            GROUP BY o.source_id""")
        conn.execute("CREATE UNIQUE INDEX ON audit_overlap(source_id)")
        conn.execute("ANALYZE audit_overlap")
        overlaps=one(conn,"""SELECT count(*) AS repeated_ids,
             count(*) FILTER(WHERE conflict) AS conflicting_ids,
             coalesce(sum(copies-1),0)::bigint AS extra_copies,
             coalesce(sum(copies) FILTER(WHERE conflict),0)::bigint AS conflicting_rows
             FROM audit_overlap""")
        print("Überlappungen:",json.dumps(overlaps),flush=True)
        print("VG25-Gemeindegeometrien vorbereiten",flush=True)
        ref=one(conn,"""SELECT count(*) AS objects,count(DISTINCT left(properties->>'ags',2)) AS states,
                 count(*) FILTER(WHERE properties->>'ags' IS NULL OR properties->>'ags' !~ '^[0-9]{8}$'
                   OR geom IS NULL OR ST_IsEmpty(geom) OR NOT ST_IsValid(geom)
                   OR ST_SRID(geom)<>4326) AS invalid
                 FROM behoerden.boundaries WHERE source_id='vg25_gem'""")
        if ref["states"]!=16 or ref["invalid"]:
            raise ValueError("VG25 reference incomplete or invalid: "+str(ref))
        conn.execute("""CREATE TEMP TABLE audit_state_parts ON COMMIT DROP AS
            SELECT left(properties->>'ags',2) AS staat,ST_Subdivide(geom,256) AS geom
            FROM behoerden.boundaries WHERE source_id='vg25_gem'""")
        conn.execute("CREATE INDEX ON audit_state_parts USING gist(geom)")
        conn.execute("ANALYZE audit_state_parts")
        print("Eindeutige OSM-Objekte räumlich den Bundesländern zuordnen",flush=True)
        conn.execute("""CREATE TEMP TABLE audit_osm_points ON COMMIT DROP AS
            SELECT o.source_id,o.ort,o.strasse,o.hausnummer,o.hausnummerzusatz,o.geom,
                CASE WHEN hit.n=1 THEN hit.staat END AS bundesland,hit.n AS state_matches
            FROM behoerden.adressen_osm o LEFT JOIN audit_overlap d USING(source_id)
            CROSS JOIN LATERAL (
                SELECT count(DISTINCT p.staat) AS n,min(p.staat) AS staat
                FROM audit_state_parts p WHERE p.geom && o.geom AND ST_Covers(p.geom,o.geom)
            ) hit
            WHERE d.source_id IS NULL OR (NOT d.conflict AND o.quellregion=d.preferred)""")
        conn.execute("CREATE INDEX ON audit_osm_points(bundesland)")
        conn.execute("ANALYZE audit_osm_points")
        assignment=one(conn,"""SELECT count(*) AS canonical_objects,
            count(*) FILTER(WHERE state_matches=0) AS no_state,
            count(*) FILTER(WHERE state_matches>1) AS ambiguous_state
            FROM audit_osm_points""")
        raw=sum(actual.values())
        if assignment["canonical_objects"] != raw-overlaps["extra_copies"]-overlaps["conflicting_ids"]:
            raise ValueError("Identity accounting mismatch")
        print("Räumliche Zuordnung:",json.dumps(assignment),flush=True)
        result={"generated_at":datetime.now(timezone.utc).isoformat(),"raw_osm_rows":raw,
                "overlap":overlaps,"assignment":assignment,"vg25_reference":ref,
                "osm_sources":{k:{"snapshot":v["snapshot"],"sha256":v["source_pbf_sha256"],
                                  "rows":actual[k]} for k,v in osm.items()},
                "states":[],"distance_threshold_m":100,
                "notes":["Identical OSM IDs counted once; conflicting copies excluded, distinct IDs not merged.",
                         "State assigned by VG25 point coverage, not extract region.",
                         "Existing source names used, except Hessen uses effective official name reference.",
                         "PLZ not used in comparison. Text key and 100 m proximity are diagnostic only.",
                         "Potential additions are not verified new addresses. No permanent merged dataset."]}
        for state,region in STATES.items():
            print("Vergleiche",region,state,flush=True)
            if state=="06":
                conn.execute("""CREATE TEMP TABLE audit_official ON COMMIT DROP AS
                    SELECT bundesland,ort_effective AS ort,strasse_effective AS strasse,
                           hausnummer,hausnummerzusatz,geom
                    FROM behoerden.adressen_de_search_effective WHERE bundesland=%s""",(state,))
            else:
                conn.execute("""CREATE TEMP TABLE audit_official ON COMMIT DROP AS
                    SELECT bundesland,ort,strasse,hausnummer,hausnummerzusatz,geom
                    FROM behoerden.adressen_de WHERE bundesland=%s""",(state,))
            conn.execute("""CREATE INDEX ON audit_official
                 (lower(btrim(ort)),lower(btrim(strasse)),lower(btrim(hausnummer)))
                 WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL""")
            conn.execute("CREATE INDEX ON audit_official USING gist(geom)")
            conn.execute("ANALYZE audit_official")
            n=one(conn,"SELECT count(*) AS n FROM audit_official")["n"]
            if n!=official[state]["counts"]["accepted"]:
                raise ValueError("Existing state row count mismatch: "+state)
            rows=[dict(r) for r in conn.execute(COMPARE,dict(state=state))]
            item={"state":state,"code":region,"existing_rows":n,
                  "existing_sha256":official[state]["sha256"],
                  "osm_objects":sum(r["osm_objects"] for r in rows),"classes":rows}
            result["states"].append(item)
            print(json.dumps(item,ensure_ascii=False),flush=True)
            conn.execute("DROP TABLE audit_official")
        if sum(s["osm_objects"] for s in result["states"]) != (
            assignment["canonical_objects"]-assignment["no_state"]-assignment["ambiguous_state"]):
            raise ValueError("State accounting mismatch")
        totals={}
        for s in result["states"]:
            for row in s["classes"]:
                key=row["classification"]
                totals[key]=totals.get(key,0)+row["osm_objects"]
        result["classification_totals"]=totals
        return result
    finally:
        conn.rollback()
        conn.close()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    result=audit(args.dsn)
    part=args.output.with_suffix(args.output.suffix+".part")
    part.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    part.replace(args.output)
    print("Bundesweit:",json.dumps(result["classification_totals"],ensure_ascii=False),flush=True)
    print("Bericht:",args.output,flush=True)

if __name__=="__main__":
    main()
