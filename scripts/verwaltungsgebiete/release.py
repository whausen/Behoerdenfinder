#!/usr/bin/env python3
"""Kontrollierte, interne Freigabe geprüfter Verwaltungsgebiets-Releases."""
import argparse
import datetime as dt
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import uuid

VERSION = "1.0.0"
STATES = ("de.sh", "de.hh", "de.ni", "de.hb", "de.nw", "de.he", "de.rp", "de.bw",
          "de.by", "de.sl", "de.be", "de.bb", "de.mv", "de.sn", "de.st", "de.th")
ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-candidate")
DIGEST = re.compile(r"[0-9a-f]{64}")
SCOPE = "internal_administrative_reference"

def require(ok, message):
    if not ok:
        raise ValueError(message)

def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def read(path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)

def date(value):
    return dt.date.fromisoformat(value)

def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def inside(base, path):
    return path.resolve().is_relative_to(base.resolve())

def relative(base, name):
    p = Path(name)
    require(not p.is_absolute() and ".." not in p.parts and bool(p.parts), f"Unerlaubter Pfad: {name}")
    result = base / p
    require(inside(base, result), f"Pfad außerhalb Archiv: {result}")
    return result

def digest_file(p, expected):
    require(isinstance(expected,str) and DIGEST.fullmatch(expected) is not None, f"Ungültiger Hash: {p}")
    require(p.is_file() and sha(p)==expected, f"Prüfsumme falsch oder Datei fehlt: {p}")

def parse_sums(path):
    require(path.is_file() and not path.is_symlink(), f"Manifest fehlt oder ist Symlink: {path}")
    values={}
    for line in path.read_text(encoding="utf-8").splitlines():
        m=re.fullmatch(r"([0-9a-f]{64}) [ *](.+)",line)
        require(m is not None, f"Ungültige Prüfsummenzeile in {path}")
        name=str(Path(m[2]))
        require(name not in values, f"Doppelte Manifestdatei: {name}")
        values[name]=m[1]
    require(bool(values), f"Leeres Prüfsummenmanifest: {path}")
    return values

def verify_archive(folder, hashes):
    require(isinstance(hashes,dict) and bool(hashes),"Archiv-Prüfsummen fehlen")
    for name,value in hashes.items():
        digest_file(relative(folder,name),value)

def candidate(land, release_id):
    require(isinstance(release_id,str) and ID.fullmatch(release_id) is not None, "Ungültige Release-ID")
    p=land/"releases"/release_id
    require(p.is_dir() and not p.is_symlink() and inside(land,p), f"Release nicht vorhanden: {p}")
    return p

def ident(s):
    require(isinstance(s,str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*",s) is not None,
            f"Ungültiger SQL-Bezeichner: {s}")
    return '"'+s+'"'

def verify_gpkg(path, info, spec, srid, state_code):
    file=path.name
    require(info["layer"]==spec["layer"] and info["key"]==spec["key"],f"Layer/Schlüssel falsch: {file}")
    require(info["crs"]==f"EPSG:{srid}" and info["geometry_type"]=="MULTIPOLYGON",f"CRS/Geometrietyp falsch: {file}")
    require(all(info.get(k) is True for k in ("valid","keys_equal","geometries_equal")),f"Exportprüfung fehlt: {file}")
    digest_file(path,info["sha256"])
    t,k=ident(info["layer"]),ident(info["key"])
    conn=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    try:
        require(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)],f"SQLite-Integrität: {path}")
        require(conn.execute("SELECT data_type,srs_id FROM gpkg_contents WHERE table_name=?",(info["layer"],)).fetchall()==[("features",srid)],f"GeoPackage-Inhalt: {file}")
        geometry=conn.execute("SELECT column_name,geometry_type_name,srs_id,z,m FROM gpkg_geometry_columns WHERE table_name=?",(info["layer"],)).fetchall()
        require(len(geometry)==1 and geometry[0][1:]==("MULTIPOLYGON",srid,0,0),f"Geometriedeklaration: {file}")
        require(conn.execute("SELECT 1 FROM gpkg_extensions WHERE table_name=? AND extension_name='gpkg_rtree_index'",(info["layer"],)).fetchone() is not None,f"RTree fehlt: {file}")
        g=ident(geometry[0][0])
        n,unique,text,nong=conn.execute(f"SELECT count(*), count(DISTINCT {k}), sum(typeof({k})='text'), count({g}) FROM {t}").fetchone()
        require(n==unique==text==nong==info["objects"] and n>0,f"Objekt-/Schlüsselanzahl falsch: {file}")
        # Schlüsselformat separat prüfen, nicht aus einer Zahl rekonstruieren.
        if spec.get("key_regex"):
            for (value,) in conn.execute(f"SELECT {k} FROM {t}"):
                require(re.fullmatch(spec["key_regex"],value) is not None,f"Schlüssel außerhalb Schema: {file}/{value}")
        if file=="gemeinden.gpkg":
            require(spec["key"]=="ags", "Gemeinden müssen über AGS identifiziert sein")
            pairs=conn.execute(f"SELECT ags, ars, typeof(ars) FROM {t}").fetchall()
            require(all(typ=="text" and ags.startswith(state_code) for ags,_,typ in pairs),"AGS/ARS-Typ bzw. Landescode falsch")
            return n,{ags:ars for ags,ars,_ in pairs}
        return n,None
    finally:
        conn.close()

