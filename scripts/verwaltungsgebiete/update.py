#!/usr/bin/env python3
"""DEV 0.8.0: Quellen- und Aktualitätsprüfung; keine Bestandsaktivierung."""
import argparse
import datetime as dt
import fcntl
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urljoin,urlsplit
from xml.etree import ElementTree as ET
import zipfile

from release import STATES, current_id, parse_sums, digest_file, sha, relative, state_status
from probe_wfs import probe
from download_wfs import download

import archive_sources as archival

VERSION="1.1.1"
HEX=re.compile(r"[a-f0-9]{64}")
RUN=re.compile(r"\d{8}T\d{6}(?:\d{6})?Z")
DEST_HOSTS={"www.destatis.de","destatis.de"}
BZST_HOSTS={"www.bzst.de","bzst.de"}
BKG_HOSTS={"daten.gdz.bkg.bund.de"}

def utc(): return dt.datetime.now(dt.timezone.utc).isoformat()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def read(p): return json.loads(p.read_text(encoding="utf-8"))
def write(p,obj):
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+"\n",encoding="utf-8")

def allowed_url(url,hosts):
    u=urlsplit(url)
    require(u.scheme=="https" and u.hostname in hosts and not u.username and not u.password and u.port in (None,443),
            f"Nicht zugelassene Quellen-URL: {url}")
    return url

class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.links=[]; self.cur=None; self.base=None; self.text=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=="base" and attrs.get("href"): self.base=attrs["href"]
        if tag=="a" and attrs.get("href"):
            self.cur=[attrs["href"],attrs.get("title",""),[]]
    def handle_data(self,data):
        self.text.append(data)
        if self.cur: self.cur[2].append(data)
    def handle_endtag(self,tag):
        if tag=="a" and self.cur:
            self.links.append((self.cur[0],self.cur[1]+" "+" ".join(self.cur[2]))); self.cur=None

def page_links(path,url,hosts):
    p=Links(); p.feed(path.read_text(encoding="utf-8",errors="replace"))
    base=urljoin(url,p.base) if p.base else url
    allowed_url(base,hosts)
    out=[]
    for href,label in p.links:
        if href.startswith("DE/") or href.startswith("SharedDocs/"):
            href="/"+href
        dest=urljoin(base,href)
        try: allowed_url(dest,hosts)
        except (ValueError,TypeError): continue
        out.append((dest,label))
    return out," ".join(p.text)

def fetch(url, dest, hosts, max_bytes=8_000_000, head=False, seconds=100):
    allowed_url(url,hosts)
    headers=dest.with_name(dest.name+".headers")
    cmd=["curl","--fail","--silent","--show-error","--location","--max-redirs","5",
         "--proto","=https","--proto-redir","=https","--retry","1","--connect-timeout","15",
         "--max-time",str(seconds),"--max-filesize",str(max_bytes),
         "--dump-header",str(headers),"--output",str(dest),"--write-out","%{url_effective}"]
    if head:
        cmd[cmd.index("--max-filesize")+1]=str(1_500_000_000)
        cmd.append("--head")
    cmd.append(url)
    final=subprocess.check_output(cmd,text=True).strip()
    allowed_url(final,hosts)
    require(dest.is_file() and dest.stat().st_size<=max_bytes,f"Antwort fehlt oder zu groß: {url}")
    return final,headers

def final_headers(path):
    blocks=re.split(r"\r?\n\r?\n",path.read_text(encoding="latin-1"))
    http=[b for b in blocks if re.match(r"HTTP/\S+\s+\d{3}",b)]
    require(bool(http),f"Keine HTTP-Antwort: {path}")
    lines=http[-1].splitlines()
    result={}
    for line in lines[1:]:
        if ":" in line:
            k,v=line.split(":",1); result[k.lower()]=v.strip()
    return {k:result[k] for k in ("etag","last-modified","content-length","content-type") if k in result}

def verified_snapshot(data, source, filename=None):
    """Jüngsten vollständig manifestierten lokalen Snapshot wählen, nicht current ändern."""
    baseline=relative(data,source["baseline_snapshot"])
    parent=baseline.parent
    require(parent.is_dir(),f"Snapshot-Archiv fehlt: {parent}")
    options=[]
    for p in parent.iterdir():
        if p.is_dir() and not p.is_symlink() and (p/"SHA256SUMS").is_file() and archival.snapshot_key(p.name):
            options.append(p)
    require(bool(options),f"Keine manifestierten Snapshots: {parent}")
    selected=max(options,key=lambda p:archival.snapshot_key(p.name))
    files=parse_sums(selected/"SHA256SUMS")
    if filename is not None:
        required=filename
    elif source["mode"]=="territorial_changes":
        names=[n for n in files if re.fullmatch(r"gebietsaenderungen-\d{4}\.xlsx",n)]
        require(len(names)==1,"Änderungssnapshot enthält keine eindeutige Originaldatei")
        required=names[0]
    else: required=source["archive_file"]
    require(required in files,f"Originaldatei fehlt im Manifest: {selected}/{required}")
    digest_file(selected/required,files[required])
    return selected,required,files

