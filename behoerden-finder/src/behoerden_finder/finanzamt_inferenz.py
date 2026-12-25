"""1.1.7: experimental inference and independent conflict diagnostics, no reassignment."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
import gzip
import hashlib
import json
import math
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

from . import finanzamt_inferenz_core as c

VERSION = "1.1.7"
NOTE = "Statistische Nachbarschaftsevidenz; keine amtliche Zuständigkeit, keine Freigabe und keine Änderung der Basisflächen."


def need(ok,msg):
    if not ok:
        raise ValueError(msg)


def case_key(row):
    return (str(row["plz"]).strip(),c.literal(row["strasse"]),c.number(row["hausnummer"]))


def point(ags,row):
    return c.Point(str(row["source_id"]),float(row["x"]),float(row["y"]),ags,
                   str(row["strasse"] or ""),str(row["hausnummer"] or ""),str(row["plz"] or ""),
                   ":".join(str(row.get(k) or "") for k in ("locality_key","street_key")) if row.get("street_key") else "",
                   str(row.get("district_id") or ""),row.get("gemfa_bufa"),row.get("kommunal_bufa"))


def eligible(ags,row):
    return (row.get("in_vg25") and row.get("source_ags")==ags and
            math.isfinite(float(row["x"])) and math.isfinite(float(row["y"])))


def cases_result(cases,rows,predictions):
    result=[]
    for case in cases:
        found=[row for row in rows if case_key(row)==case_key(case)]
        matches=[row for row in found if str(row["source_id"]) in predictions]
        item={"historisch":case,"treffer":len(found),"auswertbar":len(matches),
              "befund":"nicht_eindeutig_auswertbar"}
        if len(found)==len(matches)==1:
            row=matches[0]
            preds=predictions[str(row["source_id"])]
            inferred=preds["M6"]["bufa"]
            original=row.get("gemfa_bufa");law=row.get("kommunal_bufa")
            stable=original==case["gemfa_bufa"] and row.get("gemfa_bufa_alt",original)==case["gemfa_bufa"] and law==case["kommunal_bufa"]
            item.update({"aktuell":row,"modelle":preds,"historischer_konflikt_reproduziert":stable})
            if not stable:
                item["befund"]="historischer_fall_veraendert"
            elif inferred==law and law:
                item["befund"]="nachbarschaft_stuetzt_rechtszuordnung"
            elif inferred==original and original:
                item["befund"]="nachbarschaft_stuetzt_gemfa"
            elif inferred:
                item["befund"]="nachbarschaft_stuetzt_andere_bufa"
            else:
                item["befund"]="modell_enthaelt_sich"
        result.append(item)
    return result


def analyze(ags,rows,config,cases):
    ids=[str(r["source_id"]) for r in rows]
    need(len(ids)==len(set(ids)),"Doppelte Adress-ID "+ags)
    valid=[point(ags,r) for r in rows if eligible(ags,r)]
    need(valid,"Keine auswertbaren Adresspunkte in "+ags)
    byid={p.id:p for p in valid}
    known={case_key(r) for r in cases}
    held=[p for p in valid if (p.plz,c.literal(p.street),c.number(p.nr)) in known]
    # Hold the entire base house number / street out as a group for the 11 cases.
    held_groups={(p.street_group,c.number(p.nr)[0]) for p in held if c.number(p.nr)}
    held_coords={h.coord for h in held}
    excluded={p.coord for p in valid if p.coord in held_coords
              or (c.number(p.nr) and (p.street_group,c.number(p.nr)[0]) in held_groups)}
    index=c.Index([p for p in valid if p.coord not in excluded],config["radius_m"])
    results=[];predictions={};counts=Counter()
    for row in rows:
        p=byid.get(str(row["source_id"]))
        known_case=case_key(row) in known
        if not (known_case or not row.get("gemfa_bufa") or
                (row.get("kommunal_bufa") and row.get("gemfa_bufa")!=row["kommunal_bufa"])):
            continue
        category="chemnitz_kontrollfall" if known_case else "fehlend" if not row.get("gemfa_bufa") else "widerspruch"
        if p:
            preds=c.predict(p,index,config)
            predictions[p.id]=preds
            chosen=preds["M6"]["bufa"]
            evidence="enthaltung" if not chosen else "referenz_offen" if not p.reference else "referenz_konsistent" if chosen==p.reference else "referenz_widerspruch"
        else:
            preds={};chosen=None;evidence="ausserhalb_oder_ags_abweichend"
        counts[(category,evidence)]+=1
        results.append({"ags":ags,"category":category,"befund":evidence,"vorschlag":chosen,
                        "adresse":row,"modelle":preds})
    report={"input_records":len(rows),"eligible":len(valid),"training_sites":len(index.sites),
            "held_out_known_sites":len(excluded),
            "results":[{"category":a,"befund":b,"count":n} for (a,b),n in sorted(counts.items())],
            "validation":c.validate(valid,config,excluded)}
    return report,results,cases_result(cases,rows,predictions)


def layer_digests(path):
    # Prove every original user layer (including metadata tables) unchanged,
    # including attributes and the literal stored geometry BLOBs.
    result={}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        for name,kind,desc,srs in db.execute("SELECT table_name,data_type,description,srs_id FROM gpkg_contents ORDER BY table_name"):
            q='"'+name.replace('"','""')+'"'
            hash_=hashlib.sha256();n=0
            schema=db.execute("SELECT sql FROM sqlite_master WHERE name=?",(name,)).fetchone()
            hash_.update(repr((kind,desc,srs,schema)).encode())
            for row in db.execute("SELECT * FROM "+q+" ORDER BY rowid"):
                hash_.update(repr(row).encode()+b"\n");n+=1
            result[name]={"rows":n,"sha256":hash_.hexdigest()}
    return result


def polygon_candidates(open_features,fa,config):
    import shapely as s
    shapes=[g for _,g in fa];tree=s.STRtree(shapes)
    results=[]
    for p,g in open_features:
        parts=list(g.geoms) if g.geom_type=="MultiPolygon" else [g]
        for i,part in enumerate(parts):
            lengths=defaultdict(float)
            for j in tree.query(part,predicate="intersects"):
                code=fa[j][0]["bufa_nr"]
                if not code: continue
                length=part.boundary.intersection(shapes[j].boundary).length
                if length>0: lengths[code]+=length
            ranked=sorted(lengths.items(), key=lambda x:(-x[1],x[0]))
            total=sum(lengths.values()); perimeter=part.length
            coverage=total/perimeter if perimeter else 0
            dominance=ranked[0][1]/total if total else 0
            candidate=ranked[0][0] if ranked and config["min_boundary_contact_fraction"]<=coverage<=1.000001 and dominance>=config["min_boundary_dominance"] else None
            attrs={"id":str(p["gebiet_id"])+":"+str(i),"ags":p["ags"],"name":p["name"],
                   "vorschlag":candidate,"status":"nur_topologischer_hinweis" if candidate else "enthaltung",
                   "flaeche_m2":part.area,"kontaktanteil":coverage,"dominanz":dominance,
                   "kontakte":json.dumps(ranked,separators=(",",":"))}
            results.append((attrs,part))
    return results


def export(dst,folder,layer,features,geomtype,backend):
    from shapely.geometry import mapping
    import shapely as s
    if not features:
        return
    path=folder/(layer+".geojson")
    with path.open("w",encoding="utf-8") as f:
        f.write('{"type":"FeatureCollection","features":[')
        for i,(p,g) in enumerate(features):
            if i:f.write(",")
            f.write(json.dumps({"type":"Feature","properties":p,"geometry":mapping(g)},ensure_ascii=False,allow_nan=False))
        f.write("]}")
    subprocess.run(["ogr2ogr","-update",str(dst),str(path),"-a_srs","EPSG:25832",
                    "-nln",layer,"-nlt",geomtype,"-lco","GEOMETRY_NAME=geom"],check=True)
    path.unlink()
    # The historic VG25 reader intentionally rejects POINT; use its WKB
    # decoder but inspect the new layer's declared geometry type explicitly.
    with closing(sqlite3.connect(dst.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        meta=db.execute("SELECT column_name,srs_id,geometry_type_name FROM gpkg_geometry_columns WHERE table_name=?",(layer,)).fetchall()
        need(len(meta)==1 and meta[0][1]==25832 and meta[0][2].upper()==geomtype,"Export-CRS/Geometrietyp "+layer)
        quote=lambda name:'"'+name.replace('"','""')+'"'
        fields=",".join(quote(name) for name in features[0][0])
        sql="SELECT "+fields+","+quote(meta[0][0])+" AS geometry_blob FROM "+quote(layer)
        rows=backend.keyed([dict(r) for r in db.execute(sql)],"id")
    need(set(rows)=={p["id"] for p,g in features},"Export-Schlüssel "+layer)
    for p,g in features:
        r=rows[p["id"]]
        need(s.from_wkb(backend.wkb(r["geometry_blob"])).equals(g),"Export-Geometrie "+layer)
        for name,value in p.items():
            got=r[name]
            need((math.isclose(got,value,rel_tol=1e-12,abs_tol=1e-8) if isinstance(value,float) and isinstance(got,(float,int)) else got==value),
                 "Export-Attribut "+layer+"/"+name)


def build(a):
    import shapely as s
    from . import finanzamt_kommunal as k, finanzamt_kommunal_nrw as n
    from . import gemfa_adresse
    from behoerden_resolver.db import connect
    b,h=k.b,k.h
    old,out,config_path,cases_path=map(lambda x:Path(x).resolve(),(a.previous,a.output,a.config,a.cases))
    cfg=b.read_json(config_path); case_cfg=b.read_json(cases_path)
    need(cfg["version"]==VERSION and cfg["automatic_assignment"] is False and not out.exists(),"Version/Ausgabe")
    need(cfg["cities"]==["14511000","14612000","14713000","05315000","05911000"],"Städte")
    oldh=k.checksum_dir(old);om=b.read_json(old/"manifest.json");oq=b.read_json(old/"qualitaetsbericht.json")
    need(om["version"]==oq["version"]==cfg["basis_version"]=="1.1.6" and oq["status"]=="validierter_kandidat"
         and oq["gebietskulisse_zur_vg25_referenz_validiert_mit_toleranz"],"Basis nicht validiert")
    sources=om["sources"]; vg=Path(sources["vg25_gemfa_release"]);gemfa=Path(sources["gemfa"])
    raw=Path(sources["hauskoordinaten"]["path"]);catalog=Path(sources["koeln_strassenkatalog"]["path"])
    refs={config_path:b.sha(config_path),cases_path:b.sha(cases_path),gemfa:sources["gemfa_sha256"],
          raw:sources["hauskoordinaten"]["sha256"],catalog:sources["koeln_strassenkatalog"]["sha256"]}
    need(all(b.sha(p)==v for p,v in refs.items()),"Quellhash abweichend")
    need(case_cfg["reference_date"]==oq["gv_isys_stand"] and case_cfg["gemfa_sha256"]==refs[gemfa] and len(case_cfg["cases"])==11 and case_cfg["ags"]=="14511000","Chemnitz-Katalog")
    need(len({case_key(x) for x in case_cfg["cases"]})==11,"Doppelte Kontrollfälle")
    vg_h,vm,vq=b.verify_release(vg)
    need(vg_h==sources["vg25_gemfa_sha256"],"VG25 geändert")
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    sax=b.read_json(old/"finanzamt_kommunal.json");nrw=b.read_json(old/"finanzamt_kommunal_nrw.json")
    need(oldh["finanzamt_kommunal.json"]==sources["kommunal_config_sha256"] and oldh["finanzamt_kommunal_nrw.json"]==sources["kommunal_nrw_config_sha256"],"Konfigurationshash")
    # Verify original archived municipality and legal evidence again.
    for source in [sources["fvwzuvo"],sources["fa_zvo_nrw"],*sources["kommunale_quellen"].values(),*sources["kommunale_quellen_nrw"].values()]:
        need(k.checksum_dir(Path(source["path"]))==source["sha256"],"Quellenarchiv geändert")
    need(case_cfg["law_version"]==sax["law"]["version_date"],"Rechtsfassung Kontrollfälle")
    k.legal_verify(Path(sources["fvwzuvo"]["path"])/"fvwzuvo.html",sax)
    n.legal_verify(Path(sources["fa_zvo_nrw"]["path"])/"fa-zvo.html",nrw)
    fingerprints=k.address_fingerprints()
    fingerprint_comparison={"sachsen_identisch":fingerprints==sources["adresscode_sha256"],"nrw_identisch":fingerprints==sources["adresscode_sha256_nrw"]}
    code_paths=[Path(__file__),Path(c.__file__),Path(k.__file__),Path(n.__file__)]
    code_hashes={p:b.sha(p) for p in code_paths}
    # Read the already validated district geometries, not the inferred fiscal polygons.
    src=old/"Finanzamtsgebiete-DE.gpkg"
    district=defaultdict(dict)
    for layer in ("kommunale_stadtteile","kommunale_stadtteile_nrw"):
        for p,g in h.read_features(src,layer,backend):
            ags=p["ags"];sid=p["gebiet_id"].split(":",2)[2]
            district[ags][sid]=(p["name"],p["bufa_nr"],p["zuordnungsstatus"],sid,g)
    boundaries={r["AGS"]:s.from_wkb(backend.wkb(r["geometry_blob"])) for r in backend.gpkg_rows(vg/"VG25-GemFA.gpkg",b.MAIN,["AGS"]) if r["AGS"] in cfg["cities"]}
    need(set(boundaries)==set(district)==set(cfg["cities"]),"Stadtgeometrien fehlen")
    # Ensure code and original source bytes are logged, and archive the actual scored input.
    rows=defaultdict(list)
    sink=lambda ags,row:rows[ags].append(json.loads(json.dumps(row,ensure_ascii=False,default=str)))
    sax_audit=k.audit_addresses(raw,gemfa,sax,{ags:(district[ags],boundaries[ags]) for ags in sax["cities"]},point_sink=sink)
    from . import municipal_streets
    import os
    os.environ["MUNICIPAL_STREET_CATALOGS"]=json.dumps({"05315000":str(catalog)})
    municipal_streets.load.cache_clear()
    need(bool(municipal_streets.load(ags="05315000")),"Kölner Straßenkatalog fehlt")
    xml=gemfa_adresse.load_export(str(gemfa),gemfa.stat().st_mtime_ns)
    with connect(a.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        imports=conn.execute("SELECT bundesland,metadata FROM behoerden.adressen_de_import ORDER BY bundesland").fetchall()
        need(any(x["bundesland"]=="05" for x in imports),"Kein NRW Adressimport")
        nrw_audit={ags:n.address_audit(conn,ags,city,boundaries[ags],district[ags],xml,point_sink=sink) for ags,city in nrw["cities"].items()}
    # A changed point dataset is not silently compared against old counts.
    baseline={**b.read_json(old/"kommunal-adressabgleich.json"),**b.read_json(old/"kommunal-adressabgleich-nrw.json")}
    audits={**sax_audit,**nrw_audit}
    comparison={ags:{"count_identisch":audits[ags]["count"]==baseline[ags]["count"],
                     "matrix_identisch":audits[ags]["matrix"]==baseline[ags]["matrix"],
                     "basis_adress_sha256":baseline[ags].get("address_sha256"),
                     "aktuell_adress_sha256":audits[ags].get("address_sha256")} for ags in cfg["cities"]}
    print("Adressbasis:",json.dumps(comparison),flush=True)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa117-",dir=out.parent) as tmp:
        folder=Path(tmp)/"candidate";folder.mkdir()
        dst=folder/"Finanzamtsgebiete-DE.gpkg";shutil.copyfile(src,dst)
        before=layer_digests(src)
        reports={};all_results=[];cases=[]
        with (folder/"inferenz-adressbasis.jsonl.gz").open("wb") as file:
            with gzip.GzipFile(filename="",mode="wb",fileobj=file,mtime=0) as zipped:
                for ags in cfg["cities"]:
                    for row in rows[ags]:
                        zipped.write((json.dumps({"ags":ags,**row},ensure_ascii=False,sort_keys=True,default=str)+"\n").encode())
                    report,results,cs=analyze(ags,rows[ags],cfg,case_cfg["cases"] if ags==case_cfg["ags"] else [])
                    reports[ags]=report;all_results.extend(results);cases.extend(cs)
                    print("Inferenz:",ags,"Adressen",report["input_records"],"Prüffälle",len(results),flush=True)
        addressed=[]
        for r in all_results:
            row=r["adresse"];pred=r["modelle"].get("M6",{})
            attrs={"id":r["ags"]+":"+str(row["source_id"]),"ags":r["ags"],"strasse":row["strasse"],
                   "hausnummer":row["hausnummer"],"plz":row["plz"],"gemfa_bufa":row.get("gemfa_bufa"),
                   "rechts_bufa":row.get("kommunal_bufa"),"vorschlag":r["vorschlag"],"status":r["befund"],
                   "kategorie":r["category"],"score":pred.get("score"),"n":pred.get("support")}
            addressed.append((attrs,s.Point(row["x"],row["y"])))
        opens=h.read_features(src,"ungeklaerte_gebiete",backend)
        fa=h.read_features(src,"finanzamtsgebiete",backend)
        areas=polygon_candidates(opens,fa,cfg)
        export(dst,folder,"adressinferenz",addressed,"POINT",backend)
        export(dst,folder,"flaecheninferenz",areas,"MULTIPOLYGON",backend)
        after=layer_digests(dst)
        need(all(after.get(name)==digest for name,digest in before.items()),"Basislayer verändert")
        with closing(sqlite3.connect(dst)) as db:
            need(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"GPKG Integrität")
            need(not db.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Fremdschlüssel")
        for name,value in (("inferenz-validierung.json",reports),("inferenz-adressfaelle.json",all_results),
                           ("chemnitz-kontrollfaelle.json",cases),("inferenz-flaechen.json",[p for p,g in areas]),
                           ("inferenz-basisvergleich.json",comparison),("inferenz-basislayer.json",before)):
            b.write_json(folder/name,value)
        report={"version":VERSION,"status":"inferenz_kandidat","freigabe":False,"basis_version":"1.1.6",
                "basis_flaechenabdeckung_prozent":oq["flaechenabdeckung_prozent"],
                "basis_offene_flaeche_m2":oq["offene_flaeche_m2"],"basislayer_unveraendert":True,"adresscode_basisvergleich":fingerprint_comparison,
                "adressprueffaelle":len(all_results),"adressvorschlaege":sum(bool(r["vorschlag"]) for r in all_results),
                "chemnitz_kontrollfaelle":dict(Counter(r["befund"] for r in cases)),
                "flaechenprueffaelle":len(areas),"flaechenhinweise":sum(bool(p["vorschlag"]) for p,g in areas),
                "flaechenhinweise_m2":sum(g.area for p,g in areas if p["vorschlag"]),
                "hinweis":NOTE}
        source_files=[Path(__file__),Path(c.__file__),Path(k.__file__),Path(n.__file__),config_path,cases_path]
        manifest={"version":VERSION,"created_at":h.now(),"basis":str(old),"basis_sha256":oldh,
                  "quellen":{str(p):v for p,v in refs.items()},"code":{str(p):b.sha(p) for p in source_files},
                  "adresscode":fingerprints,"adresscode_basisvergleich":fingerprint_comparison,"vg25_sha256":vg_h,"nrw_adressimporte":json.loads(json.dumps(imports,default=str)),
                  "original_datenstand_layer":"unveraendert 1.1.6", "note":NOTE}
        for path in source_files:shutil.copy2(path,folder/path.name)
        need(all(b.sha(folder/p.name)==b.sha(p) for p in source_files),"Codekopie geändert")
        b.write_json(folder/"manifest.json",manifest);b.write_json(folder/"qualitaetsbericht.json",report)
        need(k.checksum_dir(old)==oldh and b.verify_release(vg)[0]==vg_h and all(b.sha(p)==v for p,v in refs.items()),"Basis während Lauf geändert")
        need(k.address_fingerprints()==fingerprints and all(b.sha(p)==v for p,v in code_hashes.items()),"Adresscode während Lauf geändert")
        h.write_sums(folder);k.checksum_dir(folder)
        need(not out.exists(),"Ausgabe existiert inzwischen");folder.rename(out)
    print(json.dumps(report,indent=2,ensure_ascii=False),flush=True)
    print("DATEI:",out/"Finanzamtsgebiete-DE.gpkg",flush=True)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",action="version",version=VERSION)
    for field in ("previous","output","config","cases"):p.add_argument("--"+field,required=True,type=Path)
    p.add_argument("--dsn")
    build(p.parse_args(argv))


if __name__=="__main__":
    main()
