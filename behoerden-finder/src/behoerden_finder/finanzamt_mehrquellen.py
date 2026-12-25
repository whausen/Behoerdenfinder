"""1.2.2: unabhängiger Quellenkonsens; WFS-Objektprüfung mit unknown."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET

from .finanzamt_inferenz import layer_digests

VERSION = "1.2.2"
TOL = 0.1
AGS = "13003000"
NAMES = {"4079": "Finanzamt Rostock", "4081": "Finanzamt Ribnitz-Damgarten"}
LAYER = "gebietskulisse_mehrquellen_kandidat"
NOTE = "Quellenkonsens mit historischem WFS; aktuelle Rechtsgültigkeit nicht nachgewiesen."


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def write(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def checksums(folder):
    expected = set()
    for p in folder.rglob("*"):
        need(not p.is_symlink() and (p.is_file() or p.is_dir()), "Unerlaubter Archiveintrag: "+str(p))
        if p.is_file() and p != folder/"SHA256SUMS":
            expected.add(p.relative_to(folder).as_posix())
    result = {}
    for line in (folder/"SHA256SUMS").read_text().splitlines():
        h, name = line.split(maxsplit=1)
        name = name.lstrip("*").removeprefix("./")
        need(name in expected and name not in result and re.fullmatch(r"[a-f0-9]{64}", h), "Prüfsummeneintrag: "+name)
        need(sha(folder/name) == h, "Quellhash: "+name)
        result[name] = h
    need(set(result) == expected, "Unvollständiges Archiv: "+str(folder)+
         "; ohne Prüfsumme: "+repr(sorted(expected-set(result))))
    return result


WFS_NS = "{http://www.opengis.net/wfs/2.0}"
GML_NS = "{http://www.opengis.net/gml/3.2}"


def wfs_integer(root, name, filename):
    value = root.get(name, "").strip()
    need(re.fullmatch(r"[+]?[0-9]+", value) is not None,
         f"WFS-Zählwert {name} in {filename}: {value!r} (numerisch erforderlich)")
    return int(value)


def verify_wfs_counts(folder, config):
    """Require independent numeric hits and a complete, unpaged feature response.

    OGC WFS 2.0.2 (09-025r2), 7.7.4.2 permits numberMatched="unknown".
    This is accepted only for the feature response, never as the hits evidence.
    """
    count = config["count"]
    need(type(count) is int and count > 0, "Ungültige Soll-Objektanzahl")
    hits = {}
    for name in ("hits-before.xml", "hits-after.xml"):
        root = ET.parse(folder/name).getroot()
        need(root.tag == WFS_NS+"FeatureCollection", "WFS-XML: "+name)
        matched = wfs_integer(root, "numberMatched", name)
        need(matched == count, f"WFS-Anzahl {name}: {matched} != {count}")
        need(wfs_integer(root, "numberReturned", name) == 0
             and not root.findall(WFS_NS+"member"), "WFS-Hits enthält Objekte: "+name)
        hits[name] = matched
    name = "finanzamtsgebiete.gml"
    root = ET.parse(folder/name).getroot()
    need(root.tag == WFS_NS+"FeatureCollection", "WFS-XML: "+name)
    matched_raw = root.get("numberMatched", "").strip()
    matched = "unknown" if matched_raw == "unknown" else wfs_integer(root, "numberMatched", name)
    need(matched == "unknown" or matched == count, f"WFS-Anzahl {name}: {matched} != {count}")
    returned = wfs_integer(root, "numberReturned", name)
    need(returned == count, f"WFS unvollständig: numberReturned {returned} != {count}")
    need(not root.get("next", "").strip() and not root.get("previous", "").strip(),
         "WFS-Antwort ist paginiert; vollständiger Abruf erforderlich")
    members = root.findall(WFS_NS+"member")
    need(len(members) == count, f"WFS-Mitglieder: {len(members)} != {count}")
    ids = []
    expected_type = config["wfs_layer"].split(":")[-1]
    for member in members:
        children = list(member)
        need(len(children) == 1 and children[0].tag.rsplit("}",1)[-1] == expected_type,
             "WFS-Mitglied ohne erwartetes direktes Feature")
        id_ = children[0].get(GML_NS+"id")
        need(id_ and id_.strip() == id_ and id_ not in ids, "WFS gml:id fehlt oder doppelt")
        ids.append(id_)
    return {"soll":count,"hits_vorher":hits["hits-before.xml"],
            "hits_nachher":hits["hits-after.xml"],"numberMatched_gml":matched,
            "numberReturned_gml":returned,"gml_member":len(members),
            "gml_ids":sorted(ids)}


def verify_wfs_rows(wf, evidence):
    """The already converted GeoPackage must contain exactly the GML identities."""
    ids = [p.get("gml_id") for p,g in wf]
    names = [p.get("fa_name") for p,g in wf]
    need(len(wf)==evidence["soll"] and all(ids) and len(set(ids))==len(ids)
         and all(names) and len(set(names))==len(names),"WFS-GeoPackage: Identität/Anzahl")
    need(set(ids)==set(evidence["gml_ids"]), "WFS-GeoPackage: gml_id-Menge weicht vom GML ab")
    return {**evidence,"gpkg_objekte":len(wf),"gpkg_gml_ids_identisch":True}


def verify_wfs(folder, config):
    h = checksums(folder)
    evidence = verify_wfs_counts(folder, config)
    def record(id_):
        root = ET.parse(folder/"metadaten"/(id_+".xml")).getroot()
        ids = [e.text.strip() for f in root.findall(".//{*}fileIdentifier") for e in f.iter() if e.text and e.text.strip()]
        need(ids == [id_], "CSW-Identität: "+id_)
        return root
    meta = record(config["metadata_id"])
    record(config["service_metadata_id"])
    licenses = [" ".join(x.itertext()).strip() for x in meta.findall(".//{*}otherConstraints")]
    need(any("dl-zero-de/2.0" in x or "https://www.govdata.de/dl-de/zero-2-0" in x for x in licenses), "Datensatzlizenz nicht belegt")
    caps = ET.parse(folder/"metadaten/wfs-capabilities.xml").getroot()
    need(config["wfs_layer"] in [e.findtext("{*}Name") for e in caps.findall(".//{*}FeatureTypeList/{*}FeatureType")], "WFS-Layer fehlt")
    need(config["url"] in (folder/"source-url.txt").read_text(), "WFS-Quell-URL")
    return h,evidence


def ogr_api():
    from osgeo import ogr, osr
    ogr.UseExceptions()
    return ogr, osr


def poly(g):
    ogr, _ = ogr_api()
    out = ogr.Geometry(ogr.wkbMultiPolygon)
    def add(x):
        if x is None or x.IsEmpty():
            return
        t = ogr.GT_Flatten(x.GetGeometryType())
        if t == ogr.wkbPolygon:
            out.AddGeometry(x)
        elif t in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
            for i in range(x.GetGeometryCount()):
                add(x.GetGeometryRef(i))
    add(g)
    return out


def area(g):
    return g.GetArea() if not g.IsEmpty() else 0.


def valid(g):
    return g is not None and not g.IsEmpty() and g.IsValid() and math.isfinite(area(g)) and area(g)>0


def union(gs):
    out = poly(None)
    for g in gs:
        if not g.IsEmpty():
            out = poly(g if out.IsEmpty() else out.Union(g))
    return out


def partition(original, pieces):
    need(pieces and all(valid(g) for g in pieces), "Ungültige Partition")
    u = union(pieces)
    gap, outside = area(poly(original.Difference(u))), area(poly(u.Difference(original)))
    overlap = max(0., sum(map(area, pieces))-area(u))
    need(max(gap, outside, overlap)<=TOL, "Partitionsfehler: "+repr((gap,outside,overlap)))
    return max(gap,outside,overlap)


def exclusive_consensus(legal, wfs):
    """Exclude any competing WFS object (including unrecognised third offices)."""
    need(set(legal)==set(NAMES) and set(NAMES)<=set(wfs), "Dienststellen fehlen")
    need(area(poly(legal["4079"].Intersection(legal["4081"])))<=TOL, "Rechtsmodell überlappt")
    result = {}
    for code, g in legal.items():
        others = union(v for c,v in wfs.items() if c!=code)
        supported = poly(g.Intersection(wfs[code]))
        result[code] = poly(supported.Difference(others))
        need(result[code].IsEmpty() or valid(result[code]), "Konsens ungültig")
    return result


def split_open(g, safe, conflicts):
    """A competing known address vetoes its entire connected candidate piece."""
    cuts = {}
    blocked = []
    for code, candidate in sorted(safe.items()):
        if candidate.IsEmpty() or not g.Intersects(candidate):
            continue
        overlap = poly(g.Intersection(candidate))
        for i in range(overlap.GetGeometryCount()):
            part = poly(overlap.GetGeometryRef(i))
            if not valid(part):
                raise ValueError("Konsens-Teilfläche ungültig")
            veto = [id_ for id_,p,gemfa in conflicts if gemfa!=code and part.Intersects(p)]
            if veto:
                blocked.append((code,part,veto))
            else:
                cuts.setdefault(code,[]).append(part)
    cuts = {c:union(parts) for c,parts in cuts.items()}
    if not cuts:
        return cuts,g.Clone(),blocked,0.
    remainder = poly(g.Difference(union(cuts.values())))
    pieces = list(cuts.values())+([] if remainder.IsEmpty() else [remainder])
    return cuts,remainder,blocked,partition(g,pieces)


def open_layer(path, name):
    ogr, osr = ogr_api()
    ds = ogr.Open(str(path), 0)
    need(ds is not None, "GeoPackage nicht lesbar: "+str(path))
    layer = ds.GetLayerByName(name)
    need(layer is not None, "Layer fehlt: "+name)
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(25832)
    need(layer.GetSpatialRef() is not None and layer.GetSpatialRef().IsSame(crs), "CRS: "+name)
    return ds,layer


def rows(path, name):
    ds, layer = open_layer(path,name)
    output = []
    for f in layer:
        g = poly(f.GetGeometryRef())
        need(valid(g), "Ungültige Fläche: "+name+" "+str(f.GetFID()))
        output.append((f.items(),g))
    ds = None
    return output


def unique(rows_, key):
    result = {}
    for p,g in rows_:
        k = p[key]
        need(k and k not in result, "Schlüssel nicht eindeutig: "+str(k))
        result[k] = (p,g)
    return result


def point_rows(path, wfs):
    ogr,_ = ogr_api()
    ds,layer = open_layer(path,"rechtsmodell_adressprueffaelle")
    result = []
    seen = set()
    for f in layer:
        p = f.items()
        g = f.GetGeometryRef().Clone()
        need(p["id"] and p["id"] not in seen and p["ags"]==AGS and g.IsValid() and
             not g.IsEmpty() and ogr.GT_Flatten(g.GetGeometryType())==ogr.wkbPoint, "Adressschlüssel/Geometrie")
        seen.add(p["id"])
        matches = [c for c,v in wfs.items() if v.Intersects(g)]
        code = matches[0] if len(matches)==1 and matches[0] in NAMES else ""
        legal, gemfa = p["rechtskandidat_bufa"] or "", p["gemfa_bufa"] or ""
        if p["status"]=="widerspruch":
            verdict = "wfs_stuetzt_gemfa" if code==gemfa and code else "wfs_stuetzt_rechtsmodell" if code==legal and code else "offen"
        elif p["status"]=="gemfa_offen":
            verdict = "wfs_und_rechtsmodell_gleich" if code==legal and code else "wfs_und_rechtsmodell_abweichend_oder_offen"
        else:
            verdict = "rechtsmodell_offen"
        result.append(({"id":p["id"],"ags":AGS,"status":p["status"],"gemfa_bufa":gemfa,
                        "rechts_bufa":legal,"wfs_bufa":code,"wfs_treffer":len(matches),
                        "vergleich":verdict,"wfs_stand":"2022-01-01"},g))
    return result


def export(path, name, features, kind):
    """Add a layer, then verify every attribute and exact geometry after readback."""
    ogr,osr = ogr_api()
    need(features,"Leerer Export: "+name)
    ds = ogr.Open(str(path),1)
    need(ds is not None and ds.GetLayerByName(name) is None,"Layer existiert: "+name)
    crs = osr.SpatialReference();crs.ImportFromEPSG(25832)
    layer = ds.CreateLayer(name,crs,kind,options=["GEOMETRY_NAME=geom"])
    fields = list(features[0][0])
    for key in fields:
        values = [p[key] for p,g in features if p[key] is not None]
        typ = ogr.OFTInteger64 if values and all(isinstance(v,int) for v in values) else ogr.OFTReal if values and all(isinstance(v,(int,float)) for v in values) else ogr.OFTString
        need(layer.CreateField(ogr.FieldDefn(key,typ))==0,"Feld: "+key)
    ds.StartTransaction()
    try:
        for p,g in features:
            need(set(p)==set(fields),"Uneinheitliche Exportfelder")
            f = ogr.Feature(layer.GetLayerDefn())
            for key,v in p.items():
                if v is not None:f.SetField(key,v)
            f.SetGeometry(g)
            need(layer.CreateFeature(f)==0,"Export: "+name)
            f = None
        ds.CommitTransaction()
    except Exception:
        ds.RollbackTransaction()
        raise
    layer = None; ds = None
    ds, layer = open_layer(path,name)
    expected = {p["id"]:(p,g) for p,g in features}
    need(len(expected)==len(features)==layer.GetFeatureCount(),"Exportanzahl: "+name)
    for f in layer:
        p = f.items()
        need(p["id"] in expected,"Export-ID: "+name)
        ref,g = expected.pop(p["id"])
        need(p==ref and f.GetGeometryRef().Equals(g),"Export-Readback: "+name+" "+p["id"])
    need(not expected,"Export unvollständig")


def build(args):
    ogr,_ = ogr_api()
    previous,wfsdir,out,cf = [Path(p).resolve() for p in (args.previous,args.wfs,args.output,args.config)]
    config_hash = sha(cf)
    code_hash = sha(Path(__file__))
    cfg = read(cf)
    need(cfg["version"]==VERSION and cfg["automatic_assignment"] is False
         and cfg["wfs_date"]=="2022-01-01" and cfg["ags"]==AGS and cfg["offices"]==NAMES,
         "Konfiguration")
    need(not out.exists(),"Ausgabe existiert")
    bh = checksums(previous)
    wh,wfs_evidence = verify_wfs(wfsdir,cfg)
    q,m = read(previous/"qualitaetsbericht.json"),read(previous/"manifest.json")
    need(q["version"]==m["version"]=="1.2.0" and q["freigabe"] is False and
         m["automatic_assignment"] is False and q["basislayer_unveraendert"],"Basisversion/Freigabe")
    # Bind the original legal/municipal evidence to its archived hashes.
    snap = Path(m["snapshot"])
    need(checksums(snap)==m["snapshot_sha256"],"Rechtsquellenarchiv geändert")
    src = previous/"Finanzamtsgebiete-DE.gpkg"
    before = layer_digests(src)
    need(all(before.get(k)==v for k,v in read(previous/"rechtsmodell-basislayer.json").items()),"Hauptlayer geändert")
    legal_rows = [(p,g) for p,g in rows(src,"rechtsmodell_kandidaten") if p["bufa"]
                  and p["ags"]==AGS]
    legal = {code:g for code,(p,g) in unique(legal_rows,"bufa").items()}
    need(set(legal)==set(NAMES),"Rechtsmodell-Dienststellen")
    wf = rows(wfsdir/"Finanzamtsgebiete-MV.gpkg","finanzamtsgebiete_mv")
    wfs_evidence = verify_wfs_rows(wf,wfs_evidence)
    print("WFS-Objektprüfung:",json.dumps(wfs_evidence,ensure_ascii=False),flush=True)
    reverse = {v:k for k,v in NAMES.items()}
    wfs = {reverse.get(p["fa_name"],"wfs:"+p["gml_id"]):g for p,g in wf}
    safe = exclusive_consensus(legal,wfs)
    addresses = point_rows(src,wfs)
    counters = {s:dict(Counter(p["vergleich"] for p,g in addresses if p["status"]==s)) for s in ("widerspruch","gemfa_offen","kommunal_offen")}
    conflicts = [(p["id"],g,p["gemfa_bufa"]) for p,g in addresses if p["status"]=="widerspruch"]
    base = unique(rows(src,"gebietskulisse"),"gebiet_id")
    opens = unique(rows(src,"ungeklaerte_gebiete"),"gebiet_id")
    need(set(opens)<=set(base),"Offene Flächen fehlen in Basis")
    for bid,(p,g) in opens.items():
        bp,bg = base[bid]
        need(not p.get("bufa_nr") and not bp.get("bufa_nr") and
             p.get("ags")==bp.get("ags") and area(poly(g.SymDifference(bg)))<=TOL,"Offene Basisfläche abweichend: "+bid)
    open_area = sum(area(g) for p,g in opens.values())
    need(abs(open_area-q["basis_offene_flaeche_m2"])<=TOL,"Offene Basisbilanz")
    features=[]; added=[]; vetoes=[]; error=0.
    def attrs(p,g,id_,code,status,name):
        return {"id":id_,"basis_id":p["gebiet_id"],"ags":p.get("ags") or "",
                "bufa":code or "","name":name or "","status":status,
                "rechtsstand":"aktuelle_gueltigkeit_offen" if status=="mehrquellen_kandidat" else "basis_unveraendert",
                "wfs_stand":cfg["wfs_date"] if status=="mehrquellen_kandidat" else "",
                "flaeche_m2":area(g)}
    for bid,(p,g) in base.items():
        if bid not in opens or p.get("ags")!=AGS:
            features.append((attrs(p,g,"basis:"+bid,p.get("bufa_nr"),"basis",p.get("name")),g))
            continue
        cuts,rest,blocked,err = split_open(g,safe,conflicts)
        error=max(error,err)
        for i,(code,part,ids) in enumerate(blocked):
            vetoes.append(({"id":bid+":"+str(i),"basis_id":bid,"ags":AGS,"bufa":code,
                            "grund":"gemfa_widerspruch","konflikt_ids":json.dumps(ids),"flaeche_m2":area(part)},part))
        for code,part in cuts.items():
            item=(attrs(p,part,"konsens:"+bid+":"+code,code,"mehrquellen_kandidat",NAMES[code]),part)
            features.append(item);added.append(item)
        if not rest.IsEmpty():
            features.append((attrs(p,rest,"rest:"+bid if cuts else "basis:"+bid,None,"offen" if cuts else "basis",p.get("name")),rest))
    gain=sum(area(g) for p,g in added)
    total=sum(area(g) for p,g in base.values())
    need(abs(total-sum(area(g) for p,g in features))<=TOL,"Bundesweite Flächenbilanz")
    need(gain<=open_area+TOL,"Gewinn überschreitet offene Fläche")
    unchanged={p["basis_id"] for p,g in features if p["status"]=="basis"}
    need(set(base)-set(opens)<=unchanged,"Zugeordnete Basis verändert")
    print("Quellenkonsens m²:",gain,"Konfliktveto m²:",sum(area(g) for p,g in vetoes),flush=True)
    out.parent.mkdir(parents=True,exist_ok=True)
    from osgeo import gdal
    with tempfile.TemporaryDirectory(prefix=".fa122-",dir=out.parent) as tmp:
        folder=Path(tmp)/"candidate";folder.mkdir()
        dst=folder/src.name;shutil.copyfile(src,dst)
        layers={LAYER:(features,ogr.wkbMultiPolygon),"mehrquellen_adressvergleich":(addresses,ogr.wkbPoint),
                "mehrquellen_ergaenzungen":(added,ogr.wkbMultiPolygon),"mehrquellen_konfliktveto":(vetoes,ogr.wkbMultiPolygon),
                "mehrquellen_wfs_mv_2022":([({"id":p["gml_id"],"name":p["fa_name"],"bufa":reverse.get(p["fa_name"],""),"stand":cfg["wfs_date"]},g) for p,g in wf],ogr.wkbMultiPolygon)}
        for name,(ff,typ) in layers.items():
            if ff:export(dst,name,ff,typ)
        after=layer_digests(dst)
        need(all(after.get(k)==v for k,v in before.items()) and set(after)==set(before)|{n for n,(ff,typ) in layers.items() if ff},"Basislayer verändert")
        with closing(sqlite3.connect(dst)) as db:
            need(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not db.execute("PRAGMA foreign_key_check").fetchall(),"SQLite-Integrität")
        report={"version":VERSION,"status":"mehrquellen_kandidat","freigabe":False,"fachliche_finanzamtsfreigabe":False,
                "basis_version":"1.2.0","basislayer_unveraendert":True,"ags":AGS,"wfs_stand":cfg["wfs_date"],
                "hinweis":NOTE,"wfs_objektpruefung":wfs_evidence,"basis_offene_flaeche_m2":open_area,"hypothetischer_gewinn_m2":gain,
                "hypothetische_offene_flaeche_m2":open_area-gain,"tatsaechliche_neuzuordnung_m2":0.,
                "basis_flaechenabdeckung_prozent":q["basis_flaechenabdeckung_prozent"],
                "hypothetische_flaechenabdeckung_prozent":q["basis_flaechenabdeckung_prozent"]+100*gain/total,
                "konfliktveto_flaeche_m2":sum(area(g) for p,g in vetoes),"adressvergleich":counters,
                "max_partition_fehler_m2":error,"layer_counts":{n:len(ff) for n,(ff,typ) in layers.items()},
                "absolute_lueckenfreiheit_nicht_geprueft":True,"sqlite_integrity":"ok"}
        write(folder/"qualitaetsbericht.json",report)
        write(folder/"mehrquellen-basislayer.json",before)
        write(folder/"manifest.json",{"version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
            "basis":str(previous),"basis_sha256":bh,"wfs":str(wfsdir),"wfs_sha256":wh,
            "wfs_objektpruefung":wfs_evidence,
            "rechtsquellen":str(snap),"rechtsquellen_sha256":m["snapshot_sha256"],
            "automatic_assignment":False,"law_current_verified":False,
            "code_sha256":code_hash,"config_sha256":config_hash,"gdal":gdal.VersionInfo("RELEASE_NAME")})
        shutil.copy2(__file__,folder/Path(__file__).name);shutil.copy2(cf,folder/cf.name)
        need(checksums(previous)==bh and checksums(wfsdir)==wh and checksums(snap)==m["snapshot_sha256"]
             and sha(Path(__file__))==sha(folder/Path(__file__).name)==code_hash
             and sha(cf)==sha(folder/cf.name)==config_hash,"Eingaben während Lauf verändert")
        (folder/"SHA256SUMS").write_text("".join(f"{sha(p)}  {p.name}\n" for p in sorted(folder.iterdir()) if p.is_file()))
        checksums(folder)
        need(not out.exists(),"Ausgabe existiert")
        folder.rename(out)
    print(json.dumps(report,indent=2,ensure_ascii=False),flush=True)
    print("DATEI:",out/src.name,flush=True)
    print("Keine Aktivierung, keine Änderung der bisherigen Flächen.",flush=True)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",action="version",version=VERSION)
    for name in ("previous","wfs","output","config"):
        p.add_argument("--"+name,required=True,type=Path)
    build(p.parse_args(argv))


if __name__=="__main__":
    main()
