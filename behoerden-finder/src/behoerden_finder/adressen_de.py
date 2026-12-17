"""Internal DEV address inventory, independent of jurisdiction geometries."""
import argparse
import csv
import gzip
import zipfile
import xml.etree.ElementTree as ET
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path("/opt/behoerdenfinder-dev/geodaten/adressen")
STATES = dict(zip(("01","02","03","04","05","06","07","08","09","10","11","12","13","14","15","16"),
                  ("sh","hh","ni","hb","nw","he","rp","bw","by","sl","be","bb","mv","sn","st","th")))
BERLIN = {"state":"11","source":"Adressen Berlin (Amt für Statistik Berlin-Brandenburg)",
          "url":"https://gdi.berlin.de/services/wfs/adressen_berlin",
          "metadata_url":"https://daten.berlin.de/datensaetze/adressen-berlin-wfs-634ab8ba",
          "license":"dl-de/zero-2-0","attribution":"Amt für Statistik Berlin-Brandenburg",
          "format":"geojson","crs":4326,
          "fields":{"source_id":"adressid","plz":"plz","strasse":"str_name",
                    "hausnummer":"hnr","hausnummerzusatz":"hnr_zusatz",
                    "strassenschluessel":"str_nr","datenstand":"adr_datum"},
          "constants":{"ags":"11000000","ars":"110000000000","ort":"Berlin"}}
SAXONY = {"state":"14","source":"Amtliche Hauskoordinaten Sachsen",
          "url":"https://geocloud.landesvermessung.sachsen.de/public.php/dav/files/B3HnXbDDgAkw69a/hk_sn_ascii.zip",
          "metadata_url":"https://www.geodaten.sachsen.de/downloadbereich-hauskoordinaten-4172.html",
          "license":"dl-de/by-2-0","attribution":"Landesamt für Geobasisinformation Sachsen (GeoSN)",
          "format":"csv","crs":25833,"delimiter":";","encoding":"utf-8-sig",
          "x":"ostwert","y":"nordwert","zone_field":"zone","zone":"33",
          "concat_fields":{"_ags":["landschl","regbezschl","kreisschl","gmdschl"]},
          "fields":{"source_id":"oid","ags":"_ags","plz":"postplz","ort":"postonm",
                    "strasse":"str","strassenschluessel":"strschl","hausnummer":"hnr",
                    "hausnummerzusatz":"adz"}}
BRANDENBURG = {"state":"12","source":"Gazetteer Brandenburg/Berlin – Hauskoordinaten (LGB)",
          "url":"https://ogc-api.geobasis-bb.de/datasets/gaz/collections/Hauskoordinaten/items?bulk=true&f=json",
          "metadata_url":"https://geoportal.brandenburg.de/gs-json/xml?fileid=51600a1d-c7a3-4211-aff8-e94fb7dc166d",
          "license":"dl-de/by-2-0","attribution":"Landesvermessung und Geobasisinformation Brandenburg (LGB)",
          "format":"geojson","crs":4326,"state_field":"landschluessel",
          "allowed_states":["11","12"],"fields":{"source_id":"id","ags":"gemeindeschluessel",
            "plz":"post_plz","ort":"post_ortsname","strasse":"strassenname",
            "strassenschluessel":"strassenschluessel","hausnummer":"hnr",
            "hausnummerzusatz":"adz","datenstand":"akt"}}
NRW = {"state":"05","source":"Gebäudereferenzen NRW (ALKIS)",
          "url":"https://www.opengeodata.nrw.de/produkte/geobasis/lk/akt/gebref_txt/gebref_EPSG25832_ASCII.zip",
          "metadata_url":"https://www.distributions.informationgrid.eu/trefferanzeige?docuuid=172a0ba8-d470-47c1-ac89-b85f8190ac7e",
          "license":"dl-de/zero-2-0","attribution":"Geobasis NRW",
          "format":"csv","crs":25832,"delimiter":";","encoding":"utf-8-sig",
          "fieldnames":"nba oid qua landschl land regbezschl regbez kreisschl kreis gmdschl gmd ottschl ott strschl str hnr adz zone ostwert nordwert akt".split(),
          "x":"ostwert","y":"nordwert","zone_field":"zone","zone":"32",
          "concat_fields":{"_ags":["landschl","regbezschl","kreisschl","gmdschl"]},
          "fields":{"source_id":"oid","ags":"_ags","ort":"gmd","strasse":"str",
                    "strassenschluessel":"strschl","hausnummer":"hnr",
                    "hausnummerzusatz":"adz","datenstand":"akt"}}