def parse_dmy(s):
    try: return dt.datetime.strptime(s,"%d.%m.%Y").date()
    except ValueError: return None

def month_candidates(links):
    result={}
    for url,label in links:
        if not re.search(r"/GV100ADQ/GV100AD\d{4}\.html$",urlsplit(url).path,re.I): continue
        dates={parse_dmy(s) for s in re.findall(r"\b\d{1,2}\.\d{1,2}\.\d{4}\b",label)}
        dates.discard(None)
        if len(dates)==1: result[(next(iter(dates)),url)]=None
    return sorted(result,reverse=True)

def change_candidates(links):
    matches=set()
    for url,label in links:
        m=re.search(r"/Namens-Grenz-Aenderung/(\d{4})(?:-(\d{2}))?\.html$",urlsplit(url).path,re.I)
        if not m: continue
        if m[2] and 1<=int(m[2])<=12:
            matches.add((m[1]+"-"+m[2],url))
        elif not m[2] and re.search(r"31\.\s*Dezember|Ende\s+Dezember",label,re.I):
            matches.add((m[1]+"-12",url))
    return sorted(matches,reverse=True)

def pick_download(links,pattern):
    found={url for url,_ in links if re.search(pattern,urlsplit(url).path,re.I)}
    require(len(found)==1,f"Downloadlink nicht eindeutig: {sorted(found)}")
    return next(iter(found))

def gv_content(path):
    with zipfile.ZipFile(path) as z:
        names=[n for n in z.namelist() if re.fullmatch(r"GV100AD_\d{8}\.txt",Path(n).name,re.I)]
        require(len(names)==1,"Unbekannte GV100AD-ZIP-Struktur")
        n=names[0]
        require(z.getinfo(n).file_size<25_000_000,"GV100AD zu groß")
        b=z.read(n)
    name_date=dt.datetime.strptime(re.search(r"(\d{8})\.txt$",n,re.I)[1],"%d%m%Y").date()
    content=b.decode("utf-8-sig")
    lines=content.splitlines()
    require(bool(lines) and all(len(line)==220 and line[2:10]==name_date.strftime("%Y%m%d") for line in lines),"GV100AD-Satzlänge oder Stichtag unerwartet")
    return {"reference_date":name_date.isoformat(),"payload_sha256":hashlib.sha256(b).hexdigest(),"records":len(lines)}

def result_status(remote_hash,local_hash):
    return "inhalt_identisch" if remote_hash==local_hash else "inhalt_geaendert"

def check_gv(data,source,dest):
    local,name,_=verified_snapshot(data,source)
    old=gv_content(local/name)
    url,_=fetch(source["index_url"],dest/"index.html",DEST_HOSTS)
    links,_=page_links(dest/"index.html",url,DEST_HOSTS)
    candidates=month_candidates(links)
    require(bool(candidates),"Keine eindeutig datierte GV100AD-Monatsausgabe im Index")
    publication=None
    for i,(expected,link) in enumerate(candidates[:6]):
        p=dest/f"publication-{i}.html"
        final,_=fetch(link,p,DEST_HOSTS)
        plinks,visible=page_links(p,final,DEST_HOSTS)
        if "monatsausgabe" not in visible.casefold(): continue
        chosen=pick_download(plinks,r"/GV100AD\d{4}\.zip$")
        publication=(expected,final,chosen);break
    require(publication is not None,"Keine Monatsausgabe bestätigt")
    expected,pub,chosen=publication
    tmp=dest/"download.tmp"
    try:
        final,_=fetch(chosen,tmp,DEST_HOSTS,max_bytes=20_000_000)
        new=gv_content(tmp); zip_hash=sha(tmp)
        tmp.rename(dest/"remote-gv100ad.zip")
    finally: tmp.unlink(missing_ok=True)
    require(new["reference_date"]==expected.isoformat(),"Stichtag der ZIP-Datei weicht von amtlicher Publikation ab")
    status=result_status(new["payload_sha256"],old["payload_sha256"])
    if new["reference_date"]<old["reference_date"]: status="quelle_aelter_als_lokal"
    return {"status":status,"local_snapshot":str(local.relative_to(data)),"local":old,"remote":new,
            "remote_zip_sha256":zip_hash,"publication_url":pub,"download_url":final,
            "scope":"Vollständiger GV100AD-Originalinhalt; kein neuer Import"}

