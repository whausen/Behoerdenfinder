"""1.2.0: Rechtsquelleninventar, deterministische Ortsteilrekonstruktion, Prüfkandidat."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

VERSION = "1.2.0"
STATUS = "rechtsstand_ungeklaert"
TOL = 0.1


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def norm(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def config_check(c):
    need(c["version"] == VERSION and c["schema_version"] == 1
         and c["basis_version"] == "1.1.9" and c["automatic_assignment"] is False,
         "Version/Freigabesicherung")
    need(set(c["states"]) == {f"{i:02}" for i in range(1,17)} and set(c["state_review"])==set(c["states"].values()), "Landesregister")
    need(len(c["bzst_cities"]) == 23 and all(re.fullmatch(r"[0-9]{8}", a) for a in c["bzst_cities"]), "BZSt-Register")
    for a, city in c["cities"].items():
        need(a in c["bzst_cities"] and city["law"]["current_status"] == "ursprungsfassung_aktuelle_gueltigkeit_offen",
             "Rechtsstand muss bis zur fachlichen Prüfung offen bleiben")
        need(city["law"]["mode"] == "ortsteil", "Nicht unterstütztes Rechtsmodell")
        source_lookup(city)
        need(set(city["district_ids"])=={n for v in city["office_districts"].values() for n in v}
             and len(set(city["district_ids"].values()))==len(city["district_ids"]),"Kommunale Ortsteilnummern")


def source_lookup(city):
    names = {}
    for office, districts in city["office_districts"].items():
        need(districts, "Leerer Amtsbezirk")
        for name in districts:
            n = norm(name)
            need(n not in names, "Doppelter Rechts-Ortsteil: " + name)
            names[n] = (name, office)
    for alias, official in city.get("district_aliases", {}).items():
        n = norm(alias)
        need(n not in names and norm(official) in names, "Unzulässiger Namensalias")
        names[n] = names[norm(official)]
    return names


def verify_law(text, city):
    """Check both complete annex rows, not a global string search."""
    need("Finanzamtszuständigkeitsverordnung" in text and "25. April 2019" in text,
         "FAZustVO M-V nicht erkannt")
    starts = list(re.finditer(r"(?m)^\s*(5\s+Ribnitz-Damgarten|6\s+Rostock|7\s+Schwerin)\b", text))
    need(len(starts) == 3 and [x.group(1).split()[0] for x in starts] == ["5","6","7"],
         "Anlage Nr. 5/6/7 nicht eindeutig")
    result = {}
    for i, office in enumerate(("Ribnitz-Damgarten", "Rostock")):
        segment = text[starts[i].end():starts[i+1].start()]
        names = [" ".join(x.split()) for x in re.findall(r"des\s+Ortsteils\s+([^,]+),", segment)]
        expected = city["office_districts"][office]
        need(len(names) == len(expected) and set(names) == set(expected),
             "Rechtstext abweichend: " + office + ": " + repr(names))
        result[office] = names
    return result


def catalogue_proof(html, city):
    from . import govdata_catalogue as gc
    proofs = []
    for model in gc.models(html):
        for ds in gc.dictionaries(model):
            if ds.get("type") != "DATASET" or ds.get("title") != "Ortsteile":
                continue
            resources = ds.get("resources")
            if not isinstance(resources, list):
                continue
            hits = [r for r in resources if isinstance(r,dict) and r.get("id") == city["resource_id"]]
            if not hits:
                continue
            need(len(hits) == 1 and "rostock" in json.dumps(ds,ensure_ascii=False).casefold(), "Katalogidentität")
            r = hits[0]
            need(str(r.get("formatShort","")).casefold() == "geojson", "Ressourcenformat geändert")
            u = urlsplit(r["url"])
            need(u.scheme == "https" and u.hostname in city["allowed_resource_hosts"] and
                 u.username is None and u.password is None and u.port in (None,443) and
                 "ortsteile" in u.path.casefold() and not u.fragment, "Ressourcen-URL nicht verifiziert")
            lic = r.get("license", {})
            ids = {"cc-zero","http://dcat-ap.de/def/licenses/cc-zero",
                   "https://dcat-ap.de/def/licenses/cc-zero",
                   "http://creativecommons.org/publicdomain/zero/1.0/",
                   "https://creativecommons.org/publicdomain/zero/1.0/"}
            need(lic.get("id") in ids and lic.get("open") is True
                 and lic.get("active") is True, "CC0 der GEOJSON-Ressource nicht bestätigt: " + repr(lic))
            proofs.append({"dataset_id":ds["id"],"dataset_title":ds["title"],"resource_id":r["id"],
                           "url":r["url"],"license":lic,"modified":r.get("modified"),
                           "dataset_modified":ds.get("modified")})
    need(proofs and all(x==proofs[0] for x in proofs), "GovData-Ressource fehlt oder mehrdeutig")
    return proofs[0]


def district_field(raw, city):
    """Discover only a field that is bijective to the entire legal name set."""
    need(raw.get("type") == "FeatureCollection", "Keine GeoJSON FeatureCollection")
    rows = raw["features"]
    expected = {x for v in city["office_districts"].values() for x in v}
    need(len(rows) == len(expected) and all(f["type"]=="Feature" and isinstance(f["properties"],dict)
         and f["geometry"]["type"] in ("Polygon","MultiPolygon") for f in rows), "Ortsteilanzahl/Geometrie")
    lookup = source_lookup(city)
    fields = set.intersection(*(set(f["properties"]) for f in rows))
    matches = []
    for field in sorted(fields):
        values = [f["properties"][field] for f in rows]
        if all(isinstance(v,str) and norm(v) in lookup for v in values):
            canonical = [lookup[norm(v)][0] for v in values]
            if len(set(canonical)) == len(expected) and set(canonical)==expected:
                matches.append((field,canonical))
    need(matches and all(x[1]==matches[0][1] for x in matches), "Kein eindeutiges Ortsteil-Namensfeld: "+repr(sorted(fields)))
    return matches[0][0]


def office_codes(data, ags, city):
    municipalities, offices, direct, *_ = data
    need(ags in municipalities, "AGS fehlt in GemFA: "+ags)
    result = {}
    for name in city["office_districts"]:
        hits = [(fid,o) for fid,o in offices.items()
                if norm(o.get("Name") or "")==norm(name) and re.fullmatch(r"40[0-9]{2}",o.get("BuFaNr") or "")]
        need(len(hits)==1, "Dienststelle nicht eindeutig: "+name)
        fid,o = hits[0]
        code=o["BuFaNr"]
        need(sum(x.get("BuFaNr")==code for x in offices.values())==1, "BUFA mehrfach: "+code)
        result[name]={"bufa":code,"ref":fid,"name":o["Name"],"direkte_gemfa_referenz":fid in direct.get(ags,set())}
    need(len({x["bufa"] for x in result.values()})==len(result),"BUFA nicht eindeutig")
    return result


def city_registry(cfg,data,open_area):
    municipalities,offices,direct,zip_offices,zip_municipalities,_=data
    city_rows=[]
    for ags,name in sorted(cfg["bzst_cities"].items()):
        need(ags in municipalities,"BZSt-Gemeinde fehlt im GemFA-Katalog: "+ags)
        refs=direct.get(ags,set())
        city_rows.append({"ags":ags,"name":name,"land":cfg["states"][ags[:2]],
          "status":"rechtsmodell_kandidat" if ags in cfg["cities"] else
          "rechtsmodell_vorhanden" if ags in cfg["existing_legal_geometry"] else
          "amtliche_teilintegration" if ags=="02000000" else
          cfg["city_research"].get(ags,{}).get("status","quellenpruefung_offen"),
          "quellenrecherche":cfg["city_research"].get(ags,{"modell":"offen","status":"quellenpruefung_offen"}),
          "gemfa_direkt_refs":sorted(refs),"gemfa_direkt_bufa":sorted({offices[f]["BuFaNr"] for f in refs if offices[f].get("BuFaNr")}),
          "offene_flaeche_m2":open_area.get(ags,0.)})
    # GemFA PLZ associations are incomplete; shared PLZ alone are never evidence.
    exclusive=defaultdict(set)
    for plz,aa in zip_municipalities.items():
        if len(aa)==1:exclusive[next(iter(aa))].update(zip_offices.get(plz,set()))
    extra=[]
    for a,m in sorted(municipalities.items()):
        r=direct.get(a,set())
        postal=exclusive.get(a,set())
        if a not in cfg["bzst_cities"] and (len(r)>1 or len(r|postal)>1):
            extra.append({"ags":a,"name":m.get("Name"),"land":cfg["states"][a[:2]],
                          "refs":sorted(r),"exklusive_plz_refs":sorted(postal),"offene_flaeche_m2":open_area.get(a,0.),
                          "status":"mehrere_referenzen_nur_pruefbedarf"})
    return sorted(city_rows,key=lambda r:(-r["offene_flaeche_m2"],r["ags"])),extra


def verify_bzst(html,cfg):
    # The published list is one paragraph; comparison confined to that sentence.
    from html import unescape
    plain = " ".join(unescape(re.sub(r"<[^>]*>"," ",html)).split())
    m = re.search(r"Für die Gemeinden (.*?) wurden seitens der Landesfinanzverwaltungen",plain)
    need(m is not None, "BZSt-Liste nicht erkannt")
    names = [x.strip() for x in re.split(r",|\s+und\s+",m.group(1))]
    need(len(names)==23 and set(names)==set(cfg["bzst_cities"].values()), "BZSt-Liste geändert: "+repr(names))
    return names


def acquire(folder, cfg, city):
    from . import finanzamt_kommunal as k
    b,h=k.b,k.h
    folder.parent.mkdir(parents=True,exist_ok=True)
    need(not folder.exists(),"Snapshot existiert")
    with tempfile.TemporaryDirectory(prefix=".rechtsmodell-",dir=folder.parent) as tmp:
        dst=Path(tmp)/"source";dst.mkdir()
        requests={}
        def get(name,url):
            return k.download(dst,name,url,requests)
        try:
            bzst=get("bzst.html",cfg["bzst_url"])
            city_list=verify_bzst(bzst.read_text(encoding="utf-8-sig"),cfg)
            law=get("fazustvo-mv-2019.pdf",city["law"]["url"])
            subprocess.run(["pdftotext","-layout",str(law),str(dst/"fazustvo-mv-2019.txt")],check=True)
            legal=verify_law((dst/"fazustvo-mv-2019.txt").read_text(),city)
            statute=get("hauptsatzung.pdf",city["municipal_statute"]["url"])
            subprocess.run(["pdftotext","-layout",str(statute),str(dst/"hauptsatzung.txt")],check=True)
            statute_text=(dst/"hauptsatzung.txt").read_text()
            # The map may be an image; archive it regardless, and do not claim OCR verification.
            statute_text_matches=all(norm(a) in norm(statute_text) for a in
                ("Brinckmansdorf","Seebad Diedrichshagen","Seebad Markgrafenheide","Seebad Hohe Düne"))
            cat=get("catalogue.html",city["catalogue"])
            proof=catalogue_proof(cat.read_text(encoding="utf-8-sig"),city)
            raw=get("ortsteile.geojson",proof["url"])
            field=district_field(b.read_json(raw),city)
            # Second download verifies the exact source payload; no unstable mixed snapshots.
            again=get("ortsteile-after.geojson",proof["url"])
            need(b.sha(raw)==b.sha(again),"Ortsteile änderten sich während Abruf")
            cat2=get("catalogue-after.html",city["catalogue"])
            need(catalogue_proof(cat2.read_text(encoding="utf-8-sig"),city)==proof,"Katalog geändert")
            comparison=acquire_wfs(dst,city,requests)
            b.write_json(dst/"manifest.json",{"version":VERSION,"requests":requests,"bzst_cities":city_list,
                "legal_rows":legal,"law":city["law"],"municipal_statute":city["municipal_statute"],
                "statute_aliases_text_verified":statute_text_matches,"catalogue":proof,"name_field":field,"wfs":comparison})
            h.write_sums(dst); k.checksum_dir(dst)
            dst.rename(folder)
        except Exception as exc:
            # Failed source attempts are inspectable, but never valid snapshots.
            b.write_json(dst/"fehler.json",{"status":"quellenpruefung_fehlgeschlagen","error":str(exc),"requests":requests})
            h.write_sums(dst)
            failed=folder.with_name(folder.name+"-failed")
            need(not failed.exists(),"Fehlerarchiv existiert")
            dst.rename(failed)
            print("QUELLENFEHLER-ARCHIV:",failed,flush=True)
            raise



def acquire_wfs(folder,city,requests):
    """Archive WFS capabilities and bounded full datasets; never require/assume a layer name."""
    from . import finanzamt_kommunal as k
    settings=city["comparison_wfs"]
    get=lambda name,url:k.download(folder,name,url,requests)
    info={"status":"historischer_vergleich_nicht_ausgewertet","settings":settings,"layers":[]}
    try:
        meta=get("wfs-metadata.html",settings["metadata_url"])
        # The dataset catalogue confirms the license; a changed page blocks evaluation.
        plain=meta.read_text(encoding="utf-8-sig")
        need(settings["metadata_id"] in plain and ("zero-2-0" in plain or "Zero" in plain),"WFS-Lizenz/Identität offen")
        url=settings["url"]
        caps=ET.parse(get("wfs-capabilities.xml",k.query(url,service="WFS",version="2.0.0",request="GetCapabilities"))).getroot()
        types=[e.findtext("{*}Name") for e in caps.findall(".//{*}FeatureTypeList/{*}FeatureType")]
        need(0<len(types)<=8 and len(set(types))==len(types) and all(t and re.fullmatch(r"[\w:.-]+",t) for t in types),"WFS-Typen")
        for i,t in enumerate(types):
            common={"service":"WFS","version":"2.0.0","typeNames":t}
            schema=get(f"wfs-{i}.xsd",k.query(url,request="DescribeFeatureType",**common))
            # Only polygon types; schemas with no named surface require manual review.
            if not re.search(r"(?:MultiSurface|MultiPolygon|Polygon|Surface)PropertyType",schema.read_text()):
                continue
            endpoint=k.query(url,request="GetFeature",resultType="hits",**common)
            count=k.read_wfs_hits(get(f"wfs-{i}-hits.xml",endpoint))
            need(0<count<=1000,"WFS unplausible Objektanzahl")
            raw=get(f"wfs-{i}.gml",k.query(url,request="GetFeature",count=count,**common))
            root=ET.parse(raw).getroot()
            need(root.tag=="{http://www.opengis.net/wfs/2.0}FeatureCollection" and
                 int(root.get("numberReturned","-1"))==count and
                 k.read_wfs_hits(get(f"wfs-{i}-hits-after.xml",endpoint))==count,"WFS unvollständig")
            info["layers"].append({"type":t,"file":raw.name,"count":count})
        need(info["layers"],"Keine polygonale WFS-Schicht erkannt")
        info["status"]="historische_wfs_polygone_archiviert"
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, ET.ParseError) as e:
        info["status"]="wfs_pruefung_offen";info["error"]=str(e)
    return info


def read_districts(snapshot, city, codes, working, backend):
    import shapely as s
    from . import finanzamt_kommunal as k
    b,d=k.b,k.d
    m=b.read_json(snapshot/"manifest.json")
    raw=b.read_json(snapshot/"ortsteile.geojson")
    field=district_field(raw,city)
    need(field==m["name_field"],"Namensfeld geändert")
    need(catalogue_proof((snapshot/"catalogue.html").read_text(encoding="utf-8-sig"),city)==m["catalogue"],"Quellenmetadaten geändert")
    verify_law((snapshot/"fazustvo-mv-2019.txt").read_text(),city)
    local=working/"ortsteile.gpkg"
    subprocess.run(["ogr2ogr","-f","GPKG",str(local),str(snapshot/"ortsteile.geojson"),
                    "-nln","ortsteile","-t_srs","EPSG:25832","-nlt","MULTIPOLYGON"],check=True)
    lookup=source_lookup(city);districts={}
    with closing(b.ro(local)) as db:
        need(db.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name='ortsteile'").fetchall()==[(25832,)],"CRS")
    for r in backend.gpkg_rows(local,"ortsteile",[field]):
        name,office=lookup[norm(r[field])]
        geom=s.from_wkb(backend.wkb(r["geometry_blob"]))
        need(d.valid(geom) and name not in districts,"Ortsteil ungültig/doppelt")
        districts[name]=(name,codes[office]["bufa"],"Ortsteil",city["district_ids"][name],geom)
    need(len(districts)==sum(map(len,city["office_districts"].values())),"Ortsteilmenge")
    return districts


def geometry_plan(boundary,districts,base):
    """Partition inside VG25; retain genuine missing geometry, never fill by nearest district."""
    from . import finanzamt_detail as d
    all_shapes=[x[-1] for x in districts.values()]
    union=d.union(all_shapes)
    need(d.valid(union) and max(0.,sum(g.area for g in all_shapes)-union.area)<=TOL,"Ortsteilüberlappung")
    clipped={}
    groups=defaultdict(list)
    for name,(_,code,_,_,g) in districts.items():
        p=d.polygon(g.intersection(boundary))
        need(d.valid(p),"Ortsteil ohne gültigen Schnitt: "+name)
        clipped[name]=(code,p);groups[code].append(p)
    legal={code:d.union(g) for code,g in groups.items()}
    coverage=d.union(list(legal.values()))
    residual=d.polygon(boundary.difference(coverage))
    parts={**legal}
    if not residual.is_empty:parts["offen"]=residual
    checks=d.partition_check(boundary,parts)
    changes=[]
    for p,g in base:
        if not g.intersects(boundary):continue
        for code,geo in legal.items():
            overlap=d.polygon(g.intersection(geo))
            if overlap.is_empty or overlap.area==0:continue
            need(d.valid(overlap),"Änderungsfläche ungültig")
            old=p.get("bufa_nr")
            changes.append(({"id":p["gebiet_id"]+":"+code,"alt_bufa":old or "",
                "neu_bufa":code,"status":"gleich" if old==code else "bisher_offen" if not old else "abweichung",
                "flaeche_m2":overlap.area},overlap))
    need(abs(sum(g.area for _,g in changes)-coverage.area)<=TOL,"Basis-Schnittflächenbilanz")
    return clipped,legal,residual,changes,{"partition":checks,"stadtflaeche_m2":boundary.area,
           "nicht_durch_ortsteile_abgedeckt_m2":residual.area,"ausserhalb_vg25_m2":union.difference(boundary).area,
           "rechtskandidat_abdeckung_prozent":100*coverage.area/boundary.area}


def candidate_map(base, open_ids, legal, ags, codes):
    """Nationwide alternative: only intersect genuinely open features.
    Already assigned/fixed areas are identical; contradictions are diagnostics only.
    """
    from . import finanzamt_detail as d
    names={v["bufa"]:v["name"] for v in codes.values()}
    output=[];gain=0.; changed=0
    legal_union=d.union(list(legal.values()))
    def attrs(p,g,id_,code,status,name):
        return {"id":id_,"basis_id":p["gebiet_id"],"ags":p.get("ags") or "",
                "bufa":code or "","name":name or "","status":status,
                "rechtsstand":STATUS if status=="rechtskandidat" else "basis_unveraendert",
                "flaeche_m2":g.area}
    for p,g in base:
        bid=p["gebiet_id"]
        if bid not in open_ids or not g.intersects(legal_union):
            output.append((attrs(p,g,"basis:"+bid,p.get("bufa_nr"),"basis",p.get("name")),g))
            continue
        need(not p.get("bufa_nr"),"Offene Fläche mit BUFA")
        parts={}
        for code,geom in legal.items():
            cut=d.polygon(g.intersection(geom))
            if not cut.is_empty and cut.area>0:parts[code]=cut
        if not parts:
            output.append((attrs(p,g,"basis:"+bid,None,"basis",p.get("name")),g));continue
        remainder=d.polygon(g.difference(d.union(list(parts.values()))))
        partition=dict(parts)
        if not remainder.is_empty:partition["offen"]=remainder
        d.partition_check(g,partition)
        changed+=1
        for code,cut in sorted(parts.items()):
            need(code in names,"Kandidaten-BUFA unbekannt")
            output.append((attrs(p,cut,"rechts:"+bid+":"+code,code,"rechtskandidat",names[code]),cut))
            gain+=cut.area
        if not remainder.is_empty:
            output.append((attrs(p,remainder,"rest:"+bid,None,"offen",p.get("name")),remainder))
    need(len({p["id"] for p,g in output})==len(output),"Karten-ID doppelt")
    need(abs(sum(g.area for _,g in output)-sum(g.area for _,g in base))<=TOL,"Bundesweite Kandidatenbilanz")
    return output,{"hypothetischer_gewinn_m2":gain,"betroffene_offene_objekte":changed,
                   "zugeordnete_basisobjekte_unveraendert":True,"kein_neuer_flaechenverlust":True}


def wfs_compare(snapshot,city,working,backend,legal,codes,boundary):
    import shapely as s
    from . import finanzamt_kommunal as k
    b,d=k.b,k.d
    info=b.read_json(snapshot/"manifest.json")["wfs"]
    results=[]; features=[]
    if info["status"]!="historische_wfs_polygone_archiviert":
        return info,features
    for i,layer in enumerate(info["layers"]):
        try:
            path=working/f"wfs-{i}.gpkg"
            subprocess.run(["ogr2ogr","-f","GPKG",str(path),str(snapshot/layer["file"]),
                            "-nln","fa","-t_srs","EPSG:25832","-nlt","MULTIPOLYGON"],check=True)
            with closing(b.ro(path)) as db:
                fields=[r[1] for r in db.execute("PRAGMA table_info(fa)") if r[1] not in ("fid","geom")]
                need(db.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name='fa'").fetchall()==[(25832,)],"WFS CRS")
            rows=backend.gpkg_rows(path,"fa",fields)
            need(len(rows)==layer["count"],"WFS GPKG Objektanzahl")
            groups=defaultdict(list)
            for r in rows:
                identified={o["bufa"] for name,o in codes.items()
                            if any(isinstance(v,str) and norm(v) in {norm(name),norm("Finanzamt "+name),o["bufa"]} for v in r.values())}
                need(len(identified)<=1,"WFS Dienststelle mehrdeutig")
                if not identified:continue
                g=s.from_wkb(backend.wkb(r["geometry_blob"]))
                need(d.valid(g),"WFS Geometrie ungültig")
                groups[next(iter(identified))].append(g)
            need(set(groups)==set(legal),"WFS Dienststellen nicht eindeutig erkannt")
            current=[]; local_features=[]
            for code,parts in sorted(groups.items()):
                g=d.polygon(d.union(parts).intersection(boundary))
                need(d.valid(g),"WFS ohne Stadtschnitt")
                diff=g.symmetric_difference(legal[code]).area
                current.append({"id":f"{i}:{code}","bufa":code,"status":"historischer_wfs_2022",
                                "flaeche_m2":g.area,"diff_rechtskandidat_m2":diff})
                local_features.append((current[-1],g))
            features.extend(local_features)
            results.append({"type":layer["type"],"status":"verglichen","offices":current})
        except (ValueError,KeyError,OSError,subprocess.SubprocessError,sqlite3.Error) as e:
            results.append({"type":layer["type"],"status":"schema_oder_identitaet_offen","error":str(e)})
    return {**info,"vergleich":results},features


def build(args):
    import shapely as s
    from . import finanzamt_kommunal as k, finanzamt_kommunal_nrw as n
    from . import finanzamt_inferenz as inf, gemfa_adresse
    from behoerden_resolver.db import connect
    b,h,d=k.b,k.h,k.d
    old,out,cf,archive=[Path(x).resolve() for x in (args.previous,args.output,args.config,args.archive)]
    cfg=b.read_json(cf);config_check(cfg);need(not out.exists(),"Ausgabe existiert")
    oldh=k.checksum_dir(old);m=b.read_json(old/"manifest.json");q=b.read_json(old/"qualitaetsbericht.json")
    need(m["version"]==q["version"]=="1.1.9" and q["basislayer_unveraendert"] and q["freigabe"] is False,"Basis 1.1.9")
    baseline=Path(m["basis_116"]);bh=k.checksum_dir(baseline)
    need(bh==m["basis_116_sha256"],"Basis 1.1.6 verändert")
    bm=b.read_json(baseline/"manifest.json");bq=b.read_json(baseline/"qualitaetsbericht.json")
    sources=bm["sources"];gemfa=Path(sources["gemfa"]);vg=Path(m["vg25"])
    vh,_,vq=b.verify_release(vg)
    need(vh==m["vg25_sha256"]==sources["vg25_gemfa_sha256"] and b.sha(gemfa)==sources["gemfa_sha256"],"Quellstand geändert")
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    src=old/"Finanzamtsgebiete-DE.gpkg"; before=inf.layer_digests(src)
    need(all(before.get(name)==v for name,v in inf.layer_digests(baseline/src.name).items()),"Hauptlayer verändert")
    need(all(before.get(name)==v for name,v in b.read_json(old/"fachgrenzen-basislayer.json").items()),"Inferenz-Basislayer verändert")
    base=h.read_features(src,"gebietskulisse",backend)
    open_features=h.read_features(src,"ungeklaerte_gebiete",backend)
    open_area=defaultdict(float)
    for p,g in open_features:open_area[p["ags"]]+=g.area
    need(abs(sum(open_area.values())-bq["offene_flaeche_m2"])<=TOL,"Offene Basisflächenbilanz")
    data=b.catalog(gemfa);registry,extra=city_registry(cfg,data,open_area)
    indexed={r["ags"]:r for r in registry}
    priorities=[{"ags":a,"name":data[0].get(a,{}).get("Name"),"offene_flaeche_m2":area,
                 "land":cfg["states"].get((a or "")[:2]),"quellenstatus":indexed.get(a,{}).get("status","quellenpruefung_offen")}
                for a,area in sorted(open_area.items(),key=lambda x:(-x[1],str(x[0])))]
    ags="13003000";city=cfg["cities"][ags];codes=office_codes(data,ags,city)
    boundary_rows=[r for r in backend.gpkg_rows(vg/"VG25-GemFA.gpkg",b.MAIN,["AGS"]) if r["AGS"]==ags]
    need(len(boundary_rows)==1,"Stadtgrenze nicht eindeutig")
    boundary=s.from_wkb(backend.wkb(boundary_rows[0]["geometry_blob"]));need(d.valid(boundary),"Stadtgrenze ungültig")
    ts=args.snapshot_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    need(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z",ts),"Snapshot-ID")
    snap=archive/"de.mv"/"kommunal"/ags/"snapshots"/ts
    if not args.snapshot_id:acquire(snap,cfg,city)
    sh=k.checksum_dir(snap); sm=b.read_json(snap/"manifest.json")
    need(sm["law"]==city["law"] and sm["municipal_statute"]==city["municipal_statute"]
         and sm["bzst_cities"]==verify_bzst((snap/"bzst.html").read_text(),cfg),"Snapshot-Konfiguration")
    need(all(name in sh and sh[name]==record["sha256"] for name,record in sm["requests"].items()),"Download-Manifest")
    need(sh["ortsteile.geojson"]==sh["ortsteile-after.geojson"],"Snapshot-Inhalt geändert")
    fingerprints=k.address_fingerprints()
    from . import govdata_catalogue as gc
    code=[Path(__file__),cf,Path(k.__file__),Path(n.__file__),Path(inf.__file__),Path(gc.__file__),Path(d.__file__),Path(b.__file__),Path(h.__file__)]
    hashes={str(p):b.sha(p) for p in code}
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa120-",dir=out.parent) as tmp:
        working=Path(tmp);folder=working/"candidate";folder.mkdir()
        districts=read_districts(snap,city,codes,working,backend)
        clipped,legal,residual,changes,geom=geometry_plan(boundary,districts,base)
        alternate,alternate_report=candidate_map(base,{p["gebiet_id"] for p,g in open_features},legal,ags,codes)
        comparison,wfs_features=wfs_compare(snap,city,working,backend,legal,codes,boundary)
        xml=gemfa_adresse.load_export(str(gemfa),gemfa.stat().st_mtime_ns)
        points=[];all_conflicts=[];seen=set()
        def sink(a,r):
            need(r["source_id"] not in seen,"Doppelter Adressschlüssel")
            seen.add(r["source_id"])
            if r["status"]!="gleich":
                props={"id":r["source_id"],"ags":a,"source_ags":r["source_ags"] or "",
                       "strasse":r["strasse"],"hausnummer":r["hausnummer"],"plz":r["plz"],
                       "gemfa_bufa":r["gemfa_bufa"] or "","rechtskandidat_bufa":r["kommunal_bufa"] or "",
                       "ortsteil":r["stadtteil_polygon"] or "","status":r["status"],
                       "rechtsstand":STATUS}
                points.append((props,s.Point(r["x"],r["y"])))
                all_conflicts.append(r)
        with connect(args.dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            imports=conn.execute("SELECT bundesland,metadata FROM behoerden.adressen_de_import ORDER BY bundesland").fetchall()
            need(any(x["bundesland"]=="13" for x in imports),"Kein MV Adressimport")
            audit=n.address_audit(conn,ags,city,boundary,districts,xml,point_sink=sink)
        need(len(seen)==audit["count"],"Adressbilanz")
        district_features=[({"id":ags+":"+name,"ags":ags,"name":name,"ortsteil_nr":city["district_ids"][name],"bufa":c,"status":STATUS},g) for name,(c,g) in sorted(clipped.items())]
        legal_features=[({"id":ags+":"+c,"ags":ags,"bufa":c,"status":STATUS,"quelle":city["law"]["citation"]},g) for c,g in sorted(legal.items())]
        if not residual.is_empty:
            legal_features.append(({"id":ags+":offen","ags":ags,"bufa":"","status":"geometrie_offen","quelle":city["law"]["citation"]},residual))
        dst=folder/src.name;shutil.copyfile(src,dst)
        layers={"rechtsmodell_ortsteile":(district_features,"MULTIPOLYGON"),
                "rechtsmodell_kandidaten":(legal_features,"MULTIPOLYGON"),
                "rechtsmodell_flaechenvergleich":(changes,"MULTIPOLYGON"),
                "rechtsmodell_adressprueffaelle":(points,"POINT"),
                "rechtsmodell_wfs_2022":(wfs_features,"MULTIPOLYGON"),
                "gebietskulisse_rechtsmodell_kandidat":(alternate,"MULTIPOLYGON")}
        for name,(features,typ) in layers.items():inf.export(dst,folder,name,features,typ,backend)
        after=inf.layer_digests(dst)
        need(set(after)==set(before)|{n for n,(f,t) in layers.items() if f}
             and all(after[n]==v for n,v in before.items()),"Basislayer verändert")
        with closing(sqlite3.connect(dst)) as db:
            need(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"GPKG Integrität")
            need(not db.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Fremdschlüssel")
        area_by=defaultdict(float)
        for p,g in changes:area_by[p["status"]]+=g.area
        hypothetical=alternate_report["hypothetischer_gewinn_m2"]
        report={"version":VERSION,"status":"rechtsmodell_kandidat","freigabe":False,
            "fachliche_finanzamtsfreigabe":False,"basis_version":"1.1.9","basislayer_unveraendert":True,
            "basis_flaechenabdeckung_prozent":bq["flaechenabdeckung_prozent"],
            "statute_aliases_text_verified":sm["statute_aliases_text_verified"],
            "basis_offene_flaeche_m2":bq["offene_flaeche_m2"],"bzst_gemeinden":len(registry),
            "laender":len(cfg["states"]),"zusatzkandidaten":len(extra),"pilot":ags,
            "rechtsstand":city["law"]["current_status"],"ortsteile":len(districts),"dienststellen":codes,
            "vg25_geometriestand":vq["vg25_geometriestand"],"gv_isys_stand":vq["gv_isys_stand"],"gemfa_export":vq["gemfa_export"],
            "geometrie":geom,"flaechenvergleich_m2":dict(area_by),"hypothetischer_gewinn_m2":hypothetical,
            "tatsaechliche_neuzuordnung_m2":0.0,"alternative_gebietskulisse":alternate_report,"adressabgleich":audit,"wfs_status":comparison["status"],"wfs_vergleich":comparison.get("vergleich",[]),
            "layer_counts":{n:len(f) for n,(f,t) in layers.items()},"sqlite_integrity":"ok"}
        for name,value in (("qualitaetsbericht.json",report),("rechtsmodell-staedte.json",registry),
                ("rechtsmodell-zusatzkandidaten.json",extra),("rechtsmodell-prioritaeten.json",priorities),
                ("rechtsmodell-laender.json",cfg["state_review"]),("rechtsmodell-adressprueffaelle.json",all_conflicts),
                ("rechtsmodell-wfs-vergleich.json",comparison),("rechtsmodell-basislayer.json",before)):
            b.write_json(folder/name,value)
        for p in code:shutil.copy2(p,folder/p.name)
        b.write_json(folder/"manifest.json",{"version":VERSION,"created_at":h.now(),"basis":str(old),
            "basis_sha256":oldh,"basis_116":str(baseline),"basis_116_sha256":bh,"vg25":str(vg),"vg25_sha256":vh,
            "gemfa":str(gemfa),"gemfa_sha256":sources["gemfa_sha256"],"snapshot":str(snap),
            "snapshot_sha256":sh,"code":hashes,"shapely":s.__version__,"addresses":fingerprints,
            "law_current_verified":False,"automatic_assignment":False})
        need(k.checksum_dir(old)==oldh and k.checksum_dir(baseline)==bh and b.verify_release(vg)[0]==vh
             and b.sha(gemfa)==sources["gemfa_sha256"] and k.checksum_dir(snap)==sh
             and k.address_fingerprints()==fingerprints and all(b.sha(Path(p))==v and b.sha(folder/Path(p).name)==v for p,v in hashes.items()),
             "Eingaben während Lauf verändert")
        h.write_sums(folder);k.checksum_dir(folder);need(not out.exists(),"Ausgabe existiert")
        folder.rename(out)
    print(json.dumps(report,indent=2,ensure_ascii=False),flush=True)
    print("DATEI:",out/src.name,flush=True)
    print("Keine Aktivierung, keine Änderung der bisherigen Flächen.",flush=True)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",action="version",version=VERSION)
    for x in ("previous","output","config","archive"):p.add_argument("--"+x,required=True,type=Path)
    p.add_argument("--snapshot-id")
    p.add_argument("--dsn")
    build(p.parse_args(argv))


if __name__=="__main__":
    main()