HESSEN = {"state":"06","source":"Georeferenzierte Gebäudeadressen Hessen (ALKIS NAS)",
          "url":"https://gds.hessen.de/INTERSHOP/web/WFS/HLBG-Geodaten-Site/de_DE/-/EUR/ViewDownloadcenter-Start?",
          "metadata_url":"https://hvbg.hessen.de/liegenschaftskataster/hauskoordinaten",
          "license":"dl-de/zero-2-0","attribution":"Hessische Verwaltung für Bodenmanagement und Geoinformation",
          "format":"nas_zip","crs":25832,"nas_namespace":"http://www.adv-online.de/namespaces/adv/gid/7.1",
          "fields":{"source_id":"oid","ags":"ags","strassenschluessel":"strassenschluessel",
                    "hausnummer":"hausnummer","hausnummerzusatz":"adressierungszusatz"},
          "constants":{"datenstand":"2026-12-02"}}
MV = {"state":"13","source":"Hauskoordinaten light MV (ALKIS)",
          "url":"https://www.geodaten-mv.de/dienste/alkis_hklight_download?index=0&dataset=b0828575-fe32-49bb-a703-d74e415a979c&file=HKlight.zip",
          "service_feed":"https://www.geodaten-mv.de/dienste/alkis_hklight_atom",
          "dataset_feed":"https://www.geodaten-mv.de/dienste/alkis_hklight_atom?type=dataset&id=b0828575-fe32-49bb-a703-d74e415a979c",
          "metadata_url":"https://www.distributions.informationgrid.eu/trefferanzeige?docuuid=c98aabe6-579f-4357-9f99-50e660072f38",
          "license":"CC-BY-4.0","attribution":"© GeoBasis-DE/M-V",
          "format":"csv","crs":25833,"delimiter":";","encoding":"utf-8-sig",
          "fieldnames":"nba oid qua landschl land regbezschl regbez kreisschl kreis gmdschl gmd ottschl ott strschl str hnr adz zone ostwert nordwert postplz postonm postonmzus postott poststr akt".split(),
          "x":"ostwert","y":"nordwert","zone_field":"zone","zone":"33",
          "concat_fields":{"_ags":["landschl","regbezschl","kreisschl","gmdschl"]},
          "fields":{"source_id":"oid","ags":"_ags","ort":"gmd","strasse":"str",
                    "strassenschluessel":"strschl","hausnummer":"hnr",
                    "hausnummerzusatz":"adz","plz":"postplz","datenstand":"akt"}}
ST = {**{k:v for k,v in MV.items() if k not in ("service_feed","dataset_feed")},
      "state":"15","source":"Gebäudereferenzen Sachsen-Anhalt (ALKIS)",
      "url":"https://www.geodatenportal.sachsen-anhalt.de/gfds/de/gdp-open-data.html",
      "metadata_url":"https://geodatenportal.sachsen-anhalt.de/gfds/de/gdp-amtliche-hauskoordinaten-lsa.html",
      "download_method":"manual_portal_zip","license":"dl-de/by-2-0",
      "attribution":"Landesamt für Vermessung und Geoinformation Sachsen-Anhalt",
      "crs":25832,"zone":"32"}
