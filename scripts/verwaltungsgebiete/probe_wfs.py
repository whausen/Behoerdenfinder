#!/usr/bin/env python3
"""Amtliche WFS-Verwaltungsgebiete reproduzierbar untersuchen."""

import argparse
import hashlib
import json
import subprocess

from pathlib import Path
from datetime import datetime, timezone
from xml.etree import ElementTree as ET


def request(url, dest, params, expected):

    tmp = dest.with_suffix(dest.suffix + ".part")
    headers = dest.with_suffix(dest.suffix + ".headers")

    cmd = [
        "curl", "--fail", "--location",
        "--retry", "3", "--max-time", "180",
        "--get", url,
        "--dump-header", str(headers),
        "--output", str(tmp)
    ]

    for k, v in params.items():
        cmd.extend(["--data-urlencode", f"{k}={v}"])

    subprocess.run(cmd, check=True)

    root = ET.parse(tmp).getroot()

    actual = root.tag.split("}")[-1]

    if actual != expected:
        raise RuntimeError(
            f"Unerwartete Antwort: {actual}: "
            f"{ET.tostring(root, encoding='unicode')[:2000]}"
        )

    tmp.replace(dest)

    return root


def probe(url, layers, dest):

    dest.mkdir(parents=True, exist_ok=False)

    base = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0"
    }

    capabilities = request(
        url, dest / "capabilities.xml",
        {**base, "REQUEST": "GetCapabilities"},
        "WFS_Capabilities"
    )

    available = {
        ft.findtext("{*}Name"): ft
        for ft in capabilities.findall(".//{*}FeatureType")
    }

    report = {
        "schema_version": 1,
        "source_url": url,
        "retrieved_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "wfs_version": capabilities.get("version"),
        "service_metadata": [
            {
                "field": e.tag.split("}")[-1],
                "value": e.text
            }
            for e in capabilities.iter()
            if e.tag.split("}")[-1] in (
                "Fees", "AccessConstraints",
                "ProviderName"
            )
        ],
        "layers": []
    }

    for layer in layers:

        if layer not in available:
            raise RuntimeError(
                f"FeatureType fehlt: {layer}"
            )

        print("\n===", layer, "===")

        prefix = layer.replace(":", "_")

        schema = request(
            url, dest / f"{prefix}.xsd",
            {
                **base,
                "REQUEST": "DescribeFeatureType",
                "TYPENAMES": layer
            },
            "schema"
        )

        fields = [
            dict(e.attrib)
            for e in schema.findall(".//{*}element")
        ]

        print("Schema:")
        for field in fields:
            print(field)

        hits = request(
            url, dest / f"{prefix}-hits.xml",
            {
                **base,
                "REQUEST": "GetFeature",
                "TYPENAMES": layer,
                "RESULTTYPE": "hits"
            },
            "FeatureCollection"
        )

        matched = hits.get("numberMatched")

        print("numberMatched:", matched)

        crs = available[layer].findtext(
            "{*}DefaultCRS"
        )

        sample = request(
            url, dest / f"{prefix}-sample.gml",
            {
                **base,
                "REQUEST": "GetFeature",
                "TYPENAMES": layer,
                "COUNT": "10",
                "SRSNAME": crs
            },
            "FeatureCollection"
        )

        examples = []

        for member in sample.findall("{*}member"):

            for feature in member:

                attributes = {}

                for child in feature:

                    if len(child) == 0:
                        attributes[
                            child.tag.split("}")[-1]
                        ] = child.text

                examples.append({
                    "feature_id": feature.attrib,
                    "attributes": attributes
                })

        print("Beispielattribute:")

        for example in examples:
            print(json.dumps(
                example,
                ensure_ascii=False
            ))

        report["layers"].append({
            "name": layer,
            "default_crs": crs,
            "number_matched": matched,
            "sample_returned": sample.get(
                "numberReturned"
            ),
            "schema_fields": fields,
            "examples": examples
        })

    (dest / "probe-report.json").write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2
        ) + "\n",
        encoding="utf-8"
    )

    files = sorted(
        p for p in dest.iterdir()
        if p.is_file()
        and p.name != "SHA256SUMS"
    )

    with (dest / "SHA256SUMS").open("w") as out:

        for path in files:

            sha = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()

            out.write(f"{sha}  {path.name}\n")

    print("\nSnapshot:", dest)


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument("--url", required=True)
    parser.add_argument("--layers", nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)

    args = parser.parse_args()

    probe(args.url, args.layers, args.output)