def validate(root,state,release_id,verbose=True):
    data=root/"geodaten/verwaltungsgebiete"
    repo=root/"source"
    land=data/state
    p=candidate(land,release_id)
    sums=parse_sums(p/"SHA256SUMS")
    actual=set()
    for f in p.iterdir():
        require(f.is_file() and not f.is_symlink(),f"Unerwartetes Objekt im Release: {f}")
        if f.name!="SHA256SUMS": actual.add(f.name)
    require(set(sums)==actual,"Nicht manifestierte oder fehlende Release-Dateien")
    verify_archive(p,sums)
    needed={"manifest.json","qualitaetsbericht.json","gemeindekatalog.json",
            "landeskonfiguration.json","build_release.py","geometriekonsolidierung-bericht.json",
            "SHA256SUMS-eingabelauf","SHA256SUMS-nachweise"}
    require(needed<=actual,"Unvollständiger Release; mindestens Builder 1.1.0 erforderlich")
    m=read(p/"manifest.json"); q=read(p/"qualitaetsbericht.json")
    cfg=read(p/"landeskonfiguration.json"); geo=read(p/"geometriekonsolidierung-bericht.json")
    require(m["schema_version"]==q["schema_version"]==cfg["schema_version"]==1,"Unbekannte Schemaversion")
    require(m["state"]==q["state"]==cfg["state"]==state,"Falsches Bundesland")
    require(cfg["status"]=="configured_candidate","Land ist nicht konfiguriert")
    require(cfg["state_code"]==f"{STATES.index(state)+1:02d}","Falscher Landescode")
    require(m["status"]==q["status"]=="validated_candidate","Kein validierter Kandidat")
    for field in ("freigabe","finanzamtszuordnung_freigegeben"):
        require(m.get(field) is False and q.get(field) is False,f"Unerwartete Freigabe im unveränderlichen Kandidaten: {field}")
    require(m["builder_version"]==q["builder_version"],"Builder-Version abweichend")
    require(m["reference_date"]==q["reference_date"]==geo["reference_date"],"Referenzstichtag abweichend")
    date(m["reference_date"])
    require(m["geometry_crs"]==q["geometry_crs"]==geo["geometry_crs"]==cfg["release"]["crs"]=="EPSG:25832","CRS abweichend")
    require(m["geometry_snapshot"]==cfg["geometry_source"],"Quellenkonfiguration abweichend")
    for flag in ("schluesseltest_bestanden","geometriekonsolidierung_bestanden",
                 "topologie_bestanden","exportvalidierung_bestanden","source_hashes_verified","evidence_hashes_verified"):
        require(q.get(flag) is True,f"Qualitätskriterium nicht bestanden: {flag}")
    require(geo.get("schluesseltest_bestanden") is True and geo.get("geometriekonsolidierung_bestanden") is True,"Geometriebericht nicht bestanden")
    require(q["topologie"]==geo["topologie"] and bool(q["topologie"]) and
            set(cfg["release"]["topology_checks"])<=set(q["topologie"]) and
            all(x.get("bestanden") is True for x in q["topologie"].values()),"Topologie nicht bestanden")
    for name,digest in [
        ("landeskonfiguration.json",m["config_sha256"]),
        ("build_release.py",m["builder_sha256"]),
        ("qualitaetsbericht.json",m["quality_report"]["sha256"]),
        ("geometriekonsolidierung-bericht.json",m["geometry_report_sha256"]),
        ("gemeindekatalog.json",m["gemeindekatalog"]["sha256"])]:
        digest_file(p/name,digest)
    require(m["quality_report"]["file"]=="qualitaetsbericht.json","Falscher Qualitätsreport")
    require(m["gemeindekatalog"]==q["gemeindekatalog"] and q["gemeindekatalog"].get("keys_equal") is True,"Katalogprüfung abweichend")
    # Herkunft erneut gegen die echten archivierten Dateien prüfen.
    inp=relative(data,m["geometry_input"])
    require(inside(land/"geometriekonsolidierung",inp),"Geometrieeingabe außerhalb Landesarchiv")
    require(parse_sums(inp/"SHA256SUMS")==m["input_hashes"],"Eingabemanifest abweichend")
    digest_file(inp/"SHA256SUMS",sums["SHA256SUMS-eingabelauf"])
    verify_archive(inp,m["input_hashes"])
    evidence=relative(data,cfg["statistical_key_rules"]["evidence_directory"])
    require(inside(land,evidence),"Nachweisarchiv außerhalb Landesarchiv")
    require(parse_sums(evidence/"SHA256SUMS")==m["evidence_hashes"],"Nachweismanifest abweichend")
    digest_file(evidence/"SHA256SUMS",sums["SHA256SUMS-nachweise"])
    verify_archive(evidence,m["evidence_hashes"])
    require(bool(m["source_hashes"]),"Quellenverzeichnis leer")
    entries=set()
    for item in m["source_hashes"]:
        require(item["root"] in ("data","repository"),"Unbekannter Quelltyp")
        base=data if item["root"]=="data" else repo
        path=relative(base,item["path"])
        digest_file(path,item["sha256"])
        entries.add((item["root"],item["path"],item["sha256"]))
    cat=m["gemeindekatalog"]
    require(("data",cat["source"],cat["sha256"]) in entries,"Katalogherkunft nicht belegt")
    require(all(e["file"] in m["evidence_hashes"] for e in cfg["evidence"]),"Quellennachweis fehlt")
    if verbose: print(f"{state}: {len(sums)} Release-Dateien, Eingabe- und Nachweisarchive: SHA256 OK")
    specs={s["file"]:s for s in cfg["release"]["layers"]}
    require(len(specs)==len(cfg["release"]["layers"]) and specs.keys()==m["layers"].keys() and q["layers"]==m["layers"],"Ebenenliste abweichend")
    require({n for n in actual if n.endswith(".gpkg")}==set(specs),"Nicht deklarierte GeoPackages")
    total=0; pairs=None
    for name,spec in specs.items():
        n,c=verify_gpkg(p/name,m["layers"][name],spec,25832,cfg["state_code"])
        expected=geo[spec["count_field"]] if "count_field" in spec else spec["count"]
        require(n==expected,f"Objektanzahl gegenüber Geometriebericht abweichend: {name}")
        total+=n
        if c is not None: pairs=c
        if verbose: print(f"  OK: {name}: {n} Objekte")
    require(total==q["total_objects"] and len(specs)==q["layer_count"],"Gesamtsumme abweichend")
    raw=read(p/"gemeindekatalog.json")
    rows=raw if isinstance(raw,list) else raw["gemeinden"]
    catalog={}
    for r in rows:
        ags,ars=r["ags"],r["ars"]
        require(isinstance(ags,str) and re.fullmatch(r"[0-9]{8}",ags) is not None and ags.startswith(cfg["state_code"]),f"Ungültiger AGS: {ags}")
        require(isinstance(ars,str) and re.fullmatch(r"[0-9]{12}",ars) is not None and ags==ars[:5]+ars[-3:],f"Ungültiger ARS: {ars}")
        require(ags not in catalog,f"Doppelter AGS: {ags}")
        catalog[ags]=ars
    require(bool(catalog) and catalog==pairs and len(set(catalog.values()))==len(catalog),"AGS/ARS-Katalog und GeoPackage abweichend")
    require(all(cat[x]==len(catalog) for x in ("objects","unique_ags","unique_ars")),"Katalogzahlen abweichend")
    live=repo/"config/verwaltungsgebiete"/f"{state}.json"
    matches=live.is_file() and sha(live)==m["config_sha256"]
    result={"state":state,"release_id":release_id,"reference_date":m["reference_date"],
            "manifest_sha256":sums["manifest.json"],"quality_sha256":sums["qualitaetsbericht.json"],
            "checksum_manifest_sha256":sha(p/"SHA256SUMS"),"builder_version":m["builder_version"],
            "objects":total,"municipalities":len(catalog),"layers":len(specs),"files":len(sums),
            "live_config_matches":matches,"validated":True}
    if verbose: print(f"PRÜFUNG BESTANDEN: {len(catalog)} Gemeinden, {total} Objekte, {len(specs)} Ebenen; Stichtag {m['reference_date']}")
    return result

