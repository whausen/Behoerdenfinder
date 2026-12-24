#!/usr/bin/env python3
"""Build a GemFA-key-compatible VG25 municipality layer. Never activate it."""
import argparse
from contextlib import closing
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

VERSION = "1.0.2"
VG_URL = "https://daten.gdz.bkg.bund.de/produkte/vg/vg25_ebenen/aktuell/vg25.utm32s.gpkg.zip"
ANNEX_URL = "https://sgx.geodatenzentrum.de/web_public/gdz/dokumentation/deu/anlagen_vg.pdf"
HVBG_URL = "https://basisdienste.geoportal.hessen.de/ogc/borders"
HAN = ("06435014", "06415000")
SL = ("10942115", "10042999")
MAIN = "vg25_gem"
EXTRA = "vg25_weitere_gebiete"

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def verify(folder, filename):
    p = folder / filename
    require(p.is_file(), f"Datei fehlt: {p}")
    entries = {}
    for line in (folder / "SHA256SUMS").read_text().splitlines():
        h, n = line.split(maxsplit=1)
        n = n.lstrip("*").removeprefix("./")
        require(n not in entries, f"Doppelte Prüfsumme: {n}")
        entries[n] = h
    require(filename in entries and sha(p) == entries[filename], f"SHA256-Prüfung fehlgeschlagen: {p}")
    return p

def read_json(p):
    return json.loads(p.read_text(encoding="utf-8"))

def write_json(p, obj):
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True)+"\n", encoding="utf-8")

def norm(s):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", str(s)).casefold())

def ro(p):
    return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)

def gpkg_rows(path, layer, fields):
    with closing(ro(path)) as c:
        c.row_factory = sqlite3.Row
        meta = c.execute("SELECT column_name,srs_id,geometry_type_name FROM gpkg_geometry_columns WHERE table_name=?", (layer,)).fetchall()
        require(len(meta)==1, f"Kein eindeutiger Geometrielayer: {layer}")
        col, srid, typ = meta[0]
        require(srid == 25832 and typ.upper() in ("POLYGON","MULTIPOLYGON","GEOMETRY"), f"Unerwartetes CRS/Typ: {layer}/{srid}/{typ}")
        srs = c.execute("SELECT organization,organization_coordsys_id FROM gpkg_spatial_ref_sys WHERE srs_id=?", (srid,)).fetchone()
        require(srs and srs[0].upper()=="EPSG" and srs[1]==25832, f"CRS nicht EPSG:25832: {layer}")
        qfields = ",".join('"'+x+'"' for x in fields)
        sql = f'SELECT {qfields},"{col}" AS geometry_blob FROM "{layer}"'
        return [dict(r) for r in c.execute(sql)]

def wkb(blob):
    require(isinstance(blob, bytes) and len(blob)>8 and blob[:2]==b"GP" and blob[2]==0, "Ungültiger GeoPackage-Header")
    flags=blob[3]
    env=(flags>>1)&7
    require(env in (0,1,2,3,4) and not flags&16 and not flags&32,"Leere/erweiterte Geometrie")
    require(struct.unpack(("<" if flags&1 else ">")+"i",blob[4:8])[0]==25832,"Geometrie-CRS abweichend")
    return blob[8+{0:0,1:32,2:48,3:48,4:64}[env]:]

try:
    import shapely
    BACKEND = "Shapely "+shapely.__version__+" / GEOS "+shapely.geos_version_string
    def load(b): return shapely.from_wkb(wkb(b))
    def area(g): return float(g.area)
    def bounds(g): return tuple(g.bounds)
    def valid(g): return g.geom_type in ("Polygon","MultiPolygon") and g.is_valid and not g.is_empty and math.isfinite(g.area) and g.area>0
    def equal(a,b): return bool(a.equals(b))
    def inter(a,b): return float(a.intersection(b).area)
    def diff(a,b): return float(a.symmetric_difference(b).area)
except ImportError:
    from osgeo import ogr
    BACKEND = "OGR / GEOS "+str(ogr.GetGEOSVersionMajor())+"."+str(ogr.GetGEOSVersionMinor())
    def load(b): return ogr.CreateGeometryFromWkb(wkb(b))
    def area(g): return float(g.GetArea())
    def bounds(g):
        x1,x2,y1,y2=g.GetEnvelope()
        return x1,y1,x2,y2
    def valid(g): return g is not None and g.GetGeometryName() in ("POLYGON","MULTIPOLYGON") and g.IsValid() and not g.IsEmpty() and math.isfinite(area(g)) and area(g)>0
    def equal(a,b):
        # OGR Equals can be structural; symmetric difference also covers ring-order changes.
        return bool(a.Equals(b)) or a.SymmetricDifference(b).IsEmpty()
    def inter(a,b): return float(a.Intersection(b).GetArea())
    def diff(a,b): return float(a.SymmetricDifference(b).GetArea())

