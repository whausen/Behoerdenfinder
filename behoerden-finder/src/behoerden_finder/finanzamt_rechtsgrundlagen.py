"""Fortführung 1.1.4: belegte Gebiets-/Dienststellennachfolge und allgemeine Amtsbezirke."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
from urllib.parse import urlparse
import zipfile

import shapely as s
try:
    from . import finanzamt_harmonisierung as h
except ImportError:
    import finanzamt_harmonisierung as h

b, d, need = h.b, h.d, h.need
VERSION = "1.1.4"
LEGAL = "territorial_source_candidate"
HISTORIC = "historical_gv_legal_candidate"
NOTE = ("Interner Kandidat, keine amtliche Neuausgabe und keine Einzelfallfreigabe. "
        "1.1.4 ergänzt ausschließlich zuvor vollständig offene VG25-GemFA-Gemeinden. "
        "Statistische Nachfolgeregeln und publizierte allgemeine Amtsbezirke sind getrennt "
        "von amtlichen WFS-Geometrien und adressbasierten Teilgebieten. "
        "Adresswidersprüche bleiben dokumentiert. Alle vorhandenen BUFA-Flächen bleiben erhalten.")

class Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"): self.hidden += 1
        elif tag in ("p","li","br","div","section","h1","h2","h3","h4"): self.parts.append(" ")
    def handle_endtag(self, tag):
        if tag in ("script","style"): self.hidden = max(0,self.hidden-1)
        elif tag in ("p","li","div","section","h1","h2","h3","h4"): self.parts.append(" ")
    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)

def normalized(raw):
    raw=unicodedata.normalize("NFC",raw).casefold().replace("\u00ad","")
    raw=re.sub(r"[‐‑–—]","-",raw)
    return " ".join(raw.split())

def verify_text(source, path):
    if source["format"]=="pdf":
        need(path.read_bytes()[:5]==b"%PDF-","Kein PDF")
        raw=subprocess.check_output(["pdftotext","-layout",str(path),"-"],text=True,timeout=60)
    else:
        parser=Visible()
        parser.feed(path.read_text(encoding="utf-8",errors="replace"))
        raw="".join(parser.parts)
    raw=normalized(raw)
    need(all(re.search(p,raw) for p in source["checks"]),"Amtliche Fundstelle nicht mehr eindeutig im Dokument")
    return raw

def fetch(source_id, source, folder, replay=None):
    """Keep immutable original document, response headers, URL and hash; fail closed."""
    filename="nachweis-"+source_id+"."+source["format"]
    file=folder/filename
    headers=folder/("nachweis-"+source_id+".headers")
    try:
        if replay:
            old=Path(replay)/filename
            archived=b.read_json(Path(replay)/"rechtsquellen.json")[source_id]
            need(archived["status"]=="belegt" and archived["url"]==source["url"] and b.sha(old)==archived["sha256"],"Archivnachweis abweichend")
            shutil.copyfile(old,file)
            if archived.get("headers_sha256"):
                old_headers=Path(replay)/headers.name
                need(b.sha(old_headers)==archived["headers_sha256"],"HTTP-Header verändert")
                shutil.copyfile(old_headers,headers)
            effective=archived["effective_url"]
            retrieved=archived["retrieved_at"]
        else:
            effective=subprocess.check_output(["curl","--fail","--location","--proto","=https",
                "--proto-redir","=https","--retry","2","--connect-timeout","20","--max-time","120",
                "--silent","--show-error","--dump-header",str(headers),"--write-out","%{url_effective}",
                "--output",str(file),source["url"]],text=True).strip()
            retrieved=h.now()
        need(urlparse(effective).scheme=="https" and urlparse(effective).hostname==urlparse(source["url"]).hostname,
             "Unerwartete Weiterleitung: "+effective)
        verify_text(source,file)
        return {**source,"status":"belegt","datei":filename,"sha256":b.sha(file),
                "headers_sha256":b.sha(headers) if headers.is_file() else None,
                "effective_url":effective,"retrieved_at":retrieved}
    except (ValueError,OSError,subprocess.SubprocessError,KeyError) as e:
        # Keep failed documents as audit evidence, but they cannot authorize a fill.
        return {**source,"status":"nachweis_offen","fehler":str(e),
                "datei":filename if file.is_file() else None,
                "sha256":b.sha(file) if file.is_file() else None}

def successor_from_gv(gvm):
    """Read the exact new municipality directly from the checksum-verified GV100AD ZIP."""
    folder=Path(gvm["katalog"]).parent
    original=folder/"gv100ad.zip"
    sums=folder/"SHA256SUMS"
    expected=[line.split(maxsplit=1)[0] for line in sums.read_text().splitlines()
              if len(line.split(maxsplit=1))==2 and line.split(maxsplit=1)[1].lstrip("*").removeprefix("./")==original.name]
    need(len(expected)==1 and b.sha(original)==expected[0],"GV100AD-Original: Prüfsumme abweichend")
    with zipfile.ZipFile(original) as z:
        files=[n for n in z.namelist() if Path(n).name=="GV100AD_30112026.txt"]
        need(len(files)==1 and z.getinfo(files[0]).file_size<25_000_000,"GV100AD Original nicht eindeutig")
        lines=z.read(files[0]).decode("utf-8-sig").splitlines()
    keys={"03359041","03359004","03359018","03359030","03359035","03359040"}
    relevant=[x for x in lines if x[:2]=="60" and x[10:18] in keys]
    need(len(relevant)==1 and relevant[0][10:18]=="03359041","GV-Nachfolge nicht eindeutig")
    x=relevant[0]
    need(len(x)==220 and x[2:10]=="20261130" and x[22:72].strip().startswith("Nordkehdingen") and x[177:181]=="2343",
         "GV-Nachfolger: Name, Stichtag oder BUFA abweichend")
    return {"ags":"03359041","name":x[22:72].strip(),"ars":x[10:15]+x[18:22]+x[15:18],
            "bufa":x[177:181],"stichtag":"2026-11-30","quelle":str(original),
            "sha256":expected[0],"satzart":"60","feld":"178–181","checksum_path":str(sums),
            "checksum_sha256":b.sha(sums)}

def gate(rule, ags, p, g, muni, row, gv, rep, names, states, refs, evidence, successor, reference_date):
    """Every decision requires the exact reviewed input, not a fuzzy match."""
    mode=rule["mode"];code=rule["bufa"]
    if evidence.get("status")!="belegt":return "quellennachweis_offen"
    if rule["valid_from"] and rule["valid_from"]>reference_date:return "noch_nicht_wirksam"
    if p["gebiet_id"]!=rule["gebiet_id"] or p["name"]!=rule["name"] or p["bufa_nr"] or p["geometry_status"]!="unresolved":
        return "basisobjekt_abweichend"
    if not g.equals(muni) or abs(g.area-rule["area_m2"])>.1:return "keine_vollstaendig_offene_gemeinde"
    if row["gemfa_name"]!=rule["name"] or row["zuordnungsstatus"]==b.SPECIAL:
        return "gemfa_gemeinde_abweichend"
    if names.get(code)!=rule["office"] or ags[:2] not in states.get(code,set()):
        return "bufa_identitaet_oder_landesbezug_offen"
    direct=h.codes(row,"direkte_refs");plz=h.codes(row,"plz_refs")
    if direct!=set(rule["expected_direct"]) or plz!=set(rule["expected_plz"]) or gv!=rule["expected_gv"]:
        return "fachliche_evidenz_geaendert"
    if (rep.get("adress_sha256")!=rule["expected_address_sha"] or rep.get("eindeutige_bufa")!=rule["expected_observed"]
            or rep.get("deckung_prozent")!=rule["expected_coverage"] or rep.get("koordinaten_konflikte",0)):
        return "adresseevidenz_geaendert"
    if mode=="territorial":
        if direct!={code} or gv.get("gv_isys_bufa")!=code:return "amtlicher_amtsbezirk_nicht_eindeutig"
    elif mode=="office_successor":
        predecessor=rule["predecessor"]
        if (direct or plz or rep.get("eindeutige_bufa") or rep.get("stuetzpunkte")!=0
            or gv.get("gv_isys_bufa")!=predecessor or gv.get("gv_isys_finanzamt")!=[rule["predecessor_name"]]
            or names.get(predecessor)!=rule["predecessor_name"] or refs.get(predecessor)):
            return "historischer_bufa_nicht_eindeutig"
    elif mode=="municipal_successor":
        if direct or plz or rep.get("eindeutige_bufa") or gv.get("status")!="ags_nicht_in_vergleich" or not successor:
            return "historischer_ags_nicht_eindeutig"
        if successor["ags"]!=rule["successor_ags"] or successor["bufa"]!=code:
            return "gv_nachfolger_abweichend"
    else:return "unbekannte_regel"
    return "ergaenzung_kandidat"

def plan(cfg, oldopen, muni, rows, gv, reports, names, states, refs, evidence, successor):
    decisions={};additions=[];unresolved=[]
    lookup={p["ags"]:(p,g) for p,g in oldopen if p["gebiet_id"]==cfg["rules"].get(p["ags"],{}).get("gebiet_id")}
    need(len(lookup)==len(cfg["rules"]),"Erwartete offene Gebiete fehlen")
    for ags,rule in sorted(cfg["rules"].items()):
        p,g=lookup[ags]
        status=gate(rule,ags,p,g,muni[ags],rows[ags],gv[ags],reports[ags],names,states,refs,
                    evidence[rule["source"]],successor,cfg["reference_date"])
        decisions[ags]={"ags":ags,"regel":rule,"status":status,"flaeche_m2":g.area,
                        "gv_evidenz":gv[ags],"adressbericht":reports[ags],
                        "gv_nachfolger":successor if rule["mode"]=="municipal_successor" else None,
                        "adresswiderspruch":bool(set(reports[ags]["eindeutige_bufa"])-{rule["bufa"]}),
                        "plz_kandidaten_abweichend":sorted(set(rule["expected_plz"])-{rule["bufa"]}),
                        "quellenstatus":evidence[rule["source"]]["status"]}
    # A complete merger must be accepted/rejected as a single unit.
    group=[x for x in decisions.values() if x["regel"]["mode"]=="municipal_successor"]
    if any(x["status"]!="ergaenzung_kandidat" for x in group):
        for x in group:
            if x["status"]=="ergaenzung_kandidat":x["status"]="fusion_nicht_vollstaendig_belegt"
    for p,g in oldopen:
        a=p["ags"];decision=decisions.get(a)
        if not decision or p["gebiet_id"]!=decision["regel"]["gebiet_id"] or decision["status"]!="ergaenzung_kandidat":
            unresolved.append((p,g));continue
        rule=decision["regel"];method=LEGAL if rule["mode"]=="territorial" else HISTORIC
        additions.append(d.feature("v114:"+a+":"+rule["bufa"],rule["bufa"],rule["office"],
                         "allgemeiner_amtsbezirk_pruefbeduerftig" if method==LEGAL else "historischer_gv_kandidat_pruefbeduerftig",
                         method,a,1,"rechtsquelle:"+rule["source"],g))
    return additions,unresolved,decisions

def dissolve(oldfa, additions):
    oldmap={p["bufa_nr"]:(p,g) for p,g in oldfa};need(len(oldmap)==len(oldfa),"Doppelte Basis-BUFA")
    grouped=defaultdict(list)
    for p,g in additions:grouped[p["bufa_nr"]].append((p,g))
    # No unexpected new office for this reviewed set. Each new component is a
    # completely open municipality, thus contributes one distinct AGS.
    need(set(grouped)<=set(oldmap),"Ergänzung ohne bestehendes Finanzamtsgebiet")
    result=[]
    for code,(p,g) in sorted(oldmap.items()):
        extra=grouped.get(code,[])
        if not extra:result.append((p,g));continue
        need(len({x["ags"] for x,_ in extra})==len(extra),"Mehrfache neue AGS")
        geom=d.union([g]+[x for _,x in extra])
        need(d.valid(geom) and g.difference(geom).area<=.1 and abs(geom.area-g.area-sum(x.area for _,x in extra))<=.1,
             "Dissolve verliert Fläche oder überschneidet bestehende Fläche")
        attrs={**p,"gemeinden":p["gemeinden"]+len(extra),"geometry_status":"mixed",
               "zuordnungsstatus":"allgemeiner_gebietskandidat_mit_pruefbedarf",
               "source_id":"gemfa_vg25_adressen_wfs_gv_isys_rechtsquellen",
               "methoden":b.compact(sorted(set(json.loads(p["methoden"]))|{x["geometry_status"] for x,_ in extra})),
               "case_competence_verified":0,"finanzflaeche_ok":0}
        result.append((attrs,geom))
    return result

def build(args):
    old,out,cfgpath=[Path(x).resolve() for x in (args.previous,args.output,args.config)]
    cfg=b.read_json(cfgpath);ch=b.sha(cfgpath)
    need(cfg["schema_version"]==1 and cfg["version"]==VERSION and not out.exists(),"Konfiguration/Ausgabe ungültig")
    oldh=h.sums(old,set(cfg["previous_sha256"]))
    need(oldh==cfg["previous_sha256"],"1.1.3-Basis weicht vom geprüften Stand ab: neue Quellenprüfung nötig")
    om=b.read_json(old/"manifest.json");oq=b.read_json(old/"qualitaetsbericht.json")
    need(om["version"]==oq["version"]=="1.1.3" and oq["status"]=="validierter_kandidat" and
         oq["gebietskulisse_zur_vg25_referenz_validiert_mit_toleranz"] and om["builder_sha256"]==oldh["finanzamt_harmonisierung.py"],
         "Ungültige Basis")
    src=om["sources"];vg=Path(src["vg25_gemfa_release"]);gemfa=Path(src["gemfa"])
    vgh,vm,vq=b.verify_release(vg);gh=b.sha(gemfa)
    need(vgh==src["vg25_gemfa_sha256"]==cfg["vg25_gemfa_sha256"] and gh==src["gemfa_sha256"]==cfg["gemfa_sha256"]
         and vq["gv_isys_stand"]==cfg["reference_date"],"GemFA/VG25-Quellenstand abweichend")
    gvm=src["gv_isys_vergleich"]
    need(gvm["stichtag"]==cfg["reference_date"] and all(b.sha(Path(p))==x for p,x in gvm["sha256"].items()),"GV-Evidenz verändert")
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    data=b.catalog(gemfa);names,states=h.state_offices(data)
    original=backend.keyed(backend.gpkg_rows(vg/"VG25-GemFA.gpkg",b.MAIN,b.FIELDS),"AGS")
    rows=b.classify(original,data)
    muni={a:s.from_wkb(backend.wkb(original[a]["geometry_blob"])) for a in cfg["rules"]}
    del original
    gv,_,gvhash=d.gv_evidence(Path(gvm["bericht"]),Path(gvm["katalog"]),gh,vq["gv_isys_stand"],rows,names)
    need(gv==b.read_json(old/"gv-isys-vergleich.json"),"Archivierte GV-Evidenz abweichend")
    reports=b.read_json(old/"detailpruefung.json")
    refs=defaultdict(set)
    for a,r in rows.items():
        for code in h.codes(r,"direkte_refs"):refs[code].add(a)
    srcfile=old/"Finanzamtsgebiete-DE.gpkg"
    oldfa=h.read_features(srcfile,"finanzamtsgebiete",backend)
    oldopen=h.read_features(srcfile,"ungeklaerte_gebiete",backend)
    combined=h.read_features(srcfile,"gebietskulisse",backend)
    with closing(b.ro(srcfile)) as conn:
        need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"Basis-GPKG beschädigt")
        for table,data0 in (("detailpruefung",reports),("gv_isys_vergleich",gv)):
            need({a:json.loads(r) for a,r in conn.execute("SELECT ags,bericht FROM "+table)}==data0,"Basis "+table+" abweichend")
    ids={p["gebiet_id"]:(p,g) for p,g in combined}
    for p,g in oldfa+oldopen:
        need(p["gebiet_id"] in ids and p==ids[p["gebiet_id"]][0] and g.equals(ids[p["gebiet_id"]][1]),"Basis Layer inkonsistent")
    used={p["gebiet_id"] for p,g in oldfa+oldopen}
    fixed=[(p,g) for p,g in combined if p["gebiet_id"] not in used]
    need(all(not p["bufa_nr"] for p,g in fixed),"Unbekannte Basisobjekte")
    total=oq["flaeche_epsg25832_m2"]
    h.check_coverage(combined,total)
    need(abs(sum(g.area for _,g in oldopen)-oq["offene_flaeche_m2"])<=.1,"Offene Basisflächenbilanz")
    print("Validierte Basis:",len(oldfa),"BUFA;",len(oldopen),"offene Flächen",flush=True)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa114-",dir=out.parent) as tmp:
        temp=Path(tmp);folder=temp/"candidate";folder.mkdir()
        evidence={}
        for key,source in sorted(cfg["sources"].items()):
            evidence[key]=fetch(key,source,folder,args.evidence_dir)
            print("RECHTSQUELLE:",key,evidence[key]["status"],flush=True)
        try:successor=successor_from_gv(gvm)
        except (ValueError,OSError,zipfile.BadZipFile) as e:
            successor=None
            print("GV-Nachfolger offen:",str(e),flush=True)
        additions,unresolved,decisions=plan(cfg,oldopen,muni,rows,gv,reports,names,states,refs,evidence,successor)
        need(additions,"Keine Ergänzung mit vollständig belegter Quelle; kein neues Release")
        for a,x in sorted(decisions.items()):print(a,x["status"],round(x["flaeche_m2"]/1e6,3),flush=True)
        # Additional spatial guarantee: no old assigned area can be overwritten, even if a rule is wrong.
        allold=s.STRtree([g for _,g in oldfa])
        for p,g in additions:
            need(all(g.intersection(oldfa[i][1]).area<=.1 for i in allold.query(g,predicate="intersects")),"Bestehende BUFA-Fläche betroffen")
        dissolved=dissolve(oldfa,additions);current=dissolved+unresolved+fixed
        delta=h.check_coverage(current,total)
        regression=h.compare_reference(oldfa,dissolved,oldopen,unresolved)
        added_legal=sum(g.area for p,g in additions if p["geometry_status"]==LEGAL)
        added_historic=sum(g.area for p,g in additions if p["geometry_status"]==HISTORIC)
        added=added_legal+added_historic
        assigned=sum(g.area for _,g in dissolved)
        need(abs(assigned-oq["zugeordnet_epsg25832_m2"]-added)<=.1 and
             abs(regression["reduzierung_offene_flaeche_m2"]-added)<=.1,"Ergänzungsbilanz abweichend")
        dst=folder/"Finanzamtsgebiete-DE.gpkg";shutil.copyfile(srcfile,dst)
        for layer,feats in (("gebietskulisse",current),("finanzamtsgebiete",dissolved),("ungeklaerte_gebiete",unresolved),
                            ("rechtsgrundlage_ergaenzte_gebiete",additions)):
            d.export(dst,temp,layer,feats,backend)
        conflicts=[(p,g) for p,g in additions if decisions[p["ags"]]["adresswiderspruch"] or decisions[p["ags"]]["plz_kandidaten_abweichend"]]
        d.export(dst,temp,"rechtsgrundlage_adresspruefung",conflicts,backend)
        priorgv=oq["gv_isys_kandidaten_flaeche_m2"]; restored=oq["basis_erhalten_adresskonflikt_flaeche_m2"]
        counts={**oq["layer_counts"],"gebietskulisse":len(current),"finanzamtsgebiete":len(dissolved),
                "ungeklaerte_gebiete":len(unresolved),"rechtsgrundlage_ergaenzte_gebiete":len(additions),
                "rechtsgrundlage_adresspruefung":len(conflicts),"rechtsgrundlagenabgleich":len(decisions)}
        q={**oq,"version":VERSION,"status":"validierter_kandidat","freigabe":False,"fachliche_finanzamtsfreigabe":False,
           "eindeutige_bufa":len(dissolved),"vereinigungen_geprueft":len(dissolved),"layer_counts":counts,
           "zugeordnet_epsg25832_m2":assigned,"flaechenabdeckung_prozent":100*assigned/total,
           "offene_teilflaechen":len(unresolved),"offene_flaeche_m2":sum(g.area for _,g in unresolved),
           "basis_offene_teilflaechen":len(oldopen),"basis_offene_flaeche_m2":oq["offene_flaeche_m2"],
           "basis_flaechenabdeckung_prozent":oq["flaechenabdeckung_prozent"],
           "rechtsgrundlagen_ergaenzungen":len(additions),"rechtsgrundlagen_flaeche_m2":added_legal,
           "historische_gv_kandidaten_flaeche_m2":added_historic,"rechtsgrundlagen_adresspruefung":len(conflicts),
           "rechtsgrundlagen_status":dict(Counter(x["status"] for x in decisions.values())),
           "flaechenabdeckung_ohne_gv_isys_prozent":100*(assigned-priorgv-added_historic)/total,
           "flaechenabdeckung_ohne_gv_und_wiederhergestellte_basis_prozent":100*(assigned-priorgv-added_historic-restored)/total,
           "ohne_wiederhergestellte_basis_flaechenabdeckung_prozent":100*(assigned-restored)/total,
           "flaechenabdeckung_ohne_neue_rechtskandidaten_prozent":100*(assigned-added)/total,
           "gv_isys_vergleich_offene_gemeinden":dict(Counter(gv[k]["status"] for k in {p["ags"] for p,g in unresolved})),
           "vergleich_v113":regression,"basiszuordnungen_unveraendert_erhalten":True,"partition_flaechendifferenz_m2":delta,
           "methodik":"1.1.3 erhalten; vollständig offene Gemeinden: publizierter Amtsbezirk bzw. belegte Nachfolge/GV-ISys",
           "quellenabgleich_layer":"Archiv 1.1.3; neue Entscheidungen rechtsgrundlagenabgleich"}
        m={**om,"version":VERSION,"schema_version":5,"created_at":h.now(),"disclaimer":NOTE,
           "builder_sha256":b.sha(Path(__file__)),"sources":{**src,"previous_v113":str(old),
              "previous_v113_sha256":oldh,"rechtsgrundlagen_config_sha256":ch,"rechtsquellen":evidence,"gv_nachfolger":successor},
           "method_config":{**om["method_config"],"legal_policy":"whole unresolved AGS only, exact reviewed source fingerprints; historical office/successor candidates provisional; no address conflict erased"}}
        with closing(sqlite3.connect(dst)) as conn:
            conn.execute("CREATE TABLE rechtsgrundlagenabgleich (id INTEGER PRIMARY KEY, ags TEXT UNIQUE NOT NULL, bericht TEXT NOT NULL)")
            conn.executemany("INSERT INTO rechtsgrundlagenabgleich(ags,bericht) VALUES (?,?)",[(a,b.compact(x)) for a,x in sorted(decisions.items())])
            conn.execute("INSERT INTO gpkg_contents(table_name,data_type,identifier,description) VALUES (?,?,?,?)",
                ("rechtsgrundlagenabgleich","attributes","rechtsgrundlagenabgleich","Quellen, Nachfolge und unveränderte Adressevidenz je geprüfter AGS"))
            for table,desc in (("rechtsgrundlage_ergaenzte_gebiete","Abgeleitete Kandidaten aus GV/Amtsbezirksnachweisen, nicht amtliche Fachbezirksgeometrien"),
                               ("rechtsgrundlage_adresspruefung","Ergänzte Kandidaten mit abweichenden PLZ-/Adressbefunden"),
                               ("quellenabgleich","Archiv 1.1.3; neue Entscheidungen in rechtsgrundlagenabgleich")):
                conn.execute("UPDATE gpkg_contents SET description=? WHERE table_name=?",(desc,table))
            for k,v in {"manifest":m,"qualitaetsbericht":q,"hinweis":NOTE}.items():
                need(conn.execute("UPDATE datenstand SET wert=? WHERE schluessel=?",(b.compact(v),k)).rowcount==1,"Datenstand fehlt: "+k)
            conn.commit()
            need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not conn.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Integrität")
            need({k:json.loads(v) for k,v in conn.execute("SELECT ags,bericht FROM rechtsgrundlagenabgleich")}==decisions,"Entscheidungstabelle abweichend")
        for name in sorted(oldh.keys()-{"Finanzamtsgebiete-DE.gpkg","manifest.json","qualitaetsbericht.json","offene_zuordnungen.json"}):
            shutil.copy2(old/name,folder/name)
        for name,content in (("manifest.json",m),("qualitaetsbericht.json",q),("rechtsgrundlagenabgleich.json",decisions),
                             ("rechtsquellen.json",evidence),("vergleich-v113.json",regression),
                             ("offene_zuordnungen.json",[p for p,g in unresolved])):
            b.write_json(folder/name,content)
        shutil.copy2(cfgpath,folder/"finanzamt_rechtsgrundlagen.json")
        shutil.copy2(Path(__file__),folder/Path(__file__).name)
        need(h.sums(old,set(oldh))==oldh and b.verify_release(vg)[0]==vgh and b.sha(gemfa)==gh and b.sha(cfgpath)==ch
             and all(b.sha(Path(p))==x for p,x in gvhash.items()),"Eingaben während Lauf verändert")
        if successor:need(b.sha(Path(successor["quelle"]))==successor["sha256"] and b.sha(Path(successor["checksum_path"]))==successor["checksum_sha256"],"GV-Original verändert")
        h.write_sums(folder);h.sums(folder,{p.name for p in folder.iterdir() if p.name!="SHA256SUMS"})
        need(not out.exists(),"Ausgabe existiert inzwischen");folder.rename(out)
    print(json.dumps(q,ensure_ascii=False,indent=2),flush=True)
    print("DATEI:",out/"Finanzamtsgebiete-DE.gpkg",flush=True)
    return q

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--version",action="version",version=VERSION)
    sub=p.add_subparsers(dest="command",required=True);run=sub.add_parser("build")
    for k in ("previous","output","config"):run.add_argument("--"+k,required=True,type=Path)
    run.add_argument("--evidence-dir",type=Path,help="Vorheriges Nachweisarchiv statt erneutem HTTP-Abruf")
    build(p.parse_args(argv))
if __name__=="__main__":main()
