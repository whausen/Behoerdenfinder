"""Internal DEV postal lookup. Source PLZ always wins; OSM is a separate fallback."""
import argparse
import json
import math
import re

SQL = """
SELECT i.metadata, ARRAY(
    SELECT p.plz FROM behoerden.plz_gebiete_osm p
    WHERE ST_Covers(p.geom, ST_SetSRID(ST_MakePoint(%s,%s),4326))
    ORDER BY p.plz
) AS candidates
FROM behoerden.plz_gebiete_osm_import i WHERE i.singleton
"""

def normalize_source_plz(source_plz):
    if source_plz is None or source_plz == "":
        return None
    if not isinstance(source_plz, str) or not re.fullmatch(r"[0-9]{5}",source_plz):
        raise ValueError("Source PLZ must be a five-digit string")
    return source_plz

def resolve_postcode(conn, lon, lat, source_plz=None):
    """Return one address lookup result; no writes, no nearest-area heuristic."""
    source_plz = normalize_source_plz(source_plz)
    if source_plz is not None:
        return dict(plz=source_plz, plz_method="source", plz_source="address_inventory")
    if not (math.isfinite(lon) and math.isfinite(lat)
            and -180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("Invalid WGS84 longitude/latitude")
    row = conn.execute(SQL, (lon,lat)).fetchone()
    if not row or not row["metadata"].get("complete"):
        raise ValueError("No complete OSM PLZ snapshot")
    meta = row["metadata"]
    if meta["license"] != "ODbL-1.0":
        raise ValueError("Unexpected PLZ reference license")
    candidates = row["candidates"]
    status = "unique_match" if len(candidates)==1 else "no_match" if not candidates else "ambiguous_match"
    return dict(plz=candidates[0] if len(candidates)==1 else None,
                plz_method="osm_point_in_polygon" if len(candidates)==1 else None,
                plz_source=meta["source"], plz_reference_version=meta["version"],
                plz_reference_sha256=meta["sha256"], plz_license=meta["license"],
                plz_attribution=meta["attribution"], plz_authoritative=False,
                status=status)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lon", required=True, type=float)
    parser.add_argument("--lat", required=True, type=float)
    parser.add_argument("--source-plz")
    parser.add_argument("--dsn")
    args = parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        result = resolve_postcode(conn, args.lon, args.lat, args.source_plz)
    print(json.dumps(result, indent=2, ensure_ascii=False))

if __name__=="__main__":
    main()
