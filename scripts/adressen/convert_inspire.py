#!/usr/bin/env python3
"""Resolve INSPIRE AD 4.0 component references into a validated address CSV."""
import argparse
import csv
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import urlsplit, unquote

AD = "{http://inspire.ec.europa.eu/schemas/ad/4.0}"
GML = "{http://www.opengis.net/gml/3.2}"
GN = "{http://inspire.ec.europa.eu/schemas/gn/4.0}"
BASE = "{http://inspire.ec.europa.eu/schemas/base/3.3}"
XL = "{http://www.w3.org/1999/xlink}"
KINDS = {"Address", "AdminUnitName", "ThoroughfareName", "PostalDescriptor", "AddressAreaName"}
FIELDS = ("source_id gml_id ags ort strasse hausnummer hausnummerzusatz plz "
          "x y epsg hausnummer_original component_refs unresolved_refs").split()
STATES = {"ni": ("03", 25832), "sl": ("10", 4258), "th": ("16", 25832)}

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def kind_of(elem):
    return elem.tag[len(AD):] if elem.tag.startswith(AD) else ""

def stream(src):
    stack = []
    for event, elem in ET.iterparse(src, events=("start", "end")):
        if event == "start":
            stack.append(elem)
            continue
        kind = kind_of(elem)
        if kind in KINDS and not any(kind_of(p) in KINDS for p in stack[:-1]):
            yield kind, elem
            if len(stack) > 1:
                stack[-2].remove(elem)
            elem.clear()
        elif len(stack) == 2:
            stack[-2].remove(elem)
            elem.clear()
        stack.pop()

def objects(path):
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".gml")]
            if len(names) != 1:
                raise ValueError("Expected one GML file in archive")
            with archive.open(names[0]) as src:
                yield from stream(src)
    else:
        yield from stream(path)

def value(elem, name):
    return (elem.findtext(AD + name) or "").strip()

def reference_key(uri):
    u = urlsplit(uri)
    return unquote(u.fragment or u.path.rstrip("/").rsplit("/", 1)[-1])

def unique(values):
    vals = set(v for v in values if v)
    return next(iter(vals)) if len(vals) == 1 else ""

def reference(kind, e, state):
    gid = e.get(GML + "id")
    if not gid:
        raise ValueError("Missing component gml:id")
    names = [(x.text or "").strip() for x in e.iter(GN + "text")]
    name = unique(names)
    code = ""
    if kind == "AdminUnitName":
        alt = value(e, "alternativeIdentifier")
        candidate = gid.removeprefix("AdminUnitName_")
        a = alt if re.fullmatch(state + r"[0-9]{6}", alt) else ""
        b = candidate if re.fullmatch(state + r"[0-9]{6}", candidate) else ""
        if a and b and a != b:
            raise ValueError("Conflicting municipality code in " + gid)
        code = a or b
    if kind == "PostalDescriptor":
        name = value(e, "postCode")
    identifier = (e.findtext(GML + "identifier") or "").strip()
    keys = {gid}
    if identifier:
        keys.update((identifier, reference_key(identifier)))
    return keys, (kind, name, code)

