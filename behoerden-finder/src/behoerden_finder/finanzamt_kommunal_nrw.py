"""1.1.6: general municipal districts, NRW FA-ZVO § 2, candidate only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone, date
import hashlib
import json
from pathlib import Path
import re
import os
import shutil
import sqlite3
import tempfile
import subprocess

import shapely as s
from . import finanzamt_kommunal as k
from . import govdata_catalogue

b,d,h,need = k.b,k.d,k.h,k.need
VERSION = "1.1.6"
TOL = k.TOL
METHOD = "municipal_legal_district_nrw"
NOTE = "Interner Kandidat; allgemeine räumliche Zuständigkeit nach FA-ZVO NRW, nicht amtliche Fachbezirksgeometrie oder Einzelfallfreigabe. Adresswidersprüche bleiben dokumentiert. Keine automatische Aktivierung."

def legal_verify(path, cfg):
    v=k.r.Visible(); v.feed(path.read_text(encoding="utf-8-sig"))
    content=k.norm("".join(v.parts))
    law=cfg["law"]
    start=date.fromisoformat(law["version_date"]); end=date.fromisoformat(law["valid_until"])
    need(start<=date.fromisoformat(cfg["reference_date"])<=end,"Rechtsstichtag außerhalb Fassung")
    fmt=lambda x:x.strftime("%d.%m.%Y")
    need(f"fassung gültig ab {fmt(start)} gültig bis {fmt(end)}" in content,"Rechtsfassung abweichend")
    for city in cfg["cities"].values():
        for office in city["offices"].values():
            n=office["number"]
            pattern=rf"{n}\. der bezirk des finanzamts? {re.escape(k.norm(office['name']))} mit sitz in {re.escape(k.norm(city['name']))} (.*?)\s+{n+1}\. der bezirk"
            matches=re.findall(pattern,content)
            need(len(matches)==1 and hashlib.sha256(matches[0].encode()).hexdigest()==office["clause_sha256"],
                 "Amtsbezirksregel geändert: "+office["name"])
    listing=content.split("fassungen aktuellste fassungen weitere fassungen",1)
    need(len(listing)==2,"Fassungsübersicht nicht erkannt")
    dates=re.findall(r"vom (\d{2}\.\d{2}\.\d{4})",listing[1].split("weitere funktionen",1)[0])
    versions=[datetime.strptime(x,"%d.%m.%Y").date().isoformat() for x in dates]
    need(law["version_date"] in versions,"Fassung nicht im Verzeichnis")
    return {"citation":law["citation"],"versions":versions,"valid_until":law["valid_until"],
            "new_versions":sorted(set(v for v in versions if v>law["version_date"])-set(law["known_versions"]))}

def acquire_law(folder,cfg):
    folder.mkdir(parents=True,exist_ok=False); requests={}
    path=k.download(folder,"fa-zvo.html",cfg["law"]["url"],requests)
    info=legal_verify(path,cfg)
    b.write_json(folder/"manifest.json",{"requests":requests,"law":info})
    h.write_sums(folder)
    return info

def city_signature(raw,city):
    obj=b.read_json(raw)
    need(obj.get("type")=="FeatureCollection" and len(obj["features"])==city["count"],"Kommunaler Objektbestand geändert")
    expected={i:n for o in city["offices"].values() for i,n in o["district_ids"].items()}
    need(len(expected)==city["count"],"Doppelte konfigurierte ID")
    found={}
    for f in obj["features"]:
        p=f["properties"]; key=str(p[city["id_field"]])
        need(key not in found and expected.get(key)==p[city["name_field"]],"Stadtteil ID/Name nicht belegt")
        need(f.get("geometry",{}).get("type") in ("Polygon","MultiPolygon"),"Keine Polygongeometrie")
        found[key]={"name":p[city["name_field"]],"geometry":f["geometry"]}
    need(set(found)==set(expected),"Stadtteilmenge nicht vollständig")
    return hashlib.sha256(b.compact(found).encode()).hexdigest()

def catalogue_verify(path,city):
    if city["catalogue_type"]=="govdata_html":
        proof=govdata_catalogue.verify(path.read_text(encoding="utf-8-sig"),city)
        return {"license":city["license"],"source":city["landing"],**proof}
    else:
        obj=b.read_json(path)
        need(obj.get("success") is True,"CKAN-Katalog ungültig")
        r=obj["result"]
        need(r["license_id"]=="http://dcat-ap.de/def/licenses/dl-zero-de/2.0","Bochumer Quellenlizenz geändert")
        matching=[x for x in r["resources"] if x["id"]==city["catalogue_resource"]]
        need(len(matching)==1 and matching[0]["url"].lower().startswith(city["url"].lower()+"/query?"),"Bochumer Ressourcenreferenz geändert")
    return {"license":city["license"],"source":city["landing"]}

def acquire_city(folder,city):
    folder.mkdir(parents=True,exist_ok=False); req={}
    get=lambda name,url:k.download(folder,name,url,req)
    url=city["url"]
    cat=get("catalogue.html" if city["catalogue_type"]=="govdata_html" else "catalogue.json",city.get("catalogue_api",city["landing"]))
    licence=catalogue_verify(cat,city)
    meta=b.read_json(get("layer.json",k.query(url,f="pjson")))
    need(meta.get("geometryType")=="esriGeometryPolygon" and {city["id_field"],city["name_field"]}<= {f["name"] for f in meta["fields"]},"Kommunales Schema verändert")
    counturl=k.query(url+"/query",where="1=1",returnCountOnly="true",f="json")
    before=b.read_json(get("hits-before.json",counturl))["count"]
    full=k.query(url+"/query",where="1=1",outFields="*",outSR="4326",f="geojson",returnGeometry="true")
    raw=get("stadtteile.geojson",full)
    confirm=get("stadtteile-confirm.geojson",full)
    after=b.read_json(get("hits-after.json",counturl))["count"]
    sig=city_signature(raw,city)
    need(before==after==city["count"] and sig==city_signature(confirm,city),"Änderung während Abruf oder Objektzahl falsch")
    b.write_json(folder/"manifest.json",{"raw":raw.name,"requests":req,"metadata":{"hits":before,"signature":sig,"license":city["license"],"license_source":licence["source"],"license_proof":licence},"attribution":city["attribution"],"landing":city["landing"]})
    h.write_sums(folder)
    return sig

def read_city(snapshot,city,temp,backend):
    hashes=k.checksum_dir(snapshot)
    manifest=b.read_json(snapshot/"manifest.json")
    need(city_signature(snapshot/manifest["raw"],city)==manifest["metadata"]["signature"],"Kommunale Signatur abweichend")
    cat=snapshot/("catalogue.html" if city["catalogue_type"]=="govdata_html" else "catalogue.json")
    need(cat.name in hashes and b.sha(cat)==manifest["requests"][cat.name]["sha256"],"Katalogarchiv verändert")
    need(catalogue_verify(cat,city)==manifest["metadata"]["license_proof"],"Archivierter Lizenznachweis abweichend")
    raw=snapshot/manifest["raw"]
    need(raw.parent==snapshot and b.sha(raw)==manifest["requests"][raw.name]["sha256"],"Originalquelle verändert")
    local=temp/raw.name;shutil.copyfile(raw,local);gpkg=temp/"districts.gpkg"
    subprocess.run(["ogr2ogr","-f","GPKG",str(gpkg),str(local),"-nln","districts","-t_srs","EPSG:25832","-nlt","MULTIPOLYGON"],check=True)
    with closing(b.ro(gpkg)) as conn:
        need(conn.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name='districts'").fetchall()==[(25832,)],"CRS falsch")
    lookup={i:(name,code) for code,office in city["offices"].items() for i,name in office["district_ids"].items()}
    data={}
    for row in backend.gpkg_rows(gpkg,"districts",[city["name_field"],city["id_field"]]):
        sid=str(row[city["id_field"]]);need(sid in lookup and sid not in data,"Kommunale ID fehlt/doppelt")
        name,code=lookup[sid];need(row[city["name_field"]]==name,"Kommunaler Name abweichend")
        geom=s.from_wkb(backend.wkb(row["geometry_blob"]));need(d.valid(geom),"Ungültige kommunale Geometrie")
        data[sid]=(name,code,city["label"],sid,geom)
    need(set(data)==set(lookup),"Kommunale ID-Menge unvollständig")
    union=d.union([v[-1] for v in data.values()])
    offices={code:d.union([v[-1] for v in data.values() if v[1]==code]) for code in city["offices"]}
    inner=sum(v[-1].area for v in data.values())-sum(g.area for g in offices.values())
    cross=sum(g.area for g in offices.values())-union.area
    # Bochum source itself has <1 m² internal overlap of two same-BUFA districts.
    # No geometry repair: union within that office removes it, cross-office
    # overlap is separately gated at the inherited numerical tolerance.
    need(d.valid(union) and inner<=1.0 and cross<=TOL,"Kommunale Geometrien überlappen oberhalb Toleranz")
    report={"objects":len(data),"area_m2":union.area,"same_bufa_overlap_m2":inner,
            "cross_bufa_overlap_m2":cross,"same_bufa_overlap_limit_m2":1.0,"cross_bufa_overlap_limit_m2":TOL,"source":manifest}
    return data,report,hashes

def records(conn, boundary):
    # Reuse the national audit's spatial address/PLZ query; use the validated candidate
    # boundary rather than the older VG25 table. Project candidates into the target CRS.
    return conn.execute("""
        WITH city AS (SELECT ST_Transform(ST_GeomFromWKB(%s,25832),4326) AS geom),
        addresses AS MATERIALIZED (
          SELECT a.bundesland,a.source_id,a.ags,a.plz,a.strasse,a.strassenschluessel,a.hausnummer,
                 a.hausnummerzusatz,a.datenstand,a.quelle,a.lizenz,a.geom
          FROM behoerden.adressen_de a CROSS JOIN city
          WHERE a.geom && ST_Expand(city.geom,0.00002)
            AND (ST_Covers(city.geom,a.geom) OR ST_DWithin(city.geom,a.geom,0.00002))
        )
        SELECT a.bundesland,a.source_id,a.ags,a.plz,a.strasse,a.strassenschluessel,a.hausnummer,
               a.hausnummerzusatz,a.datenstand,a.quelle,a.lizenz,
               ST_X(ST_Transform(a.geom,25832)) AS x,
               ST_Y(ST_Transform(a.geom,25832)) AS y,
               z.n AS plz_count,z.plz AS spatial_plz
        FROM addresses a
        LEFT JOIN LATERAL (
          SELECT count(DISTINCT p.plz) AS n,min(p.plz) AS plz
          FROM behoerden.plz_gebiete_osm p
          WHERE NOT(coalesce(a.plz,'') ~ '^[0-9]{5}$')
            AND p.geom && a.geom AND ST_Covers(p.geom,a.geom)
        ) z ON TRUE
        ORDER BY a.bundesland,a.source_id
    """, (s.to_wkb(boundary),))


def address_audit(conn, ags, city, boundary, districts, xml):
    from . import gemfa_flaechen, municipal_streets
    idx,offices=gemfa_flaechen.index_rules(xml)
    shapes=list(districts.values()); tree=s.STRtree([x[-1] for x in shapes])
    counts=Counter(); matrix=Counter(); sources=Counter(); examples=[]; digest=hashlib.sha256()
    for row in records(conn,boundary):
        x,y=row["x"],row["y"]
        if x is None or y is None or not s.intersects_xy(boundary,x,y):
            counts["ausserhalb_vg25"]+=1; continue
        counts["innerhalb_vg25"]+=1
        digest.update((b.compact(dict(row))+"\n").encode())
        sources[(row["bundesland"],row["quelle"],row["lizenz"],row["datenstand"])]+=1
        if row["ags"] != ags: counts["ags_abweichend"]+=1
        cand=[shapes[i] for i in tree.query(s.Point(x,y),predicate="intersects")]
        codes={a[1] for a in cand}; legal=next(iter(codes)) if len(codes)==1 else None
        plz=str(row["plz"] or "").strip()
        if not re.fullmatch(r"[0-9]{5}",plz):
            counts["plz_fehlt_original"]+=1
            if row["plz_count"]==1: plz=str(row["spatial_plz"] or "")
        street=str(row["strasse"] or "").strip()
        nr=(str(row["hausnummer"] or "")+str(row["hausnummerzusatz"] or "")).strip()
        hit=gemfa_flaechen.assign(idx,offices,plz,street,nr,ags=ags) if re.fullmatch(r"[0-9]{5}",plz) else None
        code=hit[0] if hit else None
        if ags=="05315000":
            original_plz=str(row["plz"] or "").strip()
            ref=municipal_streets.resolve(str(row["strassenschluessel"] or ""),street,row["hausnummer"],row["hausnummerzusatz"],
                source_plz=original_plz if re.fullmatch(r"[0-9]{5}",original_plz) else None,ags=ags)
            if ref:
                counts["kommunal_strassenreferenz"]+=1
                alt=gemfa_flaechen.assign(idx,offices,ref["plz"],ref["street"],nr,ags=ags)
                code2=alt[0] if alt else None
                if code and code2 and code!=code2:
                    counts["normalisierung_widerspruch"]+=1;code=None
                elif not code and code2:
                    counts["kommunal_normalisierung_zusaetzlicher_treffer"]+=1;code=code2
        status="kommunal_offen" if not legal else "gemfa_offen" if not code else "gleich" if code==legal else "widerspruch"
        counts[status]+=1; matrix[(code or "offen",legal or "offen")]+=1
        if status=="widerspruch" and len(examples)<50:
            examples.append({"plz":plz,"strasse":street,"hausnummer":nr,"gemfa_bufa":code,"kommunal_bufa":legal,
                             "stadtteil_polygon":cand[0][0] if len(cand)==1 else None})
    need(counts["innerhalb_vg25"]>0,"Keine Hauskoordinaten im Stadtgebiet")
    return {"count":counts["innerhalb_vg25"],"counts":dict(counts),"address_sha256":digest.hexdigest(),
            "matrix":[{"gemfa":a,"kommunal":c,"anzahl":n} for (a,c),n in sorted(matrix.items())],
            "conflict_examples":examples,"examples_truncated":counts["widerspruch"]>len(examples),
            "sources":[{"land":a,"quelle":q,"lizenz":l,"datenstand":ds,"anzahl":n} for (a,q,l,ds),n in sorted(sources.items(),key=lambda x:str(x[0]))]}

def build(args):
    old,out,cfgpath,archive=[Path(x).resolve() for x in (args.previous,args.output,args.config,args.archive)]
    cfg=b.read_json(cfgpath); cfg_hash=b.sha(cfgpath)
    need(cfg["version"]==VERSION and set(cfg["cities"])=={"05315000","05911000"} and not out.exists(),"Version/Städte/Ausgabe ungültig")
    oldh=k.checksum_dir(old); om=b.read_json(old/"manifest.json"); oq=b.read_json(old/"qualitaetsbericht.json")
    need(om["version"]==oq["version"]=="1.1.5" and oq["status"]=="validierter_kandidat" and
         oq["gebietskulisse_zur_vg25_referenz_validiert_mit_toleranz"] and om["builder_sha256"]==oldh["finanzamt_kommunal.py"],"Ungültige Basis")
    src=om["sources"]; vg=Path(src["vg25_gemfa_release"]); gemfa=Path(src["gemfa"])
    vg_h,vm,vq=b.verify_release(vg)
    need(vg_h==src["vg25_gemfa_sha256"] and b.sha(gemfa)==src["gemfa_sha256"] and vq["gv_isys_stand"]==cfg["reference_date"],"Quellstand geändert")
    k.office_verify(gemfa,cfg)
    fingerprints=k.address_fingerprints()
    from . import municipal_streets
    catalog=Path(json.loads(os.environ.get("MUNICIPAL_STREET_CATALOGS","{}")).get("05315000") or os.environ.get("KOELN_STREET_CATALOG",municipal_streets.DEFAULT))
    need(bool(municipal_streets.load(ags="05315000")),"Kölner Straßenkatalog fehlt")
    catalog_hash=b.sha(catalog)
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    municipalities={x["AGS"]:s.from_wkb(backend.wkb(x["geometry_blob"])) for x in backend.gpkg_rows(vg/"VG25-GemFA.gpkg",b.MAIN,["AGS"]) if x["AGS"] in cfg["cities"]}
    need(set(municipalities)==set(cfg["cities"]) and all(d.valid(g) for g in municipalities.values()),"VG25-Städte nicht eindeutig")
    srcfile=old/"Finanzamtsgebiete-DE.gpkg"
    oldfa=h.read_features(srcfile,"finanzamtsgebiete",backend); oldopen=h.read_features(srcfile,"ungeklaerte_gebiete",backend)
    combined=h.read_features(srcfile,"gebietskulisse",backend)
    ids={p["gebiet_id"]:(p,g) for p,g in combined}
    for p,g in oldfa+oldopen:
        need(p["gebiet_id"] in ids and p==ids[p["gebiet_id"]][0] and g.equals(ids[p["gebiet_id"]][1]),"Basis Layer inkonsistent")
    used={p["gebiet_id"] for p,g in oldfa+oldopen}
    fixed=[(p,g) for p,g in combined if p["gebiet_id"] not in used]
    need(all(not p["bufa_nr"] for p,g in fixed),"Unbekannte Basisobjekte")
    total=oq["flaeche_epsg25832_m2"]; h.check_coverage(combined,total)
    need(abs(sum(g.area for _,g in oldopen)-oq["offene_flaeche_m2"])<=TOL,"Offene Basisflächenbilanz")
    ts=args.snapshot_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    need(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z",ts),"Snapshot-ID ungültig")
    law=archive/"rechtsquellen"/"fa-zvo"/"snapshots"/ts
    if not args.snapshot_id:acquire_law(law,cfg)
    law_h=k.checksum_dir(law); lawinfo=legal_verify(law/"fa-zvo.html",cfg)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa116-",dir=out.parent) as tmp:
        temp=Path(tmp); folder=temp/"candidate";folder.mkdir()
        reports={}; sources={}; snapshots={}; newparts={}; maskparts={}; geometries={}
        district_features=[]; legal_features=[]; change_features=[]; rest_features=[]
        for ags,city in cfg["cities"].items():
            snap=archive/"kommunal"/ags/"snapshots"/ts
            if not args.snapshot_id:acquire_city(snap,city)
            working=temp/ags;working.mkdir()
            districts,source_report,hashes=read_city(snap,city,working,backend)
            snapshots[ags]=(snap,hashes); sources[ags]={"path":str(snap),"sha256":hashes,"manifest":source_report["source"]}
            boundary=municipalities[ags]; geometries[ags]=districts
            legal,mask,residual,revised,newopen,changes,report=k.partition_city(ags,city,districts,boundary,oldfa,oldopen,fixed,cfg["max_border_difference_fraction"])
            reports[ags]={**report,"source_validation":source_report}; newparts[ags]=(revised,newopen);maskparts[ags]=mask
            for key,(name,code,kind,sid,g) in sorted(districts.items()):
                district_features.append(d.feature("bezirk:"+ags+":"+sid,code,name,kind,METHOD,ags,1,"kommunal:"+ags+":"+ts,g))
            for code,g in legal.items():
                legal_features.append(d.feature("recht:"+ags+":"+code,code,city["offices"][code]["name"],"allgemeiner_amtsbezirk_kandidat",METHOD,ags,1,"fa-zvo:"+ts,g))
            for a,c,g in changes:
                change_features.append(d.feature("wechsel:"+ags+":"+a+":"+c,c,city["offices"][c]["name"],"vorher:"+a,"legal_vs_basis",ags,1,"vergleich_v115:"+ts,g))
            if not residual.is_empty:rest_features.append(d.feature("rest:"+ags,None,city["name"],"kommunalgrenze_abweichend","boundary_residual",ags,1,"vg25_vs_kommunal:"+ts,residual))
            print("Stadtprüfung",ags,{i:v for i,v in report.items() if i not in ("wechselmatrix","topologie")},flush=True)
        targets={code:ags for ags,city in cfg["cities"].items() for code in city["offices"]}
        dissolved=[]
        for p,g in oldfa:
            code=p["bufa_nr"]
            if code not in targets:dissolved.append((p,g));continue
            ags=targets[code];boundary=municipalities[ags]
            result=d.union([d.polygon(g.difference(boundary)),newparts[ags][0][code]])
            need(d.valid(result) and result.symmetric_difference(g).difference(boundary).area<=TOL,"BUFA außerhalb Stadt verändert")
            props={**p,"geometry_status":"mixed","zuordnungsstatus":"kommunal_rechtsgrundlage_kandidat","source_id":"vg25_gemfa_kommunal_fa_zvo_nrw",
                   "methoden":b.compact(sorted(set(json.loads(p["methoden"]))|{METHOD})),"case_competence_verified":0,"finanzflaeche_ok":0}
            dissolved.append((props,result))
        need(set(targets)<={p["bufa_nr"] for p,g in dissolved},"BUFA nach Ableitung fehlt")
        unresolved=[]
        for p,g in oldopen:
            ags=p["ags"]
            remains=d.polygon(g.difference(maskparts[ags])) if ags in maskparts else g
            if not remains.is_empty:unresolved.append((p,remains))
        current=dissolved+unresolved+fixed; delta=h.check_coverage(current,total)
        for ags,(_,un) in newparts.items():
            got=d.union([g for p,g in unresolved if p["ags"]==ags]);need(got.symmetric_difference(un).area<=TOL,"Offene Stadtfläche abweichend")
        assigned=sum(g.area for _,g in dissolved); open_area=sum(g.area for _,g in unresolved)
        added=oq["offene_flaeche_m2"]-open_area
        need(added>=-TOL and abs(assigned-oq["zugeordnet_epsg25832_m2"]-added)<=TOL,"Flächenbilanz Zuordnung")
        from behoerden_resolver.db import connect
        from .gemfa_adresse import load_export
        xml=load_export(str(gemfa),gemfa.stat().st_mtime_ns)
        with connect(args.dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            imports=conn.execute("SELECT bundesland,metadata FROM behoerden.adressen_de_import ORDER BY bundesland").fetchall()
            need(any(x["bundesland"]=="05" for x in imports),"Kein NRW Adressimport")
            audit={a:address_audit(conn,a,city,municipalities[a],geometries[a],xml) for a,city in cfg["cities"].items()}
        dst=folder/"Finanzamtsgebiete-DE.gpkg";shutil.copyfile(srcfile,dst)
        layers={"gebietskulisse":current,"finanzamtsgebiete":dissolved,"ungeklaerte_gebiete":unresolved,
                "kommunale_stadtteile_nrw":district_features,"kommunale_finanzamtsgebiete_nrw":legal_features,
                "kommunale_zuordnungswechsel_nrw":change_features,"kommunale_restflaechen_nrw":rest_features}
        for layer,feats in layers.items():d.export(dst,temp,layer,feats,backend)
        q={**oq,"version":VERSION,"status":"validierter_kandidat","freigabe":False,"fachliche_finanzamtsfreigabe":False,
           "basis_version":"1.1.5","basis_offene_flaeche_m2":oq["offene_flaeche_m2"],"basis_offene_teilflaechen":len(oldopen),
           "basis_flaechenabdeckung_prozent":oq["flaechenabdeckung_prozent"],"zugeordnet_epsg25832_m2":assigned,"flaechenabdeckung_prozent":100*assigned/total,
           "offene_flaeche_m2":open_area,"offene_teilflaechen":len(unresolved),"reduzierung_offene_flaeche_m2":added,
           "kommunale_staedte_nrw":reports,"kommunale_adresspruefung_nrw":{a:{"count":x["count"],"counts":x["counts"]} for a,x in audit.items()},
           "zuordnungswechsel_nrw_m2":sum(x["zuordnungswechsel_m2"] for x in reports.values()),
           "ausserhalb_staedte_unveraendert":True,"partition_flaechendifferenz_m2":delta,"eindeutige_bufa":len(dissolved),"vereinigungen_geprueft":len(dissolved),
           "layer_counts":{**oq["layer_counts"],**{a:len(v) for a,v in layers.items()},"kommunalabgleich_nrw":len(reports),"kommunal_adressabgleich_nrw":len(audit)},
           "methodik":"1.1.5 erhalten, innerhalb belegter Kölner/Bochumer Masken FA-ZVO NRW + kommunale Grenzen",
           "historische_kennzahlen_hinweis":"Sachsen-/Adress-/GV-/WFS-Kennzahlen sind archivierte Befunde. Neue NRW- und Gesamtflächen separat.",
           "rechtsfassung_nrw":lawinfo}
        m={**om,"version":VERSION,"schema_version":7,"created_at":h.now(),"disclaimer":NOTE,"builder_sha256":b.sha(Path(__file__)),
           "sources":{**src,"previous_v115":str(old),"previous_v115_sha256":oldh,"kommunal_nrw_config_sha256":cfg_hash,"govdata_catalogue_sha256":b.sha(Path(govdata_catalogue.__file__)),"kommunale_quellen_nrw":sources,
           "fa_zvo_nrw":{"path":str(law),"sha256":law_h,"citation":cfg["law"]["citation"]},"adresscode_sha256_nrw":fingerprints,"koeln_strassenkatalog":{"path":str(catalog),"sha256":catalog_hash}},
           "method_config":{**om["method_config"],"nrw_policy":"Explicit legal district mask, preserve residual and outside, no automatic approval."}}
        with closing(sqlite3.connect(dst)) as conn:
            k.attrtable(conn,"kommunalabgleich_nrw",reports);k.attrtable(conn,"kommunal_adressabgleich_nrw",audit)
            for key,val in {"manifest":m,"qualitaetsbericht":q,"hinweis":NOTE}.items():
                need(conn.execute("UPDATE datenstand SET wert=? WHERE schluessel=?",(b.compact(val),key)).rowcount==1,"Datenstand fehlt")
            conn.commit();need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not conn.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Integrität")
        for name in sorted(oldh.keys()-{"Finanzamtsgebiete-DE.gpkg","manifest.json","qualitaetsbericht.json","offene_zuordnungen.json"}):shutil.copy2(old/name,folder/name)
        for name,value in (("manifest.json",m),("qualitaetsbericht.json",q),("kommunalabgleich-nrw.json",reports),("kommunal-adressabgleich-nrw.json",audit),("offene_zuordnungen.json",[p for p,g in unresolved])):
            b.write_json(folder/name,value)
        shutil.copy2(Path(__file__),folder/Path(__file__).name);shutil.copy2(cfgpath,folder/cfgpath.name)
        shutil.copy2(Path(govdata_catalogue.__file__),folder/Path(govdata_catalogue.__file__).name)
        need(b.sha(folder/Path(govdata_catalogue.__file__).name)==m["sources"]["govdata_catalogue_sha256"],"Katalogparser während Lauf verändert")
        need(b.sha(catalog)==catalog_hash and b.sha(cfgpath)==cfg_hash and k.address_fingerprints()==fingerprints and k.checksum_dir(old)==oldh and b.verify_release(vg)[0]==vg_h and b.sha(gemfa)==src["gemfa_sha256"] and k.checksum_dir(law)==law_h and all(k.checksum_dir(p)==hs for p,hs in snapshots.values()),"Quellen während Lauf verändert")
        h.write_sums(folder);k.checksum_dir(folder);need(not out.exists(),"Ausgabe existiert inzwischen");folder.rename(out)
    print(json.dumps({a:v for a,v in q.items() if a not in ("kommunale_staedte","kommunale_staedte_nrw")},ensure_ascii=False,indent=2),flush=True)
    print("DATEI:",out/"Finanzamtsgebiete-DE.gpkg",flush=True);return q

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--version",action="version",version=VERSION)
    for key in ("previous","output","config","archive"):p.add_argument("--"+key,required=True,type=Path)
    p.add_argument("--snapshot-id");p.add_argument("--dsn")
    build(p.parse_args(argv))
if __name__=="__main__":main()
