"""Offline pilot: derived general finance districts, not authoritative boundaries."""
import argparse
import hashlib
import json
import time
import threading
import resource
from collections import defaultdict, Counter
from pathlib import Path
from datetime import datetime, timezone

from .gemfa_adresse import load_export, hausnummer, regel_passt, normalname

from .gemfa_normalisierung import StreetIndex

SOURCE = "gemfa_adresspunkte_derived"
DISCLAIMER = "Aus GemFA und amtlichen Adresspunkten interpoliertes Gebiet; keine amtlich festgelegte Grenze oder Einzelfallzuständigkeit."


class GemfaRuleIndex(defaultdict):
    pass


def index_rules(root):
    index = GemfaRuleIndex(list)
    index.streets = StreetIndex(
        (e.get("PLZ"), e.get("Strasse"))
        for e in root.findall("{*}AdressezustaendigkeitListe/*")
    )
    for e in root.findall("{*}AdressezustaendigkeitListe/*"):
        index[(e.get("PLZ"), normalname(e.get("Strasse")))].append(e)
    offices = {f.get("FinanzbehoerdeId"): f for f in root.findall("{*}FinanzamtListe/{*}Finanzamt")}
    return index, offices


def assign(index, offices, plz, street, number, ags=None):
    nr = hausnummer(number)
    if not nr or not street:
        return None
    if hasattr(index, "streets"):
        selected, method = index.streets.find(plz, street, ags)

        if method in ("strassenname_mehrdeutig", "alias_mehrdeutig"):
            return None

        if selected:
            street = selected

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


class BuildProgress:
    def __init__(self):
        self.started = time.monotonic()
        self.phase = "Initialisierung"
        self.phase_started = self.started
        self.detail = ""
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.heartbeat, daemon=True)

    def report(self):
        elapsed = time.monotonic() - self.started
        phase_elapsed = time.monotonic() - self.phase_started
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print(f"[{elapsed:.0f}s] {self.phase}: {self.detail or 'aktiv'} "
              f"(Phase {phase_elapsed:.0f}s, RAM-Spitze {rss:.0f} MiB)", flush=True)

    def heartbeat(self):
        while not self.stop.wait(15):
            self.report()

    def stage(self, name):
        self.phase = name
        self.phase_started = time.monotonic()
        self.detail = ""
        self.report()

    def update(self, n, total, extra=""):
        self.detail = f"{n:,}/{total:,} ({100*n/total:.1f}%) {extra}"
        if n == total or n % 10000 == 0:
            self.report()


def build(args):
    progress = BuildProgress()
    progress.worker.start()
    try:
        _build(args, progress)
    finally:
        progress.stop.set()
        progress.worker.join()


