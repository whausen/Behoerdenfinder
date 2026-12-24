#!/usr/bin/env python3
"""Statistische und administrative SH-Schluessel konsolidieren."""

import argparse
import hashlib
import json

from collections import Counter
from pathlib import Path
from datetime import datetime, timezone

from landesschluessel import transform_sh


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


def main():

    parser = argparse.ArgumentParser()

    for arg in (
        "source", "reference", "config", "output"
    ):
        parser.add_argument(
            "--" + arg,
            type=Path,
            required=True
        )

    parser.add_argument(
        "--reference-date",
        required=True
    )

    args = parser.parse_args()

    config = read(args.config)

    if config["reference_date"] != args.reference_date:
        raise RuntimeError(
            "Konfiguration fuer anderen Referenzstand"
        )

    for filename, evidence in config["sources"].items():

        path = Path(evidence["archive"])

        if sha(path) != evidence["sha256"]:
            raise RuntimeError(
                f"Nachweis veraendert: {filename}"
            )

    rules = config["rules"]

    catalog = {
        ags: row
        for ags, row in read(
            args.reference
        )["gem"].items()
        if ags.startswith("01")
    }

    rows = read(args.source)

    results = []
    special = []
    errors = []
    resolved = []

    for row in rows:

        original = row["original"]

        try:
            transformed = transform_sh(original)

        except ValueError as exc:

            errors.append({
                "original": original,
                "error": str(exc)
            })

            continue

        ags = transformed["ags"]
        source_ars = transformed["ars"]

        item = {
            "gml_id": row["gml_id"],
            "ags": ags,
            "name": row["name"],
            "ars_source": source_ars,
            "ars_statistical": source_ars,
            "administrative_parent_source":
                original.get("uebobjekt"),
            "administrative_name": None,
            "geometry_valid": row["geometry_valid"],
            "original": original
        }

        if transformed["status"] == "sondergebiet_kandidat":

            item["status"] = "sondergebiet_kandidat"
            item["finanzamtszuordnung_freigegeben"] = False

            special.append(item)
            continue

        reference = catalog.get(ags)

        if reference is None:

            errors.append({
                **item,
                "error": "ags_nicht_in_gv_isys"
            })

            continue

        expected_ars = reference["ars"]

        rule = rules.get(ags)

        if rule:

            if (
                rule["valid_from"] > args.reference_date
                or expected_ars != rule["ars_statistical"]
                or row["name"] != rule["name"]
                or source_ars not in (
                    rule["ars_source"],
                    rule["ars_statistical"]
                )
            ):

                errors.append({
                    **item,
                    "error": "regel_nicht_mehr_anwendbar",
                    "expected_ars": expected_ars
                })

                continue

            if (
                source_ars == rule["ars_source"]
                and original.get("uebobjekt")
                != rule["administrative_parent_source"]
            ):

                errors.append({
                    **item,
                    "error": "quellhierarchie_veraendert"
                })

                continue

            item["administrative_name"] = (
                rule["administrative_name"]
            )

            item["ars_statistical"] = (
                rule["ars_statistical"]
            )

            item["status"] = (
                "quellenabweichung_aufgeloest"
                if source_ars != expected_ars
                else "quellschluessel_bereits_aktuell"
            )

            item["resolution"] = rule

            resolved.append({
                "ags": ags,
                "name": row["name"],
                "ars_source": source_ars,
                "ars_statistical": expected_ars,
                "administrative_name":
                    rule["administrative_name"],
                "type": rule["type"]
            })

        elif source_ars != expected_ars:

            errors.append({
                **item,
                "error": "unbekannte_ars_abweichung",
                "expected_ars": expected_ars
            })

            continue

        else:

            item["status"] = "originalschluessel"

        item["ars"] = item["ars_statistical"]

        item["ars_match"] = (
            item["ars"] == expected_ars
        )

        results.append(item)

    counts = Counter(
        row["ags"] for row in results
    )

    ars_counts = Counter(
        row["ars"] for row in results
    )

    missing = sorted(
        set(catalog) - set(counts)
    )

    extra = sorted(
        set(counts) - set(catalog)
    )

    duplicates = {
        key: count
        for key, count in counts.items()
        if count > 1
    }

    duplicate_ars = {
        key: count
        for key, count in ars_counts.items()
        if count > 1
    }

    correct = sum(
        row["ars_match"] for row in results
    )

    complete = (
        len(results) + len(special) + len(errors)
        == len(rows)
    )

    geometry_errors = [
        row["gml_id"]
        for row in results + special
        if not row["geometry_valid"]
    ]

    passed = (
        complete
        and not errors
        and not missing
        and not extra
        and not duplicates
        and not duplicate_ars
        and not geometry_errors
        and correct == len(catalog)
    )

    report = {
        "schema_version": 1,
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "reference_date": args.reference_date,
        "sources": {
            str(path): sha(path)
            for path in (
                args.source,
                args.reference,
                args.config,
                Path(__file__),
                Path(__file__).with_name(
                    "landesschluessel.py"
                )
            )
        },
        "originalobjekte": len(rows),
        "gv_isys_gemeinden": len(catalog),
        "konsolidierte_gemeinden": len(results),
        "ars_uebereinstimmend": correct,
        "ars_uebereinstimmung_prozent":
            100 * correct / len(catalog),
        "sondergebiete": len(special),
        "aufgeloeste_faelle": resolved,
        "fehlende_ags": missing,
        "zusaetzliche_ags": extra,
        "doppelte_ags": duplicates,
        "doppelte_ars": duplicate_ars,
        "geometriefehler": geometry_errors,
        "fehler": errors,
        "schluesseltest_bestanden": passed,
        "hierarchie_geometrisch_validiert": False,
        "freigabe": False
    }

    write(
        args.output / "gemeindekatalog-konsolidiert.json",
        results
    )

    write(
        args.output / "sondergebiete.json",
        special
    )

    write(
        args.output / "konsolidierungsbericht.json",
        report
    )

    print(json.dumps(
        report,
        ensure_ascii=False,
        indent=2
    ))

    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