def xlsx_check(path):
    with zipfile.ZipFile(path) as z:
        require("xl/workbook.xml" in z.namelist(),"Kein XLSX")
        require(z.getinfo("xl/workbook.xml").file_size<1_000_000,"Unerwartete XLSX-Struktur")
        root=ET.fromstring(z.read("xl/workbook.xml"))
        sheets=[n.get("name") for n in root.findall(".//{*}sheet")]
        require("Gebietsaenderungen" in sheets,"Tabellenblatt Gebietsaenderungen fehlt")
        require(sum(x.file_size for x in z.infolist())<100_000_000,"XLSX entpackt zu groß")
        require(z.testzip() is None,"XLSX-Prüfsummen fehlerhaft")
    return sha(path)

def check_changes(data,source,dest):
    local,name,files=verified_snapshot(data,source)
    old=xlsx_check(local/name)
    require("source-url.txt" in files,"Historische Publikations-URL fehlt")
    digest_file(local/"source-url.txt",files["source-url.txt"])
    local_url=(local/"source-url.txt").read_text().strip()
    match=re.search(r"/(\d{4}-\d{2})\.xlsx$",urlsplit(local_url).path)
    period_old=match[1] if match else None
    if "archive-manifest.json" in files:
        digest_file(local/"archive-manifest.json",files["archive-manifest.json"])
        period_old=read(local/"archive-manifest.json")["remote"]["publication_period"]
    require(period_old is not None,"Lokaler Publikationszeitraum nicht erkennbar; Jahresausgabe als Baseline gesondert prüfen")
    url,_=fetch(source["index_url"],dest/"index.html",DEST_HOSTS)
    links,_=page_links(dest/"index.html",url,DEST_HOSTS)
    candidates=change_candidates(links)
    require(bool(candidates),"Keine eindeutig monatlich datierte Gebietsaenderungs-Publikation")
    period,link=candidates[0]
    for candidate,label in links:
        yr=re.search(r"/Namens-Grenz-Aenderung/(\d{4})\.html$",urlsplit(candidate).path,re.I)
        if yr and yr[1]>=period[:4] and (yr[1]+"-12",candidate) not in candidates:
            raise ValueError(f"Aktuelle Jahresausgabe ohne eindeutigen Publikationszeitraum: {candidate}")
    pub,_=fetch(link,dest/"publication.html",DEST_HOSTS)
    plinks,visible=page_links(dest/"publication.html",pub,DEST_HOSTS)
    publication_stem=Path(urlsplit(link).path).stem
    chosen=pick_download(plinks,rf"/{re.escape(publication_stem)}\.xlsx$")
    tmp=dest/"download.tmp"
    try:
        final,_=fetch(chosen,tmp,DEST_HOSTS,max_bytes=15_000_000)
        new=xlsx_check(tmp)
        tmp.rename(dest/"remote-gebietsaenderungen.xlsx")
    finally: tmp.unlink(missing_ok=True)
    status=result_status(new,old)
    if period<period_old: status="quelle_aelter_als_lokal"
    return {"status":status,"local_snapshot":str(local.relative_to(data)),
            "local":{"publication_period":period_old,"sha256":old},
            "remote":{"publication_period":period,"sha256":new},"publication_url":pub,"download_url":final,
            "scope":"Original-XLSX; Publikationsmonat ist kein Gültigkeitsstichtag aller Änderungen"}

def vg_date(path):
    with zipfile.ZipFile(path) as z:
        names=[n for n in z.namelist() if Path(n).name=="aktualitaet.txt"]
        require(len(names)==1 and z.getinfo(names[0]).file_size<4096,"VG25-Aktualitätsdatei nicht eindeutig")
        raw=z.read(names[0])
        require(any(Path(n).name=="DE_VG25.gpkg" for n in z.namelist()),"VG25-Geopackage fehlt in ZIP")
    m=re.search(rb"\d{2}\.\d{2}\.\d{4}",raw)
    require(m is not None,"VG25-Datenstand fehlt")
    return parse_dmy(m[0].decode()).isoformat()

