#!/usr/bin/env python3
"""Landesschluessel gegen amtliche GV-ISys-Referenz analysieren."""

import argparse
import hashlib
import json
import re

from collections import Counter
from pathlib import Path
from datetime import datetime, timezone


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def compact(row):
    return {
        "ags": row["ags"],
        "name": row["name"],
        "ars_landesbestand": row["ars"],
        "ars_gv_isys": row["gv_isys_ars"],
        "original": row["original"]
    }


def candidates(row):

    p = row["original"]

    ags = row["ags"]

    raw = p.get("ags") or ""
    vg = p.get("vgnr") or ""

    result = {
        "bisherige_regel": row["ars"]
    }

    if re.fullmatch(r"[0-9]{10}", raw):

        result["ags_mittlere_zwei_links"] = (
            ags[:5] + raw[5:7].zfill(4) + ags[-3:]
        )

        result["ags_mittlere_zwei_rechts"] = (
            ags[:5] + raw[5:7].ljust(4, "0") + ags[-3:]
        )

    if vg.isdigit():

        for width in (2, 3, 4):

            if len(vg) <= width:

                result[f"vgnr_{width}_links"] = (
                    ags[:5]
                    + vg.zfill(width).zfill(4)
                    + ags[-3:]
                )

                result[f"vgnr_{width}_rechts"] = (
                    ags[:5]
                    + vg.zfill(width).ljust(4, "0")
                    + ags[-3:]
                )

        if len(vg) == 9 and vg[:5] == ags[:5]:

            result["vgnr_vollstaendig"] = (
                vg + ags[-3:]
            )

    result["verbandsfrei"] = (
        ags[:5] + "0000" + ags[-3:]
    )

    return result


def analyse(sh, rp, reference, output):

    sh_file = sh / "gemeindekatalog.json"
    rp_file = rp / "gemeindekatalog.json"

    sh_rows = read(sh_file)
    rp_rows = read(rp_file)

    catalog = read(reference)["gem"]

    print("\n=== SCHLESWIG-HOLSTEIN: ZUSAETZLICHE AGS ===")

    sh_extra = [
        compact(row)
        for row in sh_rows
        if not row["gv_isys_match"]
    ]

    for row in sh_extra:
        print(json.dumps(row, ensure_ascii=False))

    print("\n=== SCHLESWIG-HOLSTEIN: ARS-ABWEICHUNGEN ===")

    sh_diff = [
        compact(row)
        for row in sh_rows
        if row["gv_isys_match"]
        and not row["ars_match"]
    ]

    for row in sh_diff:
        print(json.dumps(row, ensure_ascii=False))

    print("\n=== RHEINLAND-PFALZ: SCHLUESSELMUSTER ===")

    rp_patterns = Counter()

    matches = Counter()
    applicable = Counter()

    examples = []

    for row in rp_rows:

        p = row["original"]

        raw = p.get("ags") or ""
        vg = p.get("vgnr") or ""

        pattern = (
            p.get("gemtyp") or "unbekannt",
            len(raw),
            len(vg)
        )

        rp_patterns[pattern] += 1

        if not row["gv_isys_match"]:
            continue

        possible = candidates(row)

        expected = catalog[row["ags"]]["ars"]

        for rule, ars in possible.items():

            applicable[rule] += 1

            if ars == expected:
                matches[rule] += 1

        if not row["ars_match"] and len(examples) < 30:

            examples.append({
                **compact(row),
                "kandidaten": possible,
                "passende_regeln": [
                    rule
                    for rule, ars in possible.items()
                    if ars == expected
                ]
            })

    rules = [
        {
            "regel": rule,
            "anwendbar": count,
            "korrekt": matches[rule],
            "abweichend": count - matches[rule]
        }
        for rule, count in applicable.items()
    ]

    rules.sort(
        key=lambda r: (
            -r["korrekt"],
            r["abweichend"],
            r["regel"]
        )
    )

    print("\n=== TRANSFORMATIONSREGELN ===")

    print(json.dumps(
        rules,
        ensure_ascii=False,
        indent=2
    ))

    print("\n=== BEISPIELE DER ARS-ABWEICHUNGEN ===")

    for row in examples:
        print(json.dumps(row, ensure_ascii=False))

    print("\n=== RHEINLAND-PFALZ: SONDERGEBIET GV-ISYS ===")

    special = catalog.get("07000999")

    print(json.dumps(
        special,
        ensure_ascii=False,
        indent=2
    ))

    report = {
        "schema_version": 1,
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "sources": [
            {
                "path": str(path),
                "sha256": sha(path)
            }
            for path in (
                sh_file,
                rp_file,
                reference
            )
        ],
        "de.sh": {
            "zusaetzliche_ags": sh_extra,
            "ars_abweichungen": sh_diff
        },
        "de.rp": {
            "schluesselmuster": [
                {
                    "gemeindetyp": pattern[0],
                    "ags_laenge": pattern[1],
                    "vgnr_laenge": pattern[2],
                    "anzahl": count
                }
                for pattern, count
                in rp_patterns.items()
            ],
            "transformationsregeln": rules,
            "beispiele": examples,
            "gv_isys_sondergebiet": special
        },
        "freigabe": False
    }

    output.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2
        ) + "\n",
        encoding="utf-8"
    )


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    for arg in ("sh", "rp", "reference", "output"):

        parser.add_argument(
            "--" + arg,
            type=Path,
            required=True
        )

    args = parser.parse_args()

    analyse(
        args.sh,
        args.rp,
        args.reference,
        args.output
    )
