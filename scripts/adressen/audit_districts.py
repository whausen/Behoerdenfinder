#!/usr/bin/env python3
"""Independent national district inventory; no durable DB writes or search changes."""
import argparse
import json
import subprocess
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from import_addresses_osm import REGIONS, sha256, ATTRIBUTION
from audit_admin import REFERENCE_SQL, VALIDATION_SQL

PLACES = {"suburb", "quarter", "neighbourhood", "village", "hamlet", "locality", "isolated_dwelling"}
GN_URL = "https://sgx.geodatenzentrum.de/wfs_gnde"


def write_json(path, data):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str)+"\n", encoding="utf-8")
    tmp.replace(path)


def classify(p, geometry_type):
    name = p.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    if (p.get("boundary") == "administrative" and str(p.get("admin_level")) in ("9", "10")
            and p.get("@type") in ("relation", "way")
            and geometry_type in ("Polygon", "MultiPolygon")):
        return "admin_" + str(p["admin_level"])
    if p.get("place") in PLACES and geometry_type in ("Point", "Polygon", "MultiPolygon"):
        return "place_" + p["place"]
    return None


def extract(meta, region, folder):
    pbf = Path(meta["source_pbf"]).resolve(strict=True)
    if sha256(pbf) != meta["source_pbf_sha256"]:
        raise ValueError(f"{region}: source PBF differs from imported snapshot")
    folder.mkdir()
    filtered = folder / "districts.osm.pbf"
    exported = folder / "districts.geojsonseq"
    selected = folder / "selected.osm.pbf"
    terms = ["wr/admin_level=9,10", "nwr/place="+",".join(sorted(PLACES))]
    # A second, reference-free extract records selected objects even if no geometry exports.
    subprocess.run(["osmium", "tags-filter", str(pbf), *terms, "-R", "-o", str(selected)], check=True)
    subprocess.run(["osmium", "tags-filter", str(pbf), *terms, "-o", str(filtered)], check=True)
    with (folder / "export-errors.log").open("w") as err:
        subprocess.run(["osmium", "export", str(filtered), "--geometry-types=point,polygon",
                        "--attributes=type,id", "--show-errors", "-f", "geojsonseq",
                        "-o", str(exported)], stderr=err, check=True)
    if sha256(pbf) != meta["source_pbf_sha256"]:
        raise ValueError(f"{region}: PBF changed during extraction")
    counts = Counter()
    seen = set()
    rows = []
    with exported.open(encoding="utf-8") as src:
        for line in src:
            f = json.loads(line.lstrip("\x1e"))
            p = f["properties"]
            g = f["geometry"]
            counts["export_features"] += 1
            kind = classify(p, g["type"])
            if not kind:
                counts["not_named_district_geometry"] += 1
                continue
            identity = (p.get("@type"), p.get("@id"), kind)
            if identity[0] not in ("node", "way", "relation") or type(identity[1]) is not int:
                raise ValueError(f"Bad OSM identity: {identity}")
            if identity in seen:
                raise ValueError(f"Repeated classified identity in {region}: {identity}")
            seen.add(identity)
            counts[kind] += 1
            rows.append((region, f"{identity[0]}/{identity[1]}", kind, p["name"].strip(),
                         json.dumps(p, ensure_ascii=False), json.dumps(g)))
    # Preserve the selected original objects and export, never replace input files.
    manifest = dict(region=region, snapshot=meta["snapshot"], source_pbf=str(pbf),
                    source_pbf_sha256=meta["source_pbf_sha256"], counts=dict(counts),
                    selected_sha256=sha256(selected), filtered_sha256=sha256(filtered),
                    export_sha256=sha256(exported), license="ODbL-1.0", attribution=ATTRIBUTION,
                    note="Counts are exported named candidates, not a complete district census.")
    write_json(folder / "manifest.json", manifest)
    return rows, manifest


