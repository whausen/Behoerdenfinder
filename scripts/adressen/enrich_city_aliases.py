#!/usr/bin/env python3
"""Build a separate, source-versioned reference for administrative town-name suffixes."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

# Only titles observed and reviewed in the nationwide comma-name audit.
TITLES = frozenset("""
Stadt|Landeshauptstadt|Hansestadt|Flecken|Münchhausenstadt|Berg- und Universitätsstadt|
Klosterflecken|Inselgemeinde|Nordseebad|Klostergemeinde|Ostseebad|Fischerdorf|
Schliemanngemeinde|Warbelstadt|Ostseeheilbad|Universitäts- und Hansestadt|
Barlachstadt|Seebad|Seegemeinde|Recknitzstadt|Inselstadt|Vier-Tore-Stadt|
Schliemannstadt|Peenestadt|Residenzstadt|Klosterstadt|Bernsteinstadt|
Hanse- und Universitätsstadt|Blumenstadt|Bergringstadt|Windmühlenstadt|
Solestadt|Goethestadt|Lutherstadt|Welterbestadt|Salzstadt|Kurort|Reuterstadt
""".replace("\n", "").split("|"))


def classify(row):
    """Never infer postal locality; retain all source names not proven to be titles."""
    parts = [p.strip() for p in row["quellname"].split(",")]
    if (len(parts) < 2 or not parts[0] or parts[0] != row["vg25_name"]
            or not row["ags"] or row["ags"][:2] != row["bundesland"]
            or not all(p in TITLES for p in parts[1:])):
        return None
    return parts[0]


NAMES_SQL = """
WITH names AS (
    SELECT bundesland, ags, ort, count(*) AS adressen
    FROM behoerden.adressen_de WHERE ort LIKE '%,%'
    GROUP BY bundesland, ags, ort
)
SELECT n.bundesland,n.ags,n.ort AS quellname,n.adressen,
       b.properties->>'gen' AS vg25_name,b.properties->>'bez' AS gemeindetyp
FROM names n LEFT JOIN behoerden.boundaries b
  ON b.source_id='vg25_gem' AND b.properties->>'ags'=n.ags
ORDER BY n.bundesland,n.ort,n.ags
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS behoerden.adressen_de_city_alias (
    bundesland text NOT NULL, ags text NOT NULL, source_ort text NOT NULL,
    lookup_ort text NOT NULL, address_count bigint NOT NULL CHECK(address_count>0),
    source_sha256 text NOT NULL, source_imported_at text NOT NULL,
    vg25_run_id text NOT NULL,
    PRIMARY KEY(bundesland,ags,source_ort)
)
"""
VIEW = """
CREATE OR REPLACE VIEW behoerden.adressen_de_city_alias_current AS
SELECT a.* FROM behoerden.adressen_de_city_alias a
JOIN behoerden.adressen_de_import i ON i.bundesland=a.bundesland
WHERE i.metadata->>'sha256'=a.source_sha256
 AND i.metadata->>'imported_at'=a.source_imported_at
 AND a.vg25_run_id=(SELECT run_id::text FROM behoerden.import_runs
    WHERE source_id='vg25_gem' ORDER BY run_id DESC LIMIT 1)
"""


def build(conn, apply=False, expected_aliases=None, expected_addresses=None):
    if apply:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL lock_timeout='10s'")
        conn.execute("""LOCK TABLE behoerden.adressen_de, behoerden.adressen_de_import,
                     behoerden.boundaries, behoerden.import_runs IN SHARE MODE""")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_de_city_alias'))")
    else:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    ref = conn.execute("""SELECT count(*) AS n,count(DISTINCT properties->>'ags') AS unique_ags,
        count(DISTINCT run_id) AS runs,min(run_id::text) AS run_id
        FROM behoerden.boundaries WHERE source_id='vg25_gem'""").fetchone()
    run = conn.execute("""SELECT run_id::text AS run_id FROM behoerden.import_runs
        WHERE source_id='vg25_gem' ORDER BY run_id DESC LIMIT 1""").fetchone()
    if not ref["n"] or ref["n"] != ref["unique_ags"] or ref["runs"] != 1 or not run or run["run_id"] != ref["run_id"]:
        raise ValueError("VG25 reference is not unique/current")
    snapshots = {r["bundesland"]: dict(r) for r in conn.execute("""
        SELECT bundesland,metadata->>'sha256' AS sha256,metadata->>'imported_at' AS imported_at
        FROM behoerden.adressen_de_import
    """)}
    if len(snapshots)!=16 or any(not s["sha256"] or not s["imported_at"] for s in snapshots.values()):
        raise ValueError("Incomplete source snapshots")
    rows = [dict(r) for r in conn.execute(NAMES_SQL)]
    aliases, excluded = [], []
    for row in rows:
        name = classify(row)
        if name is None:
            excluded.append(row)
        else:
            aliases.append(dict(row,lookup_ort=name))
    total = sum(r["adressen"] for r in aliases)
    if expected_aliases is not None and len(aliases)!=expected_aliases:
        raise ValueError(f"Expected {expected_aliases} aliases, got {len(aliases)}")
    if expected_addresses is not None and total!=expected_addresses:
        raise ValueError(f"Expected {expected_addresses} addresses, got {total}")
    if apply:
        if expected_aliases is None or expected_addresses is None or not aliases:
            raise ValueError("Apply requires both expected counts and nonempty candidates")
        conn.execute(SCHEMA)
        conn.execute("DELETE FROM behoerden.adressen_de_city_alias")
        for a in aliases:
            s=snapshots[a["bundesland"]]
            conn.execute("""INSERT INTO behoerden.adressen_de_city_alias
                (bundesland,ags,source_ort,lookup_ort,address_count,source_sha256,source_imported_at,vg25_run_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (a["bundesland"],a["ags"],a["quellname"],a["lookup_ort"],a["adressen"],
                 s["sha256"],s["imported_at"],run["run_id"]))
        conn.execute("CREATE INDEX IF NOT EXISTS adressen_de_city_alias_lookup_idx ON behoerden.adressen_de_city_alias (lower(btrim(lookup_ort)))")
        conn.execute(VIEW)
        check=conn.execute("""SELECT count(*) AS aliases,coalesce(sum(address_count),0) AS addresses
            FROM behoerden.adressen_de_city_alias_current""").fetchone()
        if check["aliases"]!=len(aliases) or check["addresses"]!=total:
            raise ValueError("Current view validation failed")
    return dict(generated_at=datetime.now(timezone.utc).isoformat(),vg25_run_id=run["run_id"],
                source_snapshots=snapshots,examined=len(rows),aliases=len(aliases),
                addresses=total,excluded=excluded,accepted=aliases,
                applied=apply,source_table_unchanged=True,search_integration=False,
                method="vg25_verified_administrative_suffix_alias",
                postal_authoritative=False,
                table="behoerden.adressen_de_city_alias",view="behoerden.adressen_de_city_alias_current")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--expected-aliases",type=int)
    parser.add_argument("--expected-addresses",type=int)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        report=build(conn,args.apply,args.expected_aliases,args.expected_addresses)
    part=args.output.with_suffix(args.output.suffix+".part")
    part.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    part.replace(args.output)
    print(json.dumps({k:v for k,v in report.items() if k not in ("accepted","source_snapshots")},ensure_ascii=False,indent=2))
    print("Bericht:",args.output)


if __name__=="__main__":
    main()