def current_id(land):
    p=land/"current"
    if not p.is_symlink():
        require(not p.exists(),f"current ist kein symbolischer Link: {p}")
        return None
    target=Path(os.readlink(p))
    require(len(target.parts)==2 and target.parts[0]=="releases" and not target.is_absolute(),
            f"Unzulässiger current-Verweis: {target}")
    candidate(land,target.name)
    return target.name

def sync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

def write_record(path, value):
    # Exklusiver Dateiname; nie bestehende Historie überschreiben.
    tmp=path.with_name("."+path.name+"-"+uuid.uuid4().hex)
    try:
        with tmp.open("x",encoding="utf-8") as f:
            json.dump(value,f,ensure_ascii=False,indent=2,sort_keys=True)
            f.write("\n"); f.flush(); os.fsync(f.fileno())
        os.link(tmp,path)
        sync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)

def latest_commit(land):
    folder=land/"freigaben"
    if not folder.exists(): return None
    files=sorted(folder.glob("*-activated.json"))
    if not files: return None
    last=read(files[-1])
    require(last.get("event")=="activated" and last.get("scope")==SCOPE and last.get("state")==land.name,"Ungültiges Freigabeprotokoll")
    return last

def commit_matches(commit,result):
    return commit is not None and all(commit.get(k)==result[k] for k in ("release_id","manifest_sha256","quality_sha256","checksum_manifest_sha256"))

