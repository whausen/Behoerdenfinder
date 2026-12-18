#!/usr/bin/env python3
"""Download, extract and delete temporary Bavarian LoD2 tiles."""
import argparse
import csv
import hashlib
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl

M="{urn:ietf:params:xml:ns:metalink}"
G="{http://www.opengis.net/gml}"
B="{http://www.opengis.net/citygml/building/1.0}"
CRS={
    "urn:adv:crs:ETRS89_UTM32*DE_DHHN2016_NH",
    "urn:adv:crs:ETRS89_UTM32*DE_DHHN92_NH",
}
# Prior version produced identical 2D results for DHHN2016 tiles.
# Only reuse those manifests after the existing snapshot and digest checks.
COMPATIBLE_VERSIONS={"48fbbadcd6ee3d60361a2653fc6ba35c2254eb491b7d366547ba83528c7cb22e"}
FIELDS="source_id gebaeude_id ort strasse hausnummer hausnummerzusatz ostwert nordwert epsg kachel originaladresse geometriemethode".split()
STREET=re.compile(r"^(.+?)\s+(\d+\s*[a-zA-Z]?)$")
NUMBER=re.compile(r"^(\d+)\s*([a-zA-Z]?)$")
def digest(p,algo="sha256"):
    with p.open("rb") as f:
        return hashlib.file_digest(f,algo).hexdigest()
def save(p,obj):
    tmp=p.with_suffix(".part")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(p)
def parse(raw):
    result=[]; errors=[]
    for section in raw.split(";"):
        parts=section.strip().split(",")
        m=STREET.fullmatch(parts[0].strip())
        if not m:
            errors.append(section); continue
        for num in [m.group(2),*parts[1:]]:
            n=NUMBER.fullmatch(num.strip())
            if n: result.append((m.group(1).strip(),n.group(1),n.group(2)))
            else: errors.append(m.group(1)+" "+num)
    return list(dict.fromkeys(result)),errors
def ring(e):
    v=list(map(float,e.find(".//"+G+"posList").text.split()))
    if len(v)%3 or len(v)<12: raise ValueError("Invalid 3D ring")
    return [(v[i],v[i+1]) for i in range(0,len(v),3)]
def parts(g):
    if g.geom_type=="Polygon": yield g
    elif hasattr(g,"geoms"):
        for p in g.geoms: yield from parts(p)
def point_for(e):
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from shapely import make_valid
    polygons=[]
    for ground in e.iter(B+"GroundSurface"):
        for p in ground.iter(G+"Polygon"):
            q=Polygon(ring(p.find(G+"exterior")),[ring(h) for h in p.findall(G+"interior")])
            if not q.is_valid: q=make_valid(q)
            polygons.extend(x for x in parts(q) if x.area>0)
    if not polygons: raise ValueError("No footprint")
    f=unary_union(polygons); p=f.representative_point()
    if not f.contains(p): raise ValueError("Outside footprint")
    return p
def local(e): return e.tag.rsplit("}",1)[-1]
def extract(raw,name,out,err):
    counts=Counter(); stack=[]; crs=set(); ids=set()
    with out.open("w",encoding="utf-8",newline="") as f,err.open("w",encoding="utf-8",newline="") as h:
        w=csv.writer(f,delimiter=";"); ew=csv.writer(h,delimiter=";")
        w.writerow(FIELDS); ew.writerow(["tile","building","type","raw","detail"])
        for event,e in ET.iterparse(raw,events=("start","end")):
            if event=="start":
                if not stack and local(e)!="CityModel": raise ValueError("Not CityModel")
                stack.append(e)
                if e.get("srsName"): crs.add(e.get("srsName"))
                if e.get("srsDimension") not in (None,"3"): raise ValueError("Unexpected dimension")
                continue
            if e.tag==B+"Building":
                counts["buildings"]+=1
                bid=e.get(G+"id")
                if not bid or bid in ids: raise ValueError("Missing or duplicate building ID")
                ids.add(bid); addresses=[]
                for a in e.iter():
                    if local(a)!="Address": continue
                    ort=next((x.text.strip() for x in a.iter() if local(x)=="LocalityName" and x.text),"")
                    addresses.extend((ort,x.text.strip()) for x in a.iter() if local(x)=="ThoroughfareName" and x.text)
                if addresses:
                    counts["addressed_buildings"]+=1
                    try: p=point_for(e); counts["valid_points"]+=1
                    except Exception as ex:
                        p=None; counts["geometry_errors"]+=1
                        ew.writerow([name,bid,"geometry","",str(ex)])
                    seen=set(); idx=0
                    for ort,value in addresses:
                        counts["raw_addresses"]+=1
                        parsed,errors=parse(value)
                        if errors:
                            counts["partial_or_unparsed"]+=1
                            for error in errors: ew.writerow([name,bid,"address",value,error])
                        for street,hnr,adz in parsed:
                            key=(ort,street,hnr,adz)
                            if key in seen: continue
                            seen.add(key); counts["parsed"]+=1
                            if p is None or not ort:
                                counts["not_exported"]+=1
                                ew.writerow([name,bid,"not_exported",value,"Missing geometry or locality"])
                                continue
                            idx+=1
                            w.writerow([f"{Path(name).stem}:{bid}:{idx}",bid,ort,street,hnr,adz,repr(p.x),repr(p.y),25832,name,value,"point_on_surface"])
                            counts["exported"]+=1
                stack[-2].remove(e); e.clear()
            elif len(stack)==2:
                stack[-2].remove(e); e.clear()
            stack.pop()
    if not crs or not crs.issubset(CRS): raise ValueError("Unexpected CRS: "+str(crs))
    return dict(counts)