def gn_probe(folder):
    folder.mkdir()
    def request(name, **params):
        url = GN_URL + "?" + urllib.parse.urlencode(dict(service="WFS", version="2.0.0", **params))
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read(32*1024*1024+1)
        if len(data)>32*1024*1024:
            raise ValueError("GN-DE probe exceeds size limit")
        path = folder / (name+".xml")
        path.write_bytes(data)
        root = ET.fromstring(data)
        if root.tag.endswith("ExceptionReport"):
            raise ValueError(f"GN-DE {name}: WFS exception; see {path}")
        return root, dict(url=url, sha256=sha256(path))
    cap, cm = request("capabilities", request="GetCapabilities")
    types = [e.findtext("{*}Name") for e in cap.findall(".//{*}FeatureType")]
    schema, sm = request("schema", request="DescribeFeatureType")
    result = dict(endpoint=GN_URL, license="dl-de/by-2-0", capabilities=cm, schema=sm,
                  feature_types=types, status="schema_only",
                  note="No GN names imported; bounding boxes are not district boundaries.")
    if "gn:GnObjekt" in types:
        sample, meta = request("sample", request="GetFeature", typeNames="gn:GnObjekt", count=5)
        result["sample"] = dict(meta, number_returned=sample.get("numberReturned"))
        result["status"] = "sample_received"
    write_json(folder / "manifest.json", result)
    return result


def rows(conn, sql, *args):
    return [dict(r) for r in conn.execute(sql, args)]


