#!/usr/bin/env python3
"""Archive every advertised feature type of the public GN-DE WFS with count checks."""
import argparse
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from audit_districts import GN_URL, write_json

WFS = "{http://www.opengis.net/wfs/2.0}"
GML = "{http://www.opengis.net/gml/3.2}"
MAX_BYTES=128*1024*1024


def fetch(folder, filename, **params):
    url=GN_URL+"?"+urllib.parse.urlencode(dict(service="WFS",version="2.0.0",**params))
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url,timeout=180) as response:
                data=response.read(MAX_BYTES+1)
            break
        except (urllib.error.URLError, TimeoutError) as exc:
            if isinstance(exc,urllib.error.HTTPError) and exc.code not in (408,429,500,502,503,504):
                raise
            if attempt==2:
                raise
            print("Wiederhole:",filename,str(exc),flush=True)
            time.sleep(2**(attempt+1))
    if len(data)>MAX_BYTES:
        raise ValueError(f"{filename}: response exceeds byte limit")
    path=folder/filename
    part=path.with_suffix(path.suffix+".part")
    part.write_bytes(data)
    part.replace(path)
    root=ET.fromstring(data)
    if root.tag.endswith(("ExceptionReport","ServiceExceptionReport")):
        raise ValueError(f"WFS exception: {path}")
    return root,dict(file=filename,url=url,sha256=hashlib.sha256(data).hexdigest(),
                     bytes=len(data),response_timestamp=root.get("timeStamp"))


def feature_types(root):
    if root.tag!=WFS+"WFS_Capabilities":
        raise ValueError("Not a WFS 2.0 capabilities document")
    names=[e.findtext(WFS+"Name") for e in root.findall(".//"+WFS+"FeatureType")]
    if not names or len(set(names))!=len(names) or any(
        not n or not re.fullmatch(r"[A-Za-z_][\w.-]*:[A-Za-z_][\w.-]*",n) for n in names
    ):
        raise ValueError("Missing or invalid advertised type names")
    if "gn:GnObjekt" not in names:
        raise ValueError("GN-DE GnObjekt not advertised")
    return sorted(names)


def number(root,key,allow_unknown=False):
    value=root.get(key)
    if allow_unknown and value=="unknown":
        return None
    if not value or not re.fullmatch(r"[0-9]+",value):
        raise ValueError(f"Missing/non-numeric {key}: {value!r}")
    return int(value)


def hits_count(root):
    if root.tag!=WFS+"FeatureCollection" or number(root,"numberReturned")!=0:
        raise ValueError("Unexpected hits response")
    return number(root,"numberMatched")


def page_ids(root, typename, total, remaining, size, allow_page_number_matched=False):
    if root.tag!=WFS+"FeatureCollection":
        raise ValueError("Not a WFS FeatureCollection")
    matched=number(root,"numberMatched",allow_unknown=True)
    returned=number(root,"numberReturned")
    if matched is not None and matched!=total:
        if not (allow_page_number_matched and matched==returned):
            raise ValueError(f"{typename}: numberMatched={matched}, expected total={total}, numberReturned={returned}")
    members=root.findall(WFS+"member")
    if not 0<returned<=min(remaining,size) or returned!=len(members):
        raise ValueError("Unexpected page size or missing members")
    ids=[]
    for m in members:
        if len(m)!=1 or m[0].tag.split("}")[-1]!=typename.split(":")[-1]:
            raise ValueError("Unexpected top-level feature type")
        oid=m[0].get(GML+"id")
        if not oid:
            raise ValueError("Missing gml:id")
        ids.append(oid)
    if len(set(ids))!=len(ids):
        raise ValueError("Duplicate gml:id on page")
    return ids


def check_end_page(root, typename, total):
    """For the observed page-local count variant, prove the final offset is empty."""
    if (root.tag!=WFS+"FeatureCollection" or number(root,"numberReturned")!=0
            or root.findall(WFS+"member")
            or number(root,"numberMatched",allow_unknown=True) not in (0,total,None)):
        raise ValueError(f"{typename}: unexpected response beyond expected final offset")