def check_vg(data,source,dest,deep,retain=False):
    local,name,files=verified_snapshot(data,source)
    old={"reference_date":vg_date(local/name),"sha256":files[name]}
    head,headers=fetch(source["url"],dest/"head.txt",BKG_HOSTS,head=True)
    new=final_headers(headers)
    require(not (new.get("content-type","").lower().startswith("text/html")),"VG25-URL liefert HTML statt ZIP")
    previous=final_headers(local/"http-headers.txt") if (local/"http-headers.txt").is_file() else {}
    if "http-headers.txt" in files:
        digest_file(local/"http-headers.txt",files["http-headers.txt"])
    out={"status":"inhaltspruefung_noetig","local_snapshot":str(local.relative_to(data)),"local":old,
         "remote_http":new,"local_http":previous,"local_http_checksum_verified":"http-headers.txt" in files,"download_url":head,"scope":"Nur HTTP-Metadaten; Inhalt nicht geprüft"}
    common=set(previous)&set(new)&{"etag","last-modified","content-length"}
    if common and any(previous[k]!=new[k] for k in common):
        out["status"]="http_metadaten_geaendert"
    elif common:
        out["status"]="http_metadaten_identisch_inhalt_ungeprueft"
    if deep:
        with tempfile.TemporaryDirectory(prefix="vg25-check-") as d:
            tmp=Path(d)/"vg25.zip"
            final,h=fetch(source["url"],tmp,BKG_HOSTS,max_bytes=1_500_000_000,seconds=1800)
            shutil.copy2(h,dest/"download.headers")
            new={"reference_date":vg_date(tmp),"sha256":sha(tmp)}
            status=result_status(new["sha256"],old["sha256"])
            if new["reference_date"]<old["reference_date"]: status="quelle_aelter_als_lokal"
            out.update(status=status,remote=new,download_url=final,scope="Vollständiges ZIP per SHA256 verglichen; keine Geometrievalidierung")
            if retain and status=="inhalt_geaendert": shutil.move(str(tmp),str(dest/"remote-vg25.zip"))
    return out

def gemfa_zip_content(path):
    with zipfile.ZipFile(path) as z:
        names=[n for n in z.namelist() if n.lower().endswith(".xml")]
        require(len(names)==1 and z.getinfo(names[0]).file_size<100_000_000,"Unerwartete GemFA-ZIP-Struktur")
        b=z.read(names[0])
    root=ET.fromstring(b)
    require("gemfa" in root.tag.casefold() or bool(root.findall(".//{*}AdressezustaendigkeitListe")),"Unbekanntes GemFA-XML")
    m=re.search(r"(\d{8}_\d{4})",names[0])
    return {"xml_sha256":hashlib.sha256(b).hexdigest(),"export_date":m[1] if m else None}

def check_gemfa(root,source,dest):
    base=relative(root,source["local_root"])
    snapshot=(base/"current").resolve()
    require(snapshot.is_relative_to((base/"snapshots").resolve()) and snapshot.is_dir(),"GemFA current ungültig")
    m=read(snapshot/"manifest.json")
    digest_file(snapshot/"gemfa.xml",m["xml_sha256"]);digest_file(snapshot/"gemfa.zip",m["zip_sha256"])
    require(re.fullmatch(r"\d{8}_\d{4}",m["export_date"]) is not None,"Unbekanntes GemFA-Exportdatum")
    archived=gemfa_zip_content(snapshot/"gemfa.zip")
    require(archived["xml_sha256"]==m["xml_sha256"],"GemFA ZIP und XML sind nicht derselbe Export")
    require(archived["export_date"] in (None,m["export_date"]),"GemFA ZIP und Manifest: Exportdatum abweichend")
    old={"export_date":m["export_date"],"checked_at":m.get("checked_at"),"xml_sha256":m["xml_sha256"],
         "zip_sha256":m["zip_sha256"],"source_url":m.get("source_url")}
    out={"status":"lokal_geprueft_remote_offen","local_snapshot":str(snapshot.relative_to(root)),"local":old,
         "scope":"Bestehender GemFA-Updater bleibt zuständig; kein zweiter Import","timer":source["timer"]}
    errors=[]
    for i,url in enumerate(source["publication_pages"]):
        try:
            p=dest/f"publication-{i}.html"
            pub,_=fetch(url,p,BZST_HOSTS)
            links,_=page_links(p,pub,BZST_HOSTS)
            chosen=pick_download(links,r"/gemfa_xml_export_datei\.zip$")
            tmp=dest/"download.tmp"
            try:
                final,_=fetch(chosen,tmp,BZST_HOSTS,max_bytes=20_000_000)
                new=gemfa_zip_content(tmp)
                new["zip_sha256"]=sha(tmp)
                tmp.rename(dest/"remote-gemfa.zip")
            finally: tmp.unlink(missing_ok=True)
            status=result_status(new["xml_sha256"],old["xml_sha256"])
            if new["export_date"] and new["export_date"]<old["export_date"]: status="quelle_aelter_als_lokal"
            out.update(status=status,remote=new,publication_url=pub,download_url=final)
            break
        except (OSError,ValueError,RuntimeError,subprocess.CalledProcessError,zipfile.BadZipFile,ET.ParseError) as e:
            errors.append(str(e))
    if errors: out["remote_attempt_notes"]=errors
    return out

