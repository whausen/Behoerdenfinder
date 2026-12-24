#!/usr/bin/env python3
"""Vollstaendiger AGS-/ARS-Abgleich gegen GV-ISys."""

import argparse
import hashlib
import json

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from landesschluessel import (
    VERSION,
    transform_rp,
    transform_sh
)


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


def validate(land, source, catalog, output):

    path = source / "gemeindekatalog.json"

    rows = read(path)

    transform = {
        "de.sh": transform_sh,
        "de.rp": transform_rp
    }[land]

    results = []
    errors = []
    differences = []
    special = []
    warnings = []
    rules = Counter()

    matches = 0

    for row in rows:

        try:
            result = transform(row["original"])

        except ValueError as exc:

            errors.append({
                "ags": row["ags"],
                "name": row["name"],
                "error": str(exc),
                "original": row["original"]
            })

            continue

        ags = result["ags"]
        ars = result["ars"]

        expected = catalog.get(ags)

        expected_ars = (
            expected.get("ars")
            if expected else None
        )

        match = bool(
            expected is not None
            and expected_ars == ars
        )

        item = {
            "gml_id": row["gml_id"],
            "name": row["name"],
            "ags": ags,
            "ars": ars,
            "ars_bisher": row["ars"],
            "ars_gv_isys": expected_ars,
            "ars_match": match,
            "regel": result["regel"],
            "status": result["status"],
            "warnings": result.get("warnings", []),
            "finanzamt": row.get("finanzamt"),
            "geometry_valid": row["geometry_valid"],
            "original": row["original"]
        }

        results.append(item)

        rules[result["regel"]] += 1

        if item["warnings"]:
            warnings.append(item)

        if result["status"].startswith("sondergebiet"):
            special.append(item)

        elif match:
            matches += 1

        else:
            differences.append(item)

    assert len(results) + len(errors) == len(rows)

    counts = Counter(
        row["ags"]
        for row in results
        if row["ags"] is not None
    )

    duplicate_ags = {
        ags: count
        for ags, count in counts.items()
        if count > 1
    }

    state = {
        "de.sh": "01",
        "de.rp": "07"
    }[land]

    expected_keys = {
        ags for ags in catalog
        if ags.startswith(state)
    }

    observed_keys = set(counts)

    previous = read(
        source / "validierungsbericht.json"
    )

    report = {
        "source": str(path),
        "source_sha256": sha(path),
        "objekte": len(rows),
        "ars_uebereinstimmend": matches,
        "ars_abweichend": len(differences),
        "transformationsfehler": len(errors),
        "attributwarnungen": len(warnings),
        "sondergebiet_kandidaten": len(special),
        "separate_sondergebietsobjekte": len(
            previous.get("sondergebiete_details", [])
        ),
        "doppelte_ags": duplicate_ags,
        "nur_landesbestand": sorted(
            observed_keys - expected_keys
        ),
        "nur_gv_isys": sorted(
            expected_keys - observed_keys
        ),
        "regeln": dict(rules),
        "abweichungen": differences,
        "fehler": errors,
        "warnungen": warnings,
        "sondergebiete": special,
        "separate_sondergebiete": previous.get(
            "sondergebiete_details", []
        ),
        "freigabe": False
    }

    write(
        output / f"{land}-schluesselkatalog.json",
        results
    )

    print("\n===", land, "===")

    print(json.dumps({
        key: value
        for key, value in report.items()
        if key not in (
            "abweichungen",
            "fehler",
            "warnungen",
            "sondergebiete",
            "separate_sondergebiete"
        )
    }, ensure_ascii=False, indent=2))

    for title, items in [
        ("ABWEICHUNGEN", differences),
        ("FEHLER", errors),
        ("ATTRIBUTWARNUNGEN", warnings)
    ]:

        print("\n===", title, "===")

        for item in items[:30]:
            print(json.dumps(
                item,
                ensure_ascii=False
            ))

    return report, results


def main():

    parser = argparse.ArgumentParser()

    for arg in ("sh", "rp", "reference", "output"):
        parser.add_argument(
            "--" + arg,
            type=Path,
            required=True
        )

    args = parser.parse_args()

    args.output.mkdir(
        parents=True,
        exist_ok=True
    )

    catalog = read(args.reference)["gem"]

    report = {
        "schema_version": 1,
        "transformation_version": VERSION,
        "transformation_sha256": sha(
            Path(__file__).with_name(
                "landesschluessel.py"
            )
        ),
        "test_sha256": sha(Path(__file__)),
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "reference": str(args.reference),
        "reference_sha256": sha(args.reference),
        "bundeslaender": {},
        "freigabe": False
    }

    for land, source in [
        ("de.sh", args.sh),
        ("de.rp", args.rp)
    ]:

        result, rows = validate(
            land,
            source,
            catalog,
            args.output
        )

        report["bundeslaender"][land] = result

        if land == "de.rp":

            by_ags = {
                row["ags"]: row
                for row in rows
            }

            regression = [
                "07232075",
                "07143001",
                "07232018",
                "07137203",
                "07133006",
                "07138045",
                "07137068",
                "07134045",
                "07339005",
                "07137003",
                "07339030",
                "07141075",
                "07133052"
            ]

            print("\n=== REGRESSIONSTESTS RP ===")

            tests = []

            for ags in regression:

                expected = catalog[ags]["ars"]

                actual = by_ags.get(
                    ags, {}
                ).get("ars")

                ok = actual == expected

                tests.append({
                    "ags": ags,
                    "expected": expected,
                    "actual": actual,
                    "ok": ok
                })

                print(
                    ags,
                    actual,
                    "OK" if ok else "FEHLER"
                )

            result["regressionstests"] = tests

    rp = report["bundeslaender"]["de.rp"]

    passed = (
        rp["ars_uebereinstimmend"] == rp["objekte"]
        and rp["transformationsfehler"] == 0
        and rp["ars_abweichend"] == 0
        and not rp["doppelte_ags"]
        and all(
            t["ok"]
            for t in rp["regressionstests"]
        )
    )

    report["rp_schluesseltest_bestanden"] = passed

    write(
        args.output
        / "schluesseltransformation-bericht.json",
        report
    )

    print("\n=== GESAMTERGEBNIS ===")

    for land, result in report["bundeslaender"].items():

        print(
            land,
            "| Objekte:", result["objekte"],
            "| ARS korrekt:", result["ars_uebereinstimmend"],
            "| Abweichend:", result["ars_abweichend"],
            "| Fehler:", result["transformationsfehler"],
            "| Warnungen:", result["attributwarnungen"]
        )

    print("RP-Schluesseltest bestanden:", passed)
    print("Keine automatische Bestandsfreigabe.")

    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