def keyed(rows, field):
    out={}
    for r in rows:
        k=r[field]
        require(isinstance(k,str) and bool(k) and k not in out,f"Fehlender/doppelter Schlüssel {field}={k}")
        out[k]=r
    return out

def gemfa_keys(p):
    root=ET.parse(p).getroot()
    rows=root.findall("{*}BundeslandListe/{*}Bundesland/{*}GemeindeListe/{*}Gemeinde")
    require(rows,"Keine GemFA-Gemeinden im XML gefunden")
    keys={}
    for e in rows:
        k=e.get("AGS")
        require(k is not None and re.fullmatch(r"[0-9]{8}",k),f"Ungültiger GemFA-AGS: {k}")
        # Some formats may repeat a municipality; do not silently collapse.
        require(k not in keys,f"Doppelter GemFA-AGS: {k}")
        keys[k]=dict(e.attrib)
    return keys

def annex_evidence(pdf):
    txt=subprocess.check_output(["pdftotext","-layout",str(pdf),"-"],text=True)
    t=" ".join(txt.split())
    require(re.search(r"109420115115\s+10942115\s+100420115115\s+Deutsch.Luxemburgisches Hoheitsgebiet\s*\[Perl\]",t),"BKG-Anlage D: Perl-Schlüssel nicht nachgewiesen")
    require(re.search(r"10\s*0\s*42\s*999(?!\d)",t) and "statistischen Verzeichnissen" in t and "saarländische" in t.lower(),"BKG-Anlage D: statistischer Sondergebietsschlüssel nicht nachgewiesen")
    return {"quelle":ANNEX_URL,"fundstelle":"Anlage D, Saarland/Perl","bkg_ags":SL[0],"statistischer_ags":SL[1],"sha256":sha(pdf)}

def hanau_evidence(src, gv, events, hvbg, vg_date, gv_date):
    old,new=HAN
    require(new in gv and old not in gv and gv[new]["ars"]=="064150000000","GV-ISys Hanau nicht eindeutig")
    candidates=[r for e in events["events"] for r in e["rows"] if r["ags_before"]==old and r["ags_after"]==new and r["level"]=="Gemeinde"]
    require(len(candidates)==1,"Amtlicher Hanau-Änderungsnachweis fehlt/mehrdeutig")
    r=candidates[0]
    require(r["change_type"]=="schluesselaenderung" and vg_date<r["valid_from_legal"]<=gv_date and r["valid_from_statistical"]<=gv_date and r["ars_after"]==gv[new]["ars"] and r["ars_before"]==src["ARS"],"Hanau: Datum/Änderungsart/ARS widersprüchlich")
    h=[x for x in gpkg_rows(hvbg,"gemeinden",["GMDE_NR","GMDE_BZ","KREIS_NR","REGBEZ_NR","ERZEUGT_AM"]) if x["GMDE_NR"]=="415000" and x["KREIS_NR"]=="415" and x["REGBEZ_NR"]=="4" and x["GMDE_BZ"]=="Hanau"]
    require(len(h)==1,"HVBG Hanau nicht eindeutig")
    a,b=load(src["geometry_blob"]),load(h[0]["geometry_blob"])
    require(valid(a) and valid(b),"Ungültige Hanau-Geometrie")
    ai,bi,ov=area(a),area(b),inter(a,b)
    delta=diff(a,b)
    # Similarity test for identifying the same city, not a boundary accuracy claim.
    require(ov/ai>=0.99 and ov/bi>=0.99,"Hanau: räumliche Identität nicht bestätigt")
    return {"regel":"hanau_auskreisung","source_row":r,"gv_isys":gv[new],
            "hvbg":{k:v for k,v in h[0].items() if k!="geometry_blob"},
            "hvbg_url":HVBG_URL,"vg25_m2":ai,"hvbg_m2":bi,"schnittmenge_m2":ov,
            "symmetrische_differenz_m2":delta,"ueberdeckung_vg25_prozent":100*ov/ai,
            "ueberdeckung_hvbg_prozent":100*ov/bi,"geometrie":"VG25 unverändert; HVBG nur Identitätsnachweis"}

