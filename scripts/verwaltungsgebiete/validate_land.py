#!/usr/bin/env python3
"""Amtliche Landesverwaltungsgebiete gegen GV-ISys validieren."""

import argparse
import hashlib
import json
import re
import subprocess

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from shapely.geometry import shape
from shapely.ops import unary_union


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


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
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate(land, source, reference, output):

    print("=== QUELLENPRUEFUNG ===", flush=True)

    subprocess.run(
        ["sha256sum", "-c", "SHA256SUMS"],
        cwd=source,
        check=True
    )

    subprocess.run(
        ["sha256sum", "-c", "SHA256SUMS-derived"],
        cwd=reference.parent,
        check=True
    )

    output.mkdir(parents=True, exist_ok=False)

    catalog = read(reference)

    state = {
        "de.sh": "01",
        "de.rp": "07"
    }[land]

    expected = {
        key: value
        for key, value in catalog["gem"].items()
        if key.startswith(state)
    }

    if not expected:
        raise RuntimeError("GV-ISys-Referenz leer")

    print(
        "GV-ISys-Gemeinden:",
        len(expected),
        flush=True
    )

    prefix = {
        "de.sh": "ave_VerwaltungsEinheit",
        "de.rp": "vermkv_gemeinde_rlp"
    }[land]

    original = source / f"{prefix}.gml"

    attribute_file = (
        source / f"{prefix}-attributes.json"
    )

    original_rows = read(attribute_file)

    attributes = {
        row["gml_id"]: row["properties"]
        for row in original_rows
    }

    if len(attributes) != len(original_rows):
        raise RuntimeError(
            "Doppelte Objekt-IDs in Originalattributen"
        )

    target = output / "original-geometrien.geojson"

    print("=== GEOMETRIEKONVERTIERUNG ===", flush=True)

    subprocess.run([
        "ogr2ogr",
        "-f", "GeoJSON",
        "-t_srs", "EPSG:25832",
        "-lco", "RFC7946=NO",
        str(target),
        str(original)
    ], check=True)

    features = read(target)["features"]

    if len(features) != len(attributes):
        raise RuntimeError(
            "Objektanzahl nach Konvertierung abweichend"
        )

    rows = []
    special = []
    errors = []
    geometries = []
    seen = set()

    inventory = Counter()
    invalid_all = []

    print("=== SCHLUESSEL- UND GEOMETRIEPRUEFUNG ===",
          flush=True)

    for feature in features:

        fid = feature["properties"]["gml_id"]

        if fid in seen or fid not in attributes:
            raise RuntimeError(
                f"Ungueltige Objekt-ID: {fid}"
            )

        seen.add(fid)

        # Originalattribute verwenden.
        # GDAL kann AGS und ARS numerisch interpretieren.

        p = attributes[fid]

        geometry = (
            shape(feature["geometry"])
            if feature.get("geometry")
            else None
        )

        geometry_valid = bool(
            geometry is not None
            and not geometry.is_empty
            and geometry.is_valid
            and geometry.geom_type in (
                "Polygon", "MultiPolygon"
            )
        )

        if not geometry_valid:
            invalid_all.append({
                "gml_id": fid,
                "original": p
            })

        inventory[
            p.get("art")
            or p.get("gemtyp")
            or "unbekannt"
        ] += 1

        if land == "de.sh":

            if p.get("art") != "Gemeinde":
                continue

            ags = p.get("ags")
            ars = p.get("rs")
            name = p.get("name")

        else:

            raw = p.get("ags") or ""

            if p.get("region") == "Deutsch-Lux. Hoheitsgebiet":

                special.append({
                    "gml_id": fid,
                    "geometry_valid": geometry_valid,
                    "original": p
                })

                continue

            if not re.fullmatch(r"07[0-9]{8}", raw):

                errors.append({
                    "gml_id": fid,
                    "error": "invalid_source_key",
                    "original": p
                })

                continue

            # Kandidatenregel fuer den Landesschluessel.
            # Die fachliche Bestaetigung erfolgt gegen GV-ISys.

            ags = raw[:5] + raw[-3:]

            ars = (
                raw[:5]
                + raw[5:7].zfill(4)
                + raw[-3:]
            )

            name = p.get("gemeinde")

        key_valid = bool(
            re.fullmatch(
                state + r"[0-9]{6}",
                ags or ""
            )
            and re.fullmatch(
                state + r"[0-9]{10}",
                ars or ""
            )
        )

        ref = expected.get(ags)

        ref_ars = ref.get("ars") if ref else None

        if geometry_valid:
            geometries.append(geometry)

        rows.append({
            "gml_id": fid,
            "ags": ags,
            "ars": ars,
            "name": name,
            "key_valid": key_valid,
            "gv_isys_match": ref is not None,
            "gv_isys_ars": ref_ars,
            "ars_match": (
                ref_ars == ars if ref else False
            ),
            "geometry_valid": geometry_valid,
            "area_m2": (
                geometry.area
                if geometry_valid
                else None
            ),
            "finanzamt": p.get("finanzamt"),
            "amtsgericht": p.get("amtsgrcht"),
            "original": p
        })

    if seen != set(attributes):
        raise RuntimeError(
            "Nicht alle Originalobjekte verarbeitet"
        )

    counts = Counter(
        row["ags"]
        for row in rows
        if row["key_valid"]
    )

    observed = set(counts)

    if not geometries:
        raise RuntimeError(
            "Keine gueltigen Gemeindegeometrien"
        )

    print("=== TOPOLOGISCHER VORABGLEICH ===",
          flush=True)

    union = unary_union(geometries)

    sum_area = sum(g.area for g in geometries)

    overlap = max(
        0.0,
        sum_area - union.area
    )

    report = {
        "schema_version": 1,
        "land": land,
        "validated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "source_snapshot": str(source),
        "source_sha256": sha(original),
        "attributes_sha256": sha(attribute_file),
        "reference": str(reference),
        "reference_sha256": sha(reference),
        "geometry_crs": "EPSG:25832",
        "originalobjekte": len(features),
        "objektarten": dict(inventory),
        "gemeindeobjekte": len(rows),
        "gv_isys_gemeinden": len(expected),
        "eindeutige_gueltige_ags": len(observed),
        "gemeinsame_ags": len(
            observed & set(expected)
        ),
        "nur_landesbestand": sorted(
            observed - set(expected)
        ),
        "nur_gv_isys": sorted(
            set(expected) - observed
        ),
        "doppelte_ags": {
            key: count
            for key, count in counts.items()
            if count > 1
        },
        "ungueltige_schluessel": [
            r for r in rows
            if not r["key_valid"]
        ],
        "ars_abweichungen": [
            r for r in rows
            if r["gv_isys_match"]
            and not r["ars_match"]
        ],
        "ungueltige_geometrien": [
            r["gml_id"]
            for r in rows
            if not r["geometry_valid"]
        ],
        "ungueltige_geometrien_alle_ebenen": invalid_all,
        "sondergebiete": len(special),
        "sondergebiete_details": special,
        "flaeche_union_km2": union.area / 1e6,
        "flaeche_summe_km2": sum_area / 1e6,
        "ueberlappungsindikator_m2": overlap,
        "union_geometry_valid": union.is_valid,
        "finanzamt_bezeichnungen": dict(Counter(
            r["finanzamt"]
            for r in rows
            if r["finanzamt"]
        )),
        "amtsgericht_bezeichnungen": dict(Counter(
            r["amtsgericht"]
            for r in rows
            if r["amtsgericht"]
        )),
        "errors": errors,
        "hierarchie_validiert": False,
        "gebietsstand_validiert": False,
        "freigabe": False
    }

    write(
        output / "gemeindekatalog.json",
        rows
    )

    write(
        output / "validierungsbericht.json",
        report
    )

    write(
        output / "gemeindeunion.geojson",
        {
            "type": "FeatureCollection",
            "crs": {
                "type": "name",
                "properties": {
                    "name": "urn:ogc:def:crs:EPSG::25832"
                }
            },
            "features": [{
                "type": "Feature",
                "properties": {
                    "land": land
                },
                "geometry": union.__geo_interface__
            }]
        }
    )

    with (output / "SHA256SUMS").open("w") as f:

        for path in sorted(output.iterdir()):

            if path.is_file() and path.name != "SHA256SUMS":

                f.write(
                    f"{sha(path)}  {path.name}\n"
                )

    summary = {
        "land": land,
        "originalobjekte": report["originalobjekte"],
        "gemeindeobjekte": report["gemeindeobjekte"],
        "gv_isys_gemeinden": report["gv_isys_gemeinden"],
        "gemeinsame_ags": report["gemeinsame_ags"],
        "nur_landesbestand": report["nur_landesbestand"],
        "nur_gv_isys": report["nur_gv_isys"],
        "doppelte_ags": report["doppelte_ags"],
        "ungueltige_schluessel": len(
            report["ungueltige_schluessel"]
        ),
        "ars_abweichungen": len(
            report["ars_abweichungen"]
        ),
        "ungueltige_geometrien": len(
            report["ungueltige_geometrien"]
        ),
        "ungueltige_geometrien_alle_ebenen": len(
            invalid_all
        ),
        "sondergebiete": report["sondergebiete"],
        "flaeche_union_km2": report["flaeche_union_km2"],
        "ueberlappungsindikator_m2": overlap,
        "finanzamt_bezeichnungen": len(
            report["finanzamt_bezeichnungen"]
        ),
        "errors": len(errors),
        "freigabe": False
    }

    print("\n=== VALIDIERUNGSERGEBNIS ===")

    print(json.dumps(
        summary,
        ensure_ascii=False,
        indent=2
    ))

    print("\nErgebnisverzeichnis:", output)


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--land",
        choices=["de.sh", "de.rp"],
        required=True
    )

    for arg in ["source", "reference", "output"]:

        parser.add_argument(
            "--" + arg,
            type=Path,
            required=True
        )

    args = parser.parse_args()

    validate(
        args.land,
        args.source,
        args.reference,
        args.output
    )
