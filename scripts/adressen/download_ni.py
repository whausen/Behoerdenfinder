#!/usr/bin/env python3
"""Download Niedersachsen INSPIRE Address tiles, retaining original GML."""
import argparse
import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlencode

BASE="https://www.inspire.niedersachsen.de/doorman/noauth/alkis-dls-ad"
WFS="{http://www.opengis.net/wfs/2.0}"
AD="{http://inspire.ec.europa.eu/schemas/ad/4.0}"
GML="{http://www.opengis.net/gml/3.2}"
BOX=(250000,5600000,750000,6050000)

def request(path, box=None, hits=False, count=None):
    p=dict(SERVICE="WFS",VERSION="2.0.0",REQUEST="GetFeature",TYPENAMES="ad:Address")
    if box:
        p["BBOX"]=",".join(map(str,box))+",urn:ogc:def:crs:EPSG::25832"
    if hits:
        p["RESULTTYPE"]="hits"
    if count is not None:
        p["COUNT"]=count
    subprocess.run(["curl","-fsSL","--retry","2","--retry-delay","5",
                    "--max-time","180","-o",str(path),BASE+"?"+urlencode(p)],check=True)

def hits(folder,box=None):
    path=folder/"hits.tmp.xml"
    request(path,box,True)
    root=ET.parse(path).getroot()
    if root.tag!=WFS+"FeatureCollection":
        raise ValueError("Invalid hits response")
    return int(root.attrib["numberMatched"])

def ids(path):
    ctx=ET.iterparse(path,events=("start","end"))
    _,root=next(ctx)
    if root.tag!=WFS+"FeatureCollection":
        raise ValueError("Invalid collection: "+str(path))
    for event,e in ctx:
        if event=="end" and e.tag==WFS+"member":
            a=e.find(AD+"Address")
            if a is None:
                raise ValueError("Unexpected feature")
            ident=a.findtext(GML+"identifier")
            if not ident:
                raise ValueError("Missing identifier")
            yield ident
            root.remove(e)

def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def split(box):
    x,y,X,Y=box
    if max(X-x,Y-y)<=100:
        raise ValueError("Minimum tile size reached")
    if X-x>=Y-y:
        m=(x+X)//2
        return [(x,y,m,Y),(m,y,X,Y)]
    m=(y+Y)//2
    return [(x,y,X,m),(x,m,X,Y)]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--limit",type=int,default=50000)
    args=p.parse_args()
    folder=args.folder
    tiles=folder/"tiles"
    tiles.mkdir(parents=True,exist_ok=True)
    manifest=folder/"download-manifest.json"
    initial=hits(folder)
    if hits(folder,BOX)!=initial:
        raise ValueError("Bounding box does not match national service count")
    entries={}
    if manifest.exists():
        old=json.loads(manifest.read_text())
        if old["expected"]!=initial or old["limit"]!=args.limit:
            raise ValueError("Reference count or limit changed; use a new snapshot folder")
        entries=old["tiles"]
    def save(complete=False,unique=None):
        data=dict(expected=initial,limit=args.limit,tiles=entries,complete=complete,unique=unique)
        temp=manifest.with_suffix(".tmp")
        temp.write_text(json.dumps(data,indent=2))
        temp.replace(manifest)
    def visit(box):
        key="_".join(map(str,box))
        path=tiles/(key+".gml")
        n=hits(folder,box)
        if n>args.limit:
            for child in split(box):
                visit(child)
            return
        if n==0:
            return
        entry=entries.get(key)
        if entry and path.exists() and entry["count"]==n and sha(path)==entry["sha256"]:
            print("Reuse",key,n,flush=True)
            return
        temp=path.with_suffix(".part")
        try:
            request(temp,box,count=n+1)
            got=sum(1 for _ in ids(temp))
            if got!=n:
                raise ValueError(f"Expected {n}, received {got}")
        except (subprocess.CalledProcessError,ET.ParseError,ValueError) as exc:
            print("Split",key,str(exc),flush=True)
            for child in split(box):
                visit(child)
            return
        temp.replace(path)
        entries[key]=dict(count=n,sha256=sha(path),file=str(path.relative_to(folder)))
        save()
        print("Downloaded",key,n,flush=True)
    # Use a fixed initial grid, refine only dense or failing tiles.
    for x in range(BOX[0],BOX[2],20000):
        for y in range(BOX[1],BOX[3],20000):
            visit((x,y,min(x+20000,BOX[2]),min(y+20000,BOX[3])))
    unique=set()
    for entry in entries.values():
        path=folder/entry["file"]
        if sha(path)!=entry["sha256"]:
            raise ValueError("Checksum mismatch: "+str(path))
        unique.update(ids(path))
    final=hits(folder)
    complete=initial==final==len(unique)
    save(complete,len(unique))
    print("Initial:",initial,"Final:",final,"Unique:",len(unique),flush=True)
    if not complete:
        raise SystemExit("Count mismatch; do not import")

if __name__=="__main__":
    main()
