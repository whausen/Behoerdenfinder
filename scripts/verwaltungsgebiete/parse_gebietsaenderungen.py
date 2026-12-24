#!/usr/bin/env python3
"""Amtliche Gebietsänderungen von Destatis reproduzierbar auswerten."""

import argparse
import hashlib
import json
import re

from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

import openpyxl


TYPES = {
    "1": "aufloesung",
    "2": "teilausgliederung",
    "3": "schluesselaenderung",
    "4": "namensaenderung"
}

LEVELS = {
    "Gemeinde": 12,
    "Gemeindeverband": 9,
    "Kreis": 5,
    "Regierungsbezirk": 3,
    "Land": 2
}


def text(value):
    return "" if value is None else str(value).strip()


def key(value, length):
    if value is None or value == "":
        return None

    if isinstance(value, bool):
        raise ValueError(f"Ungueltiger Schluessel: {value}")

    if isinstance(value, int):
        value = str(value).zfill(length)

    value = text(value)

    if not re.fullmatch(r"[0-9]{" + str(length) + "}", value):
        raise ValueError(f"Ungueltiger Schluessel: {value}")

    return value


def iso_date(value):
    if isinstance(value, datetime):
        return value.date().isoformat()

    if isinstance(value, date):
        return value.isoformat()

    return datetime.strptime(
        text(value), "%d.%m.%Y"
    ).date().isoformat()


def parse(path, source_url):

    sha = hashlib.sha256(path.read_bytes()).hexdigest()

    wb = openpyxl.load_workbook(
        path, data_only=True
    )

    ws = wb["Gebietsaenderungen"]

    expected = {
        "A3": "Kennziffer",
        "B3": "Regionaleinheit",
        "C3": "Amtlicher Regionalschlüssel (ARS)",
        "D3": "Amtlicher Gemeindeschlüssel (AGS)",
        "F3": "Änderungsart 1)",
        "I3": "Amtlicher Regionalschlüssel (ARS)",
        "J3": "Amtlicher Gemeindeschlüssel (AGS)",
        "L3": "juristisch",
        "M3": "statistisch"
    }

    for cell, label in expected.items():
        if text(ws[cell].value) != label:
            raise ValueError(
                f"Unbekannte Tabellenstruktur: {cell}"
            )

    rows = []

    for row in ws.iter_rows(
        min_row=4,
        max_col=13
    ):

        values = [c.value for c in row]

        (
            cid, level, ars_before, ags_before,
            name_before, code, area, population,
            ars_after, ags_after, name_after,
            legal, statistical
        ) = values

        if not re.fullmatch(
            r"\d{2}/\d{4}/\d{4}-R", text(cid)
        ):
            if any(values[1:]):
                raise ValueError(
                    f"Unbekannte Datenzeile {row[0].row}"
                )
            continue

        level = text(level)

        if level not in LEVELS:
            raise ValueError(
                f"Unbekannte Regionaleinheit: {level}"
            )

        length = LEVELS[level]
        new = text(ars_before) == "NEUAUFNAHME"

        if new:
            if code not in (None, ""):
                raise ValueError(
                    "Unerwarteter Code bei Neuaufnahme"
                )
            change_type = "neuaufnahme"
            before = None
        else:
            change_type = TYPES[text(code)]
            before = key(ars_before, length)

        # Destatis verwendet in Einzelfaellen einen
        # Gemeinde-ARS als Ziel eines Gemeindeverbands.
        # Originalwert erhalten, nicht stillschweigend kuerzen.
        target_level = level

        if (
            level == "Gemeindeverband"
            and len(text(ars_after)) == 12
        ):
            target_level = "Gemeinde"

        after = key(
            ars_after, LEVELS[target_level]
        )

        item = {
            "change_id": text(cid),
            "level": level,
            "target_level": target_level,
            "change_type": change_type,
            "change_code": text(code) or None,
            "ars_before": before,
            "ags_before": key(ags_before, 8),
            "name_before": text(name_before) or None,
            "ars_after": after,
            "ags_after": key(ags_after, 8),
            "name_after": text(name_after) or None,
            "area_m2": area,
            "population": population,
            "valid_from_legal": iso_date(legal),
            "valid_from_statistical": iso_date(statistical),
            "source_row": row[0].row
        }

        rows.append(item)

    if not rows:
        raise ValueError("Keine Gebietsänderungen erkannt")

    groups = defaultdict(list)

    for r in rows:
        groups[r["change_id"]].append(r)

    events = []

    for cid, members in sorted(groups.items()):

        operations = []

        municipalities = defaultdict(list)

        for r in members:
            if r["level"] == "Gemeinde":
                municipalities[
                    (
                        r["ags_before"],
                        r["valid_from_legal"]
                    )
                ].append(r)

        for (ags, valid_from), changes in sorted(
            municipalities.items(),
            key=lambda item: str(item[0])
        ):

            types = {
                r["change_type"] for r in changes
            }

            targets = sorted({
                r["ags_after"]
                for r in changes
                if r["ags_after"]
            })

            if "teilausgliederung" in types:
                operation = "amtliche_geometrie_erforderlich"

            elif "aufloesung" in types:

                if len(targets) > 1:
                    operation = "amtliche_geometrie_erforderlich"

                elif len(targets) == 1 and targets[0] != ags:
                    operation = "vollstaendige_eingliederung"

                else:
                    operation = "manuelle_fachpruefung"

            elif types == {"schluesselaenderung"}:
                operation = "schluessel_und_hierarchie"

            elif types == {"namensaenderung"}:
                operation = "attribute"

            else:
                operation = "manuelle_fachpruefung"

            operations.append({
                "ags_before": ags,
                "ags_after": targets,
                "valid_from_legal": valid_from,
                "operation": operation,
                "source_rows": [
                    r["source_row"] for r in changes
                ]
            })

        events.append({
            "change_id": cid,
            "rows": members,
            "municipality_operations": operations
        })

    return {
        "schema_version": 1,
        "source": {
            "publisher": "Statistisches Bundesamt",
            "url": source_url,
            "sha256": sha,
            "filename": path.name,
            "sheet": ws.title,
            "attribution": (
                "Statistische Aemter des Bundes "
                "und der Laender, Destatis"
            ),
            "parser": "openpyxl",
            "parser_version": openpyxl.__version__,
            "title": text(ws["A1"].value),
            "cover_metadata": [
                text(cell.value)
                for row in wb["Deckblatt"].iter_rows()
                for cell in row
                if cell.value is not None
            ]
        },
        "summary": {
            "rows": len(rows),
            "change_ids": len(events),
            "change_types": dict(Counter(
                r["change_type"] for r in rows
            )),
            "operations": dict(Counter(
                op["operation"]
                for event in events
                for op in event["municipality_operations"]
            ))
        },
        "events": events
    }


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--output", type=Path, required=True)

    args = parser.parse_args()

    result = parse(args.input, args.source_url)

    tmp = args.output.with_suffix(".json.tmp")

    tmp.write_text(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2
        ) + "\n",
        encoding="utf-8"
    )

    tmp.replace(args.output)

    print(json.dumps(
        result["summary"],
        ensure_ascii=False,
        indent=2
    ))


if __name__ == "__main__":
    main()