HH = {"state":"02","source":"ALKIS-Adressen Hamburg (GML-Landesprofil)",
      "url":"https://daten-hamburg.de/opendata/ALKIS_Adressen/ALKIS_Adressen_HH_2026-04-03.zip",
      "metadata_url":"https://suche.transparenz.hamburg.de/dataset/alkis-adressen-hamburg26",
      "license":"dl-de/by-2-0","attribution":"Freie und Hansestadt Hamburg, LGV",
      "download_method":"dated_zip_from_portal","format":"gml","crs":25832,
      "feature_namespace":"http://www.safe.com/gml/fme","feature_name":"adressen",
      "member_name":"featureMember","collection_name":"FeatureCollection",
      "fields":{"source_id":"id","strassenschluessel":"strasse","strasse":"strname",
                "hausnummer":"hausnr","hausnummerzusatz":"zusatz","plz":"plz","ort":"portsname"},
      "constants":{"ags":"02000000","ars":"020000000000","datenstand":"2026-04-03"},
      "identifier_note":"GML export identifier; persistence across deliveries unverified",
      "derived_fields":["ags","ars"],"date_note":"delivery filename date"}
SH = {"state":"01","source":"Hauskoordinaten aus ALKIS ohne PLZ-Abgleich Schleswig-Holstein",
      "url":"https://geodaten.schleswig-holstein.de/gaialight-sh/_apps/dladownload/dl-hk_alkis.html",
      "metadata_url":"https://www.schleswig-holstein.de/DE/landesregierung/ministerien-behoerden/LVERMGEOSH/Service/serviceGeobasisdaten/geodatenService_Geobasisdaten_sonstigeDaten",
      "license":"CC-BY-4.0","attribution":"©GeoBasis-DE/LVermGeo SH/CC BY 4.0 (Quelle verändert)",
      "license_url":"https://geodaten.schleswig-holstein.de/gaialight-sh/_apps/dladownload/lizenz.html",
      "download_method":"manual_portal_nested_zip","format":"csv","crs":25832,
      "delimiter":";","encoding":"utf-8-sig",
      "fieldnames":"nba oid qua landschl land regbezschl regbez kreisschl kreis gmdschl gmd ottschl ott strschl str hnr adz zone ostwert nordwert postplz postonm postonmzus postott".split(),
      "x":"ostwert","y":"nordwert","zone_field":"zone","zone":"32",
      "concat_fields":{"_ags":["landschl","regbezschl","kreisschl","gmdschl"]},
      "fields":{"source_id":"oid","ags":"_ags","ort":"gmd","strasse":"str",
                "strassenschluessel":"strschl","hausnummer":"hnr","hausnummerzusatz":"adz","plz":"postplz"},
      "invalid_plz_policy":"null_and_report",
      "plz_note":"ALKIS-Information, nicht mit Deutsche Post AG abgeglichen",
      "format_description":"Datenformat_HK_aus_ALKIS_ohne_PLZ_Abgleich_04_2023.pdf"}
FIELDS = ("source_id","ags","ars","plz","ort","strasse","strassenschluessel",
          "hausnummer","hausnummerzusatz","datenstand")


def text(value):
    return str(value).strip() if value is not None and str(value).strip() else None


def normalize(props, xy, config, project):
    fields = config["fields"]
    values = {k:text(props.get(fields[k])) if k in fields else
              text(config.get("constants",{}).get(k)) for k in FIELDS}
    # Incomplete address attributes are source facts, not corrupt geometries.
    if not values["source_id"]:
        raise ValueError("Originalidentifikator fehlt")
    if values["plz"] and not re.fullmatch(r"[0-9]{5}",values["plz"]):
        if config.get("invalid_plz_policy")=="null_and_report":
            values["plz"]=None
        else:
            raise ValueError("Ungültige PLZ")
    for k,n in (("ags",8),("ars",12)):
        v=values[k]
        if v and (not re.fullmatch(r"[0-9]{"+str(n)+r"}",v) or not v.startswith(config["state"])):
            raise ValueError("Ungültiger "+k)
    x,y=project(float(xy[0]),float(xy[1]))
    if not (math.isfinite(x) and math.isfinite(y) and 5<x<16 and 47<y<56):
        raise ValueError("Koordinate außerhalb plausibler Deutschlandgrenzen")
    return (*[values[k] for k in FIELDS],x,y)


