#!/usr/bin/env python3
"""Independent, transactional ODbL address import from a Geofabrik state PBF."""
import argparse
import hashlib
import json
import math
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import mkdtemp

REGIONS = dict(rp="rheinland-pfalz", by="bayern", sh="schleswig-holstein",
               hh="hamburg", ni="niedersachsen", hb="bremen", nw="nordrhein-westfalen",
               he="hessen", bw="baden-wuerttemberg", sl="saarland", be="berlin",
               bb="brandenburg", mv="mecklenburg-vorpommern", sn="sachsen",
               st="sachsen-anhalt", th="thueringen")
BASE = "https://download.geofabrik.de/europe/germany/"
LICENSE = "ODbL-1.0"
ATTRIBUTION = "© OpenStreetMap-Mitwirkende, ODbL 1.0, https://www.openstreetmap.org/copyright"
MAX_LOSS = 0.01


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def command(*args):
    return subprocess.check_output(["osmium", *map(str, args)], text=True).strip()


def write_report(folder, report):
    part = folder / "manifest.json.part"
    part.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    part.replace(folder / "manifest.json")


def prepare(pbf, land):
    slug = REGIONS[land]
    info = lambda key: command("fileinfo", "-g", "header.option." + key, pbf)
    timestamp = info("osmosis_replication_timestamp")
    sequence = info("osmosis_replication_sequence_number")
    base_url = info("osmosis_replication_base_url").rstrip("/")
    if base_url != BASE + slug + "/updates":
        raise ValueError("PBF does not match the requested Geofabrik region: " + base_url)
    if not re.fullmatch(r"[0-9]+", sequence):
        raise ValueError("PBF replication sequence missing")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", timestamp):
        raise ValueError("PBF replication timestamp missing")
    datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    digest = sha256(pbf)
    parent = pbf.parent / "snapshots"
    parent.mkdir(exist_ok=True)
    folder = Path(mkdtemp(prefix=timestamp.replace(":", "") + "-", dir=parent))
    filtered = folder / "addresses.osm.pbf"
    exported = folder / "addresses.geojsonseq"
    report = dict(region=land, source="OpenStreetMap via Geofabrik",
                  source_url=BASE + slug + "-latest.osm.pbf",
                  replication_base_url=base_url, snapshot=timestamp,
                  replication_sequence=int(sequence), source_pbf=str(pbf),
                  source_pbf_sha256=digest, source_pbf_bytes=pbf.stat().st_size,
                  license=LICENSE, license_url="https://opendatacommons.org/licenses/odbl/1-0/",
                  attribution=ATTRIBUTION, crs=4326, authoritative=False,
                  scope="Geofabrik extract region; not an administrative state assignment",
                  osmium_version=command("--version"), applied=False,
                  source_addresses_unchanged=True, status="preparing")
    write_report(folder, report)
    print("OSM-Quellobjekte zählen:", land, flush=True)
    stats = command("tags-count", pbf, "addr:housenumber")
    (folder / "tags-count.txt").write_text(stats + "\n", encoding="utf-8")
    match = re.fullmatch(r'\s*(\d+)\s+"addr:housenumber"\s*', stats)
    if not match or int(match[1]) <= 0:
        raise ValueError("Unexpected addr:housenumber count: " + stats)
    report["expected_address_objects"] = int(match[1])
    print("OSM-Adressobjekte filtern:", report["expected_address_objects"], flush=True)
    subprocess.run(["osmium", "tags-filter", str(pbf), "nwr/addr:housenumber",
                    "-o", str(filtered)], check=True)
    with (folder / "export-errors.log").open("w", encoding="utf-8") as errors:
        subprocess.run(["osmium", "export", str(filtered), "--geometry-types=point,polygon",
                        "--attributes=type,id", "--show-errors", "-f", "geojsonseq",
                        "-o", str(exported)], stderr=errors, check=True)
    if sha256(pbf) != digest:
        raise ValueError("Original PBF changed during extraction")
    report.update(filtered_sha256=sha256(filtered), geojsonseq_sha256=sha256(exported),
                  status="extracted")
    write_report(folder, report)
    return folder, exported, report


def clean(value):
    return (value.strip() or None) if isinstance(value, str) else None