def feature_hashes(path):
    """Fingerprint je vollständigem WFS-Feature, nicht je Objektzahl.
    Reihenfolge der Mitglieder und XML-Präfixe sind unerheblich.
    Keine geometrische Normalisierung: Serialisierungsänderungen können als Änderung erscheinen.
    """
    result={}
    for _,member in ET.iterparse(path,events=("end",)):
        if member.tag!="{http://www.opengis.net/wfs/2.0}member": continue
        require(len(member)==1,"Unerwartetes WFS-Mitglied")
        f=member[0]
        key=f.get("{http://www.opengis.net/gml/3.2}id")
        require(bool(key) and key not in result,"WFS-ID fehlt oder ist doppelt")
        for el in f.iter():
            if len(el) and el.text is not None and not el.text.strip(): el.text=None
            if el.tail is not None and not el.tail.strip(): el.tail=None
        f.tail=None
        text=ET.canonicalize(ET.tostring(f,encoding="unicode"),rewrite_prefixes=True)
        result[key]=hashlib.sha256(text.encode()).hexdigest()
        member.clear()
    require(bool(result),"Keine WFS-Features für Inhaltsprüfung")
    return result

def compare_features(old,new):
    a=set(old);b=set(new)
    changed=sorted(k for k in a&b if old[k]!=new[k])
    return {"previous":len(a),"remote":len(b),"added":len(b-a),"removed":len(a-b),
            "changed":len(changed),"added_ids":sorted(b-a),"removed_ids":sorted(a-b),"changed_ids":changed}

def check_state(root,state,dest,deep,retain=False):
    data=root/"geodaten/verwaltungsgebiete";land=data/state
    cfg=read(root/"source/config/verwaltungsgebiete"/f"{state}.json")
    stat=state_status(root,state)
    if stat["status"]=="freigabeprotokoll_abweichend":
        raise ValueError("Freigabeprotokoll weicht vom aktiven Bestand ab")
    if cfg.get("status")!="configured_candidate" or not cfg.get("geometry_source"):
        return {"status":"noch_nicht_konfiguriert","release":stat}
    active=current_id(land)
    require(active is not None and stat["status"]=="intern_aktiv","Kein gültig protokollierter aktiver Landesbestand")
    p=land/"releases"/active
    manifest=read(p/"manifest.json"); archive=read(p/"landeskonfiguration.json")
    digest_file(p/"landeskonfiguration.json",manifest["config_sha256"])
    src=archive["geometry_source"]
    require(src["service"]=="WFS" and src["version"]=="2.0.0","Quellenadapter noch nicht implementiert")
    require(cfg["geometry_source"]==src,"Landesquellenkonfiguration weicht vom aktiven Release ab")
    require(src["baseline_snapshot"],"Fehlender Landesquellennachweis")
    old_dir=relative(data,src["baseline_snapshot"])
    require(old_dir.is_relative_to(land/"snapshots"),"Baseline außerhalb Landesarchiv")
    pinned=old_dir
    if retain: old_dir=archival.latest_wfs(land,pinned,src)
    hashes=parse_sums(old_dir/"SHA256SUMS")
    for n in ("download-report.json","probe/probe-report.json"):
        require(n in hashes,"Historischer WFS-Nachweis fehlt")
        digest_file(old_dir/n,hashes[n])
    old=read(old_dir/"download-report.json")
    op=read(old_dir/"probe/probe-report.json")
    require(old.get("complete") is True and old["source_url"]==src["url"] and op["source_url"]==src["url"],"WFS-Baseline falsch")
    layer=src["layer"]
    old_layer=next(x for x in old["layers"] if x["name"]==layer)
    old_probe=next(x for x in op["layers"] if x["name"]==layer)
    probe(src["url"],[layer],dest/"probe")
    np=read(dest/"probe/probe-report.json")
    new=next(x for x in np["layers"] if x["name"]==layer)
    count=int(new["number_matched"]); previous=old_layer["counts"]["observed"]
    require(count>0,"WFS ohne Objekte")
    schema_equal=new["schema_fields"]==old_probe["schema_fields"]
    crs_equal=new["default_crs"]==old_probe["default_crs"]
    out={"status":"wfs_stichprobe_inhalt_ungeprueft","release":stat,
         "local_snapshot":str(old_dir.relative_to(data)),"source_url":src["url"],
         "active_release_baseline":str(pinned.relative_to(data)),
         "layer":layer,"local_count":previous,"remote_count":count,"schema_equal":schema_equal,
         "crs_equal":crs_equal,"service_metadata_equal":np["service_metadata"]==op["service_metadata"],
         "scope":"Capabilities, Schema, hits, 10er-Stichprobe; unveränderte Objektzahl beweist keine unveränderte Geometrie"}
    if count!=previous or not schema_equal or not crs_equal or not out["service_metadata_equal"]:
        out["status"]="wfs_metadaten_geaendert"
    prefix=layer.replace(":","_")
    sample_name=f"probe/{prefix}-sample.gml"
    if sample_name in hashes:
        digest_file(old_dir/sample_name,hashes[sample_name])
        samples=compare_features(feature_hashes(old_dir/sample_name),feature_hashes(dest/sample_name))
        out["sample_comparison"]=samples
        if any(samples[k] for k in ("added","removed","changed")) and out["status"]=="wfs_stichprobe_inhalt_ungeprueft":
            out["status"]="wfs_stichprobe_geaendert"
    if not deep: return out
    require(schema_equal and crs_equal,"Schema oder CRS geändert: Adapter vor Vollabruf prüfen")
    raw=prefix+".gml"; require(raw in hashes,"Historischer Geometriehash fehlt")
    digest_file(old_dir/raw,hashes[raw])
    with tempfile.TemporaryDirectory(prefix="land-wfs-check-") as d:
        target=Path(d)/"full"
        download(dest/"probe",target)
        report=read(target/"download-report.json")
        current=next(x for x in report["layers"] if x["name"]==layer)
        old_features=feature_hashes(old_dir/raw)
        new_features=feature_hashes(target/raw)
        require(len(old_features)==previous and len(new_features)==current["counts"]["observed"],"Vollabruf-Objektzahl unplausibel")
        diff=compare_features(old_features,new_features)
        write(dest/"download-report.json",report)
        write(dest/"feature-diff.json",diff)
        out.update(status="wfs_inhalt_geaendert" if any(diff[k] for k in ("added","removed","changed")) else "wfs_featureinhalt_identisch",
                   feature_diff={k:v for k,v in diff.items() if not k.endswith("_ids")},
                   remote_count=len(new_features),remote_raw_sha256=sha(target/raw),local_raw_sha256=hashes[raw],
                   remote_object_dates=current["dates"],local_object_dates=old_layer["dates"],
                   scope="Vollständige WFS-Features je Objekt-ID verglichen, einschließlich Geometrie-XML; keine neue Topologievalidierung")
        if retain and out["status"]=="wfs_inhalt_geaendert": shutil.move(str(target),str(dest/"remote-wfs"))
    return out