def spatial(conn):
    conn.execute(REFERENCE_SQL)
    ref = dict(conn.execute(VALIDATION_SQL).fetchone())
    if (ref["invalid"] or ref["objects"] != ref["unique_ags"]
            or ref["objects"] != ref["unique_ars"] or
            conn.execute("SELECT count(DISTINCT left(ags,2)) AS n FROM address_admin_ref").fetchone()["n"] != 16):
        raise ValueError(f"Invalid or incomplete VG25 reference: {ref}")
    if len(rows(conn,"SELECT DISTINCT run_id FROM behoerden.boundaries WHERE source_id='vg25_gem'")) != 1:
        raise ValueError("VG25 reference has multiple runs")
    conn.execute("CREATE INDEX ON address_admin_ref USING gist(geom)")
    conn.execute("ANALYZE address_admin_ref")
    # Conflicting copies of the same kind/identity remain excluded, never merged by name.
    conn.execute("""CREATE TEMP TABLE district_identity ON COMMIT DROP AS
      SELECT source_id,kind,count(*) copies,
        count(DISTINCT ROW(tags,ST_AsEWKB(geom)))>1 AS conflict,min(region) AS region
      FROM district_raw GROUP BY source_id,kind""")
    conn.execute("""CREATE TEMP TABLE district ON COMMIT DROP AS
      SELECT r.* FROM district_raw r JOIN district_identity i USING(source_id,kind,region)
      WHERE NOT i.conflict AND ST_IsValid(r.geom) AND NOT ST_IsEmpty(r.geom)
        AND ST_SRID(r.geom)=4326""")
    conn.execute("CREATE INDEX ON district USING gist(geom)")
    conn.execute("ANALYZE district")
    print("Gemeindezuordnung und Abdeckung", flush=True)
    # Spatial municipality candidates are defined by positive area for polygons,
    # by coverage for point names. A mere shared polygon boundary is not a match.
    conn.execute("""CREATE TEMP TABLE district_admin ON COMMIT DROP AS
      SELECT d.source_id,d.kind,d.name,r.ags FROM district d
      JOIN address_admin_ref r ON r.geom && d.geom AND
      CASE WHEN ST_Dimension(d.geom)=0 THEN ST_Covers(r.geom,d.geom)
           ELSE ST_Relate(r.geom,d.geom,'2********') END""")
    municipality = rows(conn, """SELECT r.ags,r.municipality_name,
       count(*) FILTER(WHERE d.kind='admin_9') AS admin_9,
       count(*) FILTER(WHERE d.kind='admin_10') AS admin_10,
       count(*) FILTER(WHERE left(d.kind,6)='place_') AS place_candidates
       FROM address_admin_ref r LEFT JOIN district_admin d USING(ags)
       GROUP BY r.ags,r.municipality_name ORDER BY r.ags""")
    state_summary = []
    for code in sorted({m["ags"][:2] for m in municipality}):
        group = [m for m in municipality if m["ags"].startswith(code)]
        state_summary.append(dict(state=code, municipalities=len(group),
            with_admin_9=sum(m["admin_9"]>0 for m in group),
            with_admin_10=sum(m["admin_10"]>0 for m in group),
            with_admin_either=sum(m["admin_9"]>0 or m["admin_10"]>0 for m in group),
            with_place=sum(m["place_candidates"]>0 for m in group)))
    identities = rows(conn, """SELECT kind,count(*) AS identities,
      count(*) FILTER(WHERE copies>1) AS repeated,
      count(*) FILTER(WHERE conflict) AS conflicting
      FROM district_identity GROUP BY kind ORDER BY kind""")
    valid = rows(conn, """SELECT kind,count(*) AS valid_unique FROM district GROUP BY kind ORDER BY kind""")
    mapping = rows(conn, """SELECT d.kind,count(*) AS valid_unique,
      count(*) FILTER(WHERE coalesce(a.hits,0)=0) AS no_municipality,
      count(*) FILTER(WHERE a.hits=1) AS one_municipality,
      count(*) FILTER(WHERE a.hits>1) AS multiple_municipalities
      FROM district d LEFT JOIN
        (SELECT source_id,kind,count(*) AS hits FROM district_admin GROUP BY source_id,kind) a
      USING(source_id,kind) GROUP BY d.kind ORDER BY d.kind""")
    examples = rows(conn, """SELECT d.source_id,d.kind,d.name,a.ags
       FROM district d LEFT JOIN district_admin a USING(source_id,kind)
       WHERE lower(d.name) IN ('ebersheim','mainz-ebersheim') ORDER BY d.kind,d.source_id,a.ags""")
    conn.execute("""CREATE TEMP TABLE district_parts ON COMMIT DROP AS
       SELECT source_id,kind,ST_Subdivide(geom,256) AS geom FROM district
       WHERE kind IN ('admin_9','admin_10')""")
    ebersheim_address = rows(conn, """SELECT d.source_id,d.kind,d.name
      FROM behoerden.adressen_de a JOIN district d ON d.geom && a.geom AND ST_Covers(d.geom,a.geom)
      WHERE a.bundesland='07' AND a.ort='Mainz' AND a.strasse='Lorenz-Schneider-Straße'
      AND a.hausnummer='24' AND ST_Dimension(d.geom)=2 ORDER BY d.kind,d.source_id""")
    conn.execute("CREATE INDEX ON district_parts USING gist(geom)")
    conn.execute("ANALYZE district_parts")
    coverage = {}
    for inventory, table, region in (("land","adressen_de","bundesland"),
                                      ("osm","adressen_osm","quellregion")):
        print("Adresspunktdeckung:", inventory, flush=True)
        # One count per source row and level. OSM denominators explicitly include extract copies.
        # Polygon-first join can exploit the existing address geometry GiST index.
        totals = rows(conn, f"SELECT {region} AS region,count(*) AS records FROM behoerden.{table} GROUP BY 1 ORDER BY 1")
        hits = rows(conn, f"""WITH per_address AS (
          SELECT a.{region} AS region,a.source_id,p.kind,count(DISTINCT p.source_id) AS n
          FROM district_parts p JOIN behoerden.{table} a
            ON a.geom && p.geom AND ST_Covers(p.geom,a.geom)
          GROUP BY a.{region},a.source_id,p.kind)
          SELECT region,kind,count(*) FILTER(WHERE n=1) AS unique_polygon,
            count(*) FILTER(WHERE n>1) AS ambiguous_polygon
          FROM per_address GROUP BY region,kind ORDER BY region,kind""")
        by_key = {(h["region"], h["kind"]): h for h in hits}
        for total in totals:
            for kind in ("admin_9","admin_10"):
                h = by_key.get((total["region"],kind), dict(region=total["region"],kind=kind,unique_polygon=0,ambiguous_polygon=0))
                h["no_polygon"] = total["records"]-h["unique_polygon"]-h["ambiguous_polygon"]
                if h["no_polygon"]<0:
                    raise ValueError("Address coverage accounting mismatch")
                by_key[(total["region"],kind)] = h
        coverage[inventory] = dict(totals=totals, hits=list(by_key.values()),
            region_semantics="state code" if inventory=="land" else "extract region, includes overlapping copies")
    tags = rows(conn, """SELECT quellregion,count(*) AS records,
        count(*) FILTER(WHERE nullif(btrim(addr_tags->>'addr:suburb'),'') IS NOT NULL) AS with_suburb,
        count(*) FILTER(WHERE nullif(btrim(addr_tags->>'addr:place'),'') IS NOT NULL) AS with_place,
        count(*) FILTER(WHERE nullif(btrim(addr_tags->>'addr:district'),'') IS NOT NULL) AS with_district
        FROM behoerden.adressen_osm GROUP BY quellregion ORDER BY quellregion""")
    return dict(vg25_reference=ref, vg25_runs=rows(conn,"SELECT DISTINCT run_id::text AS run_id FROM behoerden.boundaries WHERE source_id='vg25_gem'"),
                municipality=municipality, states=state_summary, identities=identities, valid=valid, municipality_mapping=mapping,
                address_coverage=coverage, osm_address_tags=tags, ebersheim=examples, ebersheim_address_polygon_hits=ebersheim_address)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--dsn")
    parser.add_argument("--gn-probe", action="store_true")
    parser.add_argument("--extract-only", action="store_true")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    gn = None
    if args.gn_probe:
        print("GN-DE: offenen Dienst prüfen",flush=True)
        try:
            gn = gn_probe(args.output_dir/"gn-de")
        except Exception as exc:
            gn = dict(status="probe_failed",error=str(exc),endpoint=GN_URL)
        print(json.dumps(gn,ensure_ascii=False),flush=True)
    from behoerden_resolver.db import connect
    conn = connect(args.dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        metadata = {r["quellregion"]: r["metadata"] for r in conn.execute(
            "SELECT quellregion,metadata FROM behoerden.adressen_osm_import")}
        if set(metadata)!=set(REGIONS) or any(m["status"]!="imported" for m in metadata.values()):
            raise ValueError("All 16 imported OSM regions required")
        conn.execute("""CREATE TEMP TABLE district_raw (
          region text,source_id text,kind text,name text,tags jsonb,geom geometry(Geometry,4326),
          PRIMARY KEY(region,source_id,kind)) ON COMMIT DROP""")
        manifests = []
        for region in REGIONS:
            print("Extrahiere:",region,flush=True)
            data, manifest = extract(metadata[region],region,args.output_dir/region)
            manifests.append(manifest)
            if not args.extract_only:
                with conn.cursor() as cur:
                    cur.executemany("""INSERT INTO district_raw VALUES (%s,%s,%s,%s,%s::jsonb,
                        ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",data)
            print(json.dumps(manifest["counts"],ensure_ascii=False),flush=True)
        report = dict(generated_at=datetime.now(timezone.utc).isoformat(),
            regions=manifests, source_tables_unchanged=True, search_integration=False,
            status="extracted" if args.extract_only else "audited", gn_de=gn,
            notes=["Municipality overlap is a candidate, not an administrative assignment.",
                   "Polygon counts are separate per level; overlapping levels must not be added.",
                   "OSM rows include duplicates from overlapping extracts.",
                   "No GN-DE names acquired or matched yet; WFS schema/sample only.",
                   "No source completeness claim: missing export geometries can be inspected in selected PBF and export log."])
        if not args.extract_only:
            report.update(spatial(conn))
        write_json(args.output_dir/"quality-districts.json",report)
    finally:
        conn.rollback()
        conn.close()
    print("Bericht:",args.output_dir/"quality-districts.json",flush=True)


if __name__ == "__main__":
    main()