def address(e, refs, state, epsg, counts, allow_empty_geometry=False):
    gid = e.get(GML + "id") or ""
    sid = (e.findtext(GML + "identifier") or "").strip() or gid
    if not sid or not gid:
        raise ValueError("Missing address identifier")
    positions = e.findall(AD + "position/" + AD + "GeographicPosition")
    defaults = [p for p in positions if value(p, "default").lower() in ("true", "1")]
    selected = defaults or positions
    if len(selected) != 1:
        raise ValueError("Missing or ambiguous address point: " + gid)
    points = selected[0].findall(".//" + GML + "Point")
    geometry = selected[0].find(AD + "geometry")
    empty = (not points and geometry is not None and not len(geometry)
             and not geometry.attrib and not (geometry.text or "").strip())
    if allow_empty_geometry and empty:
        x = y = ""
    else:
        if len(points) != 1:
            raise ValueError("Expected one point: " + gid)
        point = points[0]
        crs = point.get("srsName", "")
        if not re.fullmatch(r"(?:urn:ogc:def:crs:EPSG::|http://www.opengis.net/def/crs/[Ee][Pp][Ss][Gg]/0/|EPSG:)" + str(epsg), crs):
            raise ValueError("Unexpected CRS: " + crs)
        xy = list(map(float, (point.findtext(GML + "pos") or "").split()))
        if len(xy) != 2 or not all(math.isfinite(v) for v in xy):
            raise ValueError("Invalid 2D coordinates: " + gid)
        if epsg == 4258:
            # GML EPSG:4258 is latitude, longitude; CSV is longitude, latitude.
            y, x = xy
            if not (5 < x < 16 and 47 < y < 56):
                raise ValueError("Invalid geographic axis order: " + gid)
        else:
            x, y = xy
            if not (100000 < x < 1000000 and 5000000 < y < 6200000):
                raise ValueError("Invalid UTM32 coordinates: " + gid)
    nums, extensions = [], []
    for d in e.iter(AD + "LocatorDesignator"):
        t = d.find(AD + "type")
        typ = (t.get(XL + "href", "") if t is not None else "").rstrip("/").rsplit("/", 1)[-1]
        val = value(d, "designator")
        if typ == "addressNumber" and val:
            nums.append(val)
        elif typ == "addressNumberExtension" and val:
            extensions.append(val)
    nums = list(dict.fromkeys(nums))
    extensions = list(dict.fromkeys(extensions))
    raw = ";".join(nums)
    if extensions:
        raw = (raw + " " + ";".join(extensions)).strip()
    m = re.fullmatch(r"([0-9]+)\s*([a-zA-Z]?)", raw)
    hnr, suffix = (m.group(1), m.group(2)) if m else (raw, "")
    if raw and not m:
        counts["nonstandard_house_number"] += 1
    links, unresolved, streets, postcodes, municipalities = [], [], [], [], []
    for c in e.findall(AD + "component"):
        href = c.get(XL + "href", "")
        if not href:
            continue
        links.append(href)
        v = refs.get(href) or refs.get(reference_key(href))
        if v is None:
            unresolved.append(href)
            continue
        k, name, code = v
        if k == "ThoroughfareName":
            streets.append(name)
        elif k == "PostalDescriptor":
            postcodes.append(name)
        elif k == "AdminUnitName" and code:
            municipalities.append((code, name))
    ags = unique(c for c,n in municipalities)
    ort = unique(n for c,n in municipalities if c == ags) if ags else ""
    street = unique(streets)
    plz = unique(postcodes)
    if len(set(c for c,n in municipalities)) > 1:
        counts["ambiguous_municipality"] += 1
    return dict(zip(FIELDS, (sid, gid, ags, ort, street, hnr, suffix, plz, x, y, epsg,
                            raw, json.dumps(links, ensure_ascii=False),
                            json.dumps(unresolved, ensure_ascii=False))))

def validate_ni_street_collection(path):
    """Distinguish WFS wrappers from actual street features in the NI snapshot."""
    wfs = "{http://www.opengis.net/wfs/2.0}"
    context = ET.iterparse(path, events=("start", "end"))
    _, root = next(context)
    if root.tag != wfs + "FeatureCollection":
        raise ValueError("Not a WFS FeatureCollection: " + str(path))
    declared = int(root.get("numberReturned", "-1"))
    members = features = 0
    empty = []
    for event, elem in context:
        if event != "end" or elem.tag != wfs + "member":
            continue
        members += 1
        if not len(elem):
            empty.append(dict(elem.attrib))
        elif len(elem) == 1 and elem[0].tag == AD + "ThoroughfareName":
            features += 1
        else:
            raise ValueError("Unexpected NI street member structure")
        root.remove(elem)
    if members != 491535 or features != declared or features != 491526 or len(empty) != 9:
        raise ValueError(f"NI street snapshot mismatch: members={members}, features={features}, "
                         f"numberReturned={declared}, empty={len(empty)}")
    return dict(wfs_members=members, number_returned=declared, street_features=features,
                empty_members=len(empty), empty_member_attributes=empty)