def plan(vg, gemfa, gv, events, hvbg, annex, vg_date, gv_date):
    mapped={k:k for k in sorted(set(vg)&set(gemfa))}
    evidence={}
    for old,new in (HAN,SL):
        if new not in gemfa or new in mapped: continue
        require(old in vg and old not in gemfa,f"Quellschlüssel für {new} fehlt oder wird noch in GemFA benötigt")
        if (old,new)==HAN:
            require(norm(vg[old]["GEN"])=="hanau" and vg[old]["BSG"]==1,"VG25 Hanau nicht eindeutig")
            require(norm(gemfa[new].get("Name","")).startswith("hanau"),"GemFA Hanau-Name widersprüchlich")
            evidence[new]=hanau_evidence(vg[old],gv,events,hvbg,vg_date,gv_date)
        else:
            require("hoheitsgebiet" in norm(gemfa[new].get("Name","")),"GemFA Sondergebietsname widersprüchlich")
            require(new in gv and old not in gv and gv[new]["ars"]=="100429999999" and gv[new]["type"]=="66" and not gv[new]["bufa"],"GV-ISys Sondergebiet nicht eindeutig")
            require(vg[old]["BSG"]==2 and vg[old]["ARS"]=="109420115115" and vg[old]["LKZ"]=="SL" and "hoheitsgebiet" in norm(vg[old]["GEN"]),"VG25 Sondergebiet nicht eindeutig")
            require([k for k,r in vg.items() if k.startswith("10") and r["BSG"]==2]==[old],"Weitere saarländische Sondergebietsgeometrien vorhanden")
            evidence[new]={"regel":"statistischer_sondergebietsschluessel","bkg":annex_evidence(annex),"gv_isys":gv[new],"keine_finanzamtsableitung":True}
        mapped[new]=old
    missing=sorted(set(gemfa)-set(mapped))
    require(not missing,f"Unbelegte GemFA-AGS: {missing}; keine automatische Zuordnung")
    require(len(set(mapped.values()))==len(mapped),"Quellgeometrie mehrfach verwendet")
    return mapped,evidence

def check_gpkg(path):
    with closing(ro(path)) as c:
        require(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)],f"SQLite-Integrität: {path}")

def validate(path, vg, mapped, *, validate_attributes=False, gv=None, proof=None, vg_date=None):
    check_gpkg(path)
    fields=["AGS","ARS","AGS_ORIGINAL"]
    if validate_attributes: fields+=["STATUS","FINANZFLAECHE_OK","GEMFA_MATCH","GEOMETRIESTAND","ARS_ORIGINAL","GEN_ORIGINAL","OBJID_ORIGINAL","GF","BSG","LKZ","GEN"]
    main=keyed(gpkg_rows(path,MAIN,fields),"AGS")
    extra=keyed(gpkg_rows(path,EXTRA,["AGS"]),"AGS")
    expected_extra=set(vg)-set(mapped.values())
    require(set(main)==set(mapped),"GemFA-AGS-Menge abweichend")
    require(set(extra)==expected_extra,"Zusatzgebiete abweichend")
    changed=[]
    for new,old in sorted(mapped.items()):
        r=main[new]
        require(r["AGS_ORIGINAL"]==old,f"AGS_ORIGINAL falsch: {new}")
        if validate_attributes:
            require(r["GEMFA_MATCH"]==1 and r["FINANZFLAECHE_OK"]==0,f"Unzulässige Freigabe-Markierung: {new}")
            for f in ("ARS","GEN","OBJID"):
                require(r[f+"_ORIGINAL"]==vg[old][f],f"Originalattribut falsch: {new}/{f}")
            for f in ("GF","BSG","LKZ"):
                require(r[f]==vg[old][f],f"Attribut falsch: {new}/{f}")
            require(r["GEOMETRIESTAND"]==vg_date,f"Geometriestand falsch: {new}")
            expected=gv[new] if new!=old else {"ars":vg[old]["ARS"],"name":vg[old]["GEN"]}
            require(r["ARS"]==expected["ars"] and r["GEN"]==expected["name"] and r["STATUS"]==(proof[new]["regel"] if new!=old else "unveraendert"),f"Zielattribute falsch: {new}")
        if not same_geom(vg[old],r): changed.append(new)
    for k,r in extra.items():
        if not same_geom(vg[k],r): changed.append(k)
    require(not changed,f"Geometrieabweichung: {changed[:30]}")
    return {"gemeinden":len(main),"weitere_gebiete":len(extra),"fehlende_ags":[],"doppelte_ags":0,"null_oder_ungueltige_geometrien":0,
            "geometrien_einzeln_identisch":len(main)+len(extra),"originalgebiet_mengenidentisch":True,
            "keine_neuen_luecken_oder_ueberlappungen_gegenueber_original":True}