def summarise(results):
    return {key:{"status":v["status"],**({"error":v["error"]} if "error" in v else {})} for key,v in results.items()}

def run(root,states,deep,archive=False):
    data=root/"geodaten/verwaltungsgebiete"
    cfgpath=root/"source/config/verwaltungsgebiete/update-sources.json"
    cfg=read(cfgpath)
    require(set(cfg["reference_sources"])=={"gv-isys","gebietsaenderungen","vg25","gemfa"},"Quellenkonfiguration unvollständig")
    require(cfg["schema_version"]==1 and cfg["auto_activate"] is False,"Unbekannte Aktualisierungskonfiguration")
    checks=data/"aktualitaetspruefungen";checks.mkdir(exist_ok=True)
    require(not checks.is_symlink(),"Prüfarchiv darf kein Symlink sein")
    lock=checks/".lock"
    with lock.open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run_id=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        stage=Path(tempfile.mkdtemp(prefix=".checking-",dir=checks))
        report={"schema_version":1,"version":VERSION,"started_at":utc(),"deep":deep,
                "mode":"download" if archive else "check",
                "archive_module_sha256":sha(Path(archival.__file__)),
                "source_config_sha256":sha(cfgpath),"script_sha256":sha(Path(__file__)),"states":{},"sources":{},
                "financial_jurisdictions_approved":False,"auto_activate":False,
                "compatibility_status":"nicht_geprueft","note":"Aktualitätsprüfung, keine fachliche Stichtagsharmonisierung oder Freigabe."}
        shutil.copy2(cfgpath,stage/"source-config.json")
        def attempt(dest,key,what,fn,source=None):
            dest.mkdir()
            print(f"=== {key} ===",flush=True)
            try:
                item=fn()
                if archive:
                    archival.archive(root,key,item,dest,run_id,source)
                    if "comparison_error" in item: item["review_required"]=True
            except Exception as exc:
                item={"status":"prueffehler","error":f"{type(exc).__name__}: {exc}"}
            what[key]=item
            write(dest/"result.json",item)
            print(json.dumps({"id":key,"status":item["status"],**({"error":item["error"]} if "error" in item else {})},ensure_ascii=False),flush=True)
        for key,source in cfg["reference_sources"].items():
            dst=stage/key
            def check(key=key,source=source,dst=dst):
                if key=="gv-isys": return check_gv(data,source,dst)
                if key=="gebietsaenderungen": return check_changes(data,source,dst)
                if key=="vg25": return check_vg(data,source,dst,deep,retain=True) if archive else check_vg(data,source,dst,deep)
                if key=="gemfa": return check_gemfa(root,source,dst)
                raise ValueError(f"Unbekannter Quellenadapter: {key}")
            attempt(dst,key,report["sources"],check,source)
        # Financial source monitoring shares the existing daily/deep schedule.
        fc=root/"source/config/gemfa/gemfa-konflikte-de.sn.json"
        if fc.is_file():
            try:
                import sys
                for path in (root/"source/behoerden-finder/src",root/"source/behoerden-resolver/src"):
                    if str(path) not in sys.path:sys.path.insert(0,str(path))
                from behoerden_finder.finanzamt_fortfuehrung import monitor
                financial=monitor(root,stage/"finanzamtsgebiete",report["sources"]["gemfa"],stage/"gemfa",deep or archive)
            except Exception as exc:
                financial={"status":"prueffehler","error":f"{type(exc).__name__}: {exc}","review_required":True}
            report["finanzamtsgebiete"]=financial
            write(stage/"finanzamtsgebiete-result.json",financial)
            print(json.dumps({"id":"finanzamtsgebiete","status":financial["status"],"gemfa_conflicts":financial.get("gemfa_conflicts")},ensure_ascii=False),flush=True)
        for state in states:
            dst=stage/state
            attempt(dst,state,report["states"],lambda state=state,dst=dst:check_state(root,state,dst,deep,retain=True) if archive else check_state(root,state,dst,deep),{"state":state,"config_sha256":sha(root/"source/config/verwaltungsgebiete"/f"{state}.json")} if archive and (root/"source/config/verwaltungsgebiete"/f"{state}.json").is_file() else None)
        if archive:
            diffs={p.parent.name:read(p) for p in stage.glob("*/object-diff.json")}
            if diffs:
                try:
                    c,n,_=verified_snapshot(data,cfg["reference_sources"]["gebietsaenderungen"])
                    ev=archival.evidence(root,c,diffs,n)
                    write(stage/"gebietsaenderungen-nachweise.json",ev)
                    report["evidence_status"]=ev["status"]
                except Exception as exc:
                    report["evidence_status"]="nachweise_nicht_ausgewertet"
                    report["evidence_error"]=f"{type(exc).__name__}: {exc}"
            else: report["evidence_status"]="kein_objektvergleich_noetig"
        report["finished_at"]=utc()
        report["errors"]=sum(v["status"]=="prueffehler" or "comparison_error" in v or (archive and v["status"] in ("quelle_aelter_als_lokal","lokal_geprueft_remote_offen")) for v in [*report["sources"].values(),*report["states"].values()])
        if report.get("evidence_error"): report["errors"]+=1
        if report.get("finanzamtsgebiete",{}).get("status")=="prueffehler":report["errors"]+=1
        write(stage/"report.json",report)
        with (stage/"SHA256SUMS").open("w",encoding="utf-8") as out:
            for p in sorted(stage.rglob("*")):
                if p.is_file() and p!=stage/"SHA256SUMS": out.write(f"{sha(p)}  {p.relative_to(stage)}\n")
        dest=checks/run_id
        require(not dest.exists(),"Prüflauf-ID schon vorhanden")
        stage.rename(dest)
        print(json.dumps({"sources":summarise(report["sources"]),"states":summarise(report["states"]),"errors":report["errors"]},ensure_ascii=False,indent=2),flush=True)
        print("PRÜFLAUF:",dest,flush=True)
        print("Nur Originalarchivierung, keine Aktivierung oder fachliche Stichtagsharmonisierung." if archive else "Keine Aktivierung, kein Download-Import, keine fachliche Stichtagsharmonisierung.",flush=True)
        return 1 if report["errors"] else 0

