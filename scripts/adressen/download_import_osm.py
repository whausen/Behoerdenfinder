#!/usr/bin/env python3
"""Download, verify and import independent Geofabrik extracts, one at a time."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp
from datetime import datetime, timezone

from import_addresses_osm import REGIONS, BASE

def download(root, land):
    slug=REGIONS[land]
    folder=root / ("de."+land) / "osm" / "downloads"
    folder.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(folder).free < 20*1024**3:
        raise RuntimeError("Less than 20 GiB free on the download filesystem")
    session=Path(mkdtemp(prefix=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-"),dir=folder))
    file=session / (slug+"-latest.osm.pbf")
    part=file.with_suffix(file.suffix+".part")
    md5file=Path(str(file)+".md5")
    url=BASE+file.name
    print("Download:",url,flush=True)
    curl=["curl","--fail","--location","--retry","3","--max-time","3600"]
    subprocess.run([*curl,url+".md5","-o",str(md5file)],check=True)
    subprocess.run([*curl,url,"-o",str(part)],check=True)
    match=re.match(r"^([a-fA-F0-9]{32})(?:\s|$)",md5file.read_text(encoding="ascii").strip())
    if not match:
        raise ValueError("Invalid Geofabrik MD5 file: "+str(md5file))
    with part.open("rb") as f:
        actual=hashlib.file_digest(f,lambda:hashlib.md5(usedforsecurity=False)).hexdigest()
    if actual!=match[1].lower():
        raise ValueError("Geofabrik MD5 mismatch; latest extract may have changed; retry with a new download")
    part.replace(file)
    # MD5 verifies delivery consistency; the importer separately records SHA-256.
    print("MD5 geprüft:",actual,flush=True)
    return file

def prepare_database(dsn):
    from behoerden_resolver.db import connect
    with connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.adressen_osm'))")
        ready=conn.execute("""SELECT to_regclass('behoerden.adressen_osm') IS NOT NULL
                  AND to_regclass('behoerden.adressen_osm_import') IS NOT NULL AS ready""").fetchone()["ready"]
        if ready:
            conn.execute("""CREATE INDEX IF NOT EXISTS adressen_osm_source_identity_idx
                         ON behoerden.adressen_osm(source_id)""")
            return {r["quellregion"] for r in conn.execute(
                "SELECT quellregion FROM behoerden.adressen_osm_import WHERE metadata->>'status'='imported'")}
        return set()

def status(dsn):
    from behoerden_resolver.db import connect
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        rows=[dict(r) for r in conn.execute("""
            SELECT quellregion,metadata->>'snapshot' AS snapshot,
                   (metadata->>'db_rows')::bigint AS records
            FROM behoerden.adressen_osm_import ORDER BY quellregion
        """)]
    return dict(regions_present=len(rows),regions_expected=len(REGIONS),
                region_records=sum(r["records"] for r in rows),
                note="Extract counts may contain overlapping OSM object identities",regions=rows)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--land",choices=REGIONS,action="append")
    parser.add_argument("--refresh",action="store_true",help="Also refresh already imported regions")
    parser.add_argument("--dsn")
    args=parser.parse_args()
    existing=prepare_database(args.dsn)
    importer=Path(__file__).with_name("import_addresses_osm.py")
    regions=list(dict.fromkeys(args.land or REGIONS))
    for land in regions:
        if land in existing and not args.refresh:
            print("Überspringe bereits importierte Region:",land,flush=True)
            continue
        file=download(args.root.resolve(),land)
        cmd=[sys.executable,"-u",str(importer),"--land",land,"--pbf",str(file),"--apply"]
        if args.dsn:
            cmd.extend(["--dsn",args.dsn])
        subprocess.run(cmd,check=True)
    print(json.dumps(status(args.dsn),ensure_ascii=False,indent=2),flush=True)

if __name__=="__main__":
    main()