def nas_records(path, config):
    adv="{"+config["nas_namespace"]+"}"
    gml="{http://www.opengis.net/gml/3.2}"
    wfs="{http://www.opengis.net/wfs/2.0}"
    with zipfile.ZipFile(path) as archive:
        members=[n for n in archive.namelist() if n.lower().endswith(".xml")]
        if len(members)!=1:
            raise ValueError("Genau eine NAS-XML-Lieferung erwartet")
        with archive.open(members[0]) as stream:
            stack=[]
            for event,elem in ET.iterparse(stream,events=("start","end")):
                if event=="start":
                    stack.append(elem)
                    if len(stack)==1 and elem.tag!=adv+"AX_NutzerbezogeneBestandsdatenaktualisierung_NBA":
                        raise ValueError("Unerwarteter NAS-Dokumenttyp")
                    if elem.tag in {wfs+"Update",wfs+"Delete",wfs+"Replace"}:
                        raise ValueError("Keine reine Insert-Lieferung")
                    continue
                if elem.tag==adv+"AX_GeoreferenzierteGebaeudeadresse":
                    if len(stack)<2 or stack[-2].tag!=wfs+"Insert":
                        raise ValueError("Adressobjekt außerhalb Insert")
                    p={k:elem.findtext(adv+k) for k in ("land","regierungsbezirk","kreis","gemeinde","strassenschluessel","hausnummer","adressierungszusatz")}
                    parts=[p[k] for k in ("land","regierungsbezirk","kreis","gemeinde")]
                    if not all(v and re.fullmatch(r"[0-9]+",v) for v in parts) or [len(v) for v in parts]!=[2,1,2,3]:
                        raise ValueError("Ungültige AGS-Bestandteile")
                    p["ags"]="".join(parts)
                    p["oid"]=elem.get(gml+"id")
                    if elem.findtext(gml+"identifier")!="urn:adv:oid:"+str(p["oid"]):
                        raise ValueError("Widersprüchliche NAS-Identifikatoren")
                    point=elem.find(adv+"position/"+gml+"Point")
                    if point is None or point.get("srsName")!="urn:adv:crs:ETRS89_UTM32":
                        raise ValueError("Unerwartetes NAS-Koordinatenreferenzsystem")
                    xy=(point.findtext(gml+"pos") or "").split()
                    if len(xy)!=2:
                        raise ValueError("NAS-Punkt muss zwei Koordinaten enthalten")
                    yield p,xy
                    stack[-2].remove(elem)
                    elem.clear()
                elif elem.tag==wfs+"Insert":
                    if len(elem):
                        raise ValueError("Unerwartete Objektart im NAS-Insert")
                    stack[-2].remove(elem)
                    elem.clear()
                stack.pop()


def gml_records(path, config):
    f="{"+config["feature_namespace"]+"}"
    g="{http://www.opengis.net/gml}"
    feature=f+config["feature_name"]
    member=f+config["member_name"]
    stack=[]
    for event,elem in ET.iterparse(path,events=("start","end")):
        if event=="start":
            stack.append(elem)
            if len(stack)==1 and elem.tag!=f+config["collection_name"]:
                raise ValueError("Unerwartete GML-Collection")
            continue
        if elem.tag==feature:
            if len(stack)<2 or stack[-2].tag!=member:
                raise ValueError("GML-Feature außerhalb featureMember")
            points=elem.findall(".//"+g+"Point")
            if len(points)!=1 or elem.find(".//"+g+"MultiPoint") is not None:
                raise ValueError("Genau eine Point-Geometrie erwartet")
            point=points[0]
            if point.get("srsName")!="EPSG:"+str(config["crs"]):
                raise ValueError("Unerwartetes GML-CRS")
            xy=(point.findtext(g+"pos") or "").split()
            if len(xy)!=2:
                raise ValueError("Genau zwei Koordinaten erwartet")
            props={k:elem.findtext(f+k) for k in config["fields"].values() if k!="id"}
            props["id"]=elem.get(g+"id")
            yield props,xy
            stack[-2].remove(elem)
            elem.clear()
        elif elem.tag==member:
            if len(elem):
                raise ValueError("Unerwarteter GML-Featuretyp")
            stack[-2].remove(elem)
            elem.clear()
        stack.pop()


