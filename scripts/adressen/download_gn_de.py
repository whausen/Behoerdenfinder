#!/usr/bin/env python3
"""Archive every advertised feature type of the public GN-DE WFS with count checks."""
import argparse
import hashlib
import http.client
import fcntl
import uuid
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
    for attempt in range(6):
        try:
            with urllib.request.urlopen(url,timeout=180) as response:
                data=response.read(MAX_BYTES+1)
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead, http.client.RemoteDisconnected) as exc:
            if isinstance(exc,urllib.error.HTTPError) and exc.code not in (408,429,500,502,503,504):
                raise
            if attempt==5:
                raise
            delay=2**(attempt+1)
            if isinstance(exc,urllib.error.HTTPError):
                retry_after=exc.headers.get("Retry-After","") if exc.headers else ""
                if retry_after.isdigit():
                    delay=max(delay,min(int(retry_after),300))
            print(f"Wiederhole: {filename} ({attempt+1}/5) nach {delay}s: {exc}",flush=True)
            time.sleep(delay)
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


def archived_xml(folder, meta, expected_file=None):
    """Check archived bytes before parsing; never trust a checkpoint blindly."""
    name=meta["file"]
    if Path(name).name!=name or (expected_file is not None and name!=expected_file):
        raise ValueError(f"Unexpected archived filename: {name}")
    data=(folder/name).read_bytes()
    if len(data)!=meta["bytes"] or hashlib.sha256(data).hexdigest()!=meta["sha256"]:
        raise ValueError(f"Archived size/checksum mismatch: {folder/name}")
    return ET.fromstring(data)


def restore_pages(sub, name, info, size, allow_page_number_matched):
    total=info["expected"]
    seen=set()
    offset=0
    local_count=False
    for meta in info["pages"]:
        if meta["start_index"]!=offset:
            raise ValueError(f"{name}: checkpoint gap at {offset}")
        root=archived_xml(sub,meta,f"page-{offset:09d}.gml")
        ids=page_ids(root,name,total,total-offset,size,allow_page_number_matched)
        matched=number(root,"numberMatched",allow_unknown=True)
        if meta["returned"]!=len(ids) or meta["number_matched"]!=matched:
            raise ValueError(f"{name}: checkpoint metadata differs at {offset}")
        if seen.intersection(ids):
            raise ValueError(f"{name}: duplicate archived feature ID at {offset}")
        seen.update(ids)
        offset+=len(ids)
        local_count|=matched is not None and matched!=total
    if offset!=info["received"]:
        raise ValueError(f"{name}: checkpoint count differs from archived pages")
    if "unique_ids" in info and info["unique_ids"]!=offset:
        raise ValueError(f"{name}: checkpoint unique count differs")
    return offset,seen,local_count