def download(folder, size, allow_page_number_matched=False):
    manifest=dict(status="in_progress",endpoint=GN_URL,
         started_at=datetime.now(timezone.utc).isoformat(),license="dl-de/by-2-0",
         attribution="© GeoBasis-DE / BKG, Statistisches Bundesamt (Destatis) (Jahr des Datenbezugs siehe Dienstmetadaten)",
         product="https://gdz.bkg.bund.de/index.php/default/open-data/wfs-geographische-namen-gn-de-wfs-gnde.html",
         scope="All feature types advertised by the public WFS; not licensed full/flat products",
         page_size=size,allow_page_number_matched=allow_page_number_matched,types={},notes=["Raw GML only; no database import or name mapping.",
            "Count and identity checks are not a server-side snapshot guarantee.",
            "BBox geometries are not administrative district boundaries.",
            "Data vintage is not inferred from HTTP download timestamps."])
    write_json(folder/"manifest.json",manifest)
    try:
        cap,manifest["capabilities"]=fetch(folder,"capabilities.xml",request="GetCapabilities")
        names=feature_types(cap)
        _,manifest["schema"]=fetch(folder,"schema.xml",request="DescribeFeatureType")
        manifest["feature_types"]=names
        # Capture counts for all types before any pages, and repeat after all pages.
        for name in names:
            sub=folder/name.replace(":","_")
            sub.mkdir()
            root,meta=fetch(sub,"hits-before.xml",request="GetFeature",typeNames=name,resultType="hits")
            manifest["types"][name]=dict(expected=hits_count(root),hits_before=meta,pages=[],received=0)
            print(name,"erwartet:",manifest["types"][name]["expected"],flush=True)
        write_json(folder/"manifest.json",manifest)
        for name in names:
            sub=folder/name.replace(":","_")
            info=manifest["types"][name]
            total=info["expected"]
            seen=set()
            offset=0
            info["page_local_number_matched"]=False
            while offset<total:
                root,meta=fetch(sub,f"page-{offset:09d}.gml",request="GetFeature",
                                typeNames=name,count=size,startIndex=offset)
                ids=page_ids(root,name,total,total-offset,size,allow_page_number_matched)
                matched=number(root,"numberMatched",allow_unknown=True)
                if matched is not None and matched!=total:
                    if not info["page_local_number_matched"]:
                        print(f"{name}: Seitenlokales numberMatched={matched}; Sollzahl aus hits={total}",flush=True)
                    info["page_local_number_matched"]=True
                if seen.intersection(ids):
                    raise ValueError(f"{name}: repeated feature ID across pages; paging not reliable")
                seen.update(ids)
                meta.update(start_index=offset,returned=len(ids),number_matched=matched)
                info["pages"].append(meta)
                offset+=len(ids)
                info["received"]=offset
                write_json(folder/"manifest.json",manifest)
                print(f"{name}: {offset}/{total}",flush=True)
                time.sleep(0.10)
            info["unique_ids"]=len(seen)
            # An independently requested last page must match the original last page IDs.
            if info["pages"]:
                last=info["pages"][-1]
                root,meta=fetch(sub,"last-page-check.gml",request="GetFeature",
                       typeNames=name,count=size,startIndex=last["start_index"])
                ids=page_ids(root,name,total,last["returned"],size,allow_page_number_matched)
                original=ET.parse(sub/last["file"]).getroot()
                if ids!=page_ids(original,name,total,last["returned"],size,allow_page_number_matched):
                    raise ValueError(f"{name}: unstable last-page ordering")
                meta["number_matched"]=number(root,"numberMatched",allow_unknown=True)
                info["last_page_check"]=meta
                if meta["number_matched"] not in (None,total):
                    info["page_local_number_matched"]=True
            if info["page_local_number_matched"]:
                root,meta=fetch(sub,"end-page-check.gml",request="GetFeature",
                                typeNames=name,count=1,startIndex=total)
                check_end_page(root,name,total)
                meta.update(start_index=total,returned=0,number_matched=number(root,"numberMatched",allow_unknown=True))
                info["end_page_check"]=meta
                print(f"{name}: Endposition {total} ist leer",flush=True)
            write_json(folder/"manifest.json",manifest)
        for name in names:
            sub=folder/name.replace(":","_")
            root,meta=fetch(sub,"hits-after.xml",request="GetFeature",typeNames=name,resultType="hits")
            info=manifest["types"][name]
            info.update(hits_after=meta,expected_after=hits_count(root))
            if not info["expected"]==info["expected_after"]==info["received"]==info["unique_ids"]:
                raise ValueError(f"{name}: final completeness check failed")
        cap,manifest["capabilities_after"]=fetch(folder,"capabilities-after.xml",request="GetCapabilities")
        if feature_types(cap)!=names:
            raise ValueError("Advertised feature types changed during download")
        manifest.update(status="count_verified",finished_at=datetime.now(timezone.utc).isoformat(),
                        total_features=sum(t["received"] for t in manifest["types"].values()))
    except Exception as exc:
        manifest.update(status="failed",error=str(exc),finished_at=datetime.now(timezone.utc).isoformat())
        write_json(folder/"manifest.json",manifest)
        raise
    write_json(folder/"manifest.json",manifest)
    print("GN-DE geprüft:",manifest["total_features"],"Features in",len(names),"FeatureTypes",flush=True)
    print("Manifest:",folder/"manifest.json",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",required=True,type=Path)
    parser.add_argument("--page-size",type=int,default=1000)
    parser.add_argument("--allow-page-number-matched",action="store_true",
                        help="GN-DE compatibility: accept numberMatched equal to page count; retain hits and ID checks")
    args=parser.parse_args()
    if not 1<=args.page_size<=5000:
        parser.error("--page-size must be between 1 and 5000")
    args.output_dir.mkdir(parents=True,exist_ok=False)
    download(args.output_dir,args.page_size,args.allow_page_number_matched)


if __name__=="__main__":
    main()