def records(path, config):
    if config["format"]=="gml":
        yield from gml_records(path,config)
        return
    if config["format"]=="nas_zip":
        yield from nas_records(path,config)
        return
    opener = gzip.open if path.suffix==".gz" else open
    if config["format"]=="geojson":
        import ijson
        with opener(path,"rb") as stream:
            kind=next(ijson.items(stream,"type"),None)
            if kind!="FeatureCollection":
                raise ValueError("FeatureCollection erwartet")
        with opener(path,"rb") as stream:
            for f in ijson.items(stream,"features.item",use_float=True):
                g=f.get("geometry") or {}
                yield f.get("properties") or {},g.get("coordinates") if g.get("type")=="Point" else None
        return
    with opener(path,"rt",encoding=config.get("encoding","utf-8-sig"),newline="") as stream:
        if config["format"]=="csv":
            reader=csv.DictReader(stream,fieldnames=config.get("fieldnames"),delimiter=config.get("delimiter",";"))
            required=(set(config["fields"].values())-set(config.get("concat_fields",{})))|{config["x"],config["y"]}
            required.update(c for cols in config.get("concat_fields",{}).values() for c in cols)
            if config.get("zone_field"):
                required.add(config["zone_field"])
            if not required.issubset(reader.fieldnames or []):
                raise ValueError("CSV-Spalten fehlen: "+str(required-set(reader.fieldnames or [])))
            for row in reader:
                if None in row or any(v is None for v in row.values()):
                    raise ValueError("Unerwartete CSV-Spaltenanzahl")
                for target, columns in config.get("concat_fields",{}).items():
                    parts=[row.get(c) for c in columns]
                    row[target]="".join(parts) if all(p is not None and p.isdigit() for p in parts) else None
                if config.get("zone_field") and row.get(config["zone_field"])!=config["zone"]:
                    raise ValueError("Unerwartete UTM-Zone: "+str(row.get(config["zone_field"])))
                yield row,(row[config["x"]],row[config["y"]])
        else:
            raise ValueError("Unbekanntes Format")


def schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.adressen_de (
      bundesland text NOT NULL, source_id text NOT NULL, ags text, ars text, plz text,
      ort text, strasse text, strassenschluessel text, hausnummer text,
      hausnummerzusatz text, datenstand text, geom geometry(Point,4326) NOT NULL,
      quelle text NOT NULL, lizenz text NOT NULL, PRIMARY KEY(bundesland,source_id))""")
    conn.execute("ALTER TABLE behoerden.adressen_de ALTER COLUMN strasse DROP NOT NULL, ALTER COLUMN hausnummer DROP NOT NULL")
    conn.execute("""CREATE TABLE IF NOT EXISTS behoerden.adressen_de_import (
      bundesland text PRIMARY KEY, metadata jsonb NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS adressen_de_geom_idx ON behoerden.adressen_de USING gist(geom)")
    conn.execute("CREATE INDEX IF NOT EXISTS adressen_de_ags_idx ON behoerden.adressen_de(ags)")
    conn.execute("CREATE INDEX IF NOT EXISTS adressen_de_plz_idx ON behoerden.adressen_de(plz)")


def import_file(path, config, dsn=None, expected=None, expected_total=None, reference_counts=None):
    from behoerden_resolver.db import connect
    from psycopg.types.json import Jsonb
    from pyproj import Transformer
    state=config["state"]
    if state not in STATES or not all(config.get(k) for k in ("source","url","license","attribution","format","crs","fields")):
        raise ValueError("Vollständiges Quellenprofil erforderlich")
    if config["license"] not in ("dl-de/zero-2-0","dl-de/by-2-0","CC-BY-4.0","CC0-1.0"):
        raise ValueError("Nur dokumentierte offene Lizenzen zugelassen")
    folder=ROOT/("de."+STATES[state])
    folder.mkdir(parents=True,exist_ok=True)
    sha=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            sha.update(chunk)
    project=Transformer.from_crs(config["crs"],4326,always_xy=True).transform
    counts=Counter()
    errors=Counter()
    invalid_plz_details=[]
    municipality_counts=Counter()
    print("Import:",state,path,flush=True)
    with connect(dsn) as conn:
        schema(conn)
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("adressen_de:"+state,))
        conn.execute("""CREATE TEMP TABLE adr_stage (
          source_id text PRIMARY KEY, ags text, ars text, plz text, ort text,
          strasse text, strassenschluessel text, hausnummer text, hausnummerzusatz text,
          datenstand text, x double precision, y double precision) ON COMMIT DROP""")
        with conn.cursor().copy("COPY adr_stage FROM STDIN") as copy:
            for props,xy in records(path,config):
                counts["source_total"]+=1
                if config.get("state_field"):
                    land=text(props.get(config["state_field"]))
                    if land not in config.get("allowed_states",[state]):
                        raise ValueError("Unerwarteter Länderschlüssel: "+str(land))
                    if land!=state:
                        counts["excluded_other_state"]+=1
                        continue
                counts["read"]+=1
                try:
                    row=normalize(props,xy,config,project)
                except (ValueError,TypeError,IndexError) as exc:
                    errors[str(exc)[:150]]+=1
                    continue
                raw_plz=text(props.get(config["fields"].get("plz")))
                if raw_plz and row[3] is None:
                    counts["invalid_plz_normalized"]+=1
                    invalid_plz_details.append({"source_row":counts["source_total"],"source_id":row[0],"ags":row[1],"original_plz":raw_plz,"normalized_plz":None})
                copy.write_row(row)
                if reference_counts is not None:
                    municipality_counts[row[1]]+=1
                counts["accepted"]+=1
                counts["without_plz"]+=int(row[3] is None)
                counts["without_ags"]+=int(row[1] is None)
                counts["without_ars"]+=int(row[2] is None)
                counts["without_street"]+=int(row[5] is None)
                counts["without_house_number"]+=int(row[7] is None)
                counts["address_fields_complete"]+=int(all(row[i] is not None for i in (3,5,7)))
                counts["address_fields_incomplete"]+=int(any(row[i] is None for i in (3,5,7)))
                if counts["read"]%50000==0:
                    print("Gelesen:",counts["read"],"akzeptiert:",counts["accepted"],flush=True)
        if expected_total is not None and counts["source_total"]!=expected_total:
            raise ValueError("Gesamtzahl der Quelldatei stimmt nicht: "+str(dict(counts)))
        if expected is not None and counts["read"]!=expected:
            raise ValueError("Quellanzahl stimmt nicht: "+str(dict(counts)))
        if not counts["accepted"] or counts["accepted"]!=counts["read"]:
            raise ValueError("Import abgebrochen, keine Bestandsänderung: "+str(dict(counts))+" "+str(dict(errors)))
        if reference_counts is not None:
            mismatch={k:{"expected":reference_counts.get(k,0),"actual":municipality_counts.get(k,0)}
                      for k in sorted(set(reference_counts)|set(municipality_counts),key=str)
                      if reference_counts.get(k,0)!=municipality_counts.get(k,0)}
            if mismatch:
                raise ValueError("Gemeindereferenzzahlen stimmen nicht: "+str(mismatch))
            counts["municipalities_verified"]=len(reference_counts)
            print("Gemeindereferenzzahlen bestätigt:",len(reference_counts),flush=True)
        # Reject cross-state coordinates rather than silently assigning them.
        # AGS from source stays nullable; no fabricated administrative identifiers.
        conn.execute("""CREATE TEMP TABLE adr_state ON COMMIT DROP AS
          SELECT ST_UnaryUnion(ST_Collect(geom)) AS g FROM behoerden.boundaries
          WHERE source_id='vg25_gem' AND left(properties->>'ags',2)=%s""",(state,))
        print("Landesgrenze prüfen:",state,flush=True)
        conn.execute("""CREATE TEMP TABLE adr_state_parts ON COMMIT DROP AS
          SELECT ST_Subdivide(g,256) AS g FROM adr_state WHERE g IS NOT NULL""")
        conn.execute("CREATE INDEX adr_state_parts_gix ON adr_state_parts USING gist(g)")
        conn.execute("ANALYZE adr_state_parts")
        outside=conn.execute("""SELECT count(*) AS n FROM adr_stage a
          WHERE NOT EXISTS (SELECT 1 FROM adr_state_parts s
            WHERE s.g && ST_SetSRID(ST_Point(a.x,a.y),4326)
              AND ST_Covers(s.g,ST_SetSRID(ST_Point(a.x,a.y),4326)))""").fetchone()["n"]
        counts["outside_vg25"]=outside
        # Preserve source points (boundary vintages may differ); report, not silently discard.
        if outside/max(1,counts["accepted"])>.01:
            raise ValueError("Mehr als 1 % außerhalb VG25-Landesgrenze; Profil prüfen")
        print("Landesbestand speichern:",state,flush=True)
        conn.execute("DELETE FROM behoerden.adressen_de WHERE bundesland=%s",(state,))
        conn.execute("""INSERT INTO behoerden.adressen_de
          SELECT %s,source_id,ags,ars,plz,ort,strasse,strassenschluessel,hausnummer,
            hausnummerzusatz,datenstand,ST_SetSRID(ST_Point(x,y),4326),%s,%s FROM adr_stage""",
          (state,config["source"],config["license"]))
        meta={"state":state,"source":config,"sha256":sha.hexdigest(),"file":str(path),
              "imported_at":datetime.now(timezone.utc).isoformat(),"counts":dict(counts),
              "complete":None,"expected_source_count":expected,
              "quality_issues":{"invalid_plz":invalid_plz_details}}
        conn.execute("""INSERT INTO behoerden.adressen_de_import VALUES (%s,%s)
          ON CONFLICT(bundesland) DO UPDATE SET metadata=excluded.metadata""",(state,Jsonb(meta)))
    (folder/"import.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(meta,ensure_ascii=False,indent=2),flush=True)


def status(dsn=None):
    from behoerden_resolver.db import connect
    with connect(dsn) as conn:
        if not conn.execute("SELECT to_regclass('behoerden.adressen_de_import') AS t").fetchone()["t"]:
            rows=[]
        else:
            rows=conn.execute("SELECT bundesland,metadata FROM behoerden.adressen_de_import ORDER BY bundesland").fetchall()
    known={r["bundesland"]:r["metadata"] for r in rows}
    return {"states":[{"state":k,"code":"de."+v,"import":known.get(k)} for k,v in STATES.items()],
            "imported_states":len(known),"total_addresses":sum(m["counts"]["accepted"] for m in known.values()),
            "national_complete":False}


def read_nrw_reference(path):
    counts={}
    with path.open(encoding="utf-8-sig",newline="") as stream:
        for row in csv.DictReader(stream,delimiter=";"):
            ags="".join(row[k] for k in ("landschl","regbezschl","kreisschl","gmdschl"))
            if not re.fullmatch(r"05[0-9]{6}",ags) or ags in counts:
                raise ValueError("Ungültiger oder doppelter Referenz-AGS: "+ags)
            counts[ags]=int(row["count"])
            if counts[ags]<=0:
                raise ValueError("Ungültige Referenzanzahl: "+ags)
    if not counts:
        raise ValueError("Leere Gemeindereferenzdatei")
    return counts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    sub=parser.add_subparsers(dest="action",required=True)
    b=sub.add_parser("berlin")
    b.add_argument("--file",type=Path,default=Path("/opt/behoerdenfinder-dev/geodaten/berlin/adressen-berlin.geojson"))
    b.add_argument("--expected",type=int,default=403303)
    sn=sub.add_parser("sachsen")
    sn.add_argument("--file",type=Path,required=True)
    sn.add_argument("--expected",type=int)
    bb=sub.add_parser("brandenburg")
    bb.add_argument("--file",type=Path,required=True)
    bb.add_argument("--expected",type=int,required=True)
    bb.add_argument("--expected-total",type=int,required=True)
    nw=sub.add_parser("nrw")
    nw.add_argument("--file",type=Path,required=True)
    nw.add_argument("--reference",type=Path,required=True)
    nw.add_argument("--expected",type=int,required=True)
    he=sub.add_parser("hessen")
    he.add_argument("--file",type=Path,required=True)
    he.add_argument("--expected",type=int,required=True)
    mv=sub.add_parser("mv")
    mv.add_argument("--file",type=Path,required=True)
    mv.add_argument("--expected",type=int,required=True)
    st=sub.add_parser("st")
    st.add_argument("--file",type=Path,required=True)
    st.add_argument("--expected",type=int,required=True)
    hh=sub.add_parser("hamburg")
    hh.add_argument("--file",type=Path,required=True)
    hh.add_argument("--expected",type=int,required=True)
    sh=sub.add_parser("sh")
    sh.add_argument("--file",type=Path,required=True)
    sh.add_argument("--info",type=Path,required=True)
    sh.add_argument("--expected",type=int)
    i=sub.add_parser("import")
    i.add_argument("--file",type=Path,required=True)
    i.add_argument("--profile",type=Path,required=True)
    i.add_argument("--expected",type=int)
    sub.add_parser("status")
    args=parser.parse_args()
    if args.action=="status":
        print(json.dumps(status(args.dsn),ensure_ascii=False,indent=2))
    else:
        config=BERLIN if args.action=="berlin" else dict(SAXONY) if args.action=="sachsen" else BRANDENBURG if args.action=="brandenburg" else NRW if args.action=="nrw" else HESSEN if args.action=="hessen" else MV if args.action=="mv" else ST if args.action=="st" else HH if args.action=="hamburg" else SH if args.action=="sh" else json.loads(args.profile.read_text())
        if args.action=="sachsen":
            match=re.fullmatch(r"hk_sn_adressen_(\d{4})(\d{2})(\d{2})\.txt",args.file.name)
            if match:
                config["constants"]={"datenstand":"-".join(match.groups())}
        if args.action=="sh":
            info=args.info.read_text(encoding="utf-8-sig")
            count=re.search(r"^Anzahl der HK:\s*(\d+)\s*$",info,re.M)
            date=re.search(r"^Auslesedatum:\s*(\d{4}-\d{2}-\d{2})\s*$",info,re.M)
            if not count or not date or not re.search(r"^Land:\s*SH\s*$",info,re.M) or not re.search(r"EPSG-Code\s+25832\b",info):
                raise ValueError("Ungültige SH-Bestandsinformation")
            if args.expected is not None and args.expected!=int(count.group(1)):
                raise ValueError("SH-Referenzanzahl widerspricht --expected")
            args.expected=int(count.group(1))
            config=dict(config)
            config["constants"]={"datenstand":date.group(1)}
            config["date_note"]="Auslesedatum laut amtlicher Begleitdatei"
            config["reference_file"]=str(args.info)
            config["reference_sha256"]=hashlib.sha256(args.info.read_bytes()).hexdigest()
        reference=None
        if args.action=="nrw":
            reference=read_nrw_reference(args.reference)
            if sum(reference.values())!=args.expected:
                raise ValueError("Referenzsumme stimmt nicht: "+str(sum(reference.values())))
            config=dict(config)
            config["reference_file"]=str(args.reference)
            config["reference_sha256"]=hashlib.sha256(args.reference.read_bytes()).hexdigest()
        import_file(args.file,config,args.dsn,args.expected,getattr(args,"expected_total",None),reference)


if __name__=="__main__":
    main()