def process(folder,name,size,url,hashes,snapshot,version):
    manifest=folder/"manifests"/(name+".json")
    out=folder/"extracted"/(name+".csv")
    err=folder/"extracted"/(name+".errors.csv")
    raw=folder/"tmp"/name
    if manifest.exists():
        old=json.loads(manifest.read_text())
        if old.get("snapshot")==snapshot and old.get("version") in ({version}|COMPATIBLE_VERSIONS) and out.exists() and err.exists() and digest(out)==old.get("csv_sha256") and digest(err)==old.get("errors_sha256"):
            raw.unlink(missing_ok=True)
            return old
    if not raw.exists() or raw.stat().st_size!=size:
        tmp=raw.with_suffix(".part")
        subprocess.run(["curl","-fsSL","--retry","3","--max-time","1800",url,"-o",str(tmp)],check=True)
        tmp.replace(raw)
    if raw.stat().st_size!=size: raise ValueError("Size mismatch")
    for algo,value in hashes.items():
        if digest(raw,algo)!=value: raise ValueError("Publisher hash mismatch")
    sha=digest(raw)
    ot=out.with_suffix(".part"); et=err.with_suffix(".part")
    counts=extract(raw,name,ot,et)
    ot.replace(out); et.replace(err)
    record=dict(name=name,url=url,size=size,snapshot=snapshot,version=version,raw_sha256=sha,publisher_hashes=hashes,csv_sha256=digest(out),errors_sha256=digest(err),counts=counts)
    save(manifest,record)
    raw.unlink()
    return record
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",required=True,type=Path)
    p.add_argument("--workers",type=int,default=4,choices=range(1,9))
    p.add_argument("--limit",type=int,default=0)
    a=p.parse_args(); folder=a.folder
    for d in ("tmp","extracted","manifests","logs"): (folder/d).mkdir(parents=True,exist_ok=True)
    lock=(folder/"download-by.lock").open("w")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    meta=folder/"lod2-by.meta4"; snapshot=digest(meta); version=digest(Path(__file__))
    entries={}
    for e in ET.parse(meta).getroot().findall(".//"+M+"file"):
        name=e.get("name"); size=int(e.findtext(M+"size","0")); url=e.findtext(M+"url")
        if not name or Path(name).name!=name or not name.endswith(".gml") or size<=0 or not url or not url.startswith("https://") or name in entries: raise ValueError("Invalid metalink entry")
        hashes={h.get("type","").lower().replace("-",""):h.text.strip().lower() for h in e.findall(M+"hash") if h.text and h.get("type","").lower().replace("-","") in ("sha256","sha512","sha1","md5")}
        entries[name]=(size,url,hashes)
    if not entries: raise ValueError("Empty metalink")
    selected=list(entries.items())
    if a.limit: selected=sorted(selected,key=lambda x:x[1][0],reverse=True)[:a.limit]
    total=Counter(); manifest_versions=Counter(); failures={}; done=0
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        futures={pool.submit(process,folder,n,*v,snapshot,version):n for n,v in selected}
        for f in as_completed(futures):
            n=futures[f]
            try:
                r=f.result(); total.update(r["counts"]); manifest_versions[r["version"]]+=1; done+=1
                print(f"{done}/{len(selected)} {n} exported={r['counts'].get('exported',0)} total={total['exported']}",flush=True)
            except Exception as e:
                failures[n]=str(e); print("FAILED",n,e,flush=True)
    report=dict(snapshot=snapshot,version=version,expected=len(entries),selected=len(selected),completed=done,complete=done==len(entries) and not failures,counts=dict(total),manifest_versions=dict(manifest_versions),failures=failures)
    save(folder/("quality-by.json" if not a.limit else "quality-by-pilot.json"),report)
    print(json.dumps(report,ensure_ascii=False),flush=True)
    if failures: raise SystemExit(1)
if __name__=="__main__": main()
