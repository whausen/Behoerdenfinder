"""Fortführung des bundesweiten Finanzamtsgebietskandidaten 1.1.1."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

import shapely as s
from shapely.strtree import STRtree
try:
    from . import finanzamt_detail as d
except ImportError:
    import finanzamt_detail as d

b = d.base
need = d.need
VERSION = "1.1.2"
OFFICIAL = "official_wfs_clip"
STATISTICAL = "gv_isys_municipality_candidate"
NOTE = ("Interner bundesweiter Kandidat. Bestehende GemFA-/Adressflächen 1.1.1 bleiben erhalten. "
        "Amtliche WFS-Flächen werden für offene Teilflächen verwendet, soweit Identität, Geometrie "
        "und vorhandene Evidenz passen. WFS-Originalgrenzen in separater Kontrollansicht. "
        "GV-ISys ist statistische Vergleichsevidenz, keine amtliche Finanzamtsgrenze. "
        "Alle Ergänzungen sind prüfbedürftig; Quellenstände sind nicht vollständig harmonisiert.")
PREV_FILES = {"Finanzamtsgebiete-DE.gpkg","audit-ags-abgleich.json","basis-erhalten.json",
              "detailpruefung.json","finanzamt_detail.py","gv-isys-vergleich.json",
              "manifest.json","offene_zuordnungen.json","qualitaetsbericht.json"}
SNAP_FILES = {"capabilities.xml","schema.xsd","hits-before.xml","features.gml","hits-after.xml",
              "manifest.json"}
FIELDS = d.FIELDS
WFS = "{http://www.opengis.net/wfs/2.0}"
GML = "{http://www.opengis.net/gml/3.2}"
CRS = {"EPSG:25832","urn:ogc:def:crs:EPSG::25832","http://www.opengis.net/def/crs/EPSG/0/25832"}

def now():
    return datetime.now(timezone.utc).isoformat()

def write_sums(folder):
    (folder/"SHA256SUMS").write_text("".join(f"{b.sha(p)}  {p.name}\n" for p in sorted(folder.iterdir()) if p.is_file() and p.name!="SHA256SUMS"))

def sums(folder, expected):
    got = {}
    for line in (folder/"SHA256SUMS").read_text().splitlines():
        h,n = line.split(maxsplit=1)
        n=n.lstrip("*").removeprefix("./")
        need(n in expected and n not in got and re.fullmatch(r"[a-f0-9]{64}",h), "Ungültiger SHA256-Eintrag: "+n)
        p=folder/n
        need(p.is_file() and not p.is_symlink() and b.sha(p)==h,"SHA256: "+str(p))
        got[n]=h
    need(set(got)==expected,"Unvollständige Prüfsummen: "+str(folder))
    return got

def config(path):
    c=b.read_json(path); need(c["schema_version"]==1 and set(c["sources"])=={"de.by","de.hh"},"Quellenkonfiguration ungültig")
    for state,k in c["sources"].items():
        need(k["url"].startswith("https://") and k["mapping"] in ("by","hh"),"Quellenkonfiguration ungültig "+state)
    return c["sources"]

def get(url, params, file):
    full=url+"?"+urlencode(params)
    subprocess.run(["curl","--fail","--location","--retry","3","--max-time","900",
                    "--silent","--show-error",full,"-o",str(file)],check=True)
    need(file.stat().st_size>0,"Leere Antwort")
    return full

def hits(path):
    r=ET.parse(path).getroot()
    need(r.tag==WFS+"FeatureCollection" and re.fullmatch(r"[0-9]+",r.get("numberMatched","")),"WFS hits ungültig")
    return int(r.get("numberMatched"))

def raw_members(path,c):
    root=ET.parse(path).getroot()
    need(root.tag==WFS+"FeatureCollection","Keine WFS FeatureCollection")
    out={}
    for member in root.findall(WFS+"member"):
        need(len(member)==1,"Unerwartetes WFS-Mitglied")
        e=member[0]
        need(e.tag=="{"+c["namespace"]+"}"+c["typename"].split(":")[-1],"WFS Featuretyp abweichend")
        id=e.get(GML+"id")
        need(id and id not in out,"WFS ID fehlt/doppelt")
        names=[x.get("srsName") for x in e.iter() if x.get("srsName")]
        need(names and set(names)<=CRS,"WFS CRS nicht eindeutig EPSG:25832: "+id)
        attrs={x.tag.rsplit("}",1)[-1]:x.text for x in e if not len(x)}
        out[id]=attrs
    need(out,"Keine WFS Features")
    return out, {"numberMatched":root.get("numberMatched"),"numberReturned":root.get("numberReturned"),"timeStamp":root.get("timeStamp")}

def verify_source(folder,state,c):
    h=sums(folder,SNAP_FILES); m=b.read_json(folder/"manifest.json")
    need(m["state"]==state and m["source"]==c,"WFS Snapshot passt nicht zur Konfiguration")
    attrs,header=raw_members(folder/"features.gml",c)
    need(hits(folder/"hits-before.xml")==hits(folder/"hits-after.xml")==len(attrs)==m["features"],"WFS Umfang abweichend")
    need(m["response_metadata"]==header,"WFS Metadaten abweichend")
    return h,m,attrs

def fetch_one(folder,state,c):
    need(not folder.exists(),"Snapshot existiert: "+str(folder))
    folder.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".wfs-",dir=folder.parent) as temp:
        p=Path(temp)/"snapshot";p.mkdir()
        common={"SERVICE":"WFS","VERSION":"2.0.0"}
        typ={**common,"TYPENAMES":c["typename"]}
        queries={}
        for name,params in [
            ("capabilities.xml",{**common,"REQUEST":"GetCapabilities"}),
            ("schema.xsd",{**typ,"REQUEST":"DescribeFeatureType"}),
            ("hits-before.xml",{**typ,"REQUEST":"GetFeature","RESULTTYPE":"hits"}),
            ("features.gml",{**typ,"REQUEST":"GetFeature","SRSNAME":"EPSG:25832"}),
            ("hits-after.xml",{**typ,"REQUEST":"GetFeature","RESULTTYPE":"hits"})]:
            queries[name]=get(c["url"],params,p/name)
        cap=ET.parse(p/"capabilities.xml").getroot()
        need(cap.tag==WFS+"WFS_Capabilities" and c["typename"] in [e.text for e in cap.findall(".//"+WFS+"FeatureType/"+WFS+"Name")],"WFS Layer nicht in Capabilities")
        need(ET.parse(p/"schema.xsd").getroot().tag=="{http://www.w3.org/2001/XMLSchema}schema","Kein XSD")
        attrs,header=raw_members(p/"features.gml",c)
        need(hits(p/"hits-before.xml")==hits(p/"hits-after.xml")==len(attrs),"WFS Umfang vor/nach Abruf abweichend")
        b.write_json(p/"manifest.json",{"state":state,"retrieved_at":now(),"source":c,"requests":queries,
                      "features":len(attrs),"response_metadata":header,
                      "count_note":"Tatsächliche eindeutige Mitglieder gegen zweimalige hits-Antwort geprüft; GetFeature-Header ggf. inkonsistent."})
        write_sums(p); verify_source(p,state,c); p.rename(folder)
    print("WFS-SNAPSHOT:",state,folder,len(attrs),flush=True)

def norm(name):
    # No phonetic or fuzzy matches, no abbreviation expansion.
    x=unicodedata.normalize("NFC",str(name or "")).casefold().strip()
    x=re.sub(r"^finanzamt\s+","",x)
    return re.sub(r"[\s\-‐‑–—]+","",x)

def state_offices(data):
    _,offices,direct,_,_,_=data
    counts=Counter(o.get("BuFaNr") for o in offices.values())
    names={o["BuFaNr"]:o["Name"] for o in offices.values() if
           re.fullmatch(r"[0-9]{4}",o.get("BuFaNr") or "") and counts[o["BuFaNr"]]==1 and o.get("Name")}
    states=defaultdict(set)
    for ags,ids in direct.items():
        for i in ids:
            code=offices[i].get("BuFaNr")
            if code in names: states[code].add(ags[:2])
    return names,states

def identity(attrs,c,names,states):
    state=c["ags_prefix"]
    if c["mapping"]=="by":
        typ=attrs.get("behoerdenUntergruppe")
        if typ not in ("finanzaemter","finanzaemter-aussenstellen"):
            return None,"nicht_allgemeines_finanzamt"
        name=attrs.get("bezeichnung")
        possible=[k for k,v in names.items() if state in states.get(k,set()) and norm(v)==norm(name)]
        if len(possible)==1 and norm(name):return possible[0],"eindeutiger_name_landesbezug"
        return None,"dienststellenzuordnung_offen"
    code=attrs.get("finanzamt_nr"); name=attrs.get("finanzamt_name")
    if code in names and norm(name) and norm(names[code])==norm(name):
        # Published Hamburg office number is BUFA; the explicit state authority
        # and matching name prove the identity, even with no municipal reference.
        if states.get(code) and state not in states[code]: return None,"landesbezug_widerspruch"
        return code,"bufa_und_name_identisch"
    return None,"bufa_oder_name_abweichend"

def load_source(folder,state,c,backend,tmp,names,states):
    h,m,attrs=verify_source(folder,state,c)
    dst=tmp/(state+".gpkg")
    subprocess.run(["ogr2ogr","-f","GPKG",str(dst),str(folder/"features.gml"),"-oo","DOWNLOAD_SCHEMA=NO",
       "-oo","EXPOSE_GML_ID=YES","-oo","WRITE_GFS=NO","-a_srs","EPSG:25832","-nln","official",
       "-nlt","CONVERT_TO_LINEAR","-select","gml_id","-lco","GEOMETRY_NAME=geom"],check=True)
    rows=backend.keyed(backend.gpkg_rows(dst,"official",["gml_id"]),"gml_id")
    need(set(rows)==set(attrs),"WFS-Konvertierung ID-Abweichung")
    records=[]
    for id,r in sorted(rows.items()):
        g=d.polygon(s.from_wkb(backend.wkb(r["geometry_blob"])))
        need(d.valid(g),"Amtliche Geometrie ungültig: "+id)
        code,reason=identity(attrs[id],c,names,states)
        a=attrs[id]
        records.append({"id":id,"bufa":code,"status":reason,"source":state,
            "name":a.get("bezeichnung") or a.get("finanzamt_name"),
            "source_key":a.get("dienststellenSchluessel") or a.get("finanzamt_nr"),
            "source_date":a.get("stand") or a.get("aenderungsdatum"),
            "subgroup":a.get("behoerdenUntergruppe"),"attributes":a,"geometry":g})
    print("WFS:",state,len(records),dict(Counter(r["status"] for r in records)),flush=True)
    return records,{"snapshot":str(folder),"sha256":h,"manifest":m}

def codes(row,key):
    return {r["bufa"] for r in json.loads(row[key] or "[]") if r.get("bufa")}

def gv_gate(row,ev,rep,names,states):
    ags=row["ags"];code=ev.get("gv_isys_bufa")
    if row["zuordnungsstatus"]!=b.MISSING or codes(row,"direkte_refs") or codes(row,"plz_refs"):
        return None,"direkte_oder_plz_evidenz_vorhanden"
    if ev.get("ags")!=ags or ev.get("status")!="nur_gv_isys_hinweis" or code not in names or not ev.get("gemfa_katalog_bufa_eindeutig"):
        return None,"gv_schluessel_oder_bufa_offen"
    names_gv=ev.get("gv_isys_finanzamt")
    if not isinstance(names_gv,list) or not names_gv or {norm(x) for x in names_gv}!={norm(names[code])}:
        return None,"gv_name_abweichend"
    if ags[:2] not in states.get(code,set()):return None,"gv_landesbezug_offen"
    if not rep:return None,"adressbericht_fehlt"
    if set(rep.get("eindeutige_bufa",{}))-{code} or rep.get("koordinaten_konflikte",0):
        return None,"gv_adresswiderspruch"
    return code,"gv_statistischer_kandidat"

def official_gate(code,row,ev,rep):
    direct=codes(row,"direkte_refs");plz=codes(row,"plz_refs")
    observed=set(rep.get("eindeutige_bufa",{}))
    if direct and code not in direct and code not in observed:return False
    if not direct and plz and code not in plz and code not in observed:return False
    if not direct and observed and code not in observed:return False
    gv=ev.get("gv_isys_bufa")
    if not direct and ev.get("gemfa_katalog_bufa_eindeutig") and gv and gv!=code and code not in observed:return False
    return True

def read_features(path,layer,backend):
    out=[]
    for r in backend.gpkg_rows(path,layer,FIELDS):
        g=s.from_wkb(backend.wkb(r.pop("geometry_blob")))
        need(d.valid(g),"Ungültige Eingabe "+layer)
        out.append((r,g))
    need(len({p["gebiet_id"] for p,g in out})==len(out),"Doppelte Gebiets-ID "+layer)
    return out

def official_index(records):
    # Non-finance statewide agencies are excluded entirely: they describe
    # another authority type, not a competing general tax district.
    relevant=[r for r in records if r["status"]!="nicht_allgemeines_finanzamt"]
    return relevant,STRtree([r["geometry"] for r in relevant])

def cover(g,index):
    records,tree=index
    groups=defaultdict(list); unknown=[]
    for i in tree.query(g,predicate="intersects"):
        r=records[i];part=d.polygon(g.intersection(r["geometry"]))
        if part.is_empty:continue
        if r["bufa"]:groups[r["bufa"]].append(part)
        else:unknown.append(part)
    return {k:d.union(v) for k,v in groups.items()},d.union(unknown)

def split_open(g,row,ev,rep,full,index,names,states):
    groups,unknown=cover(g,index) if index else ({},d.union([]))
    source_objects=[]
    if index:
        records,tree=index
        for i in tree.query(g,predicate="intersects"):
            r=records[i]
            overlap=r["geometry"].intersection(g).area
            if overlap>0:
                source_objects.append({"id":r.get("id"),"source":r.get("source"),
                    "bufa":r["bufa"],"source_date":r.get("source_date"),"status":r["status"],
                    "schnittflaeche_m2":overlap})
        source_objects.sort(key=lambda r:str(r["id"]))
    result={}; rejected=[]
    for code,part in sorted(groups.items()):
        others=[p for k,p in groups.items() if k!=code]+[unknown]
        safe=d.polygon(part.difference(d.union(others)))
        if safe.is_empty:continue
        if not official_gate(code,row,ev,rep):
            rejected.append(code);continue
        result[(code,OFFICIAL)]=safe
    residual=d.polygon(g.difference(d.union(list(result.values()))))
    gv,reason=gv_gate(row,ev,rep,names,states)
    # GV applies to an entire municipality, never to an unexplained urban residual.
    # Within states with WFS sources, no statistical fill against a different
    # official code or unresolved source polygon. No WFS absence = proof.
    if gv and not full:gv=None;reason="gv_nicht_ganze_gemeinde"
    if gv and (set(groups)-{gv} or not unknown.is_empty):
        gv=None;reason="gv_amtlicher_quellenwiderspruch"
    if gv and not residual.is_empty:
        result[(gv,STATISTICAL)]=residual
        residual=d.union([])
    if not residual.is_empty:result[(None,"unresolved")]=residual
    d.partition_check(g,result)
    return result,{"gv_gate":reason,"wfs_bufa":sorted(groups),"wfs_nicht_zugeordnet_m2":unknown.area,
                   "wfs_evidenzkonflikte":rejected,"wfs_quellenobjekte":source_objects,"teile":[{"bufa":k[0],"methode":k[1],"flaeche_m2":v.area} for k,v in result.items()]}

def check_coverage(combined,total):
    gs=[g for _,g in combined]; tree=STRtree(gs)
    for i,g in enumerate(gs):
        need(d.valid(g),"Ungültige Ergebnisgeometrie")
        for j in tree.query(g,predicate="intersects"):
            if j>i:need(g.intersection(gs[j]).area<=.1,"Neue Überdeckung: "+combined[i][0]["gebiet_id"]+"/"+combined[j][0]["gebiet_id"])
    delta=abs(sum(g.area for g in gs)-total)
    need(delta<=.1,"Flächenbilanz außerhalb 0,1 m²: "+str(delta))
    return delta

def build(a):
    old,vg,gemfa,out=[Path(x).resolve() for x in (a.previous,a.vg25_release,a.gemfa,a.output)]
    need(not out.exists(),"Ausgabe existiert bereits")
    need(s.geos_version>=(3,12,0),"GEOS >= 3.12 benötigt")
    oldh=sums(old,PREV_FILES); vgh,vm,vq=b.verify_release(vg)
    om=b.read_json(old/"manifest.json");oq=b.read_json(old/"qualitaetsbericht.json")
    gh=b.sha(gemfa);src=om["sources"]
    need(om["version"]==oq["version"]=="1.1.1" and oq["status"]=="validierter_kandidat" and
         oq["gebietskulisse_zur_vg25_referenz_validiert_mit_toleranz"] and
         src["gemfa_sha256"]==gh and src["vg25_gemfa_sha256"]==vgh and
         oldh["finanzamt_detail.py"]==om["builder_sha256"],"Basisversion/Quellen widersprechen")
    gvm=src["gv_isys_vergleich"]
    need(gvm and gvm["stichtag"]==vq["gv_isys_stand"],"GV-ISys-Evidenz fehlt")
    need(all(Path(p).is_file() and b.sha(Path(p))==h for p,h in gvm["sha256"].items()),"GV-ISys-Quellen verändert")
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    srcfile=old/"Finanzamtsgebiete-DE.gpkg"; data=b.catalog(gemfa);names,states=state_offices(data)
    original=backend.keyed(backend.gpkg_rows(vg/"VG25-GemFA.gpkg",b.MAIN,b.FIELDS),"AGS")
    rows=b.classify(original,data)
    muni={k:s.from_wkb(backend.wkb(r["geometry_blob"])) for k,r in original.items()}
    del original
    gv,_,gvhash=d.gv_evidence(Path(gvm["bericht"]),Path(gvm["katalog"]),gh,vq["gv_isys_stand"],rows,names)
    need(gv==b.read_json(old/"gv-isys-vergleich.json"),"GV-ISys-Archiv abweichend")
    reports=b.read_json(old/"detailpruefung.json")
    oldfa=read_features(srcfile,"finanzamtsgebiete",backend)
    oldopen=read_features(srcfile,"ungeklaerte_gebiete",backend)
    combined=read_features(srcfile,"gebietskulisse",backend)
    oldparts=read_features(srcfile,"teilgebiete",backend)
    with closing(b.ro(srcfile)) as conn:
        need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"Basis-GPKG beschädigt")
        for table,values in (("detailpruefung",reports),("gv_isys_vergleich",gv)):
            sql={k:json.loads(r) for k,r in conn.execute("SELECT ags,bericht FROM "+table)}
            need(sql==values,"Basis "+table+" abweichend")
    ids={p["gebiet_id"]:(p,g) for p,g in combined}
    for p,g in oldfa+oldopen:
        need(p["gebiet_id"] in ids and p==ids[p["gebiet_id"]][0] and g.equals(ids[p["gebiet_id"]][1]),"Basis Layer inkonsistent")
    oldkeys={p["gebiet_id"] for p,g in oldfa+oldopen}
    fixed=[(p,g) for p,g in combined if p["gebiet_id"] not in oldkeys]
    need(all(not p["bufa_nr"] for p,g in fixed),"Unerwartete Basisobjekte")
    oldtotal=sum(g.area for p,g in combined)
    need(abs(oldtotal-oq["flaeche_epsg25832_m2"])<=.1,"Basisflächenbilanz")
    need(abs(sum(g.area for p,g in oldopen)-oq["offene_flaeche_m2"])<=.1,"Basis offene Flächenbilanz")
    print("Validierte Basis:",len(oldfa),"Finanzamtsgebiete;",len(oldopen),"offene Flächen",flush=True)
    cfg=Path(a.config).resolve(); cfg_hash=b.sha(cfg); sources=config(cfg)
    snapshots={"de.by":Path(a.by_snapshot).resolve(),"de.hh":Path(a.hh_snapshot).resolve()}
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa112-",dir=out.parent) as t:
        temp=Path(t);folder=temp/"candidate";folder.mkdir()
        records=[]; metas={}; indexes={}
        for state,c in sources.items():
            rr,meta=load_source(snapshots[state],state,c,backend,temp,names,states)
            records+=rr;metas[state]=meta;indexes[c["ags_prefix"]]=official_index(rr)
        diagnostic=[]; source_details=[]
        for r in records:
            a0={k:v for k,v in r.items() if k!="geometry"}
            a0["flaeche_m2"]=r["geometry"].area
            source_details.append(a0)
            if r["status"]=="nicht_allgemeines_finanzamt":continue
            diagnostic.append(d.feature(r["source"]+":"+r["id"],r["bufa"],r["name"],r["status"],"amtlicher_wfs_original",
                None,0,r["source"]+":"+r["id"],r["geometry"]))
        # Reconstruct prior AGS membership from per-municipality source and
        # archived address partitions; do not inflate gemeinden on partial fills.
        detail_ags={p["ags"] for p,g in oldparts}
        memberships=defaultdict(set)
        for p,g in oldparts:
            if p["bufa_nr"]:memberships[p["bufa_nr"]].add(p["ags"])
        for ags,row in rows.items():
            if ags not in detail_ags and row["bufa_nr"]:memberships[row["bufa_nr"]].add(ags)
        for p,g in oldfa:
            need(len(memberships[p["bufa_nr"]])==p["gemeinden"],"Basis BUFA-Gemeindenzahl abweichend "+p["bufa_nr"])
        extras=[];gvfeatures=[];unresolved=[];decisions={};replacements={}
        for p,g in sorted(oldopen,key=lambda v:v[0]["gebiet_id"]):
            ags=p["ags"];need(ags in rows and not p["bufa_nr"] and rows[ags]["zuordnungsstatus"]!=b.SPECIAL,"Offene AGS abweichend")
            need(g.difference(muni[ags]).area<=.1,"Offene Fläche außerhalb AGS")
            parts,report=split_open(g,rows[ags],gv.get(ags,{}),reports.get(ags,{}),g.equals(muni[ags]),indexes.get(ags[:2]),names,states)
            report.update({"ags":ags,"name":rows[ags]["gemfa_name"],"basis_gebiet_id":p["gebiet_id"],"basis_flaeche_m2":g.area,
                           "gv_evidenz":gv.get(ags),"adress_status":reports.get(ags,{}).get("status")})
            decisions[p["gebiet_id"]]=report
            replace=[]
            for (code,method),part in parts.items():
                if code:
                    f=d.feature("v112:"+ags+":"+method+":"+code,code,names[code],
                        "amtliche_quelle_kandidat" if method==OFFICIAL else "gv_isys_gemeindekandidat_pruefbeduerftig",
                        method,ags,1,"wfs_"+ags[:2] if method==OFFICIAL else "gv_isys_"+vq["gv_isys_stand"],part)
                    (extras if method==OFFICIAL else gvfeatures).append(f);memberships[code].add(ags)
                else:
                    # Preserve original identifier and status; its address counters
                    # refer to the full former unresolved support, not a new match.
                    f=(p,part)
                    unresolved.append(f)
                replace.append(f)
            replacements[p["gebiet_id"]]=replace
        print("Ergänzungen:",len(extras),"amtliche Teilflächen;",len(gvfeatures),"statistische Kandidaten;",len(unresolved),"offen",flush=True)
        oldmap={p["bufa_nr"]:(p,g) for p,g in oldfa}
        grouped=defaultdict(list)
        for p,g in extras+gvfeatures:grouped[p["bufa_nr"]].append((p,g))
        dissolved=[]
        for code in sorted(set(oldmap)|set(grouped)):
            oldf=oldmap.get(code); additions=grouped[code]
            if not additions:dissolved.append(oldf);continue
            attrs=oldf[0] if oldf else None
            g=d.union(([oldf[1]] if oldf else [])+[g for p,g in additions])
            need(d.valid(g) and (not oldf or oldf[1].difference(g).area<=.1),"Alte Zuständigkeit verloren")
            need(abs(g.area-((oldf[1].area if oldf else 0)+sum(x.area for p,x in additions)))<=.1,"Dissolve-Flächenabweichung")
            methods=set(json.loads(attrs["methoden"])) if attrs else set()
            methods.update(p["geometry_status"] for p,g in additions)
            dissolved.append(d.feature("bufa:"+code,code,names[code],"allgemeiner_gebietskandidat_mit_pruefbedarf",
                next(iter(methods)) if len(methods)==1 else "mixed",None,len(memberships[code]),
                "gemfa_vg25_adressen_wfs_gv_isys",g,methods,attrs["adresspunkte"] if attrs else 0,attrs["eindeutige_punkte"] if attrs else 0))
        current=dissolved+unresolved+fixed
        delta=check_coverage(current,oldtotal)
        # Compare official source geometry against already assigned areas, without
        # silently replacing prior Voronoi/address assignments.
        comparison=[]
        for state,c in sources.items():
            idx=indexes[c["ags_prefix"]]
            groups=defaultdict(float)
            # Spatial comparison only against actual set of prior BUFA polygons;
            # cross-office overlap is recorded once per source/old code pair.
            for p,g in oldfa:
                for code,part in cover(g,idx)[0].items():
                    groups[(p["bufa_nr"],code)]+=part.area
            comparison += [{"state":state,"bufa_alt":x,"bufa_wfs":y,"flaeche_m2":area,
                            "uebereinstimmung":x==y} for (x,y),area in sorted(groups.items())]
        # Prior address partition retained as historical evidence. Current
        # combined partition contains all additions; new layers expose provenance.
        dst=folder/"Finanzamtsgebiete-DE.gpkg";shutil.copyfile(srcfile,dst)
        for layer,feats in (("gebietskulisse",current),("finanzamtsgebiete",dissolved),("ungeklaerte_gebiete",unresolved),
             ("amtliche_finanzamtsgebiete",diagnostic),("amtlich_ergaenzte_gebiete",extras),("gv_isys_kandidaten",gvfeatures)):
            d.export(dst,temp,layer,feats,backend)
        addedofficial=sum(g.area for p,g in extras);addedgv=sum(g.area for p,g in gvfeatures)
        oldassigned=sum(g.area for p,g in oldfa);assigned=sum(g.area for p,g in dissolved)
        need(abs(assigned-oldassigned-addedofficial-addedgv)<=.1,"Zuordnungsbilanz")
        counts={**oq["layer_counts"],"gebietskulisse":len(current),"finanzamtsgebiete":len(dissolved),
                "ungeklaerte_gebiete":len(unresolved),"amtliche_finanzamtsgebiete":len(diagnostic),
                "amtlich_ergaenzte_gebiete":len(extras),"gv_isys_kandidaten":len(gvfeatures),"quellenabgleich":len(decisions)}
        q={**oq,"version":VERSION,"status":"validierter_kandidat","freigabe":False,"fachliche_finanzamtsfreigabe":False,
           "eindeutige_bufa":len(dissolved),"vereinigungen_geprueft":len(dissolved),"layer_counts":counts,
           "zugeordnet_epsg25832_m2":assigned,"flaechenabdeckung_prozent":100*assigned/oldtotal,
           "offene_teilflaechen":len(unresolved),"offene_flaeche_m2":sum(g.area for p,g in unresolved),
           "basis_offene_teilflaechen":len(oldopen),"basis_offene_flaeche_m2":sum(g.area for p,g in oldopen),
           "basis_flaechenabdeckung_prozent":oq["flaechenabdeckung_prozent"],
           "amtlich_ergaenzte_teilflaechen":len(extras),"amtlich_ergaenzte_flaeche_m2":addedofficial,
           "gv_isys_kandidaten_teilflaechen":len(gvfeatures),"gv_isys_kandidaten_flaeche_m2":addedgv,
           "flaechenabdeckung_ohne_gv_isys_prozent":100*(assigned-addedgv)/oldtotal,
           "flaechenabdeckung_ohne_gv_und_wiederhergestellte_basis_prozent":100*(assigned-addedgv-oq["basis_erhalten_adresskonflikt_flaeche_m2"])/oldtotal,
           "ohne_wiederhergestellte_basis_flaechenabdeckung_prozent":100*(assigned-oq["basis_erhalten_adresskonflikt_flaeche_m2"])/oldtotal,
           "gv_isys_vergleich_offene_gemeinden":dict(Counter(gv[k]["status"] for k in {p["ags"] for p,g in unresolved})),
           "amtliche_und_adressbasierte_teilgebiete_integriert":bool(extras),
           "amtliche_fachbezirksgrenzen_integriert":bool(extras),"amtliche_quellen_nur_ergaenzung_offener_gebiete":True,
           "methodik":"1.1.1 erhalten; amtlicher WFS Clip / GV-ISys Gemeindekandidaten / Dissolve",
           "gemeindezuordnungen_layer":"Basis 1.0.0; aktuelle Karte gebietskulisse",
           "teilgebiete_layer":"Archivierte Adresspartition 1.1.1, nicht aktuelle Endpartition",
           "partition_flaechendifferenz_m2":delta,"basiszuordnungen_unveraendert_erhalten":True,
           "wfs_objekte":dict(Counter(r["source"] for r in records)),
           "wfs_identitaetsstatus":dict(Counter(r["status"] for r in records)),
           "wfs_abweichende_vorhandene_flaeche_m2":sum(r["flaeche_m2"] for r in comparison if not r["uebereinstimmung"]),
           "absolute_lueckenfreiheit_nicht_geprueft":True}
        m={**om,"version":VERSION,"schema_version":4,"created_at":now(),"disclaimer":NOTE,
           "builder_sha256":b.sha(Path(__file__)),"sources":{**src,"previous_detail_release":str(old),
             "previous_detail_sha256":oldh,"amtliche_wfs":metas,"amtliche_quellen_config_sha256":cfg_hash},
           "method_config":{**om["method_config"],"official_policy":"fill unresolved only; exact identity, no overlapping other or unmapped WFS; no disagreement with existing evidence",
             "gv_policy":"whole unresolved municipality only; exact current AGS, unique BUFA and exact name, state evidence, no contrary GemFA/address/WFS; provisional"}}
        with closing(sqlite3.connect(dst)) as conn:
            for name,description in {
                "amtliche_finanzamtsgebiete":"WFS Originalgeometrien, ggf. überlappend; Kontrollansicht, nicht Teil der nationalen Partition",
                "amtlich_ergaenzte_gebiete":"In Gebietskulisse enthaltene WFS-Ergänzungen, an VG25 und offene Gebiete geclippt",
                "gv_isys_kandidaten":"Statistische, prüfbedürftige Ergänzungen; keine amtlichen Fachbezirksgrenzen",
                "teilgebiete":"Archivierte Adresspartition 1.1.1; aktuelle Karte: gebietskulisse",
                "gv_isys_vergleich":"Unveränderte statistische Vergleichsevidenz 1.1.1; Ergänzungen siehe gv_isys_kandidaten"}.items():
                conn.execute("UPDATE gpkg_contents SET description=? WHERE table_name=?",(description,name))
            conn.execute("CREATE TABLE quellenabgleich (id INTEGER PRIMARY KEY, gebiet_id TEXT UNIQUE NOT NULL, ags TEXT NOT NULL, bericht TEXT NOT NULL)")
            conn.executemany("INSERT INTO quellenabgleich(gebiet_id,ags,bericht) VALUES (?,?,?)",[(k,r["ags"],b.compact(r)) for k,r in sorted(decisions.items())])
            conn.execute("INSERT INTO gpkg_contents(table_name,data_type,identifier,description) VALUES (?,?,?,?)",
                ("quellenabgleich","attributes","quellenabgleich","Entscheidung und Quellenevidenz je vormals offener Fläche"))
            for k,v in {"manifest":m,"qualitaetsbericht":q,"hinweis":NOTE}.items():
                conn.execute("UPDATE datenstand SET wert=? WHERE schluessel=?",(b.compact(v),k))
            conn.commit()
            need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not conn.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Integritätsprüfung")
        b.write_json(folder/"manifest.json",m);b.write_json(folder/"qualitaetsbericht.json",q)
        b.write_json(folder/"quellenabgleich.json",decisions);b.write_json(folder/"amtliche-quellenobjekte.json",source_details)
        b.write_json(folder/"wfs-bestandsvergleich.json",comparison);b.write_json(folder/"offene_zuordnungen.json",[p for p,g in unresolved])
        for name in ("audit-ags-abgleich.json","basis-erhalten.json","detailpruefung.json","gv-isys-vergleich.json"):
            shutil.copy2(old/name,folder/name)
        shutil.copy2(Path(__file__),folder/Path(__file__).name);shutil.copy2(cfg,folder/"finanzamt_amtlich.json")
        need(sums(old,PREV_FILES)==oldh and b.verify_release(vg)[0]==vgh and b.sha(gemfa)==gh and b.sha(cfg)==cfg_hash
             and all(b.sha(Path(p))==h for p,h in gvhash.items()),"Eingaben während Lauf verändert")
        for state,c in sources.items():need(sums(snapshots[state],SNAP_FILES)==metas[state]["sha256"],"WFS Snapshot verändert")
        write_sums(folder)
        need(not out.exists(),"Ausgabe inzwischen vorhanden");folder.rename(out)
    print(json.dumps(q,ensure_ascii=False,indent=2),flush=True)
    print("DATEI:",out/"Finanzamtsgebiete-DE.gpkg",flush=True)
    return q

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--version",action="version",version=VERSION)
    sub=p.add_subparsers(dest="command",required=True)
    f=sub.add_parser("fetch")
    for k in ("config","sources-dir"):f.add_argument("--"+k,required=True,type=Path)
    f.add_argument("--snapshot",required=True)
    buildp=sub.add_parser("build")
    for k in ("config","previous","vg25-release","gemfa","output","by-snapshot","hh-snapshot"):
        buildp.add_argument("--"+k,required=True,type=Path)
    a=p.parse_args(argv)
    if a.command=="fetch":
        need(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z",a.snapshot),"Ungültige Snapshot-ID")
        for state,c in config(a.config).items():fetch_one(a.sources_dir/state/"snapshots"/a.snapshot,state,c)
    else:build(a)
if __name__=="__main__":main()