def normalize(feature):
    """Retain original address tags; do not infer missing address fields."""
    from shapely.geometry import shape
    p = feature["properties"]
    kind = p.get("@type")
    oid = p.get("@id")
    if kind not in ("node", "way", "relation") or type(oid) is not int or oid <= 0:
        raise ValueError("Invalid OSM identity")
    source_id = f"{kind}/{oid}"
    tags = {k: v for k, v in p.items() if k.startswith("addr:")}
    raw = clean(tags.get("addr:housenumber"))
    if not raw:
        raise ValueError("Empty house number")
    street = clean(tags.get("addr:street"))
    city = clean(tags.get("addr:city"))
    place = clean(tags.get("addr:place"))
    raw_plz = clean(tags.get("addr:postcode"))
    plz = raw_plz if raw_plz and re.fullmatch(r"[0-9]{5}", raw_plz) else None
    hnr = re.fullmatch(r"([0-9]+)\s*([a-zA-Z]?)", raw)
    number, suffix = (hnr[1], hnr[2] or None) if hnr else (None, None)
    geom = shape(feature["geometry"])
    if geom.is_empty or not geom.is_valid or geom.has_z:
        raise ValueError("Empty, invalid or non-2D geometry")
    if geom.geom_type == "Point":
        point, method = geom, "osm_point"
    elif geom.geom_type in ("Polygon", "MultiPolygon"):
        point, method = geom.representative_point(), "point_on_surface"
    else:
        raise ValueError("Unsupported geometry type")
    x, y = point.x, point.y
    if not all(map(math.isfinite, (x, y))) or not (5 <= x <= 16 and 46 <= y <= 56):
        raise ValueError("Point outside broad Germany extract envelope")
    return (source_id, kind, oid, city, street, place, raw, number, suffix, plz,
            method, x, y, tags)


def extract_records(exported, folder, report):
    counts, seen = Counter(), set()
    rows = folder / "address-points.jsonl.gz"
    import gzip
    with exported.open(encoding="utf-8") as src, gzip.open(rows, "wt", encoding="utf-8") as dst, \
         (folder / "rejected.jsonl").open("w", encoding="utf-8") as errors:
        for line in src:
            feature = json.loads(line.lstrip("\x1e"))
            counts["geojson_features"] += 1
            p = feature.get("properties") or {}
            if "addr:housenumber" not in p:
                counts["without_house_number_tag"] += 1
                continue
            identity = (p.get("@type"), p.get("@id"))
            if identity in seen:
                raise ValueError("Duplicate OSM address identity: " + str(identity))
            seen.add(identity)
            counts["address_objects_in_export"] += 1
            try:
                row = normalize(feature)
            except (ValueError, KeyError, TypeError) as exc:
                counts["rejected"] += 1
                errors.write(json.dumps({"identity": identity, "reason": str(exc)}, ensure_ascii=False) + "\n")
                continue
            dst.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            counts["accepted"] += 1
            counts[row[10]] += 1
            counts["without_city"] += int(row[3] is None)
            counts["without_street"] += int(row[4] is None)
            counts["with_addr_place"] += int(row[5] is not None)
            counts["nonstandard_house_number"] += int(row[7] is None)
            counts["without_valid_plz"] += int(row[9] is None)
            counts["searchable_exact"] += int(all(row[i] is not None for i in (3, 4, 7)))
            if counts["accepted"] % 250000 == 0:
                print("Adresspunkte extrahiert:", counts["accepted"], flush=True)
    expected = report["expected_address_objects"]
    counts["missing_from_geometry_export"] = expected - len(seen)
    counts["not_accepted"] = expected - counts["accepted"]
    if counts["missing_from_geometry_export"] < 0:
        raise ValueError("More address objects in export than source")
    report.update(counts=dict(counts), records_sha256=sha256(rows),
                  status="validated" if counts["accepted"] and counts["not_accepted"]/expected <= MAX_LOSS else "validation_failed",
                  source_address_coverage_complete=False,
                  max_unaccepted_fraction=MAX_LOSS, loss_fraction=counts["not_accepted"]/expected)
    write_report(folder, report)
    if not counts["accepted"] or report["loss_fraction"] > MAX_LOSS:
        raise ValueError("Address point loss exceeds validation threshold; no database change")
    return rows