def same_geom(orig, new):
    # Source geometry is validated independently; repeat validity on output.
    a,b=orig["geometry_blob"],new["geometry_blob"]
    g=load(b)
    require(valid(g),"Ungültige Ausgabegeometrie")
    return wkb(a)==wkb(b) or equal(load(a),g)

def geometry_audit(vg):
    geo={}
    boxes=[]
    for k,r in vg.items():
        g=load(r["geometry_blob"])
        require(valid(g),f"Ungültige VG25-Geometrie {k}")
        x1,y1,x2,y2=bounds(g)
        require(all(math.isfinite(x) for x in (x1,y1,x2,y2)),f"Ungültige Ausdehnung {k}")
        geo[k]=g
        boxes.append((x1,x2,y1,y2,k))
    print(f"Geometrieprüfung: {len(geo)} gültige Originalflächen. Flächenüberschneidungen werden geprüft.",flush=True)
    active=[]
    overlaps=[]
    pairs=0
    for i,(x1,x2,y1,y2,k) in enumerate(sorted(boxes),1):
        active=[b for b in active if b[1]>=x1]
        for _,_,ay1,ay2,j in active:
            if ay2<=y1 or y2<=ay1: continue
            pairs+=1
            g,h=geo[k],geo[j]
            # Boundary contacts are not positive-area overlaps.
            if hasattr(g,"relate_pattern") and not g.relate_pattern(h,"2********"): continue
            amt=inter(g,h)
            require(math.isfinite(amt) and amt>=0,"Schnittfläche ungültig")
            if amt>0:
                overlaps.append({"ags_a":min(j,k),"ags_b":max(j,k),"m2":amt,
                    "sondergebiet_beteiligt":vg[j]["BSG"]!=1 or vg[k]["BSG"]!=1})
        active.append((x1,x2,y1,y2,k))
        if i%1000==0: print(f"  {i}/{len(boxes)} Flächen",flush=True)
    return {"gueltige_originalgeometrien":len(geo),"summierte_flaeche_m2":sum(area(g) for g in geo.values()),
            "bbox_kandidatenpaare":pairs,"positive_ueberlappungen":len(overlaps),"ueberlappungen_ueber_1m2":sum(x["m2"]>1 for x in overlaps),
            "regulaere_ueberlappungen_ueber_1m2":sum(x["m2"]>1 and not x["sondergebiet_beteiligt"] for x in overlaps),
            "ueberlappungen":overlaps,"toleranz_m2_nur_bericht":1.0,"absolute_lueckenfreiheit_nicht_geprueft":True}

def quote(v):
    return "'"+str(v).replace("'","''")+"'"

def sql_case(default, values):
    return "CASE AGS "+" ".join(f"WHEN {quote(k)} THEN {quote(v)}" for k,v in sorted(values.items()))+" ELSE "+default+" END" if values else default

def create_output(path, source, vg, mapped, proof, gv, vg_date):
    rekeys={old:new for new,old in mapped.items() if new!=old}
    arss={old:gv[new]["ars"] for old,new in rekeys.items()}
    names={old:gv[new]["name"] for old,new in rekeys.items()}
    statuses={old:proof[new]["regel"] for old,new in rekeys.items()}
    extras=sorted(set(vg)-set(mapped.values()))
    # Usually there are 34 extras; no huge IN-clause of all 10k GemFA keys.
    cond="AGS IN ("+",".join(map(quote,extras))+")" if extras else "0"
    sql=f"""SELECT geom, {sql_case("AGS",rekeys)} AS AGS,
        {sql_case("ARS",arss)} AS ARS, {sql_case("GEN",names)} AS GEN,
        AGS AS AGS_ORIGINAL, ARS AS ARS_ORIGINAL, GEN AS GEN_ORIGINAL, OBJID AS OBJID_ORIGINAL,
        GF, BSG, LKZ, {quote("BKG VG25")} AS QUELLE, {quote(vg_date)} AS GEOMETRIESTAND,
        1 AS GEMFA_MATCH, 0 AS FINANZFLAECHE_OK,
        {sql_case("'unveraendert'",statuses)} AS STATUS
        FROM vg25_gem WHERE NOT ({cond}) ORDER BY AGS"""
    cmd=["ogr2ogr","-f","GPKG",str(path),str(source),"-dialect","SQLite","-sql",sql,"-nln",MAIN,"-nlt","PROMOTE_TO_MULTI"]
    subprocess.run(cmd,check=True)
    subprocess.run(["ogr2ogr","-update","-f","GPKG",str(path),str(source),"-dialect","SQLite","-sql",f"SELECT * FROM vg25_gem WHERE {cond} ORDER BY AGS","-nln",EXTRA,"-nlt","PROMOTE_TO_MULTI"],check=True)