def activate(root,state,release_id,reason,allow_rollback=False):
    land=root/"geodaten/verwaltungsgebiete"/state
    candidate(land,release_id)
    require(isinstance(reason,str) and bool(reason.strip()),"Freigabebegründung erforderlich")
    folder=land/"freigaben"; folder.mkdir(exist_ok=True)
    require(not folder.is_symlink(),"Freigabeordner darf kein Symlink sein")
    lock=folder/".lock"
    with lock.open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        prev=current_id(land)
        result=validate(root,state,release_id)
        last=latest_commit(land)
        if prev==release_id and commit_matches(last,result):
            print("Bereits freigegeben und aktiv; keine Änderung.")
            return result
        if prev and prev!=release_id:
            require(last is not None and last["release_id"]==prev,"Vorherige Freigabe nicht eindeutig protokolliert")
            old=validate(root,state,prev,verbose=False)
            require(commit_matches(last,old),"Aktiver Release weicht vom Freigabeprotokoll ab")
            backward=(date(result["reference_date"]),release_id)<(date(old["reference_date"]),prev)
            require(not backward or allow_rollback,"Rückstufung nur mit --allow-rollback und Begründung")
        else:
            backward=False
        require(result["live_config_matches"] or (allow_rollback and backward),
                "Archivierte und aktuelle Landeskonfiguration weichen ab")
        stamp=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")+"-"+uuid.uuid4().hex[:8]
        record={**result,"schema_version":1,"manager_version":VERSION,"scope":SCOPE,"reason":reason,
                "operator":getpass.getuser(),"requested_at":utc(),"previous_release_id":prev,
                "financial_jurisdictions_approved":False,"rollback":backward}
        write_record(folder/(stamp+"-intent.json"),{**record,"event":"approved_intent"})
        tmp=land/(".current-"+uuid.uuid4().hex)
        try:
            tmp.symlink_to(Path("releases")/release_id)
            os.replace(tmp,land/"current")
            sync_dir(land)
        finally:
            tmp.unlink(missing_ok=True)
        require(current_id(land)==release_id,"Aktiver Link wurde unerwartet verändert")
        write_record(folder/(stamp+"-activated.json"),{**record,"event":"activated","activated_at":utc()})
        print("INTERNER VERWALTUNGSGEBIETSBESTAND FREIGEGEBEN:",land/"current")
        print("Freigabeprotokoll:",folder/(stamp+"-activated.json"))
        print("Keine Finanzamtsfreigabe, kein PostGIS-Import, kein Dienstneustart.")
        return result

