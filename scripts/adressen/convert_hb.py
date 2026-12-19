#!/usr/bin/env python3
"""Convert the verified Bremen WFS delivery to the standard CSV import format."""
import argparse
import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from collections import Counter

WFS = "{http://www.opengis.net/wfs/2.0}"
APP = "{http://www.deegree.org/app}"
GML = "{http://www.opengis.net/gml/3.2}"
FIELDS = ("uuid lan rbz krs gmd ott sss hnr adz plz onm stn ostwert nordwert").split()

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def convert(src, target, expected):
    ids, municipalities = set(), Counter()
    tmp = target.with_suffix(".csv.part")
    context = ET.iterparse(src, events=("start", "end"))
    _, root = next(context)
    if root.tag != WFS + "FeatureCollection":
        raise ValueError("Invalid WFS collection")
    with tmp.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=FIELDS, delimiter=";")
        writer.writeheader()
        for event, elem in context:
            if event != "end" or elem.tag != WFS + "member":
                continue
            obj = elem.find(APP + "adressen")
            if obj is None:
                raise ValueError("Unexpected feature type")
            row = {k: (obj.findtext(APP + k) or "").strip() for k in FIELDS[:-2]}
            ags = "".join(row[k] for k in ("lan","rbz","krs","gmd"))
            if not row["uuid"] or row["uuid"] in ids or ags not in ("04011000","04012000"):
                raise ValueError("Invalid or duplicate UUID or municipality")
            if [len(row[k]) for k in ("lan","rbz","krs","gmd")] != [2,1,2,3]:
                raise ValueError("Invalid AGS field widths")
            point = obj.find(APP + "geom/" + GML + "Point")
            if point is None or point.get("srsName") != "EPSG:25832":
                raise ValueError("Unexpected point CRS")
            coords = (point.findtext(GML + "pos") or "").split()
            if len(coords) != 2:
                raise ValueError("Expected 2D coordinates")
            row["ostwert"], row["nordwert"] = coords
            writer.writerow(row)
            ids.add(row["uuid"])
            municipalities[ags] += 1
            root.remove(elem)
    if len(ids) != expected:
        raise ValueError(f"Expected {expected}, got {len(ids)}")
    report = dict(expected=expected, exported=len(ids), municipalities=dict(municipalities),
                  source_sha256=digest(src), sha256=digest(tmp), complete=True)
    tmp.replace(target)
    target.with_suffix(".quality.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
    return report

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--expected", type=int, required=True)
    a = p.parse_args()
    convert(a.file,a.output,a.expected)
