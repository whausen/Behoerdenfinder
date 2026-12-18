#!/usr/bin/env python3
"""Download Saarland INSPIRE addresses using observed STARTINDEX support."""
import argparse
import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlencode

BASE = "https://geoportal.saarland.de/gdi-sl/inspirewfs_Adressen_Hauskoordinaten"
WFS = "{http://www.opengis.net/wfs/2.0}"
AD = "{http://inspire.ec.europa.eu/schemas/ad/4.0}"
GML = "{http://www.opengis.net/gml/3.2}"
TYPES = ("Address", "AdminUnitName", "PostalDescriptor", "ThoroughfareName")

def request(path, kind, **kwargs):
    params = dict(SERVICE="WFS", VERSION="2.0.0", REQUEST="GetFeature",
                  TYPENAMES="ad:"+kind, **kwargs)
    subprocess.run(["curl", "-fsSL", "--retry", "2", "--retry-delay", "5",
                    "--max-time", "600", "-o", str(path),
                    BASE+"?"+urlencode(params)], check=True)

def hits(folder, kind):
    path = folder / ("hits-"+kind+".xml")
    tmp = path.with_suffix(".tmp")
    request(tmp, kind, RESULTTYPE="hits")
    root = ET.parse(tmp).getroot()
    if root.tag != WFS+"FeatureCollection":
        raise ValueError("Invalid hits response")
    n = int(root.attrib["numberMatched"])
    tmp.replace(path)
    return n

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def identifiers(path, kind):
    ctx = ET.iterparse(path, events=("start","end"))
    _, root = next(ctx)
    if root.tag != WFS+"FeatureCollection":
        raise ValueError("Invalid FeatureCollection: "+str(path))
    ids = set()
    for event, elem in ctx:
        if event == "end" and elem.tag == WFS+"member":
            obj = elem.find(AD+kind)
            if obj is None:
                raise ValueError("Unexpected feature type")
            ident = obj.get(GML+"id")
            if not ident or ident in ids:
                raise ValueError("Missing or repeated gml:id: "+str(ident))
            ids.add(ident)
            root.remove(elem)
    return ids

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=15000)
    args = parser.parse_args()
    if not 1 <= args.limit <= 15000:
        parser.error("--limit must be 1..15000")
    folder = args.folder
    folder.mkdir(parents=True, exist_ok=True)
    expected = {kind: hits(folder, kind) for kind in TYPES}
    manifest = folder/"paging-manifest.json"
    data = dict(expected=expected, limit=args.limit, complete=False, pages={})
    if manifest.exists():
        old = json.loads(manifest.read_text())
        if old["expected"] != expected or old["limit"] != args.limit:
            raise ValueError("Reference counts or page size changed; use a new snapshot folder")
        data["pages"] = old["pages"]
    def save():
        tmp = manifest.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(manifest)
    save()
    # Existing reference files were downloaded with default count 15000.
    # Reuse only after full count and ID validation.
    for kind in TYPES:
        n = expected[kind]
        seen = set()
        out = folder/"paging"/kind
        out.mkdir(parents=True, exist_ok=True)
        for start in range(0,n,args.limit):
            count = min(args.limit,n-start)
            key = f"{kind}:{start}"
            path = out/f"{start:09d}.gml"
            entry = data["pages"].get(key)
            legacy = None
            if kind in ("AdminUnitName","PostalDescriptor") and start == 0 and n <= args.limit:
                legacy = folder/(kind+".gml")
            elif kind == "ThoroughfareName" and args.limit == 15000:
                legacy = folder/("ThoroughfareName.gml.part" if start==0 else f"ThoroughfareName-{start}.gml.part")
            if entry and path.exists() and digest(path)==entry["sha256"]:
                ids = identifiers(path,kind)
            elif legacy and legacy.exists():
                ids = identifiers(legacy,kind)
                if len(ids)!=count:
                    raise ValueError("Legacy page count mismatch: "+str(legacy))
                import shutil
                tmp = path.with_suffix(".part")
                shutil.copyfile(legacy,tmp)
                tmp.replace(path)
            else:
                tmp = path.with_suffix(".part")
                request(tmp,kind,COUNT=count,STARTINDEX=start)
                ids = identifiers(tmp,kind)
                if len(ids)!=count or seen.intersection(ids):
                    raise ValueError("Page count or overlap mismatch: "+str(tmp))
                tmp.replace(path)
            if len(ids)!=count or seen.intersection(ids):
                raise ValueError("Page count or overlap mismatch: "+str(path))
            seen.update(ids)
            data["pages"][key] = dict(file=str(path.relative_to(folder)),
                                      count=len(ids),sha256=digest(path))
            save()
            print(kind,start,len(ids),"Unique:",len(seen),flush=True)
        if len(seen)!=n:
            raise ValueError("Unique count mismatch: "+kind)
    final = {kind: hits(folder,kind) for kind in TYPES}
    data["final"] = final
    data["complete"] = expected==final
    save()
    print("Initial:",expected,"Final:",final,flush=True)
    if not data["complete"]:
        raise SystemExit("Counts changed; do not import")
    print("STATUS: VOLLSTAENDIG",flush=True)

if __name__ == "__main__":
    main()