def state_status(root,state):
    land=root/"geodaten/verwaltungsgebiete"/state
    current=current_id(land)
    live=root/"source/config/verwaltungsgebiete"/f"{state}.json"
    cfg_status=read(live).get("status","unknown") if live.is_file() else "missing"
    candidates=sum(1 for p in (land/"releases").glob("*-candidate") if ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink())
    if not current:
        return {"state":state,"config":cfg_status,"candidates":candidates,"current":None,"status":"freigabeprotokoll_abweichend" if latest_commit(land) else "nicht_aktiv"}
    p=candidate(land,current); m=read(p/"manifest.json")
    last=latest_commit(land)
    matches=commit_matches(last,{"release_id":current,"manifest_sha256":sha(p/"manifest.json"),
        "quality_sha256":sha(p/"qualitaetsbericht.json"),"checksum_manifest_sha256":sha(p/"SHA256SUMS")})
    return {"state":state,"config":cfg_status,"candidates":candidates,"current":current,
            "reference_date":m["reference_date"],"status":"intern_aktiv" if matches else "freigabeprotokoll_abweichend"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("/opt/behoerdenfinder-dev"))
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument("--state",choices=STATES); group.add_argument("--all",action="store_true")
    actions=p.add_mutually_exclusive_group(required=True)
    actions.add_argument("--check",action="store_true")
    actions.add_argument("--activate",action="store_true")
    actions.add_argument("--status",action="store_true")
    p.add_argument("--release",help="Explizite Release-ID, keine automatische Kandidatenauswahl")
    p.add_argument("--reason"); p.add_argument("--allow-rollback",action="store_true")
    args=p.parse_args()
    root=args.root.resolve()
    try:
        if args.status:
            require(not args.release and not args.reason and not args.allow_rollback,"Ungültige Statusparameter")
            failed=False
            for state in STATES if args.all else (args.state,):
                try:
                    row=state_status(root,state)
                    failed|=row["status"]=="freigabeprotokoll_abweichend"
                except (ValueError,OSError,KeyError,TypeError) as e:
                    row={"state":state,"status":"error","error":str(e)}; failed=True
                print(json.dumps(row,ensure_ascii=False))
            return 1 if failed else 0
        require(not args.all and args.release is not None,"--state und --release erforderlich")
        if args.check:
            require(not args.reason and not args.allow_rollback,"Ungültige Prüfparameter")
            validate(root,args.state,args.release)
            print("Nur Prüfung; keine Änderung.")
        else:
            activate(root,args.state,args.release,args.reason,args.allow_rollback)
        return 0
    except (ValueError,OSError,KeyError,TypeError,sqlite3.Error) as exc:
        print("ABBRUCH:",exc,file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