def files(folder, land, expected):
    refs, addresses, expected_refs = [], [], {}
    checks = {}
    if land == "ni":
        m = json.loads((folder/"download-manifest.json").read_text())
        if not m.get("complete") or m["expected"] != expected or m["unique"] != expected:
            raise ValueError("Niedersachsen download manifest incomplete or count mismatch")
        for entry in m["tiles"].values():
            p = folder/entry["file"]
            addresses.append((p, entry["count"]))
            checks[p] = entry["sha256"]
        refs = [(folder/"AdminUnitName.gml", 1202), (folder/"ThoroughfareName.gml", 491526)]
        expected_refs = {"AdminUnitName": 1202, "ThoroughfareName": 491526}
    elif land == "sl":
        m = json.loads((folder/"paging-manifest.json").read_text())
        if not m.get("complete") or m["expected"] != m["final"] or m["expected"]["Address"] != expected:
            raise ValueError("Saarland download manifest incomplete or count mismatch")
        for key, entry in m["pages"].items():
            p = folder/entry["file"]
            (addresses if key.startswith("Address:") else refs).append((p,entry["count"]))
            checks[p] = entry["sha256"]
        expected_refs = {k:v for k,v in m["expected"].items() if k != "Address"}
    else:
        p = folder/"ad_25832.zip"
        refs = [(p,None)]
        addresses = [(p,expected)]
        expected_refs = {"AdminUnitName":629,"ThoroughfareName":36253}
    hashes = {}
    for p in {p for p,_ in refs+addresses}:
        h = digest(p)
        if p in checks and h != checks[p]:
            raise ValueError("Input checksum mismatch: "+str(p))
        hashes[str(p.relative_to(folder))] = h
    return refs, addresses, expected_refs, hashes

def resolve_component_conflict(previous, current):
    """Prefer a regular street name only over its explicitly marked dummy twin."""
    if previous[0] == current[0] == "ThoroughfareName" and previous[2] == current[2]:
        if previous[1] and current[1] == previous[1] + " (Dummy)":
            return previous
        if current[1] and previous[1] == current[1] + " (Dummy)":
            return current
    return None

