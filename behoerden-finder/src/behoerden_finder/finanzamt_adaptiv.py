"""Version 1.1.8: reproduce 1.1.7 input, calibrate adaptive inference, publish hints only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from . import finanzamt_adaptiv_core as a
from . import finanzamt_inferenz as inf
from . import finanzamt_inferenz_core as c

VERSION = a.VERSION
NOTE = "Statistische Inferenz, keine amtliche Zuständigkeit; alle Basisflächen und bisherigen Hinweise unverändert."


def need(ok,msg):
    if not ok:
        raise ValueError(msg)


def city_rows(path,cities,reports):
    """The order and city counts are part of the archived input contract."""
    with gzip.open(path,"rb") as f:
        line=f.readline()
        for ags in cities:
            rows=[];digest=hashlib.sha256()
            while line:
                r=json.loads(line)
                if r["ags"]!=ags:break
                digest.update(line);rows.append(r)
                line=f.readline()
            need(len(rows)==reports[ags]["input_records"] and rows,"Archivzeilen "+ags)
            need(len({str(r["source_id"]) for r in rows})==len(rows),"Doppelte Adress-ID "+ags)
            yield ags,rows,digest.hexdigest()
        need(not line,"Unerwartete Archivstadt")


def previous_ids(report):
    return {str(t["id"]) for r in report["validation"].values() for t in r["tests"]}


def get_inputs(ags,rows,report,cases):
    points=[inf.point(ags,r) for r in rows if inf.eligible(ags,r)]
    need(len(points)==report["eligible"],"Abweichende auswertbare Adressen "+ags)
    held={inf.case_key(x) for x in cases}
    reserved=a.keyset(p for p in points if (p.plz,c.literal(p.street),c.number(p.nr)) in held)
    ids=previous_ids(report)
    prior=a.keyset(p for p in points if p.id in ids)
    return points,reserved,prior


def spatial_context(points,districts):
    import shapely as s
    by=defaultdict(list);sites=defaultdict(set);distances={}
    for p in points:
        sites[p.coord].add(p.district)
        if p.district in districts:by[p.district].append(p)
    for district,ps in by.items():
        g=districts[district]
        xy=s.points([p.x for p in ps],[p.y for p in ps])
        covers=s.covers(g,xy)
        dd=s.distance(g.boundary,xy)
        for p,covered,d in zip(ps,covers,dd):
            if covered:distances[p.id]=float(d)
            else:sites[p.coord].add("")
    return distances,sites


def Q(p,index,cfg,distances,sites):
    return a.Query(p,index,cfg,distances.get(p.id),sites)


def compact(r):
    return {k:r.get(k) for k in ("bufa","score","support","radius_m","reason","boundary_distance_m")}


def calibration(points,reserved,prior,cfg,ps,distances,sites):
    train,cal,_=a.cohort(points,cfg,reserved,prior)
    index=a.Index(train)
    counts=[Counter() for _ in ps]
    for p in cal:
        q=Q(p,index,cfg,distances,sites)
        for i,policy in enumerate(ps):
            a.count(counts[i],q.predict(policy)[1]["bufa"],p.reference)
    return counts,{"training_records":len(train),"calibration_ids":[p.id for p in cal]}


def validation(points,reserved,prior,cfg,policy,oldcfg,distances,sites):
    reports={}
    for scenario in ("block","koord","strasse"):
        train,_,test=a.cohort(points,cfg,reserved,prior,scenario)
        index=a.Index(train)
        old_index=c.Index(train,oldcfg["radius_m"])
        counts={m:Counter() for m in ("M6","M7","M8","M9")}
        records=[]
        for p in test:
            old=c.predict(p,old_index,oldcfg)["M6"]
            if policy:
                q=Q(p,index,cfg,distances,sites)
                m7,m8=q.predict(policy);m9=q.street(policy)
            else:m7=m8=m9=a.verdict(reason="keine_kalibrierte_policy")
            preds={"M6":old,"M7":m7,"M8":m8,"M9":m9}
            for m,r in preds.items():a.count(counts[m],r["bufa"],p.reference)
            records.append({"id":p.id,"reference":p.reference,"gemfa":p.label,
                            "block":c.group(p,"block",cfg["block_m"]),
                            "models":{m:compact(r) for m,r in preds.items()}})
        reports[scenario]={"training_records":len(train),"methods":{m:a.metrics(v) for m,v in counts.items()},
                           "tests":records}
    return reports


def comparison(guess,reference):
    if not guess:return "enthaltung"
    if not reference:return "referenz_offen"
    return "referenz_konsistent" if guess==reference else "referenz_widerspruch"


def actual(ags,rows,points,reserved,cfg,policy,distances,sites,old_cases):
    byid={p.id:p for p in points};raw={str(r["source_id"]):r for r in rows}
    index=a.Index([p for p in points if not a.keys(p)&reserved])
    # Reference-informed sensitivity is deliberately NOT a validation result.
    contradictory=a.keyset(p for p in points if p.label and p.reference and p.label!=p.reference)
    screened=a.Index([p for p in points if not a.keys(p)&(reserved|contradictory)])
    out=[];counts=Counter()
    for prev in old_cases:
        oldrow=prev["adresse"];sid=str(oldrow["source_id"])
        row=raw[sid]
        need(all(row.get(k)==v for k,v in oldrow.items()) and set(row)-{"ags"}<=set(oldrow),
             "Adressfall weicht vom Archiv ab "+ags+"/"+sid)
        p=byid.get(sid);ref=row.get("kommunal_bufa")
        if p and policy:
            q=Q(p,index,cfg,distances,sites)
            m7,m8=q.predict(policy);m9=q.street(policy)
            sensitivity=Q(p,screened,cfg,distances,sites).predict(policy)[1]
        else:
            m7=m8=m9=sensitivity=a.verdict(reason="keine_kalibrierte_policy" if p else "ausserhalb_oder_ags_abweichend")
        guess=m8["bufa"];old=prev["vorschlag"]
        delta=("unveraendert" if old==guess else "neu" if not old else "entfallen" if not guess else "geaendert")
        result={"ags":ags,"category":prev["category"],"adresse":oldrow,
                "M6_archiv":prev["modelle"].get("M6",{}),"M6_vorschlag":old,"M8_vorschlag":guess,
                "befund":comparison(guess,ref),"vergleich":delta,
                "modelle":{"M7":m7,"M8":m8,"M9":m9},
                "referenzinformierte_sensitivitaet":sensitivity,
                "sensitivitaetsbefund":comparison(sensitivity["bufa"],ref)}
        counts[(prev["category"],result["befund"],delta)]+=1
        out.append(result)
    return out,[{"category":x,"befund":y,"vergleich":z,"count":v} for (x,y,z),v in sorted(counts.items())]


def chemnitz(cases,actual_rows):
    results=[]
    for old in cases:
        target=old["historisch"]
        found=[r for r in actual_rows if inf.case_key(r["adresse"])==inf.case_key(target)]
        need(len(found)==1,"Kontrollfall nicht eindeutig")
        row=found[0];ref=target["kommunal_bufa"];gemfa=target["gemfa_bufa"]
        need(row["adresse"].get("kommunal_bufa")==ref and row["adresse"].get("gemfa_bufa")==gemfa,
             "Archivierter Kontrollfall verändert")
        def result(v):
            return "modell_enthaelt_sich" if not v else "nachbarschaft_stuetzt_rechtszuordnung" if v==ref else "nachbarschaft_stuetzt_gemfa" if v==gemfa else "nachbarschaft_stuetzt_andere_bufa"
        results.append({"historisch":target,"M6_befund":old["befund"],
                        "M8_befund":result(row["M8_vorschlag"]),
                        "M9_befund":result(row["modelle"]["M9"]["bufa"]),
                        "referenzinformiert_nur_sensitivitaet":result(row["referenzinformierte_sensitivitaet"]["bufa"]),
                        "modelle":row["modelle"]})
    return results


def priorities(rows):
    grouped=defaultdict(lambda:{"offene_komponenten":0,"flaeche_m2":0.0,"hinweis_m2":0.0,"bufa":set()})
    for r in rows:
        rec=grouped[(r["ags"],r["name"])]
        rec["offene_komponenten"]+=1;rec["flaeche_m2"]+=r["flaeche_m2"]
        if r["vorschlag"]:
            rec["hinweis_m2"]+=r["flaeche_m2"];rec["bufa"].add(r["vorschlag"])
    return sorted([{"ags":ags,"name":name,**r,"bufa":sorted(r["bufa"])}
                   for (ags,name),r in grouped.items()],key=lambda r:(-r["flaeche_m2"],str(r["ags"]),str(r["name"])))


def config_check(cfg):
    need(cfg["version"]==VERSION and cfg["basis_version"]=="1.1.7" and cfg["schema_version"]==1
         and cfg["automatic_assignment"] is False,"Konfiguration Version")
    need(cfg["cities"]==["14511000","14612000","14713000","05315000","05911000"],"Städte")
    need(cfg["radii_m"]==sorted(set(cfg["radii_m"])) and cfg["radii_m"][0]>0
         and set(cfg["max_radii_m"])<=set(cfg["radii_m"]) and max(cfg["radii_m"])<=1000,"Radien")
    need(all(k>=1 for k in cfg["k_values"]+cfg["support_values"]) and
         all(.5<x<=1 for x in cfg["score_values"]) and cfg["block_m"]>0
         and cfg["max_validation_points"]>0,"Parameter")


def build(args):
    import shapely as s
    from . import finanzamt_kommunal as k
    b,h=k.b,k.h
    old,out,config_path=(Path(x).resolve() for x in (args.previous,args.output,args.config))
    need(not out.exists(),"Ausgabe existiert")
    cfg=b.read_json(config_path);config_check(cfg)
    oh=k.checksum_dir(old);om=b.read_json(old/"manifest.json");oq=b.read_json(old/"qualitaetsbericht.json")
    need(om["version"]==oq["version"]=="1.1.7" and oq["status"]=="inferenz_kandidat"
         and oq["basislayer_unveraendert"] and oq["freigabe"] is False,"Basis 1.1.7")
    baseline=Path(om["basis"]);bh=k.checksum_dir(baseline)
    need(bh==om["basis_sha256"],"Basis 1.1.6 verändert")
    bm=b.read_json(baseline/"manifest.json")
    vg=Path(bm["sources"]["vg25_gemfa_release"]);vh,_,_=b.verify_release(vg)
    need(vh==om["vg25_sha256"]==bm["sources"]["vg25_gemfa_sha256"],"VG25 geändert")
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    src=old/"Finanzamtsgebiete-DE.gpkg";before=inf.layer_digests(src)
    base_layers=b.read_json(old/"inferenz-basislayer.json")
    need(inf.layer_digests(baseline/"Finanzamtsgebiete-DE.gpkg")==base_layers and
         all(before.get(n)==v for n,v in base_layers.items()),"Basislayer geändert")
    oldcfg=b.read_json(old/"finanzamt_inferenz.json")
    reports=b.read_json(old/"inferenz-validierung.json")
    historical=b.read_json(old/"chemnitz-kontrollfaelle.json")
    need(len(historical)==11 and all(x["historischer_konflikt_reproduziert"] for x in historical),"Chemnitz Kontrollfälle")
    old_cases=defaultdict(list)
    for r in b.read_json(old/"inferenz-adressfaelle.json"):old_cases[r["ags"]].append(r)
    need(sum(map(len,old_cases.values()))==oq["adressprueffaelle"],"Adressprüffälle")
    districts=defaultdict(dict)
    for layer in ("kommunale_stadtteile","kommunale_stadtteile_nrw"):
        for p,g in h.read_features(src,layer,backend):
            ags,sid=p["ags"],p["gebiet_id"].split(":",2)[2]
            need(sid not in districts[ags],"Doppelter Stadtteil")
            districts[ags][sid]=g
    need(set(districts)==set(cfg["cities"]),"Stadtteilgeometrien fehlen")
    code=[Path(__file__),Path(a.__file__),Path(inf.__file__),Path(c.__file__),Path(k.__file__),
          Path(b.__file__),Path(h.__file__),config_path]
    hashes={str(p):b.sha(p) for p in code}
    ps=a.policies(cfg);cal_counts={};cal_meta={};input_hash={}
    archive=old/"inferenz-adressbasis.jsonl.gz"
    def read():
        yield from city_rows(archive,cfg["cities"],reports)
    def inputs(ags,rows):
        cases=[x["historisch"] for x in historical] if ags=="14511000" else []
        points,reserved,prior=get_inputs(ags,rows,reports[ags],cases)
        return points,reserved,prior,*spatial_context(points,districts[ags])
    for ags,rows,digest in read():
        points,reserved,prior,dist,sites=inputs(ags,rows)
        input_hash[ags]=digest
        cal_counts[ags],cal_meta[ags]=calibration(points,reserved,prior,cfg,ps,dist,sites)
        print("Kalibrierung:",ags,len(cal_meta[ags]["calibration_ids"]),"Punkte",len(ps),"Parameterkombinationen",flush=True)
    selected,grid=a.choose(cal_counts,cfg,ps)
    policy=selected["policy"] if selected else None
    print("Gewählte Policy:",json.dumps(policy),flush=True)
    vals={};results=[];counts={};controls=[]
    for ags,rows,digest in read():
        need(digest==input_hash[ags],"Archiv während Lauf verändert")
        points,reserved,prior,dist,sites=inputs(ags,rows)
        vals[ags]=validation(points,reserved,prior,cfg,policy,oldcfg,dist,sites)
        calids=set(cal_meta[ags]["calibration_ids"])
        need(all(not calids&{r["id"] for r in v["tests"]} for v in vals[ags].values()),"Kalibrierungsleck")
        rr,counts[ags]=actual(ags,rows,points,reserved,cfg,policy,dist,sites,old_cases[ags])
        results.extend(rr)
        if ags=="14511000":controls=chemnitz(historical,rr)
        print("Validierung/Prüffälle:",ags,len(rr),sum(bool(r["M8_vorschlag"]) for r in rr),flush=True)
    need(len(results)==oq["adressprueffaelle"] and len(controls)==11,"Fehlende Prüffälle")
    pooled={}
    for scenario in ("block","koord","strasse"):
        pooled[scenario]={}
        for m in ("M6","M7","M8","M9"):
            counter=Counter()
            for city in vals.values():
                r=city[scenario]["methods"][m]
                counter.update({x:r[x] for x in ("n","correct","wrong","abstain")})
            pooled[scenario][m]=a.metrics(counter)
    # No tuning against test. The test gate is reported separately and never modifies policy.
    test=pooled["block"]["M8"]
    gate=bool(policy and test["correct"]+test["wrong"]>=cfg["min_calibration_answered"]
              and (test["accuracy_answered"] or 0)>=cfg["min_calibration_accuracy"]
              and all((v["block"]["methods"]["M8"]["accuracy_answered"] or 0)>=cfg["min_city_accuracy"]
                      and v["block"]["methods"]["M8"]["correct"]+v["block"]["methods"]["M8"]["wrong"]>=cfg["min_city_answered"]
                      for v in vals.values()))
    areas=priorities(b.read_json(old/"inferenz-flaechen.json"))
    irk=[r for r in results if r["ags"]=="14511000" and c.literal(r["adresse"]["strasse"])=="irkutsker straße".casefold()
         and c.number(r["adresse"]["hausnummer"])==(141,"")]
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa118-",dir=out.parent) as tmp:
        folder=Path(tmp)/"candidate";folder.mkdir()
        dst=folder/src.name;shutil.copyfile(src,dst)
        features=[]
        for r in results:
            row=r["adresse"];m=r["modelle"]["M8"]
            attrs={"id":r["ags"]+":"+str(row["source_id"]),"ags":r["ags"],"strasse":row["strasse"],
                   "hausnummer":row["hausnummer"],"plz":row["plz"],"gemfa_bufa":row.get("gemfa_bufa"),
                   "rechts_bufa":row.get("kommunal_bufa"),"m6":r["M6_vorschlag"],"m7":r["modelle"]["M7"]["bufa"],
                   "m8":r["M8_vorschlag"],"m9":r["modelle"]["M9"]["bufa"],"radius_m":m["radius_m"],
                   "score":m["score"],"n":m["support"],"grenzdistanz_m":m.get("boundary_distance_m"),
                   "status":r["befund"],"vergleich":r["vergleich"],"grund":m["reason"],
                   "test_gate":int(gate),"kategorie":r["category"]}
            features.append((attrs,s.Point(float(row["x"]),float(row["y"]))))
        need(features and all(g.is_valid and not g.is_empty for _,g in features),"Ungültige Prüfpunktgeometrie")
        inf.export(dst,folder,"adressinferenz_adaptiv",features,"POINT",backend)
        after=inf.layer_digests(dst)
        need(set(after)==set(before)|{"adressinferenz_adaptiv"} and all(after[n]==v for n,v in before.items()),"Basislayer verändert")
        with closing(sqlite3.connect(dst)) as db:
            need(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"GPKG Integrität")
            need(not db.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Fremdschlüssel")
        report={"version":VERSION,"status":"inferenz_kandidat","freigabe":False,"basis_version":"1.1.7",
                "basis_flaechenabdeckung_prozent":oq["basis_flaechenabdeckung_prozent"],"basis_offene_flaeche_m2":oq["basis_offene_flaeche_m2"],
                "basislayer_unveraendert":True,"policy":policy,"test_gate_bestanden":gate,
                "test_block":pooled["block"],"adressprueffaelle":len(results),
                "M6_archiv_vorschlaege":sum(bool(r["M6_vorschlag"]) for r in results),
                "M8_vorschlaege":sum(bool(r["M8_vorschlag"]) for r in results),
                "M8_vergleich":dict(Counter(r["vergleich"] for r in results)),
                "M8_gruende":dict(Counter(r["modelle"]["M8"]["reason"] for r in results)),
                "chemnitz_kontrollfaelle":dict(Counter(r["M8_befund"] for r in controls)),
                "irkutsker_141_treffer":len(irk),"hinweis":NOTE}
        for name,value in (("adaptive-kalibrierung.json",{"selected":selected,"grid":grid,"cohorts":cal_meta}),
                           ("adaptive-validierung.json",{"pooled":pooled,"cities":vals,"test_gate":gate}),
                           ("adaptive-adressfaelle.json",results),("chemnitz-kontrollfaelle-adaptiv.json",controls),
                           ("adaptive-flaechenprioritaeten.json",areas),("adaptive-adressvergleich.json",counts),
                           ("irkutsker-141.json",irk),("adaptive-basislayer.json",before),("qualitaetsbericht.json",report)):
            b.write_json(folder/name,value)
        for file in code:shutil.copy2(file,folder/file.name)
        manifest={"version":VERSION,"created_at":h.now(),"basis":str(old),"basis_sha256":oh,
                  "basis_116":str(baseline),"basis_116_sha256":bh,"vg25":str(vg),"vg25_sha256":vh,
                  "archivierte_adressbasis":str(archive),"adressbasis_stadt_sha256":input_hash,
                  "code":hashes,"shapely":s.__version__,"note":NOTE}
        b.write_json(folder/"manifest.json",manifest)
        need(k.checksum_dir(old)==oh and k.checksum_dir(baseline)==bh and b.verify_release(vg)[0]==vh
             and all(b.sha(Path(p))==v and b.sha(folder/Path(p).name)==v for p,v in hashes.items()),"Basis/Code während Lauf verändert")
        h.write_sums(folder);k.checksum_dir(folder)
        need(not out.exists(),"Ausgabe existiert inzwischen");folder.rename(out)
    print(json.dumps(report,indent=2,ensure_ascii=False),flush=True)
    print("DATEI:",out/src.name,flush=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version",action="version",version=VERSION)
    for name in ("previous","output","config"):parser.add_argument("--"+name,required=True,type=Path)
    build(parser.parse_args(argv))


if __name__=="__main__":
    main()
