#!/usr/bin/env python3
"""Audit incomplete OSM addresses and VG25 municipality aliases without changing sources."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from audit_admin import REFERENCE_SQL, VALIDATION_SQL
from audit_addresses_osm_national import STATES, one

INCOMPLETE = "(ort IS NULL OR strasse IS NULL OR hausnummer IS NULL)"

COUNTS_SQL = """
SELECT coalesce(left(ags,2),'unassigned') AS state,
       count(*) AS examined,
       count(*) FILTER (WHERE matches=0) AS no_municipality,
       count(*) FILTER (WHERE matches>1) AS ambiguous_municipality,
       count(*) FILTER (WHERE matches=1) AS unique_municipality,
       count(*) FILTER (WHERE matches=1 AND municipality_name IS NOT NULL) AS named_municipality,
       count(*) FILTER (WHERE ort IS NULL) AS missing_city,
       count(*) FILTER (WHERE strasse IS NULL) AS missing_street,
       count(*) FILTER (WHERE hausnummer IS NULL) AS nonstandard_number,
       count(*) FILTER (WHERE addr_place IS NOT NULL) AS with_addr_place,
       count(*) FILTER (WHERE strasse IS NULL AND addr_place IS NOT NULL
                         AND hausnummer IS NOT NULL) AS place_number_without_street,
       count(*) FILTER (WHERE ort IS NULL AND strasse IS NOT NULL
                         AND hausnummer IS NOT NULL) AS missing_city_only,
       count(*) FILTER (WHERE ort IS NULL AND strasse IS NOT NULL
                         AND hausnummer IS NOT NULL AND matches=1
                         AND municipality_name IS NOT NULL) AS municipality_alias_candidates,
       count(*) FILTER (WHERE ort IS NULL AND strasse IS NOT NULL
                         AND hausnummer IS NOT NULL AND matches=1
                         AND municipality_name IS NOT NULL AND plz IS NOT NULL) AS alias_with_source_plz
