"""Offline pilot: derived general finance districts, not authoritative boundaries."""
import argparse
import hashlib
import json
from collections import defaultdict, Counter
from pathlib import Path
from datetime import datetime, timezone

from .gemfa_adresse import load_export, hausnummer, regel_passt, normalname

SOURCE = "gemfa_adresspunkte_derived"
DISCLAIMER = "Aus GemFA und amtlichen Adresspunkten interpoliertes Gebiet; keine amtlich festgelegte Grenze oder Einzelfallzuständigkeit."


def index_rules(root):
    index = defaultdict(list)
    for e in root.findall("{*}AdressezustaendigkeitListe/*"):
        index[(e.get("PLZ"), normalname(e.get("Strasse")))].append(e)
    offices = {f.get("FinanzbehoerdeId"): f for f in root.findall("{*}FinanzamtListe/{*}Finanzamt")}
    return index, offices


def assign(index, offices, plz, street, number):
    nr = hausnummer(number)
    if not nr or not street:
        return None
    rules = index.get((str(plz), normalname(street)), []) + index.get((str(plz), ""), [])
    candidates = set()
    for e in rules:
        match = regel_passt(e, nr)
        if match is None:
            return None
        if match:
            candidates.add(e.get("FinanzamtRef"))
    if len(candidates) != 1:
        return None
    office = offices.get(next(iter(candidates)))
    if office is None or not office.get("BuFaNr") or not office.get("Name"):
        return None
    return office.get("BuFaNr"), office.get("Name")


