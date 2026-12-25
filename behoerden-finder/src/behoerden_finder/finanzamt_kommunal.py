"""1.1.5: allgemeine Amtsbezirke aus FVwZuVO und kommunalen Gebietsgeometrien."""
import argparse
import csv
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unicodedata
from urllib.parse import urlencode, urlparse
import xml.etree.ElementTree as ET

import shapely as s
try:
    from . import finanzamt_rechtsgrundlagen as r
except ImportError:
    import finanzamt_rechtsgrundlagen as r
h, b, d, need = r.h, r.b, r.d, r.need
VERSION = "1.1.5"
METHOD = "municipal_legal_district"
NOTE = ("Interner Kandidat für allgemeine räumliche Zuständigkeit; "
        "keine amtliche Finanzamtsgeometrie, keine Einzelfallfreigabe. "
        "Kommunale Geometrie und FVwZuVO haben in ihrem belegten Geltungsbereich Vorrang "
        "vor interpolierten Flächen; Restflächen behalten ihren bisherigen Status. "
        "Sonderzuständigkeiten und unterschiedliche Datenstände bleiben unharmonisiert.")
TOL = 0.1

def norm(x):
    return r.normalized(x).replace("\u00ad", "")

def names(city):
    result = {}
    for code, office in city["offices"].items():
        for name in office["districts"] + office.get("villages", []):
            key = norm(name)
            need(key not in result, "Doppelter Stadtteil in Konfiguration")
            result[key] = (name, code, "Ortschaft" if name in office.get("villages", []) else
                           "Stadtbezirk" if city["name"] != "Chemnitz" else "Stadtteil")
    return result

class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.cell = None
    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")
    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(norm("".join(self.cell)))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

def legal_verify(path, cfg):
    raw = path.read_text(encoding="utf-8-sig")
    p = r.Visible()
    p.feed(raw)
    visible = norm("".join(p.parts))
    need("rechtsbereinigt mit stand vom 10. juli 2025" in visible and
         "fassung gültig ab: 10. juli 2025" in visible,
         "Rechtsstand geändert: neue fachliche Prüfung erforderlich")
    t = Tables()
    t.feed(raw)
    for city in cfg["cities"].values():
        for code, office in city["offices"].items():
            title = norm(office["name"] + ", " + city["name"])
            hit = [i for i, row in enumerate(t.rows) if row and row[0] == title]
            need(len(hit) == 1, "Amtsbezirkstabelle nicht eindeutig: " + title)
            i = hit[0]
            row = t.rows[i]
            head = norm("Von der Kreisfreien Stadt " + city["name"] + " die " + ("Stadtbezirke" if city["kind"] != "arcgis" else "Stadtteile"))
            if city["kind"] == "wfs":
                def joined(v):
                    return ", ".join(v[:-1]) + " und " + v[-1]
                expected = head + " " + norm(joined(office["districts"]) + " sowie die Ortschaften " + joined(office["villages"]))
                need(row[1] == expected, "Dresdner Amtsbezirk geändert: " + title)
            else:
                need(row[1] == head, "Amtsbezirk geändert: " + title)
                remaining = []
                for item in t.rows[i+1:]:
                    # Chemnitz-Süd uses two continuation rows with rowspan.
                    if len(item) == 5 and item[0] and not any(item[1:]):
                        remaining.append(item[0])
                    elif len(item) == 6 and not item[0] and item[1] and not any(item[2:]):
                        remaining.append(item[1])
                    else:
                        break
                need(remaining == [norm(x) for x in office["districts"]], "Rechtsliste geändert: " + title)
    return cfg["law"]["citation"]

def checksum_dir(folder):
    expected = {p.name for p in folder.iterdir() if p.name != "SHA256SUMS"}
    need(all(p.is_file() and not p.is_symlink() for p in folder.iterdir()), "Unerwartete Archiveinträge")
    return h.sums(folder, expected)

def download(folder, name, url, requests):
    dest = folder/name
    need(urlparse(url).scheme == "https", "Nur HTTPS zulässig")
    effective = subprocess.check_output(["curl", "--fail", "--location", "--proto", "=https",
        "--proto-redir", "=https", "--retry", "2", "--connect-timeout", "20", "--max-time", "180",
        "--silent", "--show-error", "--dump-header", str(folder/(name+".headers")),
        "--write-out", "%{url_effective}", "--output", str(dest), url], text=True).strip()
    need(urlparse(effective).scheme == "https" and urlparse(effective).hostname == urlparse(url).hostname,
         "Unerwartete Weiterleitung: " + effective)
    need(dest.stat().st_size > 0, "Leerer Download")
    requests[name] = {"url": url, "effective_url": effective, "sha256": b.sha(dest), "retrieved_at": h.now()}
    return dest

def query(url, **kw):
    return url + ("&" if "?" in url else "?") + urlencode(kw)

def acquire_law(folder, cfg):
    folder.mkdir(parents=True, exist_ok=False)
    requests = {}
    src = download(folder, "fvwzuvo.html", cfg["law"]["url"], requests)
    citation = legal_verify(src, cfg)
    b.write_json(folder/"manifest.json", {"citation": citation, "requests": requests})
    h.write_sums(folder)

