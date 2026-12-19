#!/usr/bin/env python3
"""Import the validated ODbL PLZ reference separately; never change address rows."""
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ASSET = "odbl_plz_gebiete_voll.geojson"
REPO = "https://github.com/daimpad/PLZ"
LICENSE = "ODbL-1.0"
ATTRIBUTION = "© OpenStreetMap-Mitwirkende, ODbL 1.0, https://www.openstreetmap.org/copyright"

def load_source(path, release_path, expected):
    release = json.loads(release_path.read_text(encoding="utf-8"))
    tag = release["tag_name"]
    if not re.fullmatch(r"daten-\d{4}-\d{2}-\d{2}", tag):
        raise ValueError("Unexpected release tag")
    assets = [a for a in release["assets"] if a["name"] == ASSET]
    if len(assets) != 1:
        raise ValueError("Expected one full geometry asset")
    asset = assets[0]
    url = f"{REPO}/releases/download/{tag}/{ASSET}"
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if (asset.get("digest") != "sha256:" + digest
            or asset.get("size") != path.stat().st_size
            or asset.get("browser_download_url") != url):
        raise ValueError("Release asset identity, size or SHA256 mismatch")
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if data["type"] != "FeatureCollection" or "crs" in data:
        raise ValueError("Expected RFC 7946 GeoJSON FeatureCollection")
    features = data["features"]
    if expected <= 0 or len(features) != expected:
        raise ValueError("Feature count differs from expected")
    seen = set()
    for feature in features:
        p = feature["properties"]
        g = feature["geometry"]
        plz = p["plz"]
        if (feature["type"] != "Feature" or not isinstance(plz, str)
                or not re.fullmatch(r"[0-9]{5}", plz) or plz in seen):
            raise ValueError("Invalid or duplicate PLZ: " + repr(plz))
        if (g["type"] != "MultiPolygon" or not g["coordinates"]
                or type(p["osm_relation_id"]) is not int or p["osm_relation_id"] <= 0):
            raise ValueError("Invalid geometry or OSM relation: " + plz)
        seen.add(plz)
    return features, dict(
        source=REPO, url=url, version=tag, snapshot=tag[6:],
        published_at=release["published_at"], sha256=digest, bytes=asset["size"],
        license=LICENSE, license_url="https://opendatacommons.org/licenses/odbl/1-0/",
        attribution=ATTRIBUTION, crs=4326, format="GeoJSON", file=str(path),
        expected=expected, authoritative=False, scope="OSM delivery postal areas; may include Austrian areas",
        imported_at=datetime.now(timezone.utc).isoformat())

def import_reference(features, meta, dsn=None):
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    with connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.plz_gebiete_osm'))")
        conn.execute("""CREATE TEMP TABLE plz_stage (
            plz text PRIMARY KEY, ort text, osm_relation_id bigint NOT NULL,
            properties jsonb NOT NULL, geojson text NOT NULL) ON COMMIT DROP""")
        print("PLZ-Referenz temporär laden", flush=True)
        with conn.cursor().copy("COPY plz_stage FROM STDIN") as copy:
            for feature in features:
                p = feature["properties"]
                copy.write_row((p["plz"], p.get("ort"), p["osm_relation_id"],
                                Jsonb(p), json.dumps(feature["geometry"], separators=(",", ":"))))
        conn.execute("""CREATE TEMP TABLE plz_checked ON COMMIT DROP AS
            SELECT plz, ort, osm_relation_id, properties,
                   ST_SetSRID(ST_GeomFromGeoJSON(geojson),4326)::geometry(MultiPolygon,4326) AS geom
            FROM plz_stage""")
        stats = dict(conn.execute("""SELECT count(*) AS features,
            count(DISTINCT plz) AS unique_plz,
            count(*) FILTER (WHERE geom IS NULL OR ST_IsEmpty(geom)
                OR NOT ST_IsValid(geom) OR ST_NDims(geom) <> 2
                OR NOT ST_CoveredBy(ST_Envelope(geom),
                   ST_MakeEnvelope(5,47,16,56,4326))) AS invalid_geometry
            FROM plz_checked""").fetchone())
        if stats != dict(features=meta["expected"], unique_plz=meta["expected"], invalid_geometry=0):
            raise ValueError("PostGIS validation failed: " + str(stats))
        print("PostGIS-Prüfung:", stats, flush=True)
        conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.plz_gebiete_osm (
            plz text PRIMARY KEY CHECK (plz ~ '^[0-9]{5}$'),
            ort text, osm_relation_id bigint NOT NULL, properties jsonb NOT NULL,
            geom geometry(MultiPolygon,4326) NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.plz_gebiete_osm_import (
            singleton boolean PRIMARY KEY CHECK (singleton), metadata jsonb NOT NULL)""")
        conn.execute("DELETE FROM behoerden.plz_gebiete_osm")
        result = conn.execute("""INSERT INTO behoerden.plz_gebiete_osm
            (plz,ort,osm_relation_id,properties,geom)
            SELECT plz,ort,osm_relation_id,properties,geom FROM plz_checked""")
        if result.rowcount != meta["expected"]:
            raise ValueError("Inserted count mismatch")
        conn.execute("""CREATE INDEX IF NOT EXISTS plz_gebiete_osm_geom_idx
            ON behoerden.plz_gebiete_osm USING gist(geom)""")
        conn.execute("ANALYZE behoerden.plz_gebiete_osm")
        report = dict(meta, counts=stats, complete=True, source_addresses_unchanged=True,
                      table="behoerden.plz_gebiete_osm")
        conn.execute("""INSERT INTO behoerden.plz_gebiete_osm_import VALUES (true,%s)
            ON CONFLICT(singleton) DO UPDATE SET metadata=excluded.metadata""", (Jsonb(report),))
    return report

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--expected", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dsn")
    parser.add_argument("--apply", action="store_true", required=True)
    args = parser.parse_args()
    features, metadata = load_source(args.file, args.release, args.expected)
    report = import_reference(features, metadata, args.dsn)
    tmp = args.output.with_suffix(args.output.suffix + ".part")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(args.output)
    print(json.dumps(report, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()
