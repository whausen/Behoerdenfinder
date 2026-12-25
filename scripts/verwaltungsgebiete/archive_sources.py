"""Immutable source candidates and reproducible, non-activating change reports."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter

from release import require, relative, parse_sums, digest_file, sha, verify_archive

VERSION = "1.1.0"
def read(p): return json.loads(p.read_text(encoding="utf-8"))
def write(p, obj): p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, default=str)+"\n", encoding="utf-8")

def snapshot_key(name):
    m = re.fullmatch(r"(\d{8}T\d{6})(\d{6})?Z(?:-.*)?",name)
    return (m[1]+(m[2] or "000000"),name) if m else None

def verified_folder(folder):
    require(folder.is_dir() and not folder.is_symlink(),f"Ungültiger Snapshot: {folder}")
    sums=parse_sums(folder/"SHA256SUMS")
    for n,h in sums.items():
        p=relative(folder,n)
        require(not p.is_symlink(),f"Symlink im Archiv: {p}")
        digest_file(p,h)
    return sums

def latest_wfs(land, pinned, src):
    candidates=[pinned]
    for p in (land/"snapshots").iterdir():
        if not snapshot_key(p.name) or not p.name.endswith("-v110") or not p.is_dir() or p.is_symlink(): continue
        if snapshot_key(p.name)>snapshot_key(pinned.name): candidates.append(p)
    latest=max(candidates,key=lambda p:snapshot_key(p.name))
    if latest!=pinned:
        sums=verified_folder(latest)
        require("archive-manifest.json" in sums,"Archivmanifest fehlt")
        m=read(latest/"archive-manifest.json")
        require(m["source_id"]==land.name and m["source_url"]==src["url"] and m["layer"]==src["layer"],"WFS-Archivquelle abweichend")
    return latest

def gv_records(path):
    with zipfile.ZipFile(path) as z:
        names=[n for n in z.namelist() if re.fullmatch(r"GV100AD_\d{8}\.txt",Path(n).name,re.I)]
        require(len(names)==1 and z.getinfo(names[0]).file_size<25_000_000,"GV100AD-Original fehlt")
        day=dt.datetime.strptime(Path(names[0]).stem[-8:],"%d%m%Y").date()
        lines=z.read(names[0]).decode("utf-8-sig").splitlines()
    out={}
    for line in lines:
        typ=line[:2]
        require(len(line)==220 and line[2:10]==day.strftime("%Y%m%d") and typ in ("10","20","30","40","50","60"),"GV100AD Satzformat unerwartet")
        if typ=="60": key=line[10:18]; ars=key[:5]+line[18:22]+key[5:]
        elif typ=="50": key=line[10:15]+line[18:22]; ars=key
        else: key=line[10:{"10":12,"20":13,"30":14,"40":15}[typ]]; ars=key
        require(key.isascii() and key.isdigit() and ars.isascii() and ars.isdigit(),f"Ungültiger Schlüssel: {typ}/{key}/{ars}")
        ident=typ+":"+key
        require(ident not in out,f"Doppelter GV100AD-Schlüssel: {ident}")
        out[ident]={"level":typ,"key":key,"ars":ars,"name":line[22:72].strip(),
                    "seat":line[72:122].strip(),"type":line[122:124],
                    "bufa":line[177:181].strip() if typ=="60" else None,
                    "attribute_tail":line[124:177]+line[181:] if typ=="60" else line[124:]}
    require(bool(out),"Leerer GV100AD-Bestand")
    return day.isoformat(),out

def diff_map(old,new):
    a,b=set(old),set(new)
    changed=[]
    for k in sorted(a&b):
        fields={f:{"before":old[k].get(f),"after":new[k].get(f)} for f in sorted(set(old[k])|set(new[k])) if old[k].get(f)!=new[k].get(f)}
        if fields: changed.append({"id":k,"before":old[k],"after":new[k],"fields":fields})
    return {"previous":len(a),"remote":len(b),"added":[{"id":k,"after":new[k]} for k in sorted(b-a)],
            "removed":[{"id":k,"before":old[k]} for k in sorted(a-b)],"changed":changed}

def counts(d): return {k:len(d[k]) for k in ("added","removed","changed")}

def compare_gv(old,new):
    a,x=gv_records(old); b,y=gv_records(new)
    d=diff_map(x,y)
    return {"method":"GV100AD Satzarten 10–60; Original-AGS/ARS; kein Namensmatching","previous_date":a,"remote_date":b,
            "counts":counts(d),"by_level_before":dict(Counter(v["level"] for v in x.values())),
            "by_level_after":dict(Counter(v["level"] for v in y.values())),**d}

def wfs_attributes(folder,prefix):
    sums=parse_sums(folder/"SHA256SUMS")
    name=prefix+"-attributes.json"
    digest_file(folder/name,sums[name])
    result={}
    for row in read(folder/name):
        key=row["gml_id"]
        require(key not in result and isinstance(row["properties"],dict),"Doppelte WFS-ID oder ungültige Attribute")
        result[key]=row["properties"]
    return result

def geometry_loader():
    try:
        from shapely.geometry import shape
        def load(g):
            p=shape(g)
            require(p.geom_type in ("Polygon","MultiPolygon") and p.is_valid and not p.is_empty,"Ungültige Polygongeometrie")
            return p
        def delta(a,b):
            return 0.0 if a.equals(b) else float(a.symmetric_difference(b).area)
        return load,delta,"Shapely/GEOS"
    except ImportError:
        from osgeo import ogr
        def load(g):
            p=ogr.CreateGeometryFromJson(json.dumps(g))
            require(p is not None and p.GetGeometryName() in ("POLYGON","MULTIPOLYGON") and p.IsValid() and not p.IsEmpty(),"Ungültige Polygongeometrie")
            return p
        def delta(a,b):
            d=a.SymDifference(b)
            require(d is not None,"Geometrievergleich fehlgeschlagen")
            return float(d.GetArea())
        return load,delta,"OGR/GEOS"

def geometry_map(gml,dest,attributes,load):
    subprocess.run(["ogr2ogr","-f","GeoJSON","-t_srs","EPSG:25832","-lco","RFC7946=NO",
                    "-lco","COORDINATE_PRECISION=15",str(dest),str(gml)],check=True)
    obj=read(dest)
    crs=obj.get("crs",{}).get("properties",{}).get("name","")
    require("25832" in crs,"GeoJSON-CRS nicht EPSG:25832")
    result={}
    for f in obj["features"]:
        key=f["properties"].get("gml_id")
        require(key in attributes and key not in result,f"Geometrie-ID fehlt/doppelt: {key}")
        result[key]=load(f["geometry"])
    require(result.keys()==attributes.keys(),"Attribute/Geometrie-ID-Menge abweichend")
    return result

def compare_wfs(old,new,layer):
    prefix=layer.replace(":","_")
    a,b=wfs_attributes(old,prefix),wfs_attributes(new,prefix)
    for folder in (old,new):
        sums=parse_sums(folder/"SHA256SUMS")
        digest_file(folder/(prefix+".gml"),sums[prefix+".gml"])
    d=diff_map(a,b)
    load,delta,engine=geometry_loader()
    with tempfile.TemporaryDirectory(prefix="land-geometry-diff-") as t:
        t=Path(t)
        x=geometry_map(old/(prefix+".gml"),t/"old.geojson",a,load)
        y=x if old==new else geometry_map(new/(prefix+".gml"),t/"new.geojson",b,load)
        geo=[]
        for k in sorted(x.keys()&y.keys()):
            area=delta(x[k],y[k])
            if area!=0: geo.append({"id":k,"symmetric_difference_m2":area,"before":a[k],"after":b[k]})
    return {"method":"WFS gml:id; unveränderte Originalattribute; Polygonvergleich nach GDAL-Konvertierung EPSG:25832",
            "geometry_engine":engine,"geometry_changed":geo,"counts":{**counts(d),"geometry_changed":len(geo)},
            "note":"Keine flächendeckende Topologie-/Hierarchieprüfung; IDs können sich ändern; keine automatische Nachfolgerbildung.",**d}

def zip_validate(path,limit):
    with zipfile.ZipFile(path) as z:
        require(len(z.namelist())==len(set(z.namelist())) and sum(i.file_size for i in z.infolist())<=limit,"ZIP ungewöhnlich groß oder doppelte Einträge")
        require(z.testzip() is None,"ZIP CRC fehlerhaft")

def vg_inventory(path):
    """Object-level attributes and geometry blob fingerprints; no topology claim."""
    with tempfile.TemporaryDirectory(prefix="vg25-object-diff-") as t,zipfile.ZipFile(path) as z:
        names=[n for n in z.namelist() if Path(n).name=="DE_VG25.gpkg"]
        require(len(names)==1 and z.getinfo(names[0]).file_size<2_000_000_000,"VG25 GPKG fehlt/zu groß")
        p=Path(t)/"vg.gpkg"
        with z.open(names[0]) as src,p.open("wb") as dst: shutil.copyfileobj(src,dst)
        con=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True)
        try:
            require(con.execute("PRAGMA quick_check").fetchall()==[("ok",)],"GPKG Integritätsfehler")
            tables=dict(con.execute("SELECT table_name,column_name FROM gpkg_geometry_columns"))
            result={}
            for level in ("gem","vwg","krs","rbz","lan"):
                names=[n for n in tables if n.lower()=="vg25_"+level]
                require(len(names)==1,f"VG25 Ebene fehlt: {level}")
                table=names[0]; geom=tables[table]
                require(re.fullmatch(r"[A-Za-z0-9_]+",table) and re.fullmatch(r"[A-Za-z0-9_]+",geom),"Ungültige GPKG-Spalten")
                cur=con.execute(f'SELECT * FROM "{table}"')
                columns=[c[0].lower() for c in cur.description]
                for row in cur:
                    obj=dict(zip(columns,row))
                    key=obj.get("objid")
                    require(isinstance(key,str) and bool(key),f"VG25 objid fehlt: {level}")
                    ident=level+":"+key
                    require(ident not in result,f"Doppelte VG25 objid: {ident}")
                    blob=obj.pop(geom.lower())
                    require(isinstance(blob,bytes) and blob[:2]==b"GP",f"VG25 Geometrie fehlt: {ident}")
                    obj.pop("fid",None)
                    result[ident]={**obj,"geometry_blob_sha256":hashlib.sha256(blob).hexdigest()}
            return result
        finally: con.close()

def compare_vg(old,new):
    a,b=vg_inventory(old),vg_inventory(new)
    d=diff_map(a,b)
    return {"method":"VG25 fünf Ebenen, objid; AGS/ARS und Attribute; SHA256 der GPKG-Geometrieblobs, keine geometrische Gleichheitsprüfung",
            "counts":counts(d),**d}

def copy_evidence(src,dst):
    for p in sorted(src.iterdir()):
        if p.is_file() and (p.name.endswith(".html") or p.name.endswith(".headers") or p.name=="head.txt"):
            shutil.copy2(p,dst/p.name)

def archive(root,key,item,dest,run_id,source):
    """Archive only successful changed originals. Independent per source, never current."""
    data=root/"geodaten/verwaltungsgebiete"
    if key=="gemfa":
        item["archive_status"]="bestehender_gemfa_updater_zustaendig"
        if item["status"]=="inhalt_identisch": (dest/"remote-gemfa.zip").unlink(missing_ok=True)
        return
    if item["status"] not in ("inhalt_geaendert","wfs_inhalt_geaendert"):
        item["archive_status"]="kein_neuer_snapshot"
        if item["status"]=="inhalt_identisch":
            for n in ("remote-gv100ad.zip","remote-gebietsaenderungen.xlsx","remote-vg25.zip"):
                (dest/n).unlink(missing_ok=True)
        return
    previous=relative(data,item["local_snapshot"])
    sums=verified_folder(previous)
    parent=previous.parent
    require(parent==data/key/"snapshots" and not parent.is_symlink(),"Snapshot außerhalb Quellenarchiv")
    final=parent/(run_id+"-v110")
    require(not final.exists(),"Snapshot-ID existiert")
    manifest={"schema_version":1,"version":VERSION,"source_id":key,"run_id":run_id,
              "previous_snapshot":item["local_snapshot"],"previous_manifest_sha256":sha(previous/"SHA256SUMS"),
              "source_url":item.get("download_url",item.get("source_url")),"publication_url":item.get("publication_url"),
              "previous":item.get("local"),"remote":item.get("remote"),"layer":item.get("layer"),
              "created_at":dt.datetime.now(dt.timezone.utc).isoformat(),"status":"original_archiviert_nicht_freigegeben",
              "source_configuration":source,"archive_code_sha256":sha(Path(__file__)),
              "remote_object_dates":item.get("remote_object_dates"),"active_release_baseline":item.get("active_release_baseline"),"auto_activate":False}
    with tempfile.TemporaryDirectory(prefix=".archiving-",dir=parent) as tmp:
        stage=Path(tmp)/"snapshot"
        if key.startswith("de."):
            raw=dest/"remote-wfs"
            verified_folder(raw)
            shutil.copytree(raw,stage)
            prefix=item["layer"].replace(":","_")
            digest_file(stage/(prefix+".gml"),item["remote_raw_sha256"])
            manifest["original_sha256"]=item["remote_raw_sha256"]
            require(len(wfs_attributes(stage,prefix))==item["remote_count"],"WFS-Attributbestand unvollständig")
            compare=lambda:compare_wfs(previous,stage,item["layer"])
        else:
            stage.mkdir()
            remote_name={"gv-isys":"remote-gv100ad.zip","gebietsaenderungen":"remote-gebietsaenderungen.xlsx","vg25":"remote-vg25.zip"}[key]
            name=source["archive_file"]
            if key=="gebietsaenderungen":
                name="gebietsaenderungen-"+item["remote"]["publication_period"][:4]+".xlsx"
            expected=item.get("remote_zip_sha256") or item["remote"]["sha256"]
            digest_file(dest/remote_name,expected)
            zip_validate(dest/remote_name,2_000_000_000 if key=="vg25" else 100_000_000)
            shutil.copy2(dest/remote_name,stage/name)
            digest_file(stage/name,expected)
            manifest["original_sha256"]=expected
            (stage/"source-url.txt").write_text(item["download_url"]+"\n")
            copy_evidence(dest,stage)
            if key=="gv-isys":
                gv_records(stage/name)  # Satzschlüssel/Struktur vor Veröffentlichung validieren
                compare=lambda:compare_gv(previous/source["archive_file"],stage/name)
            elif key=="vg25":
                if (dest/"download.headers").is_file(): shutil.copy2(dest/"download.headers",stage/"http-headers.txt")
                compare=lambda:compare_vg(previous/source["archive_file"],stage/name)
            else: compare=None
        if compare:
            try:
                detail=compare()
                write(dest/"object-diff.json",detail)
                item["object_diff_counts"]=detail["counts"]
                manifest["comparison_status"]="objektvergleich_erstellt"
            except Exception as exc:
                item["comparison_error"]=f"{type(exc).__name__}: {exc}"
                manifest["comparison_status"]="vergleich_fehlgeschlagen"
        else: manifest["comparison_status"]="original_xlsx_gesichert"
        write(stage/"archive-manifest.json",manifest)
        (stage/"SHA256SUMS").write_text("".join(f"{sha(p)}  {p.relative_to(stage)}\n" for p in sorted(stage.rglob("*")) if p.is_file() and p!=stage/"SHA256SUMS"))
        verified_folder(stage)
        stage.rename(final)
    if key.startswith("de."): shutil.rmtree(dest/"remote-wfs")
    else: (dest/remote_name).unlink()
    item["archive_status"]="original_archiviert_nicht_freigegeben"
    item["archived_snapshot"]=str(final.relative_to(data))
    item["archived_manifest_sha256"]=sha(final/"SHA256SUMS")

def evidence(root,folder,diffs,changes_file):
    """Link by exact AGS/ARS only; links are evidence candidates, not causation."""
    sums=verified_folder(folder)
    digest_file(folder/"source-url.txt",sums["source-url.txt"])
    digest_file(folder/changes_file,sums[changes_file])
    parser=root/"source/scripts/verwaltungsgebiete/parse_gebietsaenderungen.py"
    require(parser.is_file(),"Gebietsänderungsparser fehlt")
    import importlib.util
    python=sys.executable if importlib.util.find_spec("openpyxl") else str(root/"tools/verwaltungsgebiete/.venv/bin/python")
    code="import sys,json; from pathlib import Path; sys.path.insert(0,str(Path(sys.argv[1]).parent)); from parse_gebietsaenderungen import parse; print(json.dumps(parse(Path(sys.argv[2]),sys.argv[3]),ensure_ascii=False))"
    obj=json.loads(subprocess.check_output([python,"-c",code,str(parser),str(folder/changes_file),(folder/"source-url.txt").read_text().strip()],text=True))
    index={}
    for event in obj["events"]:
        for row in event["rows"]:
            for name in ("ags_before","ags_after","ars_before","ars_after"):
                if row.get(name): index.setdefault(row[name],[]).append((event["change_id"],row))
    result={}
    for label,d in diffs.items():
        matches=[]
        for group in ("added","removed","changed","geometry_changed"):
            for row in d.get(group,[]):
                keys=set()
                for side in ("before","after"):
                    v=row.get(side,{})
                    if not isinstance(v,dict): continue
                    for k in ("ags","ars","rs"):
                        val=v.get(k)
                        if isinstance(val,str): keys.add(val)
                    if v.get("level")=="60" and v.get("key"): keys.add(v["key"])
                rows={(cid,r["source_row"]):r for k in keys for cid,r in index.get(k,[])}
                if rows: matches.append({"id":row["id"],"change_group":group,"candidates":[{"change_id":k[0],**v} for k,v in sorted(rows.items())]})
        result[label]=matches
    return {"status":"nur_schluesselbasierte_nachweiskandidaten","source":obj["source"],"parser_sha256":sha(parser),"matches":result}