def read_wfs_hits(path):
    x = ET.parse(path).getroot()
    need(x.tag == "{http://www.opengis.net/wfs/2.0}FeatureCollection", "Keine WFS-FeatureCollection")
    return int(x.attrib["numberMatched"])

def acquire_city(folder, city):
    folder.mkdir(parents=True, exist_ok=False)
    requests = {}
    def get(name, url):
        return download(folder, name, url, requests)
    count = len(names(city))
    url = city["url"]
    kind = city["kind"]
    if kind == "arcgis":
        meta = b.read_json(get("layer.json", query(url, f="json")))
        item = b.read_json(get("item.json", query("https://www.arcgis.com/sharing/rest/content/items/"+city["item"], f="json")))
        need(meta["serviceItemId"] == item["id"] == city["item"] and
             item["url"].rstrip("/") + "/0" == url and item["owner"] == "GISAdminChemnitz" and
             meta["geometryType"] == "esriGeometryPolygon", "ArcGIS Identität geändert")
        license_text = item.get("licenseInfo", "")
        need("dl-de/by-2-0" in license_text, "Chemnitzer Lizenz geändert")
        counturl = query(url+"/query", where="1=1",returnCountOnly="true",f="json")
        before = b.read_json(get("hits-before.json", counturl))["count"]
        raw = get("stadtteile.geojson",query(url+"/query",where="1=1",outFields="*",outSR="4326",f="geojson",returnGeometry="true"))
        after = b.read_json(get("hits-after.json", counturl))["count"]
        meta_after = b.read_json(get("layer-after.json", query(url,f="json")))
        need(before == after == count and meta["editingInfo"] == meta_after["editingInfo"], "ArcGIS Datenstand geändert")
        need(b.read_json(raw).get("type") == "FeatureCollection", "ArcGIS Fehlerantwort")
        metadata = {"license": license_text, "modified": item["modified"], "editingInfo": meta["editingInfo"], "hits": count}
    elif kind == "wfs":
        cap = ET.parse(get("capabilities.xml", query(url, Service="WFS", Request="GetCapabilities", Version="2.0.0"))).getroot()
        fts = [(ft.findtext("{*}Name"),ft.findtext("{*}Title"),ft.findtext("{*}DefaultCRS")) for ft in cap.findall(".//{*}FeatureType")]
        need(cap.attrib.get("version") == "2.0.0" and (city["typename"],city["label"],"urn:ogc:def:crs:EPSG::25833") in fts, "Dresdner WFS Schema geändert")
        params = dict(Service="WFS",Version="2.0.0",Request="GetFeature",typeNames=city["typename"],srsName="urn:ogc:def:crs:EPSG::25833")
        before = read_wfs_hits(get("hits-before.xml",query(url,**params,resultType="hits")))
        raw = get("stadtteile.gml",query(url,**params))
        after = read_wfs_hits(get("hits-after.xml",query(url,**params,resultType="hits")))
        full = ET.parse(raw).getroot()
        need(full.tag == "{http://www.opengis.net/wfs/2.0}FeatureCollection" and
             before == after == count == len(full.findall("{*}member")), "WFS Anzahl abweichend")
        metadata = {"license": "WFS AccessConstraints: "+str(cap.findtext(".//{*}AccessConstraints"))+
                    "; keine explizite Weiterverbreitungslizenz aus Capabilities abgeleitet",
                    "license_review_required": True, "hits": count, "typeName": city["typename"],
                    "source_crs": "EPSG:25833", "advertised_numberReturned":full.attrib.get("numberReturned"),
                    "actual_members":len(full.findall("{*}member"))}
    elif kind == "ckan":
        meta = b.read_json(get("package.json", url))
        need(meta["success"], "CKAN Fehler")
        found = [x for x in meta["result"]["resources"] if x["id"] == city["resource"] and x["format"] == "GeoJSON"]
        need(len(found) == 1, "Leipziger Ressource geändert")
        res = found[0]
        need(urlparse(res["url"]).hostname == "static.leipzig.de" and res["license"] == "http://dcat-ap.de/def/licenses/dl-by-de/2.0",
             "Leipziger Quelle/Lizenz geändert")
        raw = get("stadtteile.geojson", res["url"])
        need(b.read_json(raw).get("type") == "FeatureCollection", "CKAN Fehlerantwort")
        metadata = {"license": res["license"], "resource": res, "package_modified": meta["result"].get("metadata_modified")}
    else:
        raise ValueError("Unbekannter Quelltyp")
    b.write_json(folder/"manifest.json", {"raw": raw.name, "metadata": metadata, "attribution": city["attribution"],
                 "landing": city["landing"], "requests": requests})
    h.write_sums(folder)
    return metadata