def _build(args, progress):
    from shapely import voronoi_polygons, union_all, prepare, transform
    from shapely.geometry import shape, mapping, MultiPoint, Point
    from pyproj import Transformer
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    progress.stage('[1/7] Quelldaten laden')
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
        boundary = transform(shape(row["geometry"]), project, interleaved=False)
        prepare(boundary)
        progress.stage("[2/7] Adressen projizieren und zuordnen")
        points = defaultdict(set)
        counts = Counter()
        total = len(data["features"])
        for i, f in enumerate(data["features"], 1):
            progress.update(i-1, total, f"zugeordnet: {counts['matched']:,}")
            p = f.get("properties") or {}
            g = f.get("geometry") or {}
            if g.get("type") != "Point":
                counts["not_point"] += 1
                continue
            pt = Point(*project(*g["coordinates"][:2]))
            if not boundary.covers(pt):
                counts["outside"] += 1
                continue
            counts["inside"] += 1
            number = str(p.get(args.number_field) or "") + str(p.get(args.suffix_field) or "")
            label = assign(index, offices, p.get(args.zip_field), p.get(args.street_field), number, ags=args.ags)
            # Retain unmatched points as unknown seeds, so their cells are not attributed.
            points[(pt.x, pt.y)].add(label)
            counts["matched" if label else "unmatched"] += 1
        progress.update(total, total, f"zugeordnet: {counts['matched']:,}")
        print("Adressstatistik:", dict(counts), flush=True)
        if counts["inside"] < 100 or counts["matched"] / counts["inside"] < args.min_coverage:
            raise ValueError("Zu geringe Adressabdeckung: " + str(dict(counts)))
        # Unknown/conflicting addresses are not evidence for a specific office.
        # Only the unambiguous seeds define the interpolated partition.
        coords = [xy for xy, labels in points.items() if len(labels) == 1 and None not in labels]
        counts["excluded_seed_coordinates"] = len(points) - len(coords)
        counts["interpolation_seed_coordinates"] = len(coords)
        print("Interpolationsstützpunkte:", len(coords), "ausgeschlossen:", counts["excluded_seed_coordinates"], flush=True)
        if len(coords) < 3:
            raise ValueError("Zu wenige eindeutige Koordinaten")
        progress.stage(f"[3/7] Voronoi ({len(coords):,} eindeutige Koordinaten; kein Prozentwert verfügbar)")
        cells = voronoi_polygons(MultiPoint(coords), extend_to=boundary.envelope, ordered=True)
        if len(cells.geoms) != len(coords):
            raise ValueError("Voronoi-Zuordnung fehlgeschlagen")
        groups = defaultdict(list)
        progress.stage("[4/7] Voronoi-Zellen zuschneiden")
        for i, (xy, cell) in enumerate(zip(coords, cells.geoms, strict=True), 1):
            progress.update(i-1, len(coords))
            labels = points[xy]
            if len(labels) != 1 or None in labels:
                continue
            label = next(iter(labels))
            # Full coverage: clip only at the official municipal boundary.
            clipped = cell
            if not boundary.covers(clipped):
                clipped = clipped.intersection(boundary)
            if not clipped.is_empty:
                groups[label].append(clipped)
        progress.update(len(coords), len(coords))
        progress.stage("[5/7] Metadaten und PostGIS-Transaktion vorbereiten")
        features = []
        meta = {"method": "Voronoi / Clip / Dissolve", "geometry_status": "derived",
                "address_source": args.address_source, "address_license": args.address_license,
                "boundary_source": "BKG VG25", "gemfa_sha256": hashlib.sha256(args.gemfa.read_bytes()).hexdigest(),
                "addresses_sha256": hashlib.sha256(args.addresses.read_bytes()).hexdigest(),
                "built_at": datetime.now(timezone.utc).isoformat(), "counts": dict(counts),
                "max_distance_m": None, "coverage_mode": "full_municipality",
                "unknown_seed_policy": "exclude_from_seeds_interpolate_from_nearest_unambiguous_seed",
                "disclaimer": DISCLAIMER,
                "gdk_metadata_id": None}
        conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.gemfa_derived_dev (
            ags text NOT NULL, bufa_nr text NOT NULL, name text NOT NULL,
            geom geometry(MultiPolygon,4326) NOT NULL, metadata jsonb NOT NULL,
            PRIMARY KEY(ags,bufa_nr), CHECK(ST_IsValid(geom) AND NOT ST_IsEmpty(geom)))""")
        conn.execute("CREATE INDEX IF NOT EXISTS gemfa_derived_dev_geom_idx ON behoerden.gemfa_derived_dev USING gist(geom)")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("gemfa_derived_dev:"+args.ags,))
        # Preserve the last working dataset once per build, transactionally.
        conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.gemfa_derived_dev_backup
            (LIKE behoerden.gemfa_derived_dev INCLUDING ALL)""")
        conn.execute("DELETE FROM behoerden.gemfa_derived_dev_backup WHERE ags=%s", (args.ags,))
        conn.execute("""INSERT INTO behoerden.gemfa_derived_dev_backup
            SELECT * FROM behoerden.gemfa_derived_dev WHERE ags=%s""", (args.ags,))
        conn.execute("DELETE FROM behoerden.gemfa_derived_dev WHERE ags=%s", (args.ags,))
        if not groups:
            raise ValueError("Keine Flächen ableitbar")
        progress.stage("[6/7] Finanzamtsflächen vereinigen und speichern")
        for i, ((bufa, name), parts) in enumerate(sorted(groups.items()), 1):
            progress.detail = f"{i-1}/{len(groups)} fertig; aktuell {bufa} {name} ({len(parts):,} Zellen)"
            progress.report()
            geom = transform(union_all(parts), inverse, interleaved=False)
            raw = json.dumps(mapping(geom))
            checked = conn.execute("""WITH g AS (
                SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s),4326) AS geom
            ), p AS (
                SELECT ST_Multi(ST_CollectionExtract(geom,3)) AS geom FROM g
            ), fixed AS (
                SELECT geom AS original,
                    CASE WHEN ST_IsValid(geom) THEN geom ELSE
                    ST_Multi(ST_CollectionExtract(ST_MakeValid(geom),3)) END AS geom
                FROM p
            ), final AS (
                SELECT original, CASE WHEN ST_IsValid(geom) THEN geom ELSE
                    ST_Multi(ST_CollectionExtract(ST_UnaryUnion(geom),3)) END AS geom
                FROM fixed
            )
            SELECT ST_IsValidReason(original) AS reason,
                ST_IsValid(geom) AND NOT ST_IsEmpty(geom) AS ok,
                ST_IsValidReason(geom) AS final_reason,
                ST_Area(ST_Transform(original,25833)) AS area_before,
                ST_Area(ST_Transform(geom,25833)) AS area_after,
                ST_AsGeoJSON(geom,15)::jsonb AS geo,
                ST_AsEWKB(geom) AS ewkb FROM final""", (raw,)).fetchone()
            if not checked["ok"]:
                raise ValueError(f"{bufa}: Geometrie nicht reparierbar: {checked['final_reason']}")
            before, after = checked["area_before"], checked["area_after"]
            if before <= 0 or abs(after-before)/before > .001:
                raise ValueError(f"{bufa}: Flächenabweichung bei Reparatur zu groß: {before} -> {after}")
            area_meta = {**meta, "geometry_validation": {
                "original_reason": checked["reason"], "final_reason": checked["final_reason"],
                "area_before_m2": before, "area_after_m2": after}}
            print(f"{bufa}: {checked['reason']} -> {checked['final_reason']}; "
                  f"Fläche {after/1e6:.3f} km²; Differenz {after-before:.3f} m²", flush=True)
            conn.execute("""INSERT INTO behoerden.gemfa_derived_dev VALUES
                (%s,%s,%s,ST_GeomFromEWKB(%s),%s)""",
                (args.ags, bufa, "Finanzamt "+name.removeprefix("Finanzamt "), bytes(checked["ewkb"]), Jsonb(area_meta)))
            features.append({"type":"Feature","geometry":checked["geo"],"properties":{"bufa_nr":bufa,"name":name,**area_meta}})
        progress.update(len(groups), len(groups))
        progress.stage("[6/7] Topologie und Flächendeckung prüfen")
        # Work in metric CRS; snap to 1 mm for robust overlay diagnostics.
        quality = conn.execute("""WITH districts AS (
            SELECT bufa_nr, ST_ReducePrecision(ST_Transform(geom,25833),0.001) AS g
            FROM behoerden.gemfa_derived_dev WHERE ags=%s
        ), city AS (
            SELECT ST_ReducePrecision(ST_Transform(ST_UnaryUnion(ST_Collect(geom)),25833),0.001) AS g
            FROM behoerden.boundaries WHERE source_id='vg25_gem' AND properties->>'ags'=%s
        ), merged AS (
            SELECT count(*) AS n, sum(ST_Area(g)) AS sum_area, ST_Union(g,0.001) AS g FROM districts
        )
        SELECT n, ST_Area(city.g) AS city_m2, ST_Area(merged.g) AS union_m2,
            ST_Area(ST_Difference(city.g,merged.g,0.001)) AS gap_m2,
            ST_Area(ST_Difference(merged.g,city.g,0.001)) AS outside_m2,
            greatest(0,sum_area-ST_Area(merged.g)) AS overlap_m2
        FROM city CROSS JOIN merged""", (args.ags,args.ags)).fetchone()
        quality = dict(quality)
        if quality["city_m2"] <= 0:
            raise ValueError("Ungültige Referenzfläche")
        quality["coverage_percent"] = 100*(1-quality["gap_m2"]/quality["city_m2"])
        print("Topologie:", json.dumps(quality, ensure_ascii=False), flush=True)
        # Numerical tolerance only: 0.0001% of reference area, max 100 m².
        tolerance = min(100.0, quality["city_m2"]*0.000001)
        quality["tolerance_m2"] = tolerance
        if (quality["n"] != len(groups) or
                max(quality["gap_m2"],quality["outside_m2"],quality["overlap_m2"]) > tolerance):
            raise ValueError("Topologieprüfung fehlgeschlagen; bisheriger Datensatz bleibt erhalten")
        meta["topology"] = quality
        conn.execute("""UPDATE behoerden.gemfa_derived_dev SET metadata=metadata || %s
            WHERE ags=%s""", (Jsonb({"topology":quality}),args.ags))
        for feature in features:
            feature["properties"]["topology"] = quality
        # Commit only after every geometry and the full partition passed validation.
    progress.stage("[7/7] GeoJSON exportieren (PostGIS committed)")
    args.output.write_text(json.dumps({"type":"FeatureCollection","features":features}, ensure_ascii=False))
    print(json.dumps({"areas":len(features),**meta}, ensure_ascii=False,indent=2))
    progress.detail = "Fertig"
    progress.report()


