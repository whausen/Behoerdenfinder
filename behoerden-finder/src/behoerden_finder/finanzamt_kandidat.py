"""Read-only input, versioned nationwide GemFA/VG25 GeoPackage candidate."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import math
import re
import shutil
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET

VERSION = "1.0.0"
MAIN = "vg25_gem"
EXTRA = "vg25_weitere_gebiete"
ASSIGNED = "einzeln_ohne_plz_abweichung"
SPECIAL = "sondergebiet"
MISSING = "fehlend_ohne_plz_kandidaten"
MULTIPLE = "mehrfach"
CONFLICT = "einzeln_mit_plz_abweichung"
KNOWN = {ASSIGNED: 10717, MULTIPLE: 24, MISSING: 192, CONFLICT: 6, SPECIAL: 1}
SNAP_HASH = "9f2ddfc4455dd55304d8a39bc4462eca1caa36a6134798af48e4406eb7952bec"
DISCLAIMER = ("Abgeleiteter bundesweiter Kandidat für allgemeine räumliche Zuständigkeit; "
              "keine amtlichen Fachbezirksgrenzen und keine Einzelfallzuständigkeit. "
              "PLZ-Angaben im GemFA-Gemeindekatalog sind nicht vollständig. "
              "Gebietsstand nicht vollständig harmonisiert.")
FIELDS = ["AGS","ARS","GEN","AGS_ORIGINAL","ARS_ORIGINAL","GEN_ORIGINAL",
          "OBJID_ORIGINAL","GF","BSG","LKZ","QUELLE","GEOMETRIESTAND","STATUS"]
EXTRA_FIELDS = ["AGS","ARS","GEN","OBJID","GF","BSG","LKZ"]
MAP_FIELDS = ["ags", "gemfa_name", "bufa_nr", "name", "zuordnungsstatus",
              "direkte_refs", "plz_refs", "zusaetzliche_refs", "plz_katalog",
              "plz_exklusiv", "geometry_status", "case_competence_verified", "finanzflaeche_ok"]
FA_FIELDS = ["gebiet_id","bufa_nr","name","zuordnungsstatus","geometry_status",
             "source_id","ags","gemeinden","case_competence_verified","finanzflaeche_ok"]

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def sha(p):
    with open(p,"rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def ro(p):
    return sqlite3.connect(Path(p).resolve().as_uri()+"?mode=ro",uri=True)

def read_json(p):
    return json.loads(p.read_text(encoding="utf-8"))

def write_json(p, value):
    p.write_text(json.dumps(value,ensure_ascii=False,indent=2,sort_keys=True)+"\n",encoding="utf-8")

def compact(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))

def verify_release(folder):
    expected = {"VG25-GemFA.gpkg","build_vg25_gemfa.py","manifest.json",
                "qualitaetsbericht.json","schluesseltransformationen.json"}
    hashes = {}
    for line in (folder/"SHA256SUMS").read_text().splitlines():
        h,n = line.split(maxsplit=1)
        n=n.lstrip("*").removeprefix("./")
        require(n in expected and n not in hashes and re.fullmatch(r"[a-f0-9]{64}",h),f"Unerwarteter SHA256-Eintrag: {n}")
        f=folder/n
        require(f.is_file() and not f.is_symlink() and sha(f)==h,f"SHA256-Prüfung fehlgeschlagen: {f}")
        hashes[n]=h
    require(set(hashes)==expected,"VG25-GemFA-Release unvollständig")
    report=read_json(folder/"qualitaetsbericht.json")
    manifest=read_json(folder/"manifest.json")
    r=report["neuer_kandidat"]
    require(report["version"]=="1.0.2" and manifest["version"]=="1.0.2",
            "Für diesen Builder wird VG25-GemFA 1.0.2 erwartet")
    require(report["ags_abdeckung_prozent"]==100 and r["originalgebiet_mengenidentisch"]
            and r["keine_neuen_luecken_oder_ueberlappungen_gegenueber_original"]
            and r["null_oder_ungueltige_geometrien"]==0 and not r["fehlende_ags"]
            and not r["doppelte_ags"] and report["topologie"]["positive_ueberlappungen"]==0,
            "VG25-GemFA hat die erforderliche Geometrieprüfung nicht bestanden")
    return hashes,manifest,report

def geom_backend(path):
    # Reuse the already validated VG25-GemFA geometry reader and equality tests.
    spec=importlib.util.spec_from_file_location("_vg25_gemfa_geometry",path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def plzs(s):
    return set(re.findall(r"(?<![0-9])[0-9]{5}(?![0-9])",s or ""))

def catalog(gemfa):
    root=ET.parse(gemfa).getroot()
    municipalities={}
    id_to_ags={}
    zip_municipalities=defaultdict(set)
    for e in root.findall("{*}BundeslandListe/{*}Bundesland/{*}GemeindeListe/{*}Gemeinde"):
        a,i=e.get("AGS"),e.get("GemeindeId")
        require(a and re.fullmatch(r"[0-9]{8}",a) and a not in municipalities
                and i and i not in id_to_ags,f"Doppelter/ungültiger GemFA-Gemeindeschlüssel: {a}/{i}")
        municipalities[a]=dict(e.attrib)
        id_to_ags[i]=a
        for z in plzs(e.get("PLZ")): zip_municipalities[z].add(a)
    require(municipalities,"Keine GemFA-Gemeinden")
    offices={}
    direct=defaultdict(set)
    for e in root.findall("{*}FinanzamtListe/{*}Finanzamt"):
        fid=e.get("FinanzbehoerdeId")
        require(fid and fid not in offices,f"Doppelte/ungültige Finanzamt-ID: {fid}")
        offices[fid]=dict(e.attrib)
        for ref in e.findall("{*}GemeindeListe/{*}Gemeinde"):
            i=ref.get("GemeindeRef")
            require(i in id_to_ags,f"Unaufgelöste Gemeindereferenz: {i}")
            direct[id_to_ags[i]].add(fid)
    require(offices and direct,"Keine Finanzämter/Gemeindereferenzen")
    zip_offices=defaultdict(set)
    rule_n=0
    for e in root.findall("{*}AdressezustaendigkeitListe/{*}Adressezustaendigkeit"):
        fid,z=e.get("FinanzamtRef"),e.get("PLZ")
        require(fid in offices and z and re.fullmatch(r"[0-9]{5}",z),f"Ungültige Adressregel: {fid}/{z}")
        zip_offices[z].add(fid)
        rule_n+=1
    require(rule_n,"Keine GemFA-Adressregeln")
    return municipalities,offices,direct,zip_offices,zip_municipalities,rule_n

def classify(vg, data):
    municipalities,offices,direct,zip_offices,zip_municipalities,_=data
    require(set(vg)==set(municipalities),"VG25-GemFA und GemFA AGS-Mengen verschieden")
    bufa_ids=defaultdict(set)
    for fid,o in offices.items():
        bufa_ids[o.get("BuFaNr")].add(fid)
    def refs(ids):
        return [{"finanzamt_ref":f,"bufa":offices[f].get("BuFaNr"),"name":offices[f].get("Name")} for f in sorted(ids)]
    rows={}
    for ags in sorted(vg):
        m=municipalities[ags]
        z=plzs(m.get("PLZ"))
        d=direct[ags]
        p=set().union(*(zip_offices[x] for x in z))
        extra=p-d
        bufa=name=None
        if vg[ags]["BSG"]!=1 or ags=="10042999": status=SPECIAL
        elif len(d)>1: status=MULTIPLE
        elif not d: status=MISSING if not p else "fehlend_mit_plz_kandidaten"
        elif extra: status=CONFLICT
        else:
            fid=next(iter(d)); o=offices[fid]
            b=o.get("BuFaNr")
            if b and re.fullmatch(r"[0-9]{4}",b) and o.get("Name") and len(bufa_ids[b])==1:
                status=ASSIGNED
                bufa,name=b,o["Name"]
            else:
                status="bufa_ungeklaert"
        rows[ags]={"ags":ags,"gemfa_name":m.get("Name"),"bufa_nr":bufa,"name":name,
                   "zuordnungsstatus":status,"direkte_refs":compact(refs(d)),
                   "plz_refs":compact(refs(p)),"zusaetzliche_refs":compact(refs(extra)),
                   "plz_katalog":compact(sorted(z)),
                   "plz_exklusiv":compact(sorted(x for x in z if zip_municipalities[x]=={ags})),
                   "geometry_status":"municipality_assignment" if status==ASSIGNED else "unresolved",
                   "case_competence_verified":0,"finanzflaeche_ok":0}
    return rows

def q(s):
    return "'"+s.replace("'","''")+"'"

def export_layer(dst,src,sql,name,append=False):
    mode=["-update"] if dst.exists() else ["-f","GPKG"]
    if append: mode+=["-append"]
    subprocess.run(["ogr2ogr",*mode,str(dst),str(src),"-dialect","SQLite",
                    "-sql",sql,"-nln",name,"-nlt","MULTIPOLYGON",*([] if append else ["-lco","GEOMETRY_NAME=geom"]),"-gt","65536"],check=True)

def build_layers(dst,src,rows,tmp,vg_date):
    scratch=tmp/"input-copy.gpkg"
    shutil.copyfile(src,scratch)
    with closing(sqlite3.connect(scratch)) as c:
        c.execute('CREATE TABLE fa_mapping ('+','.join('"'+k+'" '+("INTEGER" if k in MAP_FIELDS[-2:] else "TEXT") for k in MAP_FIELDS)+', PRIMARY KEY (ags))')
        c.executemany("INSERT INTO fa_mapping VALUES ("+",".join("?" for _ in MAP_FIELDS)+")",
                      [tuple(r[k] for k in MAP_FIELDS) for r in rows.values()])
        c.commit()
    attributes=", ".join('g."'+k+'"' for k in FIELDS)+", "+", ".join('m."'+k+'"' for k in MAP_FIELDS[1:])
    base=f' FROM {MAIN} g JOIN fa_mapping m ON g.AGS=m.ags '
    for layer,where in [("gemeindezuordnungen","1"),
                        ("ungeklaerte_gebiete",f"m.zuordnungsstatus NOT IN ({q(ASSIGNED)},{q(SPECIAL)})"),
                        ("sondergebiete",f"m.zuordnungsstatus={q(SPECIAL)}")]:
        print("Export:",layer,flush=True)
        export_layer(dst,scratch,f"SELECT g.geom, {attributes} {base} WHERE {where} ORDER BY g.AGS",layer)
    print("Export: weitere_vg25_gebiete",flush=True)
    export_layer(dst,scratch,f"SELECT *, {q(vg_date)} AS GEOMETRIESTAND, 'BKG VG25' AS QUELLE FROM {EXTRA} ORDER BY AGS","weitere_vg25_gebiete")
    print("Auflösung nach BUFA (Dissolve)",flush=True)
    export_layer(dst,scratch,f"""SELECT ST_Union(g.geom) AS geom, 'bufa:'||m.bufa_nr AS gebiet_id,
        m.bufa_nr, min(m.name) AS name, {q(ASSIGNED)} AS zuordnungsstatus,
        'municipality_assignment' AS geometry_status, 'gemfa_vg25' AS source_id,
        CAST(NULL AS TEXT) AS ags, count(*) AS gemeinden, 0 AS case_competence_verified, 0 AS finanzflaeche_ok
        {base} WHERE m.zuordnungsstatus={q(ASSIGNED)}
        GROUP BY m.bufa_nr ORDER BY m.bufa_nr""","finanzamtsgebiete")
    # Combined map layer: dissolved office polygons plus every unresolved or extra feature.
    # This layer is a complete partition of the validated original reference, not a fully assigned tax map.
    print("Export: gebietskulisse (bundesweite Karte)",flush=True)
    export_layer(dst,dst,"SELECT geom, "+",".join(FA_FIELDS)+" FROM finanzamtsgebiete","gebietskulisse")
    sql=f"""SELECT g.geom, 'ags:'||g.AGS AS gebiet_id, CAST(NULL AS TEXT) AS bufa_nr,
         g.GEN AS name, m.zuordnungsstatus, 'unresolved' AS geometry_status, 'gemfa_vg25' AS source_id,
         g.AGS AS ags, 1 AS gemeinden, 0 AS case_competence_verified, 0 AS finanzflaeche_ok
         {base} WHERE m.zuordnungsstatus!={q(ASSIGNED)} ORDER BY g.AGS"""
    export_layer(dst,scratch,sql,"gebietskulisse",append=True)
    export_layer(dst,scratch,f"""SELECT geom, 'vg25:'||AGS AS gebiet_id, CAST(NULL AS TEXT) AS bufa_nr,
        GEN AS name, 'weiteres_vg25_gebiet' AS zuordnungsstatus, 'unresolved' AS geometry_status,
        'vg25_gem' AS source_id, AGS AS ags, 0 AS gemeinden, 0 AS case_competence_verified, 0 AS finanzflaeche_ok
        FROM {EXTRA} ORDER BY AGS""","gebietskulisse",append=True)

def union_geometry(geos):
    if hasattr(geos[0],"geom_type"):
        import shapely
        return shapely.union_all(geos)
    from osgeo import ogr
    merged=ogr.Geometry(ogr.wkbMultiPolygon)
    for g in geos:
        if g.GetGeometryName()=="POLYGON": merged.AddGeometry(g)
        else:
            for i in range(g.GetGeometryCount()): merged.AddGeometry(g.GetGeometryRef(i))
    return merged.UnionCascaded()

def validate(dst,vg,extras,rows,b):
    def layer(name,key,fields,ref):
        out=b.keyed(b.gpkg_rows(dst,name,[key]+fields),key)
        require(set(out)==set(ref),f"Schlüsselabweichung in {name}")
        for k,r in out.items():
            a=b.load(r["geometry_blob"])
            require(b.valid(a),f"Ungültige Geometrie {name}/{k}")
            require(b.equal(a,b.load(ref[k]["geometry_blob"])),f"Geometrieabweichung {name}/{k}")
            for f in fields: require(r[f]==ref[k][f],f"Attributabweichung {name}/{k}/{f}")
        return out
    main={a:{**r,**{k:v for k,v in rows[a].items() if k!="ags"}} for a,r in vg.items()}
    attr=FIELDS[1:]+MAP_FIELDS[1:]
    layer("gemeindezuordnungen","AGS",attr,main)
    open_rows={a:m for a,m in main.items() if m["zuordnungsstatus"] not in (ASSIGNED,SPECIAL)}
    special={a:m for a,m in main.items() if m["zuordnungsstatus"]==SPECIAL}
    layer("ungeklaerte_gebiete","AGS",attr,open_rows)
    layer("sondergebiete","AGS",attr,special)
    layer("weitere_vg25_gebiete","AGS",EXTRA_FIELDS[1:],extras)
    groups=defaultdict(list)
    for a,r in rows.items():
        if r["zuordnungsstatus"]==ASSIGNED: groups[r["bufa_nr"]].append(a)
    result=b.keyed(b.gpkg_rows(dst,"finanzamtsgebiete",FA_FIELDS),"bufa_nr")
    require(set(result)==set(groups),"BUFA-Schlüsselabweichung")
    area_assigned=0.0
    for code,ags_list in sorted(groups.items()):
        r=result[code]
        g=b.load(r["geometry_blob"])
        expected=union_geometry([b.load(vg[a]["geometry_blob"]) for a in ags_list])
        require(b.valid(g) and b.valid(expected) and b.equal(g,expected),
                f"BUFA-Gebiet entspricht nicht exakt der Vereinigung: {code}")
        require(r["gebiet_id"]=="bufa:"+code and r["name"]==rows[ags_list[0]]["name"] and
                r["gemeinden"]==len(ags_list) and r["case_competence_verified"]==0 and r["finanzflaeche_ok"]==0
                and r["geometry_status"]=="municipality_assignment" and r["zuordnungsstatus"]==ASSIGNED,
                f"BUFA-Attribute falsch: {code}")
        area_assigned+=b.area(g)
    combined={r["gebiet_id"]:r for r in result.values()}
    for a,r in {**open_rows,**special}.items():
        combined["ags:"+a]={**r,"name":r["GEN"],"bufa_nr":None,"ags":a,"gemeinden":1,
                           "source_id":"gemfa_vg25","geometry_status":"unresolved"}
    for a,r in extras.items():
        combined["vg25:"+a]={**r,"name":r["GEN"],"bufa_nr":None,"ags":a,"gemeinden":0,
                            "source_id":"vg25_gem","geometry_status":"unresolved",
                            "zuordnungsstatus":"weiteres_vg25_gebiet","case_competence_verified":0,"finanzflaeche_ok":0}
    layer("gebietskulisse","gebiet_id",FA_FIELDS[1:],combined)
    area_all=sum(b.area(b.load(r["geometry_blob"])) for r in list(vg.values())+list(extras.values()))
    area_main=sum(b.area(b.load(r["geometry_blob"])) for r in vg.values())
    require(math.isfinite(area_all) and area_all>0 and area_assigned<=area_all+1,"Ungültige Flächenbilanz")
    with closing(ro(dst)) as c:
        require(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"GPKG SQLite Integrität fehlgeschlagen")
        require(not c.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Fremdschlüsselfehler")
    return {"layer_counts":{"finanzamtsgebiete":len(result),"gemeindezuordnungen":len(vg),
                            "ungeklaerte_gebiete":len(open_rows),"sondergebiete":len(special),
                            "weitere_vg25_gebiete":len(extras),"gebietskulisse":len(combined)},
            "eindeutige_bufa":len(result),"originalgeometrien_geprueft":len(vg)+len(extras),
            "vereinigungen_geprueft":len(result),"gebietskulisse_mengenidentisch_zur_vg25_referenz":True,
            "neue_luecken_oder_ueberlappungen_gegenueber_validierter_referenz":False,
            "flaeche_epsg25832_m2":area_all,"gemeindeflaeche_epsg25832_m2":area_main,
            "zugeordnet_epsg25832_m2":area_assigned,
            "flaechenabdeckung_prozent":100*area_assigned/area_all,"sqlite_integrity":"ok"}

def build(release,gemfa,output):
    release,gemfa,output=map(Path,(release,gemfa,output))
    release,gemfa=release.resolve(),gemfa.resolve()
    require(not output.exists() and not output.is_symlink(),"Ausgabeverzeichnis bereits vorhanden")
    hashes,manifest,quality=verify_release(release)
    xml_hash=sha(gemfa)
    gm=read_json(gemfa.parent/"manifest.json")
    require(xml_hash==gm["xml_sha256"] and xml_hash in manifest["sources"].values() and
            gm["export_date"]==quality["gemfa_export"],"GemFA ist nicht der zur VG25-GemFA-Fassung passende Export")
    gm_hash=sha(gemfa.parent/"manifest.json")
    b=geom_backend(release/"build_vg25_gemfa.py")
    src=release/"VG25-GemFA.gpkg"
    print("Lade AGS, GemFA-Regeln und Geometrien",flush=True)
    vg=b.keyed(b.gpkg_rows(src,MAIN,FIELDS),"AGS")
    extras=b.keyed(b.gpkg_rows(src,EXTRA,EXTRA_FIELDS),"AGS")
    require(len(vg)==quality["gemfa_ags"] and len(vg)+len(extras)==quality["vg25_ags"],
            "Anzahl AGS stimmt nicht mit geprüftem Release überein")
    data=catalog(gemfa)
    rows=classify(vg,data)
    counts=Counter(r["zuordnungsstatus"] for r in rows.values())
    if xml_hash==SNAP_HASH:
        comparison=counts.copy()
        if comparison.get("bufa_ungeklaert"):
            comparison[ASSIGNED]+=comparison.pop("bufa_ungeklaert")
        require(comparison==KNOWN,f"Regression gegen bekannten Audit: {dict(counts)} statt {KNOWN}")
    require(counts[ASSIGNED]>0,"Keine auflösbaren Finanzamtsflächen")
    print("Zuordnungsklassen:",compact(counts),flush=True)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".finanzamt-",dir=output.parent) as td:
        tmp=Path(td); folder=tmp/"candidate"; folder.mkdir()
        dst=folder/"Finanzamtsgebiete-DE.gpkg"
        build_layers(dst,src,rows,tmp,quality["vg25_geometriestand"])
        print("Unabhängige Geometrie- und Schlüsselprüfung",flush=True)
        stats=validate(dst,vg,extras,rows,b)
        require(all(sha(release/n)==h for n,h in hashes.items()) and sha(gemfa)==xml_hash
                and sha(gemfa.parent/"manifest.json")==gm_hash,"Eingaben während Aufbau verändert")
        report={"version":VERSION,"status":"validierter_kandidat","freigabe":False,
                "fachliche_finanzamtsfreigabe":False,"gemfa_ags":len(vg),
                "gemfa_finanzbehoerden":len(data[1]),"adressregeln":data[-1],
                "zuordnungsklassen":dict(counts),"ags_abdeckung_prozent":100.0,
                "gemeindebasierte_zuordnung_prozent":100*counts[ASSIGNED]/len(vg),
                "klassifizierte_ags_ohne_plz":sum(not plzs(d.get("PLZ")) for d in data[0].values()),
                "vg25_geometriestand":quality["vg25_geometriestand"],"gemfa_export":gm["export_date"],
                "gv_isys_stand":quality["gv_isys_stand"],"fachlicher_gebietsstand_vollstaendig_harmonisiert":False,
                "amtliche_und_adressbasierte_teilgebiete_integriert":False,
                "absolute_lueckenfreiheit_nicht_geprueft":True,"crs":"EPSG:25832",**stats}
        write_json(folder/"qualitaetsbericht.json",report)
        write_json(folder/"offene_zuordnungen.json",[r for r in rows.values() if r["zuordnungsstatus"]!=ASSIGNED])
        write_json(folder/"manifest.json",{"version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
                   "status":"candidate","freigabe":False,"schema_version":1,"sources":{
                   "vg25_gemfa_release":str(release),"vg25_gemfa_sha256":hashes,"gemfa":str(gemfa),
                   "gemfa_sha256":xml_hash,"gemfa_manifest_sha256":gm_hash,"source_urls":manifest["source_urls"]},
                   "attribution":manifest.get("attribution"),"crs":"EPSG:25832",
                   "backend":b.BACKEND,"gdal":subprocess.check_output(["ogr2ogr","--version"],text=True).strip(),
                   "builder_sha256":sha(Path(__file__)),"disclaimer":DISCLAIMER,
                   "date_note":"Quellenstände sind verschieden; AGS-Mengen stimmen überein, nicht notwendigerweise Gebietsstand."})
        # Embed provenance and quality in the GeoPackage itself for portable use in QGIS.
        with closing(sqlite3.connect(dst)) as c:
            c.execute("CREATE TABLE datenstand (id INTEGER PRIMARY KEY, schluessel TEXT UNIQUE NOT NULL, wert TEXT NOT NULL)")
            content={"manifest":read_json(folder/"manifest.json"),"qualitaetsbericht":report,"hinweis":DISCLAIMER}
            c.executemany("INSERT INTO datenstand(schluessel,wert) VALUES (?,?)",
                          [(k,compact(v)) for k,v in content.items()])
            c.execute("INSERT INTO gpkg_contents(table_name,data_type,identifier,description) VALUES (?,?,?,?)",
                      ("datenstand","attributes","datenstand","Quellen, Prüfsummen, Datenstände und Qualität"))
            c.commit()
            require(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"GPKG nach Metadatenexport fehlerhaft")
        shutil.copy2(Path(__file__),folder/Path(__file__).name)
        (folder/"SHA256SUMS").write_text("".join(f"{sha(p)}  {p.name}\n" for p in sorted(folder.iterdir()) if p.is_file()))
        require(not output.exists() and not output.is_symlink(),"Ausgabeverzeichnis inzwischen vorhanden")
        folder.rename(output)
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    print("DATEI:",output/"Finanzamtsgebiete-DE.gpkg",flush=True)
    return report

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",action="version",version=VERSION)
    for k in ("vg25-release","gemfa","output"): p.add_argument("--"+k,type=Path,required=True)
    args=p.parse_args(argv)
    build(args.vg25_release,args.gemfa,args.output)

if __name__=="__main__":
    main()