def read_districts(snapshot, city, temp, backend):
    checksum_dir(snapshot)
    manifest = b.read_json(snapshot/"manifest.json")
    raw = snapshot/manifest["raw"]
    need(raw.parent == snapshot and b.sha(raw) == manifest["requests"][raw.name]["sha256"], "Originalquelle verändert")
    # Convert in a private working directory; prevent sidecars in source snapshot.
    local = temp/raw.name
    shutil.copyfile(raw, local)
    dest = temp/"districts.gpkg"
    subprocess.run(["ogr2ogr","-f","GPKG",str(dest),str(local),"-nln","districts",
                    "-t_srs","EPSG:25832","-nlt","MULTIPOLYGON"],check=True)
    with closing(b.ro(dest)) as c:
        need(c.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name='districts'").fetchall()==[(25832,)],"CRS falsch")
    fields=[city["name_field"], city["id_field"]]+([city["type_field"]] if "type_field" in city else [])
    rows=backend.gpkg_rows(dest,"districts",fields)
    lookup=names(city)
    data={}
    ids=set()
    for row in rows:
        key=norm(row[city["name_field"]])
        sid=str(row[city["id_field"]])
        need(key in lookup and key not in data and row[city["id_field"]] is not None and sid not in ids, "Stadtteilname/ID unklar")
        name,code,kind=lookup[key]
        if "type_field" in city:
            need(row[city["type_field"]]==kind,"Gebietstyp abweichend: "+name)
        geom=s.from_wkb(backend.wkb(row["geometry_blob"]))
        need(d.valid(geom),"Ungültige kommunale Geometrie: "+name)
        data[key]=(name, code, kind, sid, geom)
        ids.add(sid)
    need(set(data)==set(lookup),"Stadtteilmenge unvollständig")
    gs=[v[-1] for v in data.values()]
    union=d.union(gs)
    overlap=sum(g.area for g in gs)-union.area
    need(d.valid(union) and overlap<=TOL,"Kommunale Gebiete überlappen")
    return data,{"objects":len(data),"area_m2":union.area,"overlap_m2":overlap,"source":manifest}

def partition_city(ags, city, districts, boundary, oldfa, oldopen, fixed, max_fraction):
    """Replace only the legally covered mask; preserve old assignment of residual."""
    def clip(g, mask):
        return d.polygon(g.intersection(mask))
    def diff(g, mask):
        return d.polygon(g.difference(mask))
    original=d.union([v[-1] for v in districts.values()])
    missing=diff(boundary,original)
    outside=diff(original,boundary)
    need((missing.area+outside.area)/boundary.area<=max_fraction,
         "Kommunal/VG25-Außengrenze weicht zu stark ab")
    legal={code:clip(d.union([v[-1] for v in districts.values() if v[1]==code]),boundary) for code in city["offices"]}
    need(all(d.valid(g) for g in legal.values()),"Leere Amtsbezirksgeometrie")
    mask=d.union(list(legal.values()))
    d.partition_check(boundary,{**legal,**({"rest":missing} if not missing.is_empty else {})})
    old={}
    for p,g in oldfa:
        if not g.intersects(boundary):continue
        part=clip(g,boundary)
        if part.is_empty:continue
        need(p["bufa_nr"] in legal,"Fremde BUFA innerhalb Stadt: "+p["bufa_nr"])
        old[p["bufa_nr"]]=part
    need(set(old)==set(legal),"Bisherige Stadt-BUFA nicht vollständig")
    open_geoms=[]
    for p,g in oldopen:
        if not g.intersects(boundary):continue
        part=clip(g,boundary)
        if part.is_empty:continue
        need(p["ags"]==ags and g.difference(boundary).area<=TOL,"Offene Fläche reicht über Stadt hinaus")
        open_geoms.append(part)
    un=d.union(open_geoms)
    need(all(clip(g,boundary).area<=TOL for _,g in fixed if g.intersects(boundary)),"Sondergebiet innerhalb Stadt")
    d.partition_check(boundary,{**old,**({"offen":un} if not un.is_empty else {})})
    revised={code:d.union([diff(old[code],mask),geom]) for code,geom in legal.items()}
    new_open=diff(un,mask)
    d.partition_check(boundary,{**revised,**({"offen":new_open} if not new_open.is_empty else {})})
    changes=[]
    for code,geom in legal.items():
        for oldcode,prior in {**old,"offen":un}.items():
            if code==oldcode:continue
            part=clip(geom,prior)
            if part.area>0:changes.append((oldcode,code,part))
    report={"ags":ags,"city":city["name"],"vg25_m2":boundary.area,"kommunal_m2":original.area,
        "vg25_ohne_kommunal_m2":missing.area,"kommunal_ausserhalb_vg25_m2":outside.area,
        "belegt_m2":mask.area,"offen_vorher_m2":un.area,"offen_nachher_m2":new_open.area,
        "zuordnungswechsel_m2":sum(g.area for oldcode,_,g in changes if oldcode!="offen"),
        "wechselmatrix":[{"von":a,"nach":c,"m2":g.area} for a,c,g in changes],
        "topologie":d.partition_check(boundary,{**revised,**({"offen":new_open} if not new_open.is_empty else {})})}
    return legal,mask,missing,revised,new_open,changes,report

def office_verify(gemfa,cfg):
    municipalities,offices,direct,*_=b.catalog(gemfa)
    for ags,city in cfg["cities"].items():
        need(ags in municipalities,"Stadt fehlt in GemFA")
        for code,office in city["offices"].items():
            hits=[(fid,x) for fid,x in offices.items() if x.get("BuFaNr")==code]
            need(len(hits)==1 and hits[0][1].get("Name")==office["name"] and hits[0][0] in direct[ags],
                 "GemFA Dienststellenidentität/Gemeindereferenz geändert: "+code)

def clean(value):
    return str(value or "").strip()

def literal(value):
    return " ".join(unicodedata.normalize("NFKC", clean(value)).casefold().split())

def safe_ref(rules, number, judge):
    """Only explicit positive evidence; unknown other-office rules still block."""
    if number is None:
        return None
    yes, unknown = set(), set()
    for rule in rules:
        art = rule.get("HausNrArt")
        # A known opposite parity cannot apply even if an endpoint is malformed.
        if (art == "G" and number[0] % 2) or (art == "U" and not number[0] % 2):
            continue
        result = judge(rule, number)
        ref = rule.get("FinanzamtRef")
        if result is True:
            yes.add(ref)
        elif result is None:
            unknown.add(ref)
    if len(yes) == 1 and None not in yes and unknown <= yes:
        return next(iter(yes))
    return None

class QualifiedStreets:
    def __init__(self, rules):
        self.by_place = defaultdict(set)
        self.by_base = defaultdict(set)
        self.exact = defaultdict(list)
        for rule in rules:
            z, street = clean(rule.get("PLZ")), clean(rule.get("Strasse"))
            self.exact[z, literal(street)].append(rule)
            match = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", street)
            if match:
                self.by_base[z, literal(match[1])].add(street)
                self.by_place[z, literal(match[1]), literal(match[2])].add(street)

    def qualified(self, plz, street, locality):
        hits = self.by_place.get((plz, literal(street), literal(locality)), set())
        return next(iter(hits)) if len(hits) == 1 else None

    def rules(self, plz, street):
        return self.exact.get((plz, literal(street)), []) + self.exact.get((plz, ""), [])

def propose(index, catalog, offices, plz, street, number, raw, judge, ags, allowed):
    """Fallback only, after old algorithm reports no office."""
    selected, method = index.streets.find(plz, street, ags)
    if method in {"strassenname_mehrdeutig", "alias_mehrdeutig"}:
        return None, "mehrdeutiger_alter_strassenabgleich", None
    qualified = catalog.qualified(plz, street, raw["ott"])
    variants = catalog.by_base.get((plz, literal(street)), set())
    if variants:
        if not (raw["ottschl"] and raw["strschl"] and raw["ott"] and qualified):
            return None, "ortsteil_nicht_eindeutig_bestaetigt", None
        # Do not silently override an existing unqualified street identity.
        if selected and literal(selected) != literal(qualified):
            return None, "direkte_und_ortsteilregel_konkurrieren", None
        chosen, reason = qualified, "amtlicher_ortsteilzusatz"
    elif selected:
        chosen, reason = selected, "regelpruefung_konservativ"
    else:
        return None, "keine_neue_strassenevidenz", None
    ref = safe_ref(catalog.rules(plz, chosen), number, judge)
    office = offices.get(ref)
    if office is None or office.get("BuFaNr") not in allowed or not office.get("Name"):
        return None, "keine_eindeutige_positive_regel", chosen
    return office.get("BuFaNr"), reason, chosen

def transform_hk(rows):
    """Transform original coordinates in batches via installed GDAL/PROJ."""
    groups=defaultdict(list)
    result={}
    for x in rows:
        zone=x["zone"].strip()
        xx,yy=float(x["ostwert"]),float(x["nordwert"])
        need(zone in {"32","33"} and math.isfinite(xx) and math.isfinite(yy),"Ungültige HK-Koordinate/Zone")
        groups[zone].append((x["oid"],xx,yy))
    for zone,values in groups.items():
        if zone=="32":
            result.update({oid:(xx,yy) for oid,xx,yy in values})
            continue
        inp="".join(f"{xx:.9f} {yy:.9f}\n" for _,xx,yy in values)
        out=subprocess.run(["gdaltransform","-s_srs","EPSG:25833","-t_srs","EPSG:25832"],
                           input=inp,text=True,capture_output=True,check=True)
        lines=out.stdout.splitlines()
        need(len(lines)==len(values),"HK-Reprojektion unvollständig")
        for (oid,_,_),line in zip(values,lines):
            coords=line.split()
            need(len(coords)==3,"Ungültige GDAL-Transformationsantwort")
            xx,yy=map(float,coords[:2])
            need(math.isfinite(xx) and math.isfinite(yy),"Ungültige reprojizierte HK-Koordinate")
            result[oid]=(xx,yy)
    need(len(result)==len(rows),"HK-OID bei Reprojektion nicht eindeutig")
    return result

def audit_addresses(raw, gemfa, cfg, geometries, point_sink=None):
    """Use original HK, not interpolated postcode or municipal centroid."""
    from . import gemfa_adresse, gemfa_flaechen
    xml=gemfa_adresse.load_export(str(gemfa),gemfa.stat().st_mtime_ns)
    idx,offices=gemfa_flaechen.index_rules(xml)
    catalog=QualifiedStreets(xml.findall("{*}AdressezustaendigkeitListe/*"))
    rows=defaultdict(list)
    seen=set()
    with raw.open(encoding="utf-8-sig",newline="") as f:
        for x in csv.DictReader(f,delimiter=";"):
            ags="".join(x[k] for k in ("landschl","regbezschl","kreisschl","gmdschl"))
            if ags not in cfg["cities"]:continue
            need(x["oid"] and x["oid"] not in seen,"Doppelte HK-OID")
            seen.add(x["oid"])
            rows[ags].append(x)
    reports={}
    for ags,city in cfg["cities"].items():
        districts,boundary=geometries[ags]
        gs=list(districts.values())
        tree=s.STRtree([x[-1] for x in gs])
        counts=Counter()
        by_district=defaultdict(Counter)
        matrix=Counter()
        cases=[]
        target=[]
        need(rows[ags],"Keine HK für "+ags)
        xy=transform_hk(rows[ags])
        s.prepare(boundary)
        for x in rows[ags]:
            num=x["hnr"].strip()+x["adz"].strip()
            xx,yy=xy[x["oid"]]
            point=s.Point(xx,yy)
            need(s.is_valid(point) and not point.is_empty,"Ungültige HK-Koordinate")
            inside=bool(boundary.covers(point))
            cand=[gs[i] for i in tree.query(point,predicate="intersects")]
            codes={v[1] for v in cand}
            legal=next(iter(codes)) if len(codes)==1 else None
            name=cand[0][0] if len(cand)==1 else None
            matched=gemfa_flaechen.assign(idx,offices,x["postplz"].strip(),x["str"].strip(),num,ags=ags)
            old=matched[0] if matched else None
            previous=old
            rule_method="bestehend"
            if old is None:
                old,rule_method,_=propose(idx,catalog,offices,x["postplz"].strip(),x["str"].strip(),
                                    gemfa_adresse.hausnummer(num),x,gemfa_adresse.regel_passt,ags,set(city["offices"]))
                if old:counts["konservativ_neue_gemfa_zuordnung"]+=1
            status=("kein_eindeutiger_stadtteil" if not legal else "gemfa_offen_kommunal_eindeutig" if not old
                    else "gleich" if old==legal else "widerspruch")
            counts[status]+=1
            by_district[name or "mehrdeutig_oder_ausserhalb"][status]+=1
            matrix[(old or "offen",legal or "offen")]+=1
            if not inside:counts["ausserhalb_vg25"]+=1
            if len(cand)!=1:counts["stadtteil_nicht_eindeutig"]+=1
            rec={"oid":x["oid"],"plz":x["postplz"],"strasse":x["str"],"hausnummer":num,
                 "hk_ortsteil":x["ott"],"stadtteil_polygon":name,"gemfa_bufa_alt":previous,"gemfa_bufa":old,"gemfa_methode":rule_method,"kommunal_bufa":legal,
                 "in_vg25":inside,"status":status}
            if point_sink is not None:
                point_sink(ags, {**rec, "source_id":x["oid"], "x":xx, "y":yy,
                                 "street_key":x["strschl"], "locality_key":x["ottschl"],
                                 "district_id":cand[0][3] if len(cand)==1 else None,
                                 "source_ags":ags})
            if status=="widerspruch" and len(cases)<50:cases.append(rec)
            if ags=="14511000" and norm(x["str"])==norm("Irkutsker Straße") and num=="141":target.append(rec)
        reports[ags]={"count":len(rows[ags]),"counts":dict(counts),
                      "districts":{k:dict(v) for k,v in sorted(by_district.items())},
                      "matrix":[{"gemfa":a,"kommunal":c,"anzahl":n} for (a,c),n in sorted(matrix.items())],
                      "conflict_examples":cases,"Irkutsker_Strasse_141":target}
        print("HK-Abgleich",ags,len(rows[ags]),dict(counts),flush=True)
    need(reports["14511000"]["count"]==39919,"Chemnitzer HK-Basis abweichend")
    return reports

def attrtable(conn, table, rows):
    conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, ags TEXT UNIQUE NOT NULL, bericht TEXT NOT NULL)")
    conn.executemany(f"INSERT INTO {table}(ags,bericht) VALUES (?,?)", [(a,b.compact(x)) for a,x in sorted(rows.items())])
    conn.execute("INSERT INTO gpkg_contents(table_name,data_type,identifier,description) VALUES (?,?,?,?)",
                 (table,"attributes",table,"Kommunale Quellen und Vergleich 1.1.5"))