def convert(folder, land, expected, expected_without_geometry=0):
    if not 0 <= expected_without_geometry < expected or (expected_without_geometry and land != 'th'):
        raise ValueError('Explicit empty geometry allowance is only supported for Thüringen')
    state, epsg = STATES[land]
    ref_files, addr_files, expected_refs, hashes = files(folder,land,expected)
    layout = validate_ni_street_collection(folder/"ThoroughfareName.gml") if land == "ni" else None
    if layout:
        print("NI street WFS members:", layout["wfs_members"], "features:", layout["street_features"],
              "empty:", layout["empty_members"], flush=True)
    refs, ref_counts, counts = {}, Counter(), Counter()
    dummy_resolutions, conflicts = {}, {}
    for path, target in ref_files:
        n = 0
        for kind, obj in objects(path):
            if kind == "Address":
                continue
            keys, item = reference(kind,obj,state)
            for key in sorted(keys):
                previous = refs.get(key)
                if previous is not None and previous != item:
                    resolved = resolve_component_conflict(previous, item) if land == "ni" else None
                    if resolved is None:
                        conflicts.setdefault(key, set()).update((previous, item))
                        continue
                    gid = obj.get(GML + "id")
                    dummy_resolutions[gid] = {
                        "gml_id": gid,
                        "names": sorted({previous[1], item[1]}),
                        "chosen": resolved[1],
                    }
                    refs[key] = resolved
                else:
                    refs[key] = item
            ref_counts[kind] += 1
            n += 1
        if target is not None and n != target:
            raise ValueError(f"Reference file count mismatch: {path}; expected={target}, read={n}")
    if dict(ref_counts) != expected_refs:
        raise ValueError("Reference count mismatch: "+str(dict(ref_counts)))
    if conflicts:
        conflict_file = folder / f"reference-conflicts-{land}.json"
        conflict_file.write_text(json.dumps(
            {key: sorted(items) for key, items in sorted(conflicts.items())},
            indent=2, ensure_ascii=False
        )+"\n", encoding="utf-8")
        raise ValueError(f"{len(conflicts)} ambiguous component keys; see {conflict_file}")
    counts["dummy_street_resolutions"] = len(dummy_resolutions)
    print("Components:",dict(ref_counts),flush=True)
    print("Resolved dummy street identifiers:",len(dummy_resolutions),flush=True)
    target = folder/f"adressen-{land}-inspire.csv"
    tmp = target.with_suffix(".csv.part")
    missing_target = folder/f"adressen-{land}-without-geometry.csv"
    missing_tmp = missing_target.with_suffix(".csv.part")
    missing_context = (missing_tmp.open("w", encoding="utf-8", newline="")
                       if expected_without_geometry else nullcontext(None))
    seen = {}
    with tmp.open("w",encoding="utf-8",newline="") as out, missing_context as missing_out:
        writer=csv.DictWriter(out,fieldnames=FIELDS,delimiter=";")
        writer.writeheader()
        missing_writer = csv.DictWriter(missing_out, fieldnames=FIELDS, delimiter=";") if missing_out else None
        if missing_writer:
            missing_writer.writeheader()
        for path, target_count in addr_files:
            n=0
            for kind,obj in objects(path):
                if kind != "Address":
                    continue
                n+=1
                row=address(obj,refs,state,epsg,counts,allow_empty_geometry=bool(expected_without_geometry))
                sid=row["source_id"]
                fingerprint=hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False).encode()).digest()
                if sid in seen:
                    if land != "ni" or seen[sid]!=fingerprint:
                        raise ValueError("Unexpected or conflicting duplicate: "+sid)
                    counts["identical_tile_duplicates"]+=1
                    continue
                seen[sid]=fingerprint
                if row["x"] == "" and row["y"] == "":
                    if missing_writer is None:
                        raise ValueError("Empty address geometry: "+sid)
                    missing_writer.writerow(row)
                    counts["without_geometry"] += 1
                    continue
                writer.writerow(row)
                counts["exported"]+=1
                for k in ("ags","ort","strasse","hausnummer","plz"):
                    counts["without_"+k]+=not bool(row[k])
                counts["with_unresolved_refs"]+=row["unresolved_refs"]!="[]"
                if counts["exported"]%100000==0:
                    print("Exported:",counts["exported"],flush=True)
            if n!=target_count:
                raise ValueError("Address file count mismatch: "+str(path))
    if len(seen)!=expected:
        raise ValueError(f"Expected {expected}, got {len(seen)}")
    if counts["without_geometry"] != expected_without_geometry or counts["exported"] != expected - expected_without_geometry:
        raise ValueError(f"Geometry partition mismatch: exported={counts['exported']}, without_geometry={counts['without_geometry']}, expected_source={expected}, expected_without_geometry={expected_without_geometry}")
    counts["source_total"] = len(seen)
    report=dict(state=state,expected=expected,counts=dict(counts),references=dict(ref_counts),
                geocoded_complete=not expected_without_geometry,
                expected_without_geometry=expected_without_geometry,
                source_sha256=hashes,sha256=digest(tmp),complete=True,
                reference_quality={"dummy_street_resolutions": list(dummy_resolutions.values()),
                                   "ni_street_wfs_layout": layout})
    if expected_without_geometry:
        report["without_geometry_file"] = missing_target.name
        report["without_geometry_sha256"] = digest(missing_tmp)
        missing_tmp.replace(missing_target)
    tmp.replace(target)
    (folder/f"quality-{land}-inspire.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in ("source_sha256", "reference_quality")},indent=2))
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--land",choices=STATES,required=True)
    p.add_argument("--expected",type=int,required=True)
    p.add_argument("--expected-without-geometry", type=int, default=0,
                   help="Explicit expected count of empty geometries in the TH source; preserved separately")
    a=p.parse_args()
    convert(a.folder,a.land,a.expected,a.expected_without_geometry)
