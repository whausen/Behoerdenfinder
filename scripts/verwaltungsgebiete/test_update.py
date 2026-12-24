#!/usr/bin/env python3
"""Offline regression tests for the source checks."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import update as u

def zipped(path, entries):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name,value in entries.items():
            z.writestr(name,value)

def write_sums(folder):
    (folder/"SHA256SUMS").write_text("".join(
        f"{u.sha(p)}  {p.relative_to(folder)}\n" for p in sorted(folder.rglob("*"))
        if p.is_file() and p.name!="SHA256SUMS"))

def gv_zip(path, date="20261130", text="Hanau"):
    d=date[6:]+date[4:6]+date[:4]
    zipped(path,{f"GV100AD_{d}.txt":("60"+date+"064150000000"+text).ljust(220)+"\n"})

def xlsx(path):
    zipped(path,{"xl/workbook.xml":'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="Gebietsaenderungen"/></sheets></workbook>'})

def gml(path, ids, prefix="a"):
    rows="".join(f'<wfs:member><{prefix}:unit gml:id="{key}"><{prefix}:geom><gml:pos>{geom}</gml:pos></{prefix}:geom></{prefix}:unit></wfs:member>' for key,geom in ids)
    path.write_text(f'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:{prefix}="urn:test">{rows}</wfs:FeatureCollection>')

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.data=self.root/"geodaten/verwaltungsgebiete"
        self.cfg=self.root/"source/config/verwaltungsgebiete"
        self.cfg.mkdir(parents=True)
        self.data.mkdir(parents=True)
        self.out=self.root/"out";self.out.mkdir()
        cfg=Path(u.__file__).resolve().with_name("update-sources.json")
        if not cfg.is_file():
            cfg=Path(u.__file__).resolve().parents[2]/"config/verwaltungsgebiete/update-sources.json"
        self.config=u.read(cfg)
    def baseline(self,key):
        c=self.config["reference_sources"][key]
        d=self.data/c["baseline_snapshot"];d.mkdir(parents=True)
        return c,d
    def mock_fetch(self, entries):
        def fetch(url,dest,hosts,**kwargs):
            u.allowed_url(url,hosts)
            if url not in entries: raise ValueError(f"unbekannte URL {url}")
            v=entries[url]
            dest.write_bytes(v if isinstance(v,bytes) else v.encode())
            h=dest.with_name(dest.name+".headers")
            h.write_text("HTTP/2 200\ncontent-type: application/zip\ncontent-length: 100\netag: test\n\n")
            return url,h
        return fetch
    def test_links_and_dates(self):
        p=self.out/"page.html"
        p.write_text('<a href="DE/Themen/Laender-Regionen/Regionales/Gemeindeverzeichnis/Administrativ/Archiv/GV100ADQ/GV100AD3011.html">30.11.2026</a><a href="https://bad.example/GV100ADQ/GV100AD3011.html">31.12.2026</a>')
        links,_=u.page_links(p,"https://www.destatis.de/index",u.DEST_HOSTS)
        self.assertEqual(len(links),1)
        self.assertEqual(u.month_candidates(links)[0][0].isoformat(),"2026-11-30")
        changes=[("https://www.destatis.de/Namens-Grenz-Aenderung/2026-11.html","November"),("https://www.destatis.de/Namens-Grenz-Aenderung/2026.html","2026: 01. Januar bis 31. Dezember")]
        self.assertEqual(u.change_candidates(changes)[0][0],"2026-12")
    def test_gv_stichtag(self):
        p=self.out/"gv.zip";gv_zip(p)
        self.assertEqual(u.gv_content(p)["reference_date"],"2026-11-30")
        self.assertEqual(u.gv_content(p)["records"],1)
        zipped(p,{"GV100AD_30112026.txt":("60"+"20261031").ljust(220)})
        with self.assertRaises(ValueError):u.gv_content(p)
    def test_gv_new_release(self):
        c,d=self.baseline("gv-isys");gv_zip(d/c["archive_file"]);write_sums(d)
        i=c["index_url"];p="https://www.destatis.de/DE/Administrativ/Archiv/GV100ADQ/GV100AD3112.html";z=p.replace(".html",".zip")+"?v=3"
        new=self.root/"new.zip";gv_zip(new,"20261231")
        with patch.object(u,"fetch",self.mock_fetch({i:f'<a href="{p}">31.12.2026</a>',p:f'<h1>Monatsausgabe</h1><a href="{z}">Download</a>',z:new.read_bytes()})):
            r=u.check_gv(self.data,c,self.out)
        self.assertEqual(r["status"],"inhalt_geaendert")
        self.assertEqual(r["remote"]["reference_date"],"2026-12-31")
        self.assertTrue((self.out/"remote-gv100ad.zip").is_file())
    def test_changes_same(self):
        c,d=self.baseline("gebietsaenderungen");local=d/c["archive_file"];xlsx(local)
        i=c["index_url"];p="https://www.destatis.de/Namens-Grenz-Aenderung/2026-11.html";z=p.replace(".html",".xlsx")+"?v=5"
        (d/"source-url.txt").write_text(z);write_sums(d)
        with patch.object(u,"fetch",self.mock_fetch({i:f'<a href="{p}">2026: bis November</a>',p:f'<a href="{z}">Download</a>',z:local.read_bytes()})):
            r=u.check_changes(self.data,c,self.out)
        self.assertEqual(r["status"],"inhalt_identisch")
    def test_http_metadata_not_content(self):
        c,d=self.baseline("vg25")
        zipped(d/c["archive_file"],{"dokumentation/aktualitaet.txt":"31.12.2025","vg25_ebenen/DE_VG25.gpkg":b"test"})
        (d/"http-headers.txt").write_text("HTTP/2 200\ncontent-length: 100\netag: test\n\n")
        write_sums(d)
        with patch.object(u,"fetch",self.mock_fetch({c["url"]:b""})):
            r=u.check_vg(self.data,c,self.out,False)
        self.assertEqual(r["local"]["reference_date"],"2025-12-31")
        self.assertEqual(r["status"],"http_metadaten_identisch_inhalt_ungeprueft")
        self.assertNotIn("remote",r)
    def test_vg_deep(self):
        c,d=self.baseline("vg25")
        local=d/c["archive_file"]
        zipped(local,{"dokumentation/aktualitaet.txt":"31.12.2025","vg25_ebenen/DE_VG25.gpkg":b"test"})
        write_sums(d)
        with patch.object(u,"fetch",self.mock_fetch({c["url"]:local.read_bytes()})):
            r=u.check_vg(self.data,c,self.out,True)
        self.assertEqual(r["status"],"inhalt_identisch")
        self.assertEqual(r["remote"]["reference_date"],"2025-12-31")
    def test_wfs_geometry_change_despite_count(self):
        a,b=self.out/"a.gml",self.out/"b.gml"
        gml(a,[("one","1 2"),("two","3 4")])
        gml(b,[("two","3 4"),("one","5 6")],prefix="b")
        r=u.compare_features(u.feature_hashes(a),u.feature_hashes(b))
        self.assertEqual(r["changed_ids"],["one"])
        self.assertEqual(r["added"],0)
        self.assertEqual(r["removed"],0)
    def test_wfs_order_and_prefix(self):
        a,b=self.out/"a.gml",self.out/"b.gml"
        gml(a,[("one","1 2"),("two","3 4")])
        gml(b,[("two","3 4"),("one","1 2")],prefix="b")
        self.assertEqual(u.feature_hashes(a),u.feature_hashes(b))
        gml(b,[("one","1 2"),("one","3 4")])
        with self.assertRaises(ValueError):u.feature_hashes(b)
    def test_state_adapter_deep(self):
        land=self.data/"de.sh"; old=land/"snapshots"/"20261224T192645Z-full"
        (old/"probe").mkdir(parents=True)
        layer="ave:VerwaltungsEinheit";prefix=layer.replace(":","_")
        src={"service":"WFS","version":"2.0.0","url":"https://example.invalid/wfs",
             "baseline_snapshot":"de.sh/snapshots/20261224T192645Z-full","layer":layer}
        cfg={"status":"configured_candidate","geometry_source":src}
        u.write(self.cfg/"de.sh.json",cfg)
        release=land/"releases"/"sentinel";release.mkdir(parents=True)
        u.write(release/"landeskonfiguration.json",cfg)
        u.write(release/"manifest.json",{"config_sha256":u.sha(release/"landeskonfiguration.json")})
        (land/"current").symlink_to("releases/sentinel")
        probe_report={"source_url":src["url"],"service_metadata":[],
            "layers":[{"name":layer,"number_matched":"2","schema_fields":[],"default_crs":"EPSG:25832"}]}
        full_report={"source_url":src["url"],"complete":True,"layers":[
            {"name":layer,"counts":{"observed":2},"dates":{"2026-12-24":2}}]}
        u.write(old/"probe/probe-report.json",probe_report)
        u.write(old/"download-report.json",full_report)
        gml(old/"probe"/(prefix+"-sample.gml"),[("one","1 2"),("two","3 4")])
        gml(old/(prefix+".gml"),[("one","1 2"),("two","3 4")])
        write_sums(old)
        def probe(url,layers,dest):
            dest.mkdir()
            u.write(dest/"probe-report.json",probe_report)
            gml(dest/(prefix+"-sample.gml"),[("one","1 2"),("two","3 4")])
        def download(source,dest):
            dest.mkdir()
            u.write(dest/"download-report.json",full_report)
            gml(dest/(prefix+".gml"),[("one","1 2"),("two","7 8")])
        with patch.object(u,"state_status",return_value={"status":"intern_aktiv"}),patch.object(u,"current_id",return_value="sentinel"),patch.object(u,"probe",side_effect=probe),patch.object(u,"download",side_effect=download):
            r=u.check_state(self.root,"de.sh",self.out,True)
        self.assertEqual(r["status"],"wfs_inhalt_geaendert")
        self.assertEqual(r["feature_diff"]["changed"],1)
        self.assertEqual(u.read(self.out/"feature-diff.json")["changed_ids"],["two"])
        self.assertEqual((land/"current").readlink(),Path("releases/sentinel"))

    def test_gemfa_remote_unresolved(self):
        c=self.config["reference_sources"]["gemfa"]
        base=self.root/c["local_root"];d=base/"snapshots"/"test";d.mkdir(parents=True)
        (base/"current").symlink_to("snapshots/test")
        b=b"<GemFA/>"
        (d/"gemfa.xml").write_bytes(b);zipped(d/"gemfa.zip",{"GemFA_Export_20261216_0631.xml":b})
        u.write(d/"manifest.json",{"export_date":"20261216_0631","xml_sha256":u.sha(d/"gemfa.xml"),"zip_sha256":u.sha(d/"gemfa.zip")})
        with patch.object(u,"fetch",side_effect=ValueError("remote nicht erreichbar")):
            r=u.check_gemfa(self.root,c,self.out)
        self.assertEqual(r["status"],"lokal_geprueft_remote_offen")
        self.assertIn("remote_attempt_notes",r)
        self.assertEqual((base/"current").readlink(),Path("snapshots/test"))
    def test_newest_snapshot_tamper(self):
        c,d=self.baseline("gv-isys");gv_zip(d/c["archive_file"]);write_sums(d)
        (d/c["archive_file"]).write_text("corrupt")
        with self.assertRaises(ValueError):u.verified_snapshot(self.data,c)
    def test_report_and_no_activation(self):
        u.write(self.cfg/"update-sources.json",self.config)
        land=self.data/"de.sh";(land/"releases"/"sentinel").mkdir(parents=True)
        (land/"current").symlink_to("releases/sentinel")
        generic={"status":"inhalt_identisch"}
        with patch.object(u,"check_gv",return_value=generic),patch.object(u,"check_changes",side_effect=ValueError("Quelle fehlt")),patch.object(u,"check_vg",return_value=generic),patch.object(u,"check_gemfa",return_value={"status":"lokal_geprueft_remote_offen"}),patch.object(u,"check_state",return_value={"status":"wfs_stichprobe_inhalt_ungeprueft"}),contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(u.run(self.root,("de.sh",),False),1)
        runs=[p for p in (self.data/"aktualitaetspruefungen").iterdir() if p.is_dir()]
        self.assertEqual(len(runs),1)
        r=u.read(runs[0]/"report.json")
        self.assertEqual(r["errors"],1)
        self.assertFalse(r["auto_activate"])
        self.assertEqual(r["compatibility_status"],"nicht_geprueft")
        self.assertEqual((land/"current").readlink(),Path("releases/sentinel"))
        for name,digest in u.parse_sums(runs[0]/"SHA256SUMS").items(): u.digest_file(runs[0]/name,digest)

if __name__=="__main__": unittest.main()