def extract_verified(zip_path, entry, local):
    with zipfile.ZipFile(zip_path) as z, z.open(entry) as f, open(local,"rb") as g:
        require(hashlib.file_digest(f,"sha256").hexdigest()==hashlib.file_digest(g,"sha256").hexdigest(),f"Extrahierte Datei weicht vom geprüften ZIP ab: {local}")
    return local

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("vg-snapshot","gemfa","gv-snapshot","changes-snapshot","hvbg-dir","previous","output"):
        p.add_argument("--"+n,type=Path,required=n!="previous")
    p.add_argument("--version",action="version",version=VERSION)
    args=p.parse_args()
    require(not args.output.exists(),"Ausgabeverzeichnis existiert bereits")
    # Import existing project parsers, no parallel schema versions.
    import archive_sources
    import parse_gebietsaenderungen
    import release
    vzip=verify(args.vg_snapshot,"vg25.utm32s.gpkg.zip")
    source=extract_verified(vzip,"vg25_ebenen/DE_VG25.gpkg",args.vg_snapshot/"original/vg25_ebenen/DE_VG25.gpkg")
    annex=extract_verified(vzip,"dokumentation/anlagen_vg.pdf",args.vg_snapshot/"original/dokumentation/anlagen_vg.pdf")
    datefile=extract_verified(vzip,"dokumentation/aktualitaet.txt",args.vg_snapshot/"original/dokumentation/aktualitaet.txt")
    vg_date=dt.datetime.strptime(datefile.read_text().strip(),"%d.%m.%Y").date().isoformat()
    gemfa=args.gemfa.resolve()
    gmanifest=read_json(gemfa.parent/"manifest.json")
    require(sha(gemfa)==gmanifest["xml_sha256"],"GemFA Manifest-Prüfsumme falsch")
    gvzip=verify(args.gv_snapshot,"gv100ad.zip")
    gv_date, records=archive_sources.gv_records(gvzip)
    gv={r["key"]:r for r in records.values() if r["level"]=="60"}
    books=sorted(args.changes_snapshot.glob("gebietsaenderungen-*.xlsx"))
    require(len(books)==1,"Genau eine archivierte Gebietsaenderungsdatei erwartet")
    changes=verify(args.changes_snapshot,books[0].name)
    change_url=verify(args.changes_snapshot,"source-url.txt").read_text().strip()
    events=parse_gebietsaenderungen.parse(changes,change_url)
    hvbg=verify(args.hvbg_dir,"hvbg-he.gpkg")
    hvbg_gml=verify(args.hvbg_dir.parent,"gemeindenHE_wfs.gml")
    gvurl=verify(args.gv_snapshot,"source-url.txt")
    changeurl=verify(args.changes_snapshot,"source-url.txt")
    input_paths=[vzip,source,annex,datefile,gemfa,gemfa.parent/"manifest.json",gvzip,gvurl,changes,changeurl,hvbg,hvbg_gml,Path(__file__).resolve(),Path(archive_sources.__file__).resolve(),Path(parse_gebietsaenderungen.__file__).resolve(),Path(release.__file__).resolve()]
    hashes={str(x.resolve()):sha(x) for x in input_paths}
    print("Einlesen: GemFA, VG25 und amtliche Schlüsselreferenzen",flush=True)
    keys=gemfa_keys(gemfa)
    vg=keyed(gpkg_rows(source,MAIN,["AGS","ARS","GEN","OBJID","GF","BSG","LKZ"]),"AGS")
    require(all(re.fullmatch(r"[0-9]{8}",k) for k in vg),"Ungültiger Original-AGS")
    mapped,proof=plan(vg,keys,gv,events,hvbg,annex,vg_date,gv_date)
    print(f"GemFA {len(keys)} AGS, VG25 {len(vg)} AGS. Belegte Transformationen: {list(proof)}",flush=True)
    audit=geometry_audit(vg)
    previous=None
    if args.previous:
        hashes[str(args.previous.resolve())]=sha(args.previous)
        print("Unabhängige Prüfung des bestehenden Kandidaten",flush=True)
        previous=validate(args.previous,vg,mapped)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".vg25-gemfa-",dir=args.output.parent) as tmp:
        folder=Path(tmp)/"candidate"
        folder.mkdir()
        target=folder/"VG25-GemFA.gpkg"
        print("Reproduzierbarer Neuaufbau",flush=True)
        create_output(target,source,vg,mapped,proof,gv,vg_date)
        result=validate(target,vg,mapped,validate_attributes=True,gv=gv,proof=proof,vg_date=vg_date)
        # Re-check all sources after processing; no mutable inputs accepted.
        require(all(sha(Path(n))==h for n,h in hashes.items()),"Eingaben während der Verarbeitung verändert")
        report={"version":VERSION,"status":"validierter_kandidat","gemfa_ags":len(keys),"vg25_ags":len(vg),"ags_abdeckung_prozent":100.0,
                "identische_ags":len(mapped)-len(proof),"fachlich_belegte_transformationen":proof,
                "vg25_geometriestand":vg_date,"gv_isys_stand":gv_date,"gemfa_export":gmanifest["export_date"],
                "gemfa_ags_nicht_in_gv_isys":sorted(set(keys)-set(gv)),"gv_isys_ags_nicht_in_gemfa":sorted(set(gv)-set(keys)),
                "direkte_ars_abweichungen":[{"ags":k,"vg25_ars":vg[k]["ARS"],"gv_isys_ars":gv[k]["ars"]} for k in sorted(set(keys)&set(vg)&set(gv)) if vg[k]["ARS"]!=gv[k]["ars"]],
                "neuer_kandidat":result,"bisheriger_kandidat":previous,"topologie":audit,
                "fachlicher_gebietsstand_vollstaendig_harmonisiert":False,
                "finanzamtszuordnung_geprueft":False,"freigabe":False}
        write_json(folder/"qualitaetsbericht.json",report)
        write_json(folder/"schluesseltransformationen.json",proof)
        write_json(folder/"manifest.json",{"version":VERSION,"schema_version":1,"status":"candidate","created_at":dt.datetime.now(dt.timezone.utc).isoformat(),
                   "sources":hashes,"source_urls":{"vg25":VG_URL,"bkg_anlage_d":ANNEX_URL,"gv_isys":gvurl.read_text().strip(),
                   "changes":change_url,"hvbg":HVBG_URL,"gemfa":gmanifest["source_url"]},"backend":BACKEND,
                   "gdal":subprocess.check_output(["ogr2ogr","--version"],text=True).strip(),
                   "attribution":"BKG VG25; Statistische Ämter des Bundes und der Länder, Destatis; BZSt GemFA; HVBG Hessen. Original-Nutzungsbedingungen beachten.",
                   "git_head":subprocess.check_output(["git","-C",str(Path(__file__).resolve().parent),"rev-parse","HEAD"],text=True).strip(),
                   "freigabe":False})
        shutil.copy2(Path(__file__),folder/Path(__file__).name)
        (folder/"SHA256SUMS").write_text("".join(f"{sha(x)}  {x.name}\n" for x in sorted(folder.iterdir()) if x.is_file()),encoding="utf-8")
        require(not args.output.exists(),"Ausgabeverzeichnis inzwischen vorhanden")
        folder.rename(args.output)
    print(json.dumps({k:v for k,v in report.items() if k not in ("topologie","fachlich_belegte_transformationen","direkte_ars_abweichungen")},ensure_ascii=False,indent=2),flush=True)
    print("TOPOLOGIE:",json.dumps({k:v for k,v in audit.items() if k!="ueberlappungen"},ensure_ascii=False),flush=True)
    print("KANDIDAT:",args.output,flush=True)
    print("Keine Aktivierung, keine PostGIS- oder Dienständerung.",flush=True)

if __name__=="__main__":
    main()