def lookup(result, dsn=None):
    if (result.get("kategorie") or {}).get("id") != "finanzamt":
        return
    z = result.get("zustaendigkeit") or {}
    s = result.get("standort") or {}
    if not s or any(m.get("territorial_match_verified") is True and m.get("match_type") != "pvog_ars_boundary"
                    for m in z.get("matches") or []):
        return
    if s.get("mehrdeutig"):
        return
    from behoerden_resolver.db import connect
    info = result.get("gemfa_adresse") or {}
    candidates = info.get("kandidaten") or []
    ids = {x.get("bufa_nr") for x in candidates if x.get("bufa_nr")}
    precision = s.get("genauigkeit")
    city = precision == "ort"
    try:
        with connect(dsn) as conn:
            if not conn.execute("SELECT to_regclass('behoerden.gemfa_derived_dev') AS t").fetchone()["t"]:
                return
            municipalities = conn.execute("""SELECT DISTINCT b.properties->>'ags' AS ags
                FROM behoerden.boundaries b JOIN behoerden.gemfa_derived_dev d
                ON d.ags=b.properties->>'ags' WHERE b.source_id='vg25_gem'
                AND ST_Covers(b.geom,ST_SetSRID(ST_Point(%s,%s),4326))""",
                (s["lon"],s["lat"])).fetchall()
            if len(municipalities) != 1:
                return
            ags = municipalities[0]["ags"]
            rows = conn.execute("""SELECT bufa_nr,name,metadata,
                ST_AsGeoJSON(geom,15)::jsonb AS geometry
                FROM behoerden.gemfa_derived_dev WHERE ags=%s ORDER BY bufa_nr""",
                (ags,)).fetchall()
    except Exception:
        return
    if not city:
        # Never select an office based on an arbitrary street or address centroid.
        if not ids:
            return
        rows = [r for r in rows if r["bufa_nr"] in ids]
    elif ids:
        rows = [r for r in rows if r["bufa_nr"] in ids]
    if not rows:
        return
    matches = []
    for r in rows:
        meta = r["metadata"]
        derived = {"source_id":SOURCE,"source_key":r["bufa_nr"],"authority_name":r["name"],
                   "geometry":r["geometry"],"properties":{"bufa_nr":r["bufa_nr"],**meta},
                   "match_type":"gemfa_derived","geometry_status":"derived",
                   "territorial_match_verified":False,"derived_spatial_match":True,
                   "case_competence_verified":False,"attribution":"GemFA: BZSt; "+meta["address_source"]+"; BKG VG25",
                   "license":meta["address_license"]+"; VG25 CC BY 4.0","evidence_url":"https://bzst.de/DE/Service/Behoerdenwegweiser/Finanzamtsuche/GemFa/finanzamtsuche_node.html"}

        derived["scope"] = "ort" if city else "adressregel"
        matches.append(derived)
    z["matches"] = matches
    z["fallback_used"] = False
    z["data_status"] = "gemfa_derived"
    result["zustaendigkeit"] = z
    result["hinweise"] = [h for h in result.get("hinweise") or []
                          if not h.startswith("PVOG-Meldegebiet am Anfrageort")]
    result["hinweise"].append(DISCLAIMER)
    if city:
        result["hinweise"].append("Ortsbezogene Übersicht; der Ortsmittelpunkt bestimmt kein Finanzamt.")
        if not ids:
            info["status"] = "ortsuebersicht"
            info["kandidaten"] = [{"name":r["name"],"bufa_nr":r["bufa_nr"],
                                  "regel_eindeutig":False} for r in rows]
            result["gemfa_adresse"] = info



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
    args=parser.parse_args()
    if not 0 < args.min_coverage <= 1:
        parser.error("Ungültige Qualitätsparameter")
    build(args)


if __name__ == "__main__":
    main()
