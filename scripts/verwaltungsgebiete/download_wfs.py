#!/usr/bin/env python3
"""Amtliche WFS-Vollbestaende archivieren und validieren."""

import argparse
import hashlib
import json
import shutil
import subprocess

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from probe_wfs import request


def download(probe, dest):

    subprocess.run(
        ["sha256sum", "-c", "SHA256SUMS"],
        cwd=probe,
        check=True
    )

    config = json.loads(
        (probe / "probe-report.json").read_text()
    )

    dest.mkdir(parents=True, exist_ok=False)

    shutil.copytree(probe, dest / "probe")

    url = config["source_url"]

    base = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature"
    }

    report = {
        "schema_version": 1,
        "source_url": url,
        "retrieved_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "service_metadata": config["service_metadata"],
        "layers": [],
        "complete": False
    }

    for layer in config["layers"]:

        name = layer["name"]
        prefix = name.replace(":", "_")

        print("\n===", name, "===", flush=True)

        params = {
            **base,
            "TYPENAMES": name
        }

        before = request(
            url,
            dest / f"{prefix}-hits-before.xml",
            {**params, "RESULTTYPE": "hits"},
            "FeatureCollection"
        )

        expected = int(before.get("numberMatched"))

        if expected <= 0:
            raise RuntimeError("Leerer Datenbestand")

        root = request(
            url,
            dest / f"{prefix}.gml",
            {
                **params,
                "COUNT": str(expected),
                "SRSNAME": layer["default_crs"]
            },
            "FeatureCollection"
        )

        after = request(
            url,
            dest / f"{prefix}-hits-after.xml",
            {**params, "RESULTTYPE": "hits"},
            "FeatureCollection"
        )

        members = root.findall("{*}member")

        ids = []
        attributes = []
        dates = Counter()
        types = Counter()
        regions = Counter()
        finance = Counter()

        for member in members:

            if len(member) != 1:
                raise RuntimeError("Ungueltiges WFS member")

            feature = member[0]

            fid = feature.get(
                "{http://www.opengis.net/gml/3.2}id"
            )

            if not fid:
                raise RuntimeError("Feature ohne gml:id")

            ids.append(fid)

            props = {
                c.tag.split("}")[-1]: c.text
                for c in feature
                if len(c) == 0
            }

            attributes.append({
                "gml_id": fid,
                "properties": props
            })

            dates[
                props.get("aktualit")
                or props.get("datum")
                or "unbekannt"
            ] += 1

            types[
                props.get("art")
                or props.get("gemtyp")
                or props.get("kreistyp")
                or name
            ] += 1

            regions[
                props.get("region") or "unbekannt"
            ] += 1

            if props.get("finanzamt"):
                finance[props["finanzamt"]] += 1

        counts = {
            "expected": expected,
            "returned": int(root.get("numberReturned")),
            "observed": len(members),
            "unique_ids": len(set(ids)),
            "matched_after": int(
                after.get("numberMatched")
            )
        }

        if len(set(counts.values())) != 1:
            raise RuntimeError(
                f"Unvollstaendiger Bestand: {counts}"
            )

        (dest / f"{prefix}-attributes.json").write_text(
            json.dumps(
                attributes,
                ensure_ascii=False,
                indent=2
            ) + "\n",
            encoding="utf-8"
        )

        item = {
            "name": name,
            "crs": layer["default_crs"],
            "counts": counts,
            "dates": dict(sorted(dates.items())),
            "types": dict(types),
            "regions": dict(regions),
            "finanzamt": dict(sorted(finance.items()))
        }

        report["layers"].append(item)

        print(json.dumps(
            item,
            ensure_ascii=False,
            indent=2
        ), flush=True)

    report["complete"] = True

    report["geometry_validated"] = False
    report["reference_date_validated"] = False

    report["consistency_note"] = (
        "Objektzahlen vor und nach Download identisch; "
        "keine serverseitige Snapshot-Garantie."
    )

    (dest / "download-report.json").write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2
        ) + "\n",
        encoding="utf-8"
    )

    with (dest / "SHA256SUMS").open("w") as out:

        for path in sorted(dest.rglob("*")):

            if not path.is_file():
                continue

            if path == dest / "SHA256SUMS":
                continue

            with path.open("rb") as f:
                sha = hashlib.file_digest(
                    f, "sha256"
                ).hexdigest()

            out.write(
                f"{sha}  {path.relative_to(dest)}\n"
            )

    print("Snapshot:", dest)


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--probe", type=Path, required=True
    )

    parser.add_argument(
        "--output", type=Path, required=True
    )

    args = parser.parse_args()

    download(args.probe, args.output)
