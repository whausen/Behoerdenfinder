"""Reproducible conflict/source monitoring, open-area work queue; read only."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import shutil
import zipfile

import shapely as s
from . import finanzamt_kommunal as k
from . import finanzamt_kommunal_nrw as n
from . import gemfa_adresse, gemfa_flaechen

b,h,need=k.b,k.h,k.need
VERSION="1.1.0"
def release(path,version):
    hashes=k.checksum_dir(path)
    m=b.read_json(path/"manifest.json"); q=b.read_json(path/"qualitaetsbericht.json")
    need(m["version"]==q["version"]==version and q["status"]=="validierter_kandidat" and q["freigabe"] is False,"Ungültiger Finanzamtsgebietskandidat")
    return hashes,m,q

def find_release(root,version):
    parent=root/"geodaten/adressen/finanzaemter/gemfa/bzb/releases"
    paths=sorted(p for p in parent.glob("*-v"+version+"-candidate") if (p/"SHA256SUMS").is_file())
    need(len(paths)==1,"Genau ein vollständiger "+version+"-Kandidat erforderlich; mehrere Kandidaten vor automatischer Prüfung auflösen")
    return paths[0]

def extract_remote(result,source_folder,root):
    remote=result.get("remote")
    need(remote and remote.get("export_date") and result["status"]!="quelle_aelter_als_lokal","Kein gültiger neuer/identischer Remote-GemFA-Export")
    archive=source_folder/"remote-gemfa.zip"
    if archive.is_file():
        need(b.sha(archive)==remote["zip_sha256"],"Remote ZIP-Hash abweichend")
        with zipfile.ZipFile(archive) as z:
            names=[a for a in z.infolist() if a.filename.lower().endswith(".xml")]
            need(len(names)==1 and names[0].file_size<100_000_000,"GemFA ZIP ungültig")
            raw=z.read(names[0])
    else:
        need(result["status"]=="inhalt_identisch" and remote["xml_sha256"]==result["local"]["xml_sha256"],"Remote ZIP fehlt")
        local=(root/result["local_snapshot"]/"gemfa.xml").resolve()
        need(local.is_relative_to(root.resolve()) and local.is_file(),"GemFA lokal fehlt")
        raw=local.read_bytes()
    need(hashlib.sha256(raw).hexdigest()==remote["xml_sha256"],"GemFA XML-Hash abweichend")
    return raw,remote

def verify_conflict_catalog(cfg,baseline_audit):
    actual=baseline_audit[cfg["ags"]]
    need(actual["counts"]["widerspruch"]==len(actual["conflict_examples"])==len(cfg["cases"])==11,"Konfliktbestand unvollständig")
    def key(x):return tuple(x[f] for f in ("plz","strasse","hausnummer","hk_ortsteil","stadtteil_polygon","gemfa_bufa","kommunal_bufa"))
    need({key(x) for x in cfg["cases"]}=={key(x) for x in actual["conflict_examples"]},"Konfliktkatalog weicht vom archivierten Audit ab")

def recheck(xml, cfg, baseline_sha):
    idx,offices=gemfa_flaechen.index_rules(xml)
    rows=[]
    for case in cfg["cases"]:
        hit=gemfa_flaechen.assign(idx,offices,case["plz"],case["strasse"],case["hausnummer"],ags=cfg["ags"])
        now=hit[0] if hit else None
        status=("offen_keine_eindeutige_regel" if now is None else "stimmt_mit_archivierter_rechtszuordnung_ueberein" if now==case["kommunal_bufa"]
                else "widerspruch_unveraendert" if now==case["gemfa_bufa"] else "neuer_widerspruch")
        rows.append({**case,"ags":cfg["ags"],"gemfa_bufa_neu":now,"status":status})
    counts=dict(Counter(x["status"] for x in rows))
    if baseline_sha==cfg["gemfa_sha256"]:
        need(counts=={"widerspruch_unveraendert":11},"Historischer GemFA-Abgleich nicht reproduzierbar; Code/Aliasstand untersuchen")
    return {"method":"gemfa_flaechen.assign (unveränderte direkte Regelprüfung; kein automatisches Umdeuten)",
            "reference":"Kommunale Zuordnung 1.1.5, kein neuer amtlicher Einzelfallentscheid",
            "gemfa_sha256":baseline_sha,"counts":counts,"cases":rows,"review_required":True}

def compare_city(old_snapshot,new_snapshot,city,backend,reader):
    with tempfile.TemporaryDirectory() as work:
        a=Path(work)/"old";a.mkdir();c=Path(work)/"new";c.mkdir()
        old=reader(old_snapshot,city,a,backend)[0]; new=reader(new_snapshot,city,c,backend)[0]
        changed=sorted(i for i in set(old)|set(new) if i not in old or i not in new or old[i][:-1]!=new[i][:-1] or not old[i][-1].equals(new[i][-1]))
        return {"status":"geometrie_oder_attribute_geaendert" if changed else "geometrie_und_schluessel_identisch","changed":changed,
                "review_required":bool(changed)}

def monitor(root,folder,gemfa_result,gemfa_folder,deep):
    """Called under update.py lock; all originals and results remain in check archive."""
    cfgdir=root/"source/config/gemfa"
    conflict=b.read_json(cfgdir/"gemfa-konflikte-de.sn.json")
    folder.mkdir()
    for name in ("gemfa-konflikte-de.sn.json","finanzamt_kommunal.json","finanzamt_kommunal_nrw.json"):
        shutil.copy2(cfgdir/name,folder/name)
    result={"version":VERSION,"status":"geprueft","auto_activate":False,"sources":{},"review_required":True}
    baseline=find_release(root,"1.1.5"); hashes,m,q=release(baseline,"1.1.5")
    result["reference"]={"path":str(baseline),"manifest_sha256":hashes["manifest.json"],"audit_sha256":hashes["kommunal-adressabgleich.json"]}
    need(m["sources"]["gemfa_sha256"]==conflict["gemfa_sha256"],"Konflikt-GemFA-Quelle abweichend")
    verify_conflict_catalog(conflict,b.read_json(baseline/"kommunal-adressabgleich.json"))
    raw,remote=extract_remote(gemfa_result,gemfa_folder,root)
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"gemfa.xml";p.write_bytes(raw)
        xml=gemfa_adresse.load_export(str(p),p.stat().st_mtime_ns)
        report=recheck(xml,conflict,remote["xml_sha256"])
    report["export_date"]=remote["export_date"];report["matcher_hashes"]=k.address_fingerprints()
    b.write_json(folder/"gemfa-konfliktpruefung.json",report)
    result["gemfa_conflicts"]=report["counts"]
    # Quick checks always evaluate the exact remote export. Deep checks additionally
    # archive the whole municipal sources and law publications, never activate.
    if not deep:
        result["municipal_check"]="naechster_vollprueflauf"
        return result
    backend=b.geom_backend(Path(m["sources"]["vg25_gemfa_release"])/"build_vg25_gemfa.py")
    cfg=b.read_json(folder/"finanzamt_kommunal.json")
    need(b.sha(folder/"finanzamt_kommunal.json")==m["sources"]["kommunal_config_sha256"],"Sachsen-Konfiguration nicht identisch mit Basis")
    def attempt(key,fn):
        try:result["sources"][key]=fn()
        except Exception as exc:result["sources"][key]={"status":"prueffehler","error":f"{type(exc).__name__}: {exc}","review_required":True}
    def saxlaw():
        old=m["sources"]["fvwzuvo"];path=Path(old["path"])
        need(k.checksum_dir(path)==old["sha256"],"Rechtsquellenarchiv geändert")
        dest=folder/"de.sn-law"; k.acquire_law(dest,cfg)
        changed=b.sha(dest/"fvwzuvo.html")!=b.sha(path/"fvwzuvo.html")
        return {"status":"rechtsliste_unveraendert_publikation_geaendert" if changed else "inhalt_identisch","review_required":changed}
    attempt("de.sn-law",saxlaw)
    for ags,city in cfg["cities"].items():
        def check(ags=ags,city=city):
            old=m["sources"]["kommunale_quellen"][ags];p=Path(old["path"])
            need(k.checksum_dir(p)==old["sha256"],"Kommunalarchiv geändert")
            dest=folder/ags;k.acquire_city(dest,city)
            return compare_city(p,dest,city,backend,k.read_districts)
        attempt(ags,check)
    nrw=b.read_json(folder/"finanzamt_kommunal_nrw.json")
    def nrwlaw():
        info=n.acquire_law(folder/"de.nw-law",nrw)
        expires=date.today()>date.fromisoformat(info["valid_until"])
        return {"status":"rechtsfassung_neu_pruefen" if expires or info["new_versions"] else "referenzregeln_identisch","review_required":expires or bool(info["new_versions"]),"law":info}
    attempt("de.nw-law",nrwlaw)
    # If 1.1.6 is not built yet, validate the original source schema and ID universe;
    # after build, compare each geometry against its archived source.
    v116=None
    parent=root/"geodaten/adressen/finanzaemter/gemfa/bzb/releases"
    if any((p/"SHA256SUMS").is_file() for p in parent.glob("*-v1.1.6-candidate")):
        _,v116,_=release(find_release(root,"1.1.6"),"1.1.6")
        need(b.sha(folder/"finanzamt_kommunal_nrw.json")==v116["sources"]["kommunal_nrw_config_sha256"],"NRW-Konfiguration nicht identisch mit Basis")
    for ags,city in nrw["cities"].items():
        def check(ags=ags,city=city):
            dest=folder/ags; sig=n.acquire_city(dest,city)
            if v116:
                source=v116["sources"]["kommunale_quellen_nrw"][ags];p=Path(source["path"])
                need(k.checksum_dir(p)==source["sha256"],"NRW Kommunalarchiv geändert")
                return compare_city(p,dest,city,backend,n.read_city)
            with tempfile.TemporaryDirectory() as t:
                n.read_city(dest,city,Path(t),backend)
            return {"status":"quelle_validiert_noch_kein_116_bestand","signature":sig,"review_required":True}
        attempt(ags,check)
    if any(x["status"]=="prueffehler" for x in result["sources"].values()):result["status"]="prueffehler"
    return result

def rank_areas(path,cfg,out):
    version=b.read_json(path/"manifest.json")["version"]
    need(version in ("1.1.5","1.1.6"),"Nur geprüfte Bezugsstände 1.1.5/1.1.6")
    hashes,m,q=release(path,version)
    backend=b.geom_backend(Path(m["sources"]["vg25_gemfa_release"])/"build_vg25_gemfa.py")
    features=h.read_features(path/"Finanzamtsgebiete-DE.gpkg","ungeklaerte_gebiete",backend)
    groups={}
    for p,g in features:
        ags=p["ags"];need(ags and dvalid(g),"Offenes Gebiet ungültig")
        row=groups.setdefault(ags,{"ags":ags,"name":p["name"],"land":ags[:2],"area_m2":0.0,"teilflaechen":0,"methoden":set()})
        row["area_m2"]+=g.area;row["teilflaechen"]+=1;row["methoden"].update(json.loads(p["methoden"]))
    total=sum(x["area_m2"] for x in groups.values())
    need(abs(total-q["offene_flaeche_m2"])<=k.TOL and len(features)==q["offene_teilflaechen"],"Offene Fläche nicht identisch mit Qualitätsbericht")
    gv=b.read_json(path/"gv-isys-vergleich.json")
    evidence=b.read_json(path/"quellenabgleich.json")
    evidence_by_ags=defaultdict(list)
    for x in evidence.values():evidence_by_ags[x["ags"]].append(x)
    for row in groups.values():
        ags=row["ags"];hint=gv.get(ags,{})
        row["gv_status"]=hint.get("status");row["gv_bufa"]=hint.get("gv_isys_bufa")
        row["gemfa_direkte_bufa"]=hint.get("gemfa_direkte_bufa",[])
        row["wfs_quellenobjekte"]=sorted({str(i) for x in evidence_by_ags[ags] for i in x.get("wfs_quellenobjekte",[])})
        row["source_status"]=cfg["priority_sources"].get(ags,
            "amtlicher_wfs_hinweis_pruefen" if row["wfs_quellenobjekte"] else
            "gv_isys_und_gemfa_evidenz_pruefen" if hint.get("gv_isys_bufa") else "amtliche_quellenrecherche_offen")
        row["area_km2"]=row["area_m2"]/1e6;row["methoden"]=sorted(row["methoden"])
        row["sondergebietshinweis"]=any(t in row["name"].casefold() for t in ("gemfr.","gemeindefrei","forst","hoheitsgebiet","(see)"))
        row["priority"]=1 if row["source_status"]=="rechtsgrundlage_und_kommunalgeometrie_verifiziert" else 2 if ags in cfg["priority_sources"] or row["wfs_quellenobjekte"] else 3 if hint.get("gv_isys_bufa") else 4
    rows=sorted(groups.values(),key=lambda x:(x["priority"],-x["area_m2"],x["ags"]))
    for i,r in enumerate(rows,1):r["rang"]=i
    by_area=sorted(rows,key=lambda x:(-x["area_m2"],x["ags"]))
    for i,r in enumerate(by_area,1):r["flaechenrang"]=i
    out.mkdir(parents=True,exist_ok=False)
    result={"version":version,"manifest_sha256":hashes["manifest.json"],"offene_flaeche_km2":total/1e6,"teilflaechen":len(features),"ags":len(rows),
            "criteria":"Quellenreife zuerst, dann absteigende Restfläche; Flächenrang separat, keine stillen Zuordnungen","rows":rows}
    b.write_json(out/"prioritaeten.json",result)
    with (out/"prioritaeten.csv").open("w",encoding="utf-8-sig",newline="") as f:
        cols=["rang","flaechenrang","ags","name","land","area_km2","teilflaechen","source_status","priority","methoden","gv_status","gv_bufa","gemfa_direkte_bufa","wfs_quellenobjekte","sondergebietshinweis"]
        w=csv.DictWriter(f,fieldnames=cols,extrasaction="ignore",delimiter=";");w.writeheader()
        for r in rows:w.writerow(r)
    h.write_sums(out)
    print(json.dumps({**result,"rows":rows[:20]},ensure_ascii=False,indent=2));return result

def dvalid(g):return k.d.valid(g)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="command",required=True)
    r=sub.add_parser("rank");r.add_argument("--release",required=True,type=Path);r.add_argument("--config",required=True,type=Path);r.add_argument("--output",required=True,type=Path)
    args=p.parse_args(argv);rank_areas(args.release.resolve(),b.read_json(args.config),args.output)
if __name__=="__main__":main()