SCHEMA = """
CREATE TABLE IF NOT EXISTS behoerden.adressen_osm (
    quellregion text NOT NULL, source_id text NOT NULL, osm_type text NOT NULL,
    osm_id bigint NOT NULL, ort text, strasse text, addr_place text,
    hausnummer_raw text NOT NULL, hausnummer text, hausnummerzusatz text, plz text,
    geometriemethode text NOT NULL, geom geometry(Point,4326) NOT NULL,
    addr_tags jsonb NOT NULL, datenstand text NOT NULL,
    PRIMARY KEY (quellregion, source_id)
)
"""
STAGE = """
CREATE TEMP TABLE osm_address_stage (
    source_id text PRIMARY KEY, osm_type text NOT NULL, osm_id bigint NOT NULL,
    ort text, strasse text, addr_place text, hausnummer_raw text NOT NULL,
    hausnummer text, hausnummerzusatz text, plz text, geometriemethode text NOT NULL,
    lon double precision, lat double precision, addr_tags jsonb NOT NULL
) ON COMMIT DROP
"""


def apply(rows, folder, report, dsn=None):
    import gzip
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    if report["status"] != "validated" or sha256(rows) != report["records_sha256"]:
        raise ValueError("Extract not validated or records changed")
    with connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.adressen_osm'))")
        conn.execute(SCHEMA)
        conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.adressen_osm_import (
            quellregion text PRIMARY KEY, metadata jsonb NOT NULL)""")
        conn.execute(STAGE)
        with conn.cursor().copy("COPY osm_address_stage FROM STDIN") as copy, \
             gzip.open(rows, "rt", encoding="utf-8") as src:
            for line in src:
                row = json.loads(line)
                row[-1] = Jsonb(row[-1])
                copy.write_row(row)
        n = conn.execute("SELECT count(*) AS n FROM osm_address_stage").fetchone()["n"]
        if n != report["counts"]["accepted"]:
            raise ValueError("Staging count mismatch")
        old = conn.execute("SELECT metadata FROM behoerden.adressen_osm_import WHERE quellregion=%s",
                           (report["region"],)).fetchone()
        if old and int(old["metadata"]["replication_sequence"]) > report["replication_sequence"]:
            raise ValueError("Refusing replacement with older OSM snapshot")
        conn.execute("DELETE FROM behoerden.adressen_osm WHERE quellregion=%s", (report["region"],))
        result = conn.execute("""INSERT INTO behoerden.adressen_osm
            SELECT %s, source_id, osm_type, osm_id, ort, strasse, addr_place,
                   hausnummer_raw, hausnummer, hausnummerzusatz, plz, geometriemethode,
                   ST_SetSRID(ST_Point(lon,lat),4326), addr_tags, %s
            FROM osm_address_stage""", (report["region"], report["snapshot"]))
        if result.rowcount != n:
            raise ValueError("Imported row count mismatch")
        conn.execute("""CREATE INDEX IF NOT EXISTS adressen_osm_geom_idx
                     ON behoerden.adressen_osm USING gist(geom)""")
        conn.execute("""CREATE INDEX IF NOT EXISTS adressen_osm_exact_idx
                     ON behoerden.adressen_osm (lower(btrim(ort)),lower(btrim(strasse)),hausnummer)""")
        conn.execute("""CREATE INDEX IF NOT EXISTS adressen_osm_source_identity_idx
                     ON behoerden.adressen_osm (source_id)""")
        conn.execute("ANALYZE behoerden.adressen_osm")
        applied = dict(report, applied=True, status="imported", db_rows=n,
                       table="behoerden.adressen_osm", manifest_dir=str(folder),
                       imported_at=datetime.now(timezone.utc).isoformat())
        conn.execute("""INSERT INTO behoerden.adressen_osm_import VALUES (%s,%s)
          ON CONFLICT(quellregion) DO UPDATE SET metadata=excluded.metadata""",
                     (report["region"], Jsonb(applied)))
    write_report(folder, applied)
    return applied


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--land", required=True, choices=REGIONS)
    parser.add_argument("--pbf", required=True, type=Path)
    parser.add_argument("--apply", action="store_true", help="Replace only selected OSM extract region")
    parser.add_argument("--dsn")
    args = parser.parse_args()
    folder, exported, report = prepare(args.pbf.resolve(strict=True), args.land)
    rows = extract_records(exported, folder, report)
    if args.apply:
        report = apply(rows, folder, report, args.dsn)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