def status(root,states):
    data=root/"geodaten/verwaltungsgebiete"; checks=data/"aktualitaetspruefungen"
    runs=sorted((p for p in checks.glob("*") if p.is_dir() and RUN.fullmatch(p.name) and (p/"report.json").is_file()),reverse=True)
    newest={}
    summaries={}
    for p in runs:
        sums=parse_sums(p/"SHA256SUMS");digest_file(p/"report.json",sums["report.json"])
        r=read(p/"report.json")
        for key,value in r["sources"].items():
            if key not in summaries: summaries[key]={"checked_at":r["finished_at"],"run":p.name,"status":value["status"]}
        for key,value in r["states"].items():
            if key in states and key not in newest: newest[key]={"checked_at":r["finished_at"],"run":p.name,"status":value["status"]}
        if len(newest)==len(states) and len(summaries)==4: break
    rows=[{**state_status(root,s),"last_check":newest.get(s)} for s in states]
    print(json.dumps({"sources":summaries,"states":rows},ensure_ascii=False,indent=2))
    return 1 if any(x["status"]=="freigabeprotokoll_abweichend" for x in rows) else 0

def offline_compare(root,state,before=None,after=None,source_id=None):
    """Compare two verified snapshots. Default: active WFS baseline vs latest archived WFS."""
    data=root/"geodaten/verwaltungsgebiete"
    checks=data/"aktualitaetspruefungen";checks.mkdir(exist_ok=True)
    require(not checks.is_symlink(),"Prüfarchiv darf kein Symlink sein")
    cfg=read(root/"source/config/verwaltungsgebiete/update-sources.json")
    key=source_id or state
    require(key is not None,"Quelle oder Bundesland erforderlich")
    if source_id:
        src=cfg["reference_sources"][key]
        default=relative(data,src["baseline_snapshot"])
        latest,_,_=verified_snapshot(data,src)
    else:
        land=data/state; active=current_id(land)
        require(active and state_status(root,state)["status"]=="intern_aktiv","Kein gültiger aktiver Landesbestand")
        release=land/"releases"/active
        m=read(release/"manifest.json");digest_file(release/"landeskonfiguration.json",m["config_sha256"])
        src=read(release/"landeskonfiguration.json")["geometry_source"]
        default=relative(data,src["baseline_snapshot"])
        latest=archival.latest_wfs(land,default,src)
    with (checks/".lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        a,b=[relative(data,v) if v else d for v,d in [(before,default),(after,latest)]]
        for p in (a,b):
            require(p.parent==data/key/"snapshots","Snapshot außerhalb Quellenarchiv")
            archival.verified_folder(p)
            if not source_id:
                r=read(p/"download-report.json")
                require(r.get("complete") is True and r["source_url"]==src["url"] and any(x["name"]==src["layer"] for x in r["layers"]),"WFS-Quelle oder Layer abweichend")
        if key=="gv-isys": detail=archival.compare_gv(a/src["archive_file"],b/src["archive_file"])
        elif key=="vg25": detail=archival.compare_vg(a/src["archive_file"],b/src["archive_file"])
        else: detail=archival.compare_wfs(a,b,src["layer"])
        out=data/"aenderungsvergleiche";out.mkdir(exist_ok=True)
        require(not out.is_symlink(),"Vergleichsarchiv darf kein Symlink sein")
        rid=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        report={"schema_version":1,"version":VERSION,"source_id":key,"created_at":utc(),"auto_activate":False,
                "previous":str(a.relative_to(data)),"remote":str(b.relative_to(data)),
                "previous_manifest_sha256":sha(a/"SHA256SUMS"),"remote_manifest_sha256":sha(b/"SHA256SUMS"),
                "comparison_script_sha256":sha(Path(archival.__file__)),"counts":detail["counts"],"comparison":detail}
        rc=0
        try:
            d,n,_=verified_snapshot(data,cfg["reference_sources"]["gebietsaenderungen"])
            report["evidence"]=archival.evidence(root,d,{key:detail},n)
        except Exception as exc:
            report["evidence_status"]="nachweise_nicht_ausgewertet"
            report["evidence_error"]=f"{type(exc).__name__}: {exc}"
            rc=1
        with tempfile.TemporaryDirectory(prefix=".compare-",dir=out) as tmp:
            stage=Path(tmp)/"report";stage.mkdir()
            write(stage/"vergleich.json",report)
            (stage/"SHA256SUMS").write_text(f"{sha(stage/'vergleich.json')}  vergleich.json\n")
            stage.rename(out/rid)
        print(json.dumps({"source":key,"before":report["previous"],"after":report["remote"],"counts":detail["counts"],
                          "evidence_status":report.get("evidence_status","ausgewertet"),"result":str(out/rid)},ensure_ascii=False,indent=2))
        return rc

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path("/opt/behoerdenfinder-dev"))
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--state",choices=STATES);group.add_argument("--all",action="store_true")
    actions=parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--check-only",action="store_true");actions.add_argument("--status",action="store_true")
    actions.add_argument("--download",action="store_true",help="Vollprüfung und Archivierung neuer Originale; keine Aktivierung")
    actions.add_argument("--compare",action="store_true",help="Lokaler Objektvergleich ohne Netzabruf")
    group.add_argument("--source",choices=("gv-isys","vg25"),help="Nationaler Objektvergleich")
    parser.add_argument("--previous",help="Relativer Pfad des früheren Snapshots")
    parser.add_argument("--current",dest="compare_current",help="Relativer Pfad des Vergleichssnapshots (kein current-Wechsel)")
    parser.add_argument("--version",action="version",version=VERSION)
    parser.add_argument("--deep",action="store_true",help="Auch vollständige WFS-/VG25-Inhalte temporär abrufen und vergleichen")
    a=parser.parse_args()
    states=STATES if a.all else (a.state,)
    try:
        require(not a.deep or a.check_only,"--deep nur mit --check-only; --download ist immer vollständig")
        require(not a.source or a.compare,"--source nur mit --compare")
        require(not a.compare or not a.all,"--compare erfordert genau eine Quelle/ein Land")
        require(a.compare or not (a.previous or a.compare_current),"Snapshot-Optionen nur mit --compare")
        if a.compare: return offline_compare(a.root.resolve(),a.state,a.previous,a.compare_current,a.source)
        if a.status: return status(a.root.resolve(),states)
        return run(a.root.resolve(),states,a.deep or a.download,a.download)
    except (OSError,ValueError,KeyError,TypeError) as e:
        print("ABBRUCH:",e,file=sys.stderr);return 1

if __name__=="__main__": sys.exit(main())
