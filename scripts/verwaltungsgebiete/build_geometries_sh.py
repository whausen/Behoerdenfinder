#!/usr/bin/env python3
"""Statistische und administrative Gebiete SH ableiten.

Originalgeometrien bleiben unveraendert.
Ausgabe: projiziertes GeoJSON in EPSG:25832.
"""

import argparse
import hashlib
import json

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from shapely.geometry import shape, mapping
from shapely.ops import unary_union


VERSION = "1.1.0"

TOLERANCE_M2 = 1.0

MUNICIPALITY = "Gemeinde"

ASSOCIATION = (
    "Verwaltungsgemeinschaft / Einheitsgemeinde"
)

COUNTY = "Kreis / kreisfreie Stadt"

# Amtlich belegte tatsaechliche Amtszugehoerigkeit.
# Die statistische Zuordnung wird getrennt gebildet.

# Administrative Sonderfälle: versionierte Landeskonfiguration (DEV 0.8.0).
ADMINISTRATIVE_TARGETS = None


def read(path):
    return json.loads(
        path.read_text(encoding="utf-8")
    )


def write(path, value):
    path.write_text(
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2
        ) + "\n",
        encoding="utf-8"
    )


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(
            f, "sha256"
        ).hexdigest()


def valid(geom):
    return (
        not geom.is_empty
        and geom.is_valid
        and geom.geom_type in (
            "Polygon", "MultiPolygon"
        )
    )


def feature(properties, geometry):
    return {
        "type": "Feature",
        "properties": properties,
        "geometry": mapping(geometry)
    }


def geojson(path, features):
    write(path, {
        "type": "FeatureCollection",
        "crs": {
            "type": "name",
            "properties": {
                "name": "urn:ogc:def:crs:EPSG::25832"
            }
        },
        "features": features
    })


def topology(geometries, reference):

    merged = unary_union(geometries)

    total = sum(
        geom.area for geom in geometries
    )

    overlap = max(
        0.0,
        total - merged.area
    )

    missing = reference.difference(
        merged
    ).area

    outside = merged.difference(
        reference
    ).area

    invalid = sum(
        not valid(geom)
        for geom in geometries
    )

    return {
        "objekte": len(geometries),
        "ungueltige_geometrien": invalid,
        "union_gueltig": valid(merged),
        "flaeche_km2": merged.area / 1e6,
        "ueberlappungsindikator_m2": overlap,
        "fehlende_flaeche_m2": missing,
        "zusaetzliche_flaeche_m2": outside,
        "symmetrische_differenz_m2":
            merged.symmetric_difference(
                reference
            ).area,
        "bestanden": (
            invalid == 0
            and valid(merged)
            and overlap <= TOLERANCE_M2
            and missing <= TOLERANCE_M2
            and outside <= TOLERANCE_M2
        )
    }


