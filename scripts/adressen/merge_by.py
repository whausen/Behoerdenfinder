#!/usr/bin/env python3
"""Merge the verified Bavarian LoD2 tile extracts into one CSV."""
import argparse
import csv
import hashlib
import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
import fcntl

M = "{urn:ietf:params:xml:ns:metalink}"
FIELDS = ("source_id gebaeude_id ort strasse hausnummer hausnummerzusatz "
          "ostwert nordwert epsg kachel originaladresse geometriemethode").split()

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def merge(folder):
    with (folder / "download-by.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return merge_locked(folder)

def merge_locked(folder):
    meta = folder / "lod2-by.meta4"
    snapshot = digest(meta)
    quality = json.loads((folder / "quality-by.json").read_text())
    names = [e.get("name") for e in ET.parse(meta).getroot().findall(".//" + M + "file")]
    if not names or len(set(names)) != len(names) or any(
        not n or Path(n).name != n or not n.endswith(".gml") for n in names
    ):
        raise ValueError("Invalid metalink tile names")
    if not (quality.get("complete") is True and not quality.get("failures")
            and quality.get("snapshot") == snapshot
            and all(quality.get(k) == len(names) for k in ("expected", "selected", "completed"))):
        raise ValueError("Download quality report is not complete for this snapshot")
    actual = {p.name for p in (folder / "manifests").glob("*.gml.json")}
    if actual != {n + ".json" for n in names}:
        raise ValueError("Manifest set differs from metalink")
    target = folder / "adressen-by-lod2.csv"
    tmp = target.with_suffix(".csv.part")
    versions = Counter()
    total = 0
    with tmp.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=FIELDS, delimiter=";")
        writer.writeheader()
        for index, name in enumerate(sorted(names), 1):
            manifest = json.loads((folder / "manifests" / (name + ".json")).read_text())
            src = folder / "extracted" / (name + ".csv")
            errors = folder / "extracted" / (name + ".errors.csv")
            if (manifest.get("name") != name or manifest.get("snapshot") != snapshot
                or digest(src) != manifest.get("csv_sha256")
                or digest(errors) != manifest.get("errors_sha256")):
                raise ValueError("Manifest or digest mismatch: " + name)
            versions[manifest["version"]] += 1
            count = 0
            ids = set()
            prefix = Path(name).stem + ":"
            with src.open(encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f, delimiter=";")
                if reader.fieldnames != FIELDS:
                    raise ValueError("Invalid header: " + name)
                for row in reader:
                    sid = row["source_id"]
                    if (None in row or any(v is None for v in row.values())
                        or not sid.startswith(prefix) or sid in ids
                        or row["kachel"] != name or row["epsg"] != "25832"):
                        raise ValueError("Invalid or duplicate tile row: " + name)
                    ids.add(sid)
                    writer.writerow(row)
                    count += 1
            if count != manifest["counts"].get("exported", 0):
                raise ValueError("Tile count mismatch: " + name)
            total += count
            if index % 1000 == 0:
                print(f"{index}/{len(names)} tiles, {total} rows", flush=True)
    if total != quality["counts"]["exported"] or dict(versions) != quality["manifest_versions"]:
        raise ValueError("Aggregate count or version mismatch")
    report = dict(snapshot=snapshot, tiles=len(names), exported=total,
                  manifest_versions=dict(versions), sha256=digest(tmp),
                  file=target.name, complete=True)
    tmp.replace(target)
    report_file = folder / "quality-by-lod2-merge.json"
    report_tmp = report_file.with_suffix(".json.part")
    report_tmp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report_tmp.replace(report_file)
    print(json.dumps(report, indent=2))
    return report

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", required=True, type=Path)
    merge(p.parse_args().folder)
