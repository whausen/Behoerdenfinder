"""Version 1.1.9: fiscal-boundary-aware adaptive inference; diagnostic layers only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from . import finanzamt_adaptiv as prev
from . import finanzamt_adaptiv_core as a
from . import finanzamt_fachgrenze_core as f
from . import finanzamt_inferenz as inf
from . import finanzamt_inferenz_core as c

VERSION = f.VERSION
METHODS = ("M7", "M8", "M10a", "M10b")
NOTE = ("M10a nutzt die Rechtsreferenz als Prüfschranke; seine Referenzübereinstimmung ist keine unabhängige "
        "Genauigkeit. M10b nutzt GemFA-Stützpunkte für die empirische Grenze. Beide sind Hinweise, keine "
        "amtliche Zuständigkeit; keine Änderung der bisherigen Flächen oder Hinweise.")
need = prev.need


def dissolve(districts, codes):
    import shapely as s
    groups = defaultdict(list)
    for sid,g in districts.items():
        code = codes[sid]
        if code:
            groups[code].append(g)
    out={}
    for code,gs in sorted(groups.items()):
        g=s.union_all(gs)
        need(g.is_valid and not g.is_empty and g.geom_type in ("Polygon","MultiPolygon"),
             "Ungültige Fachreferenz "+code)
        s.prepare(g)
        out[code]=g
    need(out,"Keine Fachreferenz")
    return out


def site_membership(points, offices):
    import shapely as s
    coords=sorted({p.coord for p in points})
    xy=s.points([p[0] for p in coords],[p[1] for p in coords])
    sites=defaultdict(set)
    for code,g in offices.items():
        for coord,inside in zip(coords,s.covers(g,xy)):
            if inside:
                sites[coord].add(code)
    return sites


def predict(p,index,cfg,policy,dist,sites,offices,memberships,margin):
    q=prev.Q(p,index,cfg,dist,sites)
    m7,m8=q.predict(policy)
    return {"M7":m7,"M8":m8,
            "M10a":f.legal_guard(p,m7,offices,memberships,margin),
            "M10b":f.empirical_guard(p,m7,q.near,max(cfg["max_radii_m"]),margin)}


def metrics(rows):
    counts={m:Counter() for m in METHODS}
    for r in rows:
        for m in METHODS:
            a.count(counts[m],r["models"][m]["bufa"],r["reference"])
    return {m:a.metrics(v) for m,v in counts.items()}


def validation(points,reserved,prior,cfg,policy,dist,sites,offices,memberships,newcfg,oldval,oldcal):
    reports={}
    old_ids=set(oldcal["calibration_ids"])
    for scenario in ("block","koord","strasse"):
        train,_,test=a.cohort(points,cfg,reserved,prior,scenario)
        archived=oldval[scenario]["tests"]
        need([p.id for p in test]==[r["id"] for r in archived],"Historische Testkohorte nicht reproduzierbar "+scenario)
        need(len(train)==oldval[scenario]["training_records"],"Historischer Trainingsumfang "+scenario)
        index=a.Index(train)
        rows=[]
        for p,r in zip(test,archived):
            preds=predict(p,index,cfg,policy,dist,sites,offices,memberships,newcfg["boundary_margin_m"])
            need(p.reference==r["reference"] and p.label==r["gemfa"] and
                 all(prev.compact(preds[m])==r["models"][m] for m in ("M7","M8")),
                 "Historischer Modellbefund nicht reproduzierbar "+p.id)
            rows.append({"id":p.id,"reference":p.reference,"gemfa":p.label,"block":r["block"],"models":{m:prev.compact(v) if m in ("M7","M8") else v for m,v in preds.items()}})
        old_ids.update(p.id for p in test)
        reports[scenario]={"training_records":len(train),"methods":metrics(rows),"tests":rows}
    held=prior|a.keyset(p for p in points if p.id in old_ids)
    train,test=f.fresh_cohort(points,cfg,reserved,held,newcfg["fresh_max_points_per_city"])
    need(not a.keyset(train)&a.keyset(test) and not a.keyset(test)&held,"Halteblock-Identitätsleck")
    need({c.group(p,"block",cfg["block_m"]) for p in train}.isdisjoint(
         {c.group(p,"block",cfg["block_m"]) for p in test}),"Halteblock-Leck")
    index=a.Index(train)
    rows=[{"id":p.id,"reference":p.reference,"gemfa":p.label,
           "block":c.group(p,"block",cfg["block_m"]),
           "models":predict(p,index,cfg,policy,dist,sites,offices,memberships,newcfg["boundary_margin_m"])}
          for p in test]
    reports["neuer_block"]={"training_records":len(train),"methods":metrics(rows),"tests":rows,
                          "sufficient_size":len(test)>=newcfg["fresh_min_points_per_city"]}
    return reports


def actual(ags,points,reserved,cfg,policy,dist,sites,offices,memberships,margin,old_cases):
    byid={p.id:p for p in points}
    index=a.Index([p for p in points if not a.keys(p)&reserved])
    rows=[]
    for r in old_cases:
        raw=r["adresse"];p=byid.get(str(raw["source_id"]))
        if p:
            preds=predict(p,index,cfg,policy,dist,sites,offices,memberships,margin)
            need(all(prev.compact(preds[m])==prev.compact(r["modelle"][m]) for m in ("M7","M8")),
                 "Abweichung historische Prüffälle "+p.id)
        else:
            need(not r["M8_vorschlag"],"Prüffall unerwartet nicht auswertbar")
            preds={m:a.verdict(reason="ausserhalb_oder_ags_abweichend") for m in METHODS}
        rows.append({"ags":ags,"category":r["category"],"adresse":raw,"models":preds,
                     "M8_vorschlag":r["M8_vorschlag"],
                     **{m+"_befund":prev.comparison(preds[m]["bufa"],raw.get("kommunal_bufa"))
                        for m in ("M10a","M10b")}})
    return rows


def summary(rows):
    original=sum(bool(r["M8_vorschlag"]) for r in rows)
    out={"n":len(rows),"M8_vorschlaege":original,"M8_enthaltungen":len(rows)-original}
    for m in ("M10a","M10b"):
        counts=Counter()
        reasons=Counter()
        for r in rows:
            old=r["M8_vorschlag"];new=r["models"][m]["bufa"]
            counts["vorschlaege" if new else "enthaltungen"]+=1
            counts["unveraendert" if old==new else "neu" if not old else "entfallen" if not new else "geaendert"]+=1
            counts[r[m+"_befund"]]+=1
            if not old and new and r["models"]["M8"]["reason"]=="grenznaehe_unsicher":
                counts["wiedergewonnen_grenznaehe"]+=1
            reasons[r["models"][m]["reason"]]+=1
        out[m]={**counts,"gruende":dict(reasons)}
    return out


def controls(historical,rows):
    out=[]
    for old in historical:
        target=old["historisch"]
        matches=[r for r in rows if inf.case_key(r["adresse"])==inf.case_key(target)]
        need(len(matches)==1,"Kontrollfall nicht eindeutig")
        r=matches[0]
        need(r["adresse"]["kommunal_bufa"]==target["kommunal_bufa"] and
             r["adresse"]["gemfa_bufa"]==target["gemfa_bufa"],"Kontrollfall geändert")
        out.append({"historisch":target,"models":r["models"],
                    **{m+"_befund":("modell_enthaelt_sich" if not r["models"][m]["bufa"] else
                                      "stuetzt_rechtszuordnung" if r["models"][m]["bufa"]==target["kommunal_bufa"] else
                                      "stuetzt_gemfa" if r["models"][m]["bufa"]==target["gemfa_bufa"] else "andere_bufa")
                       for m in ("M10a","M10b")}})
    return out


def build(args):
    import shapely as s
    from . import finanzamt_kommunal as k
    b,h=k.b,k.h
    old,out,config_path=(Path(x).resolve() for x in (args.previous,args.output,args.config))
    cfg=b.read_json(config_path)
    need(cfg["version"]==VERSION and cfg["basis_version"]=="1.1.8" and cfg["schema_version"]==1
         and cfg["automatic_assignment"] is False and not out.exists(),"Version / Ausgabe")
    need(cfg["cities"]==["14511000","14612000","14713000","05315000","05911000"] and
         cfg["boundary_margin_m"]==1.0 and cfg["fresh_max_points_per_city"]==1000
         and cfg["fresh_min_points_per_city"]==100,"Vordefinierte Versuchskonfiguration")
    oh=k.checksum_dir(old);om=b.read_json(old/"manifest.json");oq=b.read_json(old/"qualitaetsbericht.json")
    need(om["version"]==oq["version"]=="1.1.8" and oq["status"]=="inferenz_kandidat"
         and oq["basislayer_unveraendert"] and oq["freigabe"] is False and oq["test_gate_bestanden"],"Basis 1.1.8")
    prior=Path(om["basis"]);ph=k.checksum_dir(prior)
    baseline=Path(om["basis_116"]);bh=k.checksum_dir(baseline)
    vg=Path(om["vg25"]);vh,_,_=b.verify_release(vg)
    need(ph==om["basis_sha256"] and bh==om["basis_116_sha256"] and vh==om["vg25_sha256"],"Quellhash")
    archive=Path(om["archivierte_adressbasis"])
    need(archive.resolve()==(prior/"inferenz-adressbasis.jsonl.gz").resolve(),"Archivpfad")
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    src=old/"Finanzamtsgebiete-DE.gpkg";before=inf.layer_digests(src)
    base_layers=b.read_json(old/"adaptive-basislayer.json")
    need(inf.layer_digests(prior/src.name)==base_layers and all(before.get(n)==v for n,v in base_layers.items()),
         "Basislayer geändert")
    oldcfg=b.read_json(old/"finanzamt_adaptiv.json");prev.config_check(oldcfg)
    policy=oq["policy"];cal=b.read_json(old/"adaptive-kalibrierung.json")
    need(policy==cal["selected"]["policy"]=={"max_radius_m":1000,"k":5,"min_support":3,"min_score":1.0},
         "Eingefrorene Policy")
    oldval=b.read_json(old/"adaptive-validierung.json")["cities"]
    reports=b.read_json(prior/"inferenz-validierung.json")
    historical=b.read_json(prior/"chemnitz-kontrollfaelle.json")
    need(len(historical)==11 and all(x["historischer_konflikt_reproduziert"] for x in historical),"Chemnitz Kontrollfälle")
    old_cases=defaultdict(list)
    for r in b.read_json(old/"adaptive-adressfaelle.json"):old_cases[r["ags"]].append(r)
    need(sum(map(len,old_cases.values()))==oq["adressprueffaelle"],"Adressprüffälle")
    districts=defaultdict(dict);codes=defaultdict(dict)
    for layer in ("kommunale_stadtteile","kommunale_stadtteile_nrw"):
        for p,g in h.read_features(src,layer,backend):
            ags,sid=p["ags"],p["gebiet_id"].split(":",2)[2]
            need(sid not in districts[ags],"Doppelter Stadtteil")
            districts[ags][sid]=g;codes[ags][sid]=p["bufa_nr"]
    need(set(districts)==set(cfg["cities"]),"Stadtteilgeometrien fehlen")
    code=[Path(__file__),Path(f.__file__),Path(prev.__file__),Path(a.__file__),Path(inf.__file__),
          Path(c.__file__),Path(k.__file__),Path(b.__file__),Path(h.__file__),config_path]
    hashes={str(p):b.sha(p) for p in code}
    for p in code[2:-1]:
        need(b.sha(old/p.name)==hashes[str(p)],"Historischer Programmstand abweichend: "+p.name)
    vals={};results=[];boundaries=[];context={};city_summary={}
    for ags,rows,digest in prev.city_rows(archive,cfg["cities"],reports):
        need(digest==om["adressbasis_stadt_sha256"][ags],"Archivinhalt geändert "+ags)
        cases=[x["historisch"] for x in historical] if ags=="14511000" else []
        points,reserved,previous=prev.get_inputs(ags,rows,reports[ags],cases)
        dist,sites=prev.spatial_context(points,districts[ags])
        offices=dissolve(districts[ags],codes[ags])
        memberships=site_membership(points,offices)
        overlap=sum(float(g.intersection(other).area) for i,g in enumerate(offices.values())
                    for other in list(offices.values())[i+1:])
        context[ags]={"stadtteile":len(districts[ags]),"fachgebiete":len(offices),
                      "stadtteile_ohne_code":sum(not v for v in codes[ags].values()),
                      "fachgebiet_ueberlappung_m2":overlap,
                      "mehrdeutige_stuetzorte":sum(len(x)>1 for x in memberships.values())}
        for office,g in offices.items():
            boundaries.append(({"id":ags+":"+office,"ags":ags,"bufa":office,
                                "quelle":"kommunale_Stadtteile_Rechtsreferenz",
                                "status":"diagnostisch_aufgeloest"},
                               s.MultiPolygon([g]) if g.geom_type=="Polygon" else g))
        vals[ags]=validation(points,reserved,previous,oldcfg,policy,dist,sites,offices,memberships,cfg,
                             oldval[ags],cal["cohorts"][ags])
        rr=actual(ags,points,reserved,oldcfg,policy,dist,sites,offices,memberships,cfg["boundary_margin_m"],old_cases[ags])
        results.extend(rr);city_summary[ags]=summary(rr)
        print("Fachgrenzen:",ags,json.dumps(context[ags]),"Prüffälle:",len(rr),
              "M8/M10a/M10b:",*[sum(bool(r["models"][m]["bufa"]) for r in rr) for m in ("M8","M10a","M10b")],flush=True)
    need(len(results)==oq["adressprueffaelle"],"Fehlende Adressfälle")
    ctrl=controls(historical,[r for r in results if r["ags"]=="14511000"]);need(len(ctrl)==11,"Kontrollfälle")
    pooled={scenario:metrics([r for v in vals.values() for r in v[scenario]["tests"]])
            for scenario in ("block","koord","strasse","neuer_block")}
    fresh=pooled["neuer_block"]["M10b"]
    gate=(all(v["neuer_block"]["sufficient_size"] for v in vals.values())
          and fresh["correct"]+fresh["wrong"]>=oldcfg["min_calibration_answered"]
          and (fresh["accuracy_answered"] or 0)>=oldcfg["min_calibration_accuracy"]
          and all(v["neuer_block"]["methods"]["M10b"]["correct"]+v["neuer_block"]["methods"]["M10b"]["wrong"]>=oldcfg["min_city_answered"]
                  and (v["neuer_block"]["methods"]["M10b"]["accuracy_answered"] or 0)>=oldcfg["min_city_accuracy"]
                  for v in vals.values()))
    report={"version":VERSION,"status":"inferenz_kandidat","freigabe":False,"basis_version":"1.1.8",
            "basislayer_unveraendert":True,"basis_flaechenabdeckung_prozent":oq["basis_flaechenabdeckung_prozent"],
            "basis_offene_flaeche_m2":oq["basis_offene_flaeche_m2"],"policy":policy,
            "adressprueffaelle":len(results),"gesamt":summary(results),"staedte":city_summary,
            "chemnitz_kontrollfaelle":{m:dict(Counter(r[m+"_befund"] for r in ctrl)) for m in ("M10a","M10b")},
            "test_block_replay":pooled["block"],"test_neuer_block":pooled["neuer_block"],
            "test_neuer_block_M10b_gate_bestanden":gate,
            "M10a_referenzinformiert_keine_unabhaengige_genauigkeit":True,"flaechen_geaendert":False,"hinweis":NOTE}
    features=[]
    for r in results:
        raw=r["adresse"];ma,mb=r["models"]["M10a"],r["models"]["M10b"]
        attrs={"id":r["ags"]+":"+str(raw["source_id"]),"ags":r["ags"],"strasse":raw["strasse"],
               "hausnummer":raw["hausnummer"],"plz":raw["plz"],"gemfa_bufa":raw.get("gemfa_bufa"),
               "rechts_bufa":raw.get("kommunal_bufa"),"m7":r["models"]["M7"]["bufa"],"m8":r["M8_vorschlag"],
               "m10a":ma["bufa"],"m10b":mb["bufa"],"grund_a":ma["reason"],"grund_b":mb["reason"],
               "fachdistanz_m":ma.get("grenzdistanz_m"),"empirisch_min_m":mb.get("grenzdistanz_untergrenze_m"),
               "stuetzweite_m":mb.get("stuetzweite_m"),"stadtteildistanz_m":r["models"]["M8"].get("boundary_distance_m"),
               "befund_a":r["M10a_befund"],"befund_b":r["M10b_befund"],"kategorie":r["category"],
               "test_gate_b":int(gate),"status":"diagnostisch"}
        features.append((attrs,s.Point(float(raw["x"]),float(raw["y"]))))
    need(features and all(g.is_valid and not g.is_empty for _,g in features),"Ungültige Prüfpunktgeometrie")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa119-",dir=out.parent) as tmp:
        folder=Path(tmp)/"candidate";folder.mkdir();dst=folder/src.name
        shutil.copyfile(src,dst)
        inf.export(dst,folder,"adressinferenz_fachgrenze",features,"POINT",backend)
        inf.export(dst,folder,"fachgrenzen_rechtsreferenz",boundaries,"MULTIPOLYGON",backend)
        after=inf.layer_digests(dst)
        need(set(after)==set(before)|{"adressinferenz_fachgrenze","fachgrenzen_rechtsreferenz"}
             and all(after[n]==v for n,v in before.items()),"Basislayer verändert")
        with closing(sqlite3.connect(dst)) as db:
            need(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"GPKG Integrität")
            need(not db.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Fremdschlüssel")
        irk=[r for r in results if r["ags"]=="14511000" and c.literal(r["adresse"]["strasse"])=="irkutsker straße".casefold()
             and c.number(r["adresse"]["hausnummer"])==(141,"")]
        for name,value in (("fachgrenzen-validierung.json",{"pooled":pooled,"cities":vals,"gate_M10b":gate}),
                           ("fachgrenzen-adressfaelle.json",results),("chemnitz-kontrollfaelle-fachgrenze.json",ctrl),
                           ("fachgrenzen-kontext.json",context),("irkutsker-141.json",irk),
                           ("fachgrenzen-basislayer.json",before),("qualitaetsbericht.json",report)):
            b.write_json(folder/name,value)
        for file in code:shutil.copy2(file,folder/file.name)
        manifest={"version":VERSION,"created_at":h.now(),"basis":str(old),"basis_sha256":oh,
                  "basis_117":str(prior),"basis_117_sha256":ph,"basis_116":str(baseline),"basis_116_sha256":bh,
                  "vg25":str(vg),"vg25_sha256":vh,"archivierte_adressbasis":str(archive),
                  "adressbasis_stadt_sha256":om["adressbasis_stadt_sha256"],"code":hashes,"shapely":s.__version__,"note":NOTE}
        b.write_json(folder/"manifest.json",manifest)
        need(k.checksum_dir(old)==oh and k.checksum_dir(prior)==ph and k.checksum_dir(baseline)==bh and b.verify_release(vg)[0]==vh
             and all(b.sha(Path(p))==v and b.sha(folder/Path(p).name)==v for p,v in hashes.items()),"Basis/Code während Lauf verändert")
        h.write_sums(folder);k.checksum_dir(folder)
        need(not out.exists(),"Ausgabe existiert inzwischen");folder.rename(out)
    print(json.dumps(report,indent=2,ensure_ascii=False),flush=True)
    print("DATEI:",out/src.name,flush=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version",action="version",version=VERSION)
    for name in ("previous","output","config"):
        parser.add_argument("--"+name,required=True,type=Path)
    build(parser.parse_args(argv))


if __name__=="__main__":
    main()