def address_fingerprints():
    import os
    result=d.source_fingerprints()
    default=Path(__file__).resolve().parents[3]/"config/gemfa/aliases"
    folder=Path(os.environ.get("GEMFA_ALIAS_DIR",str(default)))
    for p in sorted(folder.glob("*/*.json")):
        result[str(p.resolve())]=b.sha(p)
    return result

def build(args):
    old,out,cfgpath,raw,archive=[Path(x).resolve() for x in (args.previous,args.output,args.config,args.addresses,args.archive)]
    cfg=b.read_json(cfgpath)
    config_hash=b.sha(cfgpath)
    fingerprints=address_fingerprints()
    need(cfg["version"]==VERSION and set(cfg["cities"])=={"14511000","14612000","14713000"} and not out.exists(),"Version/Ausgabe ungültig")
    oldh=checksum_dir(old)
    om=b.read_json(old/"manifest.json");oq=b.read_json(old/"qualitaetsbericht.json")
    need(om["version"]==oq["version"]=="1.1.4" and oq["status"]=="validierter_kandidat" and
         oq["gebietskulisse_zur_vg25_referenz_validiert_mit_toleranz"] and
         om["builder_sha256"]==oldh["finanzamt_rechtsgrundlagen.py"],"Ungültige Basis")
    src=om["sources"]; vg=Path(src["vg25_gemfa_release"]); gemfa=Path(src["gemfa"])
    vg_h,vm,vq=b.verify_release(vg)
    need(vg_h==src["vg25_gemfa_sha256"] and vg_h["VG25-GemFA.gpkg"]==cfg["vg_sha256"] and
         b.sha(gemfa)==src["gemfa_sha256"]==cfg["gemfa_sha256"] and b.sha(raw)==cfg["addresses_sha256"] and
         vq["gv_isys_stand"]==cfg["reference_date"],"Quellstand geändert")
    office_verify(gemfa,cfg)
    backend=b.geom_backend(vg/"build_vg25_gemfa.py")
    municipalities={x["AGS"]:s.from_wkb(backend.wkb(x["geometry_blob"])) for x in backend.gpkg_rows(vg/"VG25-GemFA.gpkg",b.MAIN,["AGS"])
                    if x["AGS"] in cfg["cities"]}
    need(set(municipalities)==set(cfg["cities"]) and all(d.valid(g) for g in municipalities.values()),"VG25-Städte nicht eindeutig")
    srcfile=old/"Finanzamtsgebiete-DE.gpkg"
    oldfa=h.read_features(srcfile,"finanzamtsgebiete",backend)
    oldopen=h.read_features(srcfile,"ungeklaerte_gebiete",backend)
    combined=h.read_features(srcfile,"gebietskulisse",backend)
    ids={p["gebiet_id"]:(p,g) for p,g in combined}
    for p,g in oldfa+oldopen:
        need(p["gebiet_id"] in ids and p==ids[p["gebiet_id"]][0] and g.equals(ids[p["gebiet_id"]][1]),"Basis Layer inkonsistent")
    used={p["gebiet_id"] for p,g in oldfa+oldopen}
    fixed=[(p,g) for p,g in combined if p["gebiet_id"] not in used]
    need(all(not p["bufa_nr"] for p,g in fixed),"Unbekannte Basisobjekte")
    total=oq["flaeche_epsg25832_m2"]
    h.check_coverage(combined,total)
    need(abs(sum(g.area for _,g in oldopen)-oq["offene_flaeche_m2"])<=TOL,"Offene Basisflächenbilanz")
    # New snapshots are separate per city; --snapshot-id replays exact archived bytes.
    ts=args.snapshot_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    need(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z",ts),"Snapshot-ID ungültig")
    law=archive/"rechtsquellen"/"fvwzuvo"/"snapshots"/ts
    if not args.snapshot_id:acquire_law(law,cfg)
    law_h=checksum_dir(law)
    legal_verify(law/"fvwzuvo.html",cfg)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fa115-",dir=out.parent) as tmp:
        temp=Path(tmp);folder=temp/"candidate";folder.mkdir()
        reports={}; sources={}; snapshots={}; newparts={}; maskparts={}; addresses={}
        district_features=[]; legal_features=[]; change_features=[]; rest_features=[]
        for ags,city in cfg["cities"].items():
            print("Kommunale Quelle:",city["name"],flush=True)
            snapshot=archive/"kommunal"/ags/"snapshots"/ts
            if not args.snapshot_id:acquire_city(snapshot,city)
            snapshots[ags]=(snapshot,checksum_dir(snapshot))
            working=temp/ags;working.mkdir()
            districts,source_report=read_districts(snapshot,city,working,backend)
            boundary=municipalities[ags]
            legal,mask,residual,revised,newopen,changes,report=partition_city(
                ags,city,districts,boundary,oldfa,oldopen,fixed,cfg["max_border_difference_fraction"])
            reports[ags]={**report,"source_validation":source_report}
            sources[ags]={"path":str(snapshot),"sha256":snapshots[ags][1],"manifest":source_report["source"]}
            addresses[ags]=(districts,boundary)
            newparts[ags]=(revised,newopen)
            maskparts[ags]=mask
            for key,(name,code,kind,sid,g) in sorted(districts.items()):
                district_features.append(d.feature("bezirk:"+ags+":"+sid,code,name,kind,METHOD,ags,1,"kommunal:"+ags+":"+ts,g))
            for code,g in legal.items():
                legal_features.append(d.feature("recht:"+ags+":"+code,code,city["offices"][code]["name"],
                      "allgemeiner_amtsbezirk_kandidat",METHOD,ags,1,"fvwzuvo:"+ts,g))
            for a,c,g in changes:
                change_features.append(d.feature("wechsel:"+ags+":"+a+":"+c,c,city["offices"][c]["name"],
                      "vorher:"+a,"legal_vs_basis",ags,1,"vergleich_v114:"+ts,g))
            if not residual.is_empty:
                rest_features.append(d.feature("rest:"+ags,None,city["name"],"kommunalgrenze_abweichend",
                     "boundary_residual",ags,1,"vg25_vs_kommunal:"+ts,residual))
            print("Stadtprüfung",ags, {k:v for k,v in report.items() if k not in ("wechselmatrix","topologie")},flush=True)
        # Rebuild affected BUFA only. All other features must stay spatially and
        # attributively identical; every difference of an affected BUFA is inside its own city.
        targets={code:ags for ags,city in cfg["cities"].items() for code in city["offices"]}
        dissolved=[]
        for p,g in oldfa:
            code=p["bufa_nr"]
            if code not in targets:
                dissolved.append((p,g));continue
            ags=targets[code];boundary=municipalities[ags]
            part=d.polygon(g.difference(boundary))
            result=d.union([part,newparts[ags][0][code]])
            need(d.valid(result) and result.symmetric_difference(g).difference(boundary).area<=TOL,"BUFA außerhalb Stadt verändert")
            props={**p,"geometry_status":"mixed","zuordnungsstatus":"kommunal_rechtsgrundlage_kandidat",
                "source_id":"vg25_gemfa_kommunal_fvwzuvo","methoden":b.compact(sorted(set(json.loads(p["methoden"]))|{METHOD})),
                "case_competence_verified":0,"finanzflaeche_ok":0}
            # Prior address counts describe archived evaluations, not coverage of new geometry.
            dissolved.append((props,result))
        need(set(targets)<={p["bufa_nr"] for p,g in dissolved},"BUFA nach Ableitung fehlt")
        unresolved=[]
        for p,g in oldopen:
            ags=p["ags"]
            if ags not in maskparts:unresolved.append((p,g));continue
            remains=d.polygon(g.difference(maskparts[ags]))
            if not remains.is_empty:unresolved.append((p,remains))
        current=dissolved+unresolved+fixed
        delta=h.check_coverage(current,total)
        # Verify open remainder per city, not just its global sum.
        for ags,(_,un) in newparts.items():
            got=d.union([g for p,g in unresolved if p["ags"]==ags])
            need(got.symmetric_difference(un).area<=TOL,"Offene Stadtfläche abweichend")
        assigned=sum(g.area for _,g in dissolved)
        open_area=sum(g.area for _,g in unresolved)
        added=oq["offene_flaeche_m2"]-open_area
        need(added>=-TOL and abs(assigned-oq["zugeordnet_epsg25832_m2"]-added)<=TOL,"Flächenbilanz Zuordnung")
        audit=audit_addresses(raw,gemfa,cfg,addresses)
        dst=folder/"Finanzamtsgebiete-DE.gpkg";shutil.copyfile(srcfile,dst)
        layers={"gebietskulisse":current,"finanzamtsgebiete":dissolved,"ungeklaerte_gebiete":unresolved,
                "kommunale_stadtteile":district_features,"kommunale_finanzamtsgebiete":legal_features,
                "kommunale_zuordnungswechsel":change_features,"kommunale_restflaechen":rest_features}
        for layer,feats in layers.items():d.export(dst,temp,layer,feats,backend)
        # Legacy per-source counts refer to 1.1.4 and cannot be subtracted from the
        # current area without re-intersection. Avoid presenting stale metrics as current.
        q={k:v for k,v in oq.items() if not (k.startswith("flaechenabdeckung_") or k in
            {"ohne_wiederhergestellte_basis_flaechenabdeckung_prozent","basiszuordnungen_unveraendert_erhalten",
             "gv_isys_vergleich_offene_gemeinden"})}
        q.update({"version":VERSION,"status":"validierter_kandidat","freigabe":False,"fachliche_finanzamtsfreigabe":False,
            "basis_version":"1.1.4","basis_offene_flaeche_m2":oq["offene_flaeche_m2"],"basis_offene_teilflaechen":len(oldopen),
            "basis_flaechenabdeckung_prozent":oq["flaechenabdeckung_prozent"],
            "zugeordnet_epsg25832_m2":assigned,"flaechenabdeckung_prozent":100*assigned/total,
            "offene_flaeche_m2":open_area,"offene_teilflaechen":len(unresolved),"reduzierung_offene_flaeche_m2":added,
            "kommunale_stadtteile":len(district_features),"kommunale_staedte":reports,
            "kommunale_adresspruefung":{a:{"count":x["count"],"counts":x["counts"]} for a,x in audit.items()},
            "zuordnungswechsel_m2":sum(x["zuordnungswechsel_m2"] for x in reports.values()),
            "ausserhalb_staedte_unveraendert":True,"partition_flaechendifferenz_m2":delta,
            "gebietskulisse_zur_vg25_referenz_validiert_mit_toleranz":True,
            "eindeutige_bufa":len(dissolved),"vereinigungen_geprueft":len(dissolved),
            "layer_counts":{**oq["layer_counts"],**{k:len(v) for k,v in layers.items()},"kommunalabgleich":len(reports),"kommunal_adressabgleich":len(audit)},
            "methodik":"1.1.4 außerhalb der drei Städte; kommunale Gebietsgrenzen + FVwZuVO innerhalb belegter Stadtteilmasken.",
            "historische_kennzahlen_hinweis":"Adress-/GV-/WFS-Kennzahlen aus 1.1.4 sind archivierte Befunde; oben genannte aktuelle Gesamtflächen sind neu berechnet.",
            "teilgebiete_layer":"Archiv 1.1.1; aktuelle Karte gebietskulisse; kommunale Teilflächen kommunale_finanzamtsgebiete"})
        # Source license metadata retained; Dresden redistribution terms require review.
        m={**om,"version":VERSION,"schema_version":6,"created_at":h.now(),"disclaimer":NOTE,
           "builder_sha256":b.sha(Path(__file__)),"sources":{**src,"previous_v114":str(old),
           "previous_v114_sha256":oldh,"kommunal_config_sha256":config_hash,"kommunale_quellen":sources,
           "fvwzuvo":{"path":str(law),"sha256":law_h,"citation":cfg["law"]["citation"]},
           "hauskoordinaten":{"path":str(raw),"sha256":b.sha(raw)},
           "adresscode_sha256":fingerprints},
           "method_config":{**om["method_config"],"kommunal_policy":"Replace within explicit municipal mask only; preserve original residual and outside; general districts only."}}
        with closing(sqlite3.connect(dst)) as conn:
            attrtable(conn,"kommunalabgleich",reports)
            attrtable(conn,"kommunal_adressabgleich",audit)
            for table,desc in (("kommunale_stadtteile","Originale kommunale Gliederung reprojiziert; inklusive außerhalb der VG25-Maske"),
                ("kommunale_finanzamtsgebiete","Abgeleitete allgemeine Amtsbezirke aus FVwZuVO und kommunaler Gliederung; Clip VG25"),
                ("kommunale_zuordnungswechsel","Vorherige und neue BUFA; auch zuvor offene Ergänzungen"),
                ("kommunale_restflaechen","VG25 ohne kommunale Quellabdeckung; bisherige Zuordnung bleibt"),
                ("teilgebiete","Archivierte Adressinterpolation 1.1.1; nicht aktuelle Endpartition")):
                conn.execute("UPDATE gpkg_contents SET description=? WHERE table_name=?",(desc,table))
            for k,v in {"manifest":m,"qualitaetsbericht":q,"hinweis":NOTE}.items():
                need(conn.execute("UPDATE datenstand SET wert=? WHERE schluessel=?",(b.compact(v),k)).rowcount==1,"Datenstand fehlt: "+k)
            conn.commit()
            need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not conn.execute("PRAGMA foreign_key_check").fetchall(),"GPKG Integrität")
        for name in sorted(oldh.keys()-{"Finanzamtsgebiete-DE.gpkg","manifest.json","qualitaetsbericht.json","offene_zuordnungen.json"}):
            shutil.copy2(old/name,folder/name)
        for name,value in (("manifest.json",m),("qualitaetsbericht.json",q),("kommunalabgleich.json",reports),
                            ("kommunal-adressabgleich.json",audit),("offene_zuordnungen.json",[p for p,g in unresolved])):
            b.write_json(folder/name,value)
        shutil.copy2(Path(__file__),folder/Path(__file__).name)
        shutil.copy2(cfgpath,folder/cfgpath.name)
        need(b.sha(cfgpath)==config_hash and address_fingerprints()==fingerprints and checksum_dir(old)==oldh and b.verify_release(vg)[0]==vg_h and b.sha(gemfa)==cfg["gemfa_sha256"] and
             b.sha(raw)==cfg["addresses_sha256"] and checksum_dir(law)==law_h and
             all(checksum_dir(path)==hashes for path,hashes in snapshots.values()),"Quellen während Lauf verändert")
        h.write_sums(folder);checksum_dir(folder)
        need(not out.exists(),"Ausgabe existiert inzwischen");folder.rename(out)
    print(json.dumps({k:v for k,v in q.items() if k!="kommunale_staedte"},ensure_ascii=False,indent=2),flush=True)
    print("DATEI:",out/"Finanzamtsgebiete-DE.gpkg",flush=True)
    return q

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",action="version",version=VERSION)
    sub=p.add_subparsers(dest="command",required=True)
    run=sub.add_parser("build")
    for k in ("previous","output","config","archive","addresses"):
        run.add_argument("--"+k,required=True,type=Path)
    run.add_argument("--snapshot-id",help="Wiederholung mit vorhandenen unveränderten Quellarchiven")
    build(p.parse_args(argv))
if __name__=="__main__":main()