FROM locality_candidates
GROUP BY 1 ORDER BY 1
"""


def summarize(rows, identities):
    totals = {}
    for row in rows:
        for key, value in row.items():
            if key != "state":
                totals[key] = totals.get(key, 0) + value
    n = totals.get("examined", 0)
    if n != identities["identities"] - identities["conflicting_ids"]:
        raise ValueError("Incomplete identity accounting mismatch")
    if n != sum(totals.get(k, 0) for k in (
            "no_municipality", "ambiguous_municipality", "unique_municipality")):
        raise ValueError("Municipality accounting mismatch")
    if not (0 <= totals.get("alias_with_source_plz", 0)
            <= totals.get("municipality_alias_candidates", 0)
            <= min(totals.get("missing_city_only", 0), totals.get("named_municipality", 0))
            <= n):
        raise ValueError("Alias candidate accounting mismatch")
    return totals


def audit(dsn=None):
    from behoerden_resolver.db import connect
    conn = connect(dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        metadata = {r["quellregion"]: r["metadata"] for r in conn.execute(
            "SELECT quellregion,metadata FROM behoerden.adressen_osm_import")}
        if set(metadata) != set(STATES.values()):
            raise ValueError("All 16 OSM extract regions must be present")
        print("Unvollständige OSM-Quellzeilen zählen", flush=True)
        raw = [dict(r) for r in conn.execute(f"""
            SELECT quellregion,count(*) AS rows,
                   count(*) FILTER (WHERE {INCOMPLETE}) AS incomplete
            FROM behoerden.adressen_osm GROUP BY quellregion ORDER BY quellregion""")]
        if {r["quellregion"]: r["rows"] for r in raw} != {
                k: v["db_rows"] for k, v in metadata.items()}:
            raise ValueError("OSM database counts differ from manifests")
        print("Alle Kopien unvollständiger OSM-Identitäten abgleichen", flush=True)
        conn.execute(f"""CREATE TEMP TABLE locality_ids ON COMMIT DROP AS
            SELECT DISTINCT source_id FROM behoerden.adressen_osm WHERE {INCOMPLETE}""")
        conn.execute("CREATE UNIQUE INDEX ON locality_ids(source_id)")
        conn.execute("ANALYZE locality_ids")
        # Inspect every copy, including complete copies, before considering aliases.
        conn.execute("""CREATE TEMP TABLE locality_identity ON COMMIT DROP AS
            SELECT o.source_id, count(*) AS copies,
                (array_agg(o.quellregion ORDER BY o.datenstand DESC,o.quellregion DESC))[1] AS preferred,
                count(DISTINCT ROW(o.ort,o.strasse,o.addr_place,o.hausnummer_raw,o.hausnummer,
                  o.hausnummerzusatz,o.plz,o.geometriemethode,o.addr_tags,ST_AsEWKB(o.geom)))>1 AS conflict
            FROM locality_ids d JOIN behoerden.adressen_osm o USING(source_id)
            GROUP BY o.source_id""")
        conn.execute("CREATE UNIQUE INDEX ON locality_identity(source_id)")
        conn.execute("ANALYZE locality_identity")
        identities = one(conn, """SELECT count(*) AS identities,
            count(*) FILTER (WHERE conflict) AS conflicting_ids,
            count(*) FILTER (WHERE copies>1) AS repeated_ids
            FROM locality_identity""")
        print("Identitäten:", json.dumps(identities), flush=True)

        print("VG25-Referenz und Gemeindenamen prüfen", flush=True)
        conn.execute(REFERENCE_SQL)
        ref = one(conn, VALIDATION_SQL)
        states = one(conn, "SELECT count(DISTINCT left(ags,2)) AS n FROM address_admin_ref")["n"]
        if (states != 16 or ref["invalid"] or not ref["objects"]
                or ref["objects"] != ref["unique_ags"]
                or ref["objects"] != ref["unique_ars"]):
            raise ValueError("VG25 reference incomplete or invalid: " + str(ref))
        runs = conn.execute("""SELECT DISTINCT run_id::text AS run_id
            FROM behoerden.boundaries WHERE source_id='vg25_gem'""").fetchall()
        current = conn.execute("""SELECT run_id::text AS run_id FROM behoerden.import_runs
            WHERE source_id='vg25_gem' ORDER BY run_id DESC LIMIT 1""").fetchone()
        if len(runs)!=1 or not current or runs[0]["run_id"]!=current["run_id"]:
            raise ValueError("No single current VG25 reference run")
        conn.execute("""CREATE TEMP TABLE locality_parts ON COMMIT DROP AS
            SELECT ags,ars,nullif(btrim(municipality_name),'') AS municipality_name,
                ST_Subdivide(geom,256) AS geom FROM address_admin_ref""")
        conn.execute("CREATE INDEX ON locality_parts USING gist(geom)")
        conn.execute("ANALYZE locality_parts")

        print("Unvollständige Adressobjekte räumlich Gemeinden zuordnen", flush=True)
        conn.execute("""CREATE TEMP TABLE locality_candidates ON COMMIT DROP AS
            SELECT o.source_id,o.ort,o.strasse,o.addr_place,o.hausnummer,o.plz,
                   hit.n AS matches,
                   CASE WHEN hit.n=1 THEN hit.ags END AS ags,
                   CASE WHEN hit.n=1 THEN hit.ars END AS ars,
                   CASE WHEN hit.n=1 THEN hit.municipality_name END AS municipality_name
            FROM locality_identity d
            JOIN behoerden.adressen_osm o ON o.source_id=d.source_id AND o.quellregion=d.preferred
            CROSS JOIN LATERAL (
                SELECT count(DISTINCT p.ags) AS n,min(p.ags) AS ags,min(p.ars) AS ars,
                    min(p.municipality_name) AS municipality_name
                FROM locality_parts p WHERE p.geom && o.geom AND ST_Covers(p.geom,o.geom)
            ) hit WHERE NOT d.conflict""")
        rows = [dict(r) for r in conn.execute(COUNTS_SQL)]
        totals = summarize(rows, identities)
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), flush=True)
        return dict(generated_at=datetime.now(timezone.utc).isoformat(),
                    source_table_unchanged=True, raw_regions=raw, identities=identities,
                    sources={k: {"snapshot": v["snapshot"], "sha256": v["source_pbf_sha256"],
                                 "imported_at": v["imported_at"]} for k,v in metadata.items()},
                    vg25_reference=ref, vg25_run_id=current["run_id"], states=rows, totals=totals,
                    notes=[
                        "Incomplete means a missing city, street or normalized house number.",
                        "Identical OSM IDs counted once; conflicting copies excluded.",
                        "A unique VG25 municipality is a geographic search alias, not a postal locality.",
                        "Alias candidates have an existing OSM street and normalized house number.",
                        "addr:place is counted separately and never treated as addr:street.",
                        "Alias candidates may duplicate existing addresses; no search behavior changed.",
                        "Only temporary tables are used; no persistent enrichment is written."])
    finally:
        conn.rollback()
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.dsn)
    tmp = args.output.with_suffix(args.output.suffix+".part")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    tmp.replace(args.output)
    print("Bundesweit:", json.dumps(result["totals"], ensure_ascii=False), flush=True)
    print("Bericht:", args.output, flush=True)


if __name__ == "__main__":
    main()