def main():

    parser = argparse.ArgumentParser()

    for arg in (
        "input",
        "original",
        "consolidated",
        "reference",
        "hierarchy",
        "output"
    ):

        parser.add_argument(
            "--" + arg,
            type=Path,
            required=True
        )

    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[2] / "config/verwaltungsgebiete/de.sh.json")
    args = parser.parse_args()
    global ADMINISTRATIVE_TARGETS
    state_config = json.loads(args.config.read_text(encoding="utf-8"))
    if state_config.get("state") != "de.sh" or state_config.get("status") != "configured_candidate":
        raise ValueError("Ungültige SH-Landeskonfiguration")
    ADMINISTRATIVE_TARGETS = state_config["administrative_targets"]
    if not isinstance(ADMINISTRATIVE_TARGETS, dict):
        raise ValueError("Ungültiges administratives Regelwerk")

    args.output.mkdir(
        parents=True,
        exist_ok=True
    )

    report_file = (
        args.consolidated
        / "konsolidierungsbericht.json"
    )

    previous = read(report_file)

    if not previous["schluesseltest_bestanden"]:
        raise RuntimeError(
            "Schluesselkonsolidierung nicht bestanden"
        )

    reference_date = previous["reference_date"]

    hierarchy_file = (
        args.hierarchy
        / "hierarchiepruefung.json"
    )

    hierarchy = read(hierarchy_file)

    if hierarchy["auffaellige_parentgruppen"] != 0:
        raise RuntimeError(
            "Originalhierarchie nicht konsistent"
        )

    attributes_file = (
        args.original
        / "ave_VerwaltungsEinheit-attributes.json"
    )

    geometries_file = (
        args.input
        / "original-geometrien.geojson"
    )

    municipality_file = (
        args.consolidated
        / "gemeindekatalog-konsolidiert.json"
    )

    special_file = (
        args.consolidated
        / "sondergebiete.json"
    )

    attributes_rows = read(attributes_file)

    attributes = {
        row["gml_id"]: row["properties"]
        for row in attributes_rows
    }

    if len(attributes) != len(attributes_rows):
        raise RuntimeError(
            "Doppelte Originalattribut-ID"
        )

    original_features = read(
        geometries_file
    )["features"]

    objects = {}

    for row in original_features:

        fid = row["properties"]["gml_id"]

        if fid in objects:
            raise RuntimeError(
                f"Doppelte Geometrie-ID: {fid}"
            )

        geom = shape(row["geometry"])

        if not valid(geom):
            raise RuntimeError(
                f"Ungueltige Geometrie: {fid}"
            )

        objects[fid] = {
            "attributes": attributes[fid],
            "geometry": geom
        }

    if set(objects) != set(attributes):
        raise RuntimeError(
            "Originalobjekte nicht vollstaendig"
        )

    catalog = read(args.reference)

    municipalities = read(municipality_file)

    special = read(special_file)

    expected_municipalities = {
        ags: row
        for ags, row in catalog["gem"].items()
        if ags.startswith("01")
    }

    municipality_counts = Counter(
        row["ags"] for row in municipalities
    )

    if (
        set(municipality_counts)
        != set(expected_municipalities)
        or any(
            count != 1
            for count in municipality_counts.values()
        )
    ):
        raise RuntimeError(
            "Gemeindekatalog nicht eindeutig oder unvollstaendig"
        )

    all_municipalities = municipalities + special

    original_municipality_ids = {
        fid
        for fid, item in objects.items()
        if item["attributes"].get("art")
        == MUNICIPALITY
    }

    selected_ids = [
        row["gml_id"]
        for row in all_municipalities
    ]

    if (
        len(selected_ids) != len(set(selected_ids))
        or set(selected_ids)
        != original_municipality_ids
    ):
        raise RuntimeError(
            "Gemeindegeometrien nicht vollstaendig"
        )

    print("=== STATISTISCHE UND ADMINISTRATIVE ZUORDNUNG ===")

    statistical_groups = defaultdict(list)

    administrative_groups = defaultdict(list)

    municipality_features = []

    assignments = []

    resolved = []

    special_features = []

    for row in municipalities:

        fid = row["gml_id"]

        ags = row["ags"]
        ars = row["ars_statistical"]

        ref = expected_municipalities[ags]

        if ars != ref["ars"]:
            raise RuntimeError(
                f"ARS-Konflikt: {ags}"
            )

        item = objects[fid]

        geom = item["geometry"]

        original_parent = item[
            "attributes"
        ].get("uebobjekt")

        if original_parent not in objects:
            raise RuntimeError(
                f"Originalparent fehlt: {ags}"
            )

        if objects[original_parent][
            "attributes"
        ].get("art") != ASSOCIATION:
            raise RuntimeError(
                f"Originalparent falscher Typ: {ags}"
            )

        statistical_parent = ars[:9]

        administrative_parent = original_parent

        rule = ADMINISTRATIVE_TARGETS.get(ags)

        if rule:

            if rule["valid_from"] > reference_date:
                raise RuntimeError(
                    f"Regel noch nicht gueltig: {ags}"
                )

            if original_parent not in (
                rule["source_parent"],
                rule["target_parent"]
            ):
                raise RuntimeError(
                    f"Unbekannter Originalparent: {ags}"
                )

            administrative_parent = rule[
                "target_parent"
            ]

            if administrative_parent not in objects:
                raise RuntimeError(
                    f"Zielamt fehlt: {ags}"
                )

            target_attributes = objects[
                administrative_parent
            ]["attributes"]

            if (
                target_attributes.get("art")
                != ASSOCIATION
                or target_attributes.get("name")
                != rule["name"]
            ):
                raise RuntimeError(
                    f"Zielamt nicht eindeutig: {ags}"
                )

            resolved.append({
                "ags": ags,
                "name": row["name"],
                "original_parent": original_parent,
                "statistical_parent":
                    statistical_parent,
                "administrative_parent":
                    administrative_parent,
                "administrative_name": rule["name"],
                "gemeindeflaeche_km2":
                    geom.area / 1e6
            })

        properties = {
            "ags": ags,
            "ars": ars,
            "name": row["name"],
            "ars_source": row["ars_source"],
            "gml_id_source": fid,
            "statistical_parent":
                statistical_parent,
            "administrative_parent":
                administrative_parent,
            "original_parent":
                original_parent,
            "reference_date": reference_date,
            "geometry_source": "LVermGeo SH",
            "original": item["attributes"]
        }

        municipality_features.append(
            feature(properties, geom)
        )

        statistical_groups[
            statistical_parent
        ].append((properties, geom))

        administrative_groups[
            administrative_parent
        ].append((properties, geom))

        assignments.append({
            "ags": ags,
            "ars": ars,
            "statistical_parent":
                statistical_parent,
            "administrative_parent":
                administrative_parent
        })

    if set(
        row["ags"] for row in resolved
    ) != set(ADMINISTRATIVE_TARGETS):

        raise RuntimeError(
            "Sonderfallregeln nicht vollstaendig angewandt"
        )

    # Sondergebiete getrennt erhalten.
    # Keine automatische statistische oder
    # administrative Amtszuordnung.

    for row in special:

        fid = row["gml_id"]

        item = objects[fid]

        special_features.append(feature({
            "ags": row["ags"],
            "ars_source": row["ars_source"],
            "name": row["name"],
            "gml_id_source": fid,
            "status": "sondergebiet_kandidat",
            "finanzamtszuordnung_freigegeben": False,
            "original": item["attributes"]
        }, item["geometry"]))

    regular_union = unary_union([
        objects[row["gml_id"]]["geometry"]
        for row in municipalities
    ])

    full_union = unary_union([
        objects[row["gml_id"]]["geometry"]
        for row in all_municipalities
    ])

    print("=== STATISTISCHE GEMEINDEVERBAENDE ===")

    gv_vwg = catalog["vwg"]

    expected_vwg = {
        key: value
        for key, value in gv_vwg.items()
        if key.startswith("01")
    }

    statistical_features = []

    statistical_geometries = []

    unknown_vwg = sorted(
        set(statistical_groups)
        - set(expected_vwg)
    )

    missing_vwg = sorted(
        set(expected_vwg)
        - set(statistical_groups)
    )

    for key, rows in sorted(
        statistical_groups.items()
    ):

        geom = unary_union([
            g for _, g in rows
        ])

        reference = expected_vwg.get(key, {})

        statistical_features.append(feature({
            "ars": key,
            "name": reference.get("name"),
            "ags_list": sorted(
                p["ags"] for p, _ in rows
            ),
            "gemeinden": len(rows),
            "reference_date": reference_date,
            "geometry_source": "LVermGeo SH",
            "assignment_source": "GV-ISys",
            "derivation_method":
                "union_municipalities_by_statistical_ars",
            "flaeche_km2": geom.area / 1e6
        }, geom))

        statistical_geometries.append(geom)

    print("=== ADMINISTRATIVE AMTSGEBIETE ===")

    administrative_features = []

    administrative_geometries = []

    administrative_changes = []

    for key, rows in sorted(
        administrative_groups.items()
    ):

        geom = unary_union([
            g for _, g in rows
        ])

        original = objects[key]

        before = original["geometry"]

        added = geom.difference(before).area

        removed = before.difference(geom).area

        properties = {
            "administrative_id": key,
            "ars_source":
                original["attributes"].get("rs"),
            "name":
                original["attributes"].get("name"),
            "ags_list": sorted(
                p["ags"] for p, _ in rows
            ),
            "gemeinden": len(rows),
            "kreise": sorted({
                p["ags"][:5]
                for p, _ in rows
            }),
            "reference_date": reference_date,
            "geometry_source": "LVermGeo SH",
            "derivation_method":
                "union_municipalities_by_administrative_parent",
            "flaeche_km2": geom.area / 1e6,
            "originalflaeche_km2":
                before.area / 1e6,
            "hinzugekommen_m2": added,
            "entfallen_m2": removed
        }

        administrative_features.append(
            feature(properties, geom)
        )

        administrative_geometries.append(geom)

        if (
            added > TOLERANCE_M2
            or removed > TOLERANCE_M2
        ):
            administrative_changes.append(properties)

    print("=== KREISGEOMETRIEN ===")

    county_groups = defaultdict(list)

    for row in municipalities:

        county_groups[
            row["ags"][:5]
        ].append(row)

    county_features = []

    county_geometries = []

    county_checks = []

    for key, rows in sorted(
        county_groups.items()
    ):

        geom = unary_union([
            objects[row["gml_id"]]["geometry"]
            for row in rows
        ])

        county_geometries.append(geom)

        candidates = [
            (fid, item)
            for fid, item in objects.items()
            if item["attributes"].get("art") == COUNTY
            and item["attributes"].get("rs") == key
        ]

        if len(candidates) != 1:

            county_checks.append({
                "ars": key,
                "error": "originalkreis_nicht_eindeutig"
            })

            name = None

        else:

            fid, item = candidates[0]

            name = item["attributes"].get("name")

            county_special = [
                objects[row["gml_id"]]["geometry"]
                for row in special
                if row["ags"][:5] == key
            ]

            full_county = unary_union(
                [geom] + county_special
            )

            check = topology(
                [full_county],
                item["geometry"]
            )

            county_checks.append({
                "ars": key,
                "name": name,
                **check
            })

        county_features.append(feature({
            "ars": key,
            "name": name,
            "ags_list": sorted(
                row["ags"] for row in rows
            ),
            "gemeinden": len(rows),
            "sondergebiete_enthalten": False,
            "reference_date": reference_date,
            "flaeche_km2": geom.area / 1e6
        }, geom))

    print("=== LANDESWEITE TOPOLOGIE ===")

    statistical_topology = topology(
        statistical_geometries,
        regular_union
    )

    administrative_topology = topology(
        administrative_geometries,
        regular_union
    )

    county_topology = topology(
        county_geometries,
        regular_union
    )

    special_geometries = [
        objects[row["gml_id"]]["geometry"]
        for row in special
    ]

    special_topology = topology(
        [regular_union] + special_geometries,
        full_union
    )

    original_states = [
        item["geometry"]
        for item in objects.values()
        if item["attributes"].get("art")
        == "Bundesland"
    ]

    if len(original_states) != 1:
        raise RuntimeError(
            "Landesgeometrie nicht eindeutig"
        )

    state_topology = topology(
        [full_union],
        original_states[0]
    )

    county_errors = [
        row for row in county_checks
        if not row.get("bestanden")
    ]

    original_admin_ids = {
        fid
        for fid, item in objects.items()
        if item["attributes"].get("art")
        == ASSOCIATION
    }

    retired_admin_ids = sorted(
        original_admin_ids
        - set(administrative_groups)
    )

    checks = {
        "statistische_gemeindeverbaende":
            statistical_topology,
        "administrative_amtsgebiete":
            administrative_topology,
        "kreisgebiete":
            county_topology,
        "gemeinden_und_sondergebiete":
            special_topology,
        "landesgebiet":
            state_topology
    }

    passed = (
        all(
            item["bestanden"]
            for item in checks.values()
        )
        and not unknown_vwg
        and not missing_vwg
        and not county_errors
    )

    print("=== GEODATEN EXPORTIEREN ===")

    geojson(
        args.output / "gemeinden.geojson",
        municipality_features
    )

    geojson(
        args.output / "gemeindeverbaende-statistisch.geojson",
        statistical_features
    )

    geojson(
        args.output / "amtsgebiete-administrativ.geojson",
        administrative_features
    )

    geojson(
        args.output / "kreise-ohne-sondergebiete.geojson",
        county_features
    )

    geojson(
        args.output / "sondergebiete.geojson",
        special_features
    )

    geojson(
        args.output / "landesgebiet.geojson",
        [feature({
            "ars": "01",
            "name": "Schleswig-Holstein",
            "reference_date": reference_date,
            "sondergebiete_enthalten": True
        }, full_union)]
    )

    write(
        args.output / "gemeindezuordnungen.json",
        assignments
    )

    report = {
        "schema_version": 1,
        "version": VERSION,
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "reference_date": reference_date,
        "geometry_crs": "EPSG:25832",
        "toleranz_m2": TOLERANCE_M2,
        "sources": {**({
            str(path): sha(path)
            for path in (
                attributes_file,
                geometries_file,
                municipality_file,
                special_file,
                report_file,
                hierarchy_file,
                args.reference,
                Path(__file__)
            )
        }), str(args.config.resolve()): __import__("hashlib").sha256(args.config.read_bytes()).hexdigest()},
        "originalobjekte": len(objects),
        "gemeinden": len(municipalities),
        "sondergebiete": len(special),
        "statistische_gemeindeverbaende":
            len(statistical_groups),
        "gv_isys_gemeindeverbaende":
            len(expected_vwg),
        "administrative_gebiete":
            len(administrative_groups),
        "kreise": len(county_groups),
        "fehlende_statistische_verbaende":
            missing_vwg,
        "unbekannte_statistische_verbaende":
            unknown_vwg,
        "nicht_mehr_separat_abgeleitete_parentobjekte":
            retired_admin_ids,
        "sonderfallzuordnungen": resolved,
        "administrative_geometrieaenderungen":
            administrative_changes,
        "topologie": checks,
        "kreispruefung": county_checks,
        "kreisfehler": county_errors,
        "schluesseltest_bestanden": True,
        "geometriekonsolidierung_bestanden": passed,
        "finanzamtszuordnung_freigegeben": False,
        "freigabe": False
    }

    write(
        args.output
        / "geometriekonsolidierung-bericht.json",
        report
    )

    print("\n=== GESAMTERGEBNIS ===")

    print(json.dumps({
        key: value
        for key, value in report.items()
        if key != "kreispruefung"
    }, ensure_ascii=False, indent=2))

    print("\nGeometriekonsolidierung bestanden:", passed)

    print("Keine automatische Bestandsfreigabe.")

    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