def build(args):
    from shapely import voronoi_polygons, union_all
    from shapely.geometry import shape, mapping, MultiPoint, Point
    from shapely.ops import transform
    from pyproj import Transformer
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    root = load_export(str(args.gemfa), args.gemfa.stat().st_mtime_ns)
    index, offices = index_rules(root)
    data = json.loads(args.addresses.read_text())
    if data.get("type") != "FeatureCollection":
        raise ValueError("Adressdaten müssen GeoJSON FeatureCollection in EPSG:4326 sein")
    project = Transformer.from_crs(4326, 25833, always_xy=True).transform
    inverse = Transformer.from_crs(25833, 4326, always_xy=True).transform
    with connect(args.dsn) as conn:
        row = conn.execute("""SELECT ST_AsGeoJSON(ST_UnaryUnion(ST_Collect(geom)))::jsonb AS geometry
            FROM behoerden.boundaries WHERE source_id='vg25_gem' AND properties->>'ags'=%s""",
            (args.ags,)).fetchone()
        if not row or not row["geometry"]:
            raise ValueError("VG25 Gemeindegrenze fehlt")
        boundary = transform(project, shape(row["geometry"]))
        points = defaultdict(set)
        counts = Counter()
        for f in data["features"]:
            p = f.get("properties") or {}
            g = f.get("geometry") or {}
            if g.get("type") != "Point":
                counts["not_point"] += 1
                continue
            pt = transform(project, shape(g))
            if not boundary.covers(pt):
                counts["outside"] += 1
                continue
            counts["inside"] += 1
            number = str(p.get(args.number_field) or "") + str(p.get(args.suffix_field) or "")
            label = assign(index, offices, p.get(args.zip_field), p.get(args.street_field), number)
            # Retain unmatched points as unknown seeds, so their cells are not attributed.
            points[(pt.x, pt.y)].add(label)
            counts["matched" if label else "unmatched"] += 1
        if counts["inside"] < 100 or counts["matched"] / counts["inside"] < args.min_coverage:
            raise ValueError("Zu geringe Adressabdeckung: " + str(dict(counts)))
        coords = list(points)
        if len(coords) < 3:
            raise ValueError("Zu wenige eindeutige Koordinaten")
        cells = voronoi_polygons(MultiPoint(coords), extend_to=boundary.envelope, ordered=True)
        if len(cells.geoms) != len(coords):
            raise ValueError("Voronoi-Zuordnung fehlgeschlagen")
        groups = defaultdict(list)
        for xy, cell in zip(coords, cells.geoms, strict=True):
            labels = points[xy]
            if len(labels) != 1 or None in labels:
                continue
            label = next(iter(labels))
            # Restrict extrapolation in uninhabited areas.
            clipped = cell.intersection(boundary).intersection(Point(xy).buffer(args.max_distance))
            if not clipped.is_empty:
                groups[label].append(clipped)
        features = []
        meta = {"method": "Voronoi / Clip / Dissolve", "geometry_status": "derived",
                "address_source": args.address_source, "address_license": args.address_license,
                "boundary_source": "BKG VG25", "gemfa_sha256": hashlib.sha256(args.gemfa.read_bytes()).hexdigest(),
                "addresses_sha256": hashlib.sha256(args.addresses.read_bytes()).hexdigest(),
                "built_at": datetime.now(timezone.utc).isoformat(), "counts": dict(counts),
                "max_distance_m": args.max_distance, "disclaimer": DISCLAIMER,
                "gdk_metadata_id": None}
        conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.gemfa_derived_dev (
            ags text NOT NULL, bufa_nr text NOT NULL, name text NOT NULL,
            geom geometry(MultiPolygon,4326) NOT NULL, metadata jsonb NOT NULL,
            PRIMARY KEY(ags,bufa_nr), CHECK(ST_IsValid(geom) AND NOT ST_IsEmpty(geom)))""")
        conn.execute("CREATE INDEX IF NOT EXISTS gemfa_derived_dev_geom_idx ON behoerden.gemfa_derived_dev USING gist(geom)")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("gemfa_derived_dev:"+args.ags,))
        conn.execute("DELETE FROM behoerden.gemfa_derived_dev WHERE ags=%s", (args.ags,))
        if not groups:
            raise ValueError("Keine Flächen ableitbar")
        for (bufa, name), parts in sorted(groups.items()):
            geom = transform(inverse, union_all(parts))
            geo = mapping(geom)
            conn.execute("""INSERT INTO behoerden.gemfa_derived_dev VALUES
                (%s,%s,%s,ST_Multi(ST_CollectionExtract(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),3)),%s)""",
                (args.ags, bufa, "Finanzamt "+name.removeprefix("Finanzamt "), json.dumps(geo), Jsonb(meta)))
            features.append({"type":"Feature","geometry":geo,"properties":{"bufa_nr":bufa,"name":name,**meta}})
        # Commit only after every geometry passed the table constraints.
    args.output.write_text(json.dumps({"type":"FeatureCollection","features":features}, ensure_ascii=False))
    print(json.dumps({"areas":len(features),**meta}, ensure_ascii=False,indent=2))


def lookup(result, dsn=None):
    if (result.get("kategorie") or {}).get("id") != "finanzamt":
        return
    z = result.get("zustaendigkeit") or {}
    s = result.get("standort") or {}
    if not s or any(m.get("territorial_match_verified") is True and m.get("match_type") != "pvog_ars_boundary"
                    for m in z.get("matches") or []):
        return
    from behoerden_resolver.db import connect
    try:
        with connect(dsn) as conn:
            if not conn.execute("SELECT to_regclass('behoerden.gemfa_derived_dev') AS t").fetchone()["t"]:
                return
            rows = conn.execute("""SELECT bufa_nr,name,metadata,ST_AsGeoJSON(geom)::jsonb AS geometry
                FROM behoerden.gemfa_derived_dev WHERE ST_Covers(geom,ST_SetSRID(ST_Point(%s,%s),4326))""",
                (s["lon"],s["lat"])).fetchall()
    except Exception:
        return
    candidates = (result.get("gemfa_adresse") or {}).get("kandidaten") or []
    ids = {x.get("bufa_nr") for x in candidates}
    # A street-only or city-only location is not an address-level determination.
    if len(rows) != 1 or (ids and rows[0]["bufa_nr"] not in ids):
        return
    r = rows[0]
    meta = r["metadata"]
    derived = {"source_id":SOURCE,"source_key":r["bufa_nr"],"authority_name":r["name"],
               "geometry":r["geometry"],"properties":{"bufa_nr":r["bufa_nr"],**meta},
               "match_type":"gemfa_derived","geometry_status":"derived",
               "territorial_match_verified":False,"derived_spatial_match":True,
               "case_competence_verified":False,"attribution":"GemFA: BZSt; "+meta["address_source"]+"; BKG VG25",
               "license":meta["address_license"]+"; VG25 CC BY 4.0","evidence_url":"https://bzst.de/DE/Service/Behoerdenwegweiser/Finanzamtsuche/GemFa/finanzamtsuche_node.html"}
    z["matches"] = [derived]
    z["fallback_used"] = False
    result["zustaendigkeit"] = z
    result.setdefault("hinweise",[]).append(DISCLAIMER)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gemfa",type=Path,required=True)
    parser.add_argument("--addresses",type=Path,required=True)
    parser.add_argument("--ags",required=True)
    parser.add_argument("--zip-field",required=True)
    parser.add_argument("--street-field",required=True)
    parser.add_argument("--number-field",required=True)
    parser.add_argument("--suffix-field",default="hausnummerzusatz")
    parser.add_argument("--address-source",required=True)
    parser.add_argument("--address-license",required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--dsn")
    parser.add_argument("--min-coverage",type=float,default=.85)
    parser.add_argument("--max-distance",type=float,default=200)
    args=parser.parse_args()
    if not 0 < args.min_coverage <= 1 or not 0 < args.max_distance <= 1000:
        parser.error("Ungültige Qualitätsparameter")
    build(args)


if __name__ == "__main__":
    main()