def resume_preflight(folder, manifest, size, allow_page_number_matched, prefix):
    if (manifest["status"] not in ("failed","in_progress")
            or manifest["endpoint"]!=GN_URL or manifest["page_size"]!=size
            or manifest.get("allow_page_number_matched",False)!=allow_page_number_matched):
        raise ValueError("Resume requires an incomplete archive with identical endpoint and options")
    names=feature_types(archived_xml(folder,manifest["capabilities"],"capabilities.xml"))
    archived_xml(folder,manifest["schema"],"schema.xml")
    if names!=manifest["feature_types"] or set(names)!=set(manifest["types"]):
        raise ValueError("Resume requires a complete initial hits inventory")
    # Keep original manifests, responses and preflight evidence on every retry.
    cap,cap_meta=fetch(folder,prefix+"capabilities.xml",request="GetCapabilities")
    if feature_types(cap)!=names:
        raise ValueError("Advertised feature types changed since archive started")
    _,schema_meta=fetch(folder,prefix+"schema.xml",request="DescribeFeatureType")
    if schema_meta["sha256"]!=manifest["schema"]["sha256"]:
        raise ValueError("DescribeFeatureType changed since archive started")
    evidence=dict(capabilities=cap_meta,schema=schema_meta,types={})
    # Validate all existing pages and current counts before downloading new pages.
    for name in names:
        sub=folder/name.replace(":","_")
        info=manifest["types"][name]
        total=info["expected"]
        if hits_count(archived_xml(sub,info["hits_before"],"hits-before.xml"))!=total:
            raise ValueError(f"{name}: archived hits disagree")
        offset,seen,_=restore_pages(sub,name,info,size,allow_page_number_matched)
        del seen
        root,meta=fetch(sub,prefix+"hits.xml",request="GetFeature",typeNames=name,resultType="hits")
        if hits_count(root)!=total:
            raise ValueError(f"{name}: hits changed since archive started")
        checks=[]
        pages=info["pages"]
        # Compare first, middle and last persisted page IDs with the current endpoint.
        for index in sorted({0,len(pages)//2,len(pages)-1}) if pages else []:
            saved=pages[index]
            start=saved["start_index"]
            root,check=fetch(sub,prefix+f"probe-{start:09d}.gml",request="GetFeature",
                             typeNames=name,count=size,startIndex=start)
            current=page_ids(root,name,total,total-start,size,allow_page_number_matched)
            original=archived_xml(sub,saved)
            if current!=page_ids(original,name,total,total-start,size,allow_page_number_matched):
                raise ValueError(f"{name}: stored page IDs changed at {start}")
            # Ignore response envelope timestamps; check member payloads as well.
            def payload(doc):
                return [ET.canonicalize(ET.tostring(m,encoding="unicode")) for m in doc.findall(WFS+"member")]
            if payload(root)!=payload(original):
                raise ValueError(f"{name}: stored page content changed at {start}")
            checks.append(check)
        evidence["types"][name]=dict(hits=meta,probes=checks,validated=offset)
        print(f"{name}: {offset}/{total} archivierte Objekte geprüft",flush=True)
    return evidence


def download(folder, size, allow_page_number_matched=False, resume=False):
    prefix=""
    if resume:
        prefix="resume-"+uuid.uuid4().hex[:12]+"-"
        old=(folder/"manifest.json").read_bytes()
        manifest=json.loads(old)
        (folder/(prefix+"manifest-before.json")).write_bytes(old)
        evidence=resume_preflight(folder,manifest,size,allow_page_number_matched,prefix)
        manifest.setdefault("resume_history",[]).append(dict(at=datetime.now(timezone.utc).isoformat(),prefix=prefix,**evidence))
        manifest.update(status="in_progress")
        manifest.pop("error",None)
        manifest.pop("finished_at",None)
    else:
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
        if resume:
            names=manifest["feature_types"]
        else:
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
            if resume:
                offset,seen,local_count=restore_pages(sub,name,info,size,allow_page_number_matched)
                info["page_local_number_matched"]=local_count
                # These are regenerated at the end of the current attempt.
                for field in ("unique_ids","last_page_check","end_page_check","hits_after","expected_after"):
                    info.pop(field,None)
                if offset:
                    print(f"{name}: Fortsetzung ab {offset}/{total}",flush=True)
            else:
                seen=set()
                offset=0
                info["page_local_number_matched"]=False
            while offset<total:
                page_file=f"page-{offset:09d}.gml"
                if resume and (sub/page_file).exists():
                    # Preserve a crash-window page not committed to the manifest.
                    (sub/page_file).rename(sub/(prefix+"uncommitted-"+page_file))
                root,meta=fetch(sub,page_file,request="GetFeature",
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
                root,meta=fetch(sub,prefix+"last-page-check.gml",request="GetFeature",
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
                root,meta=fetch(sub,prefix+"end-page-check.gml",request="GetFeature",
                                typeNames=name,count=1,startIndex=total)
                check_end_page(root,name,total)
                meta.update(start_index=total,returned=0,number_matched=number(root,"numberMatched",allow_unknown=True))
                info["end_page_check"]=meta
                print(f"{name}: Endposition {total} ist leer",flush=True)
            write_json(folder/"manifest.json",manifest)
        for name in names:
            sub=folder/name.replace(":","_")
            root,meta=fetch(sub,prefix+"hits-after.xml",request="GetFeature",typeNames=name,resultType="hits")
            info=manifest["types"][name]
            info.update(hits_after=meta,expected_after=hits_count(root))
            if not info["expected"]==info["expected_after"]==info["received"]==info["unique_ids"]:
                raise ValueError(f"{name}: final completeness check failed")
        cap,manifest["capabilities_after"]=fetch(folder,prefix+"capabilities-after.xml",request="GetCapabilities")
        if feature_types(cap)!=names:
            raise ValueError("Advertised feature types changed during download")
        manifest.update(status="count_verified",finished_at=datetime.now(timezone.utc).isoformat(),
                        total_features=sum(t["received"] for t in manifest["types"].values()))
    except (Exception,KeyboardInterrupt) as exc:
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
    parser.add_argument("--resume",action="store_true",help="Validate and continue an incomplete existing archive")
    args=parser.parse_args()
    if not 1<=args.page_size<=5000:
        parser.error("--page-size must be between 1 and 5000")
    if not args.resume:
        args.output_dir.mkdir(parents=True,exist_ok=False)
    elif not (args.output_dir/"manifest.json").is_file():
        parser.error("--resume requires an existing archive manifest")
    with (args.output_dir/".download.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another downloader holds the archive lock")
        download(args.output_dir,args.page_size,args.allow_page_number_matched,args.resume)


if __name__=="__main__":
    main()
