import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import sqlite3

import archive_sources as a
import update as u

def sums(p):
    (p/"SHA256SUMS").write_text("".join(f"{u.sha(f)}  {f.relative_to(p)}\n" for f in sorted(p.rglob("*")) if f.is_file() and f!=p/"SHA256SUMS"))

def gv(p, day, records):
    with zipfile.ZipFile(p,"w") as z:
        z.writestr("GV100AD_"+day[6:]+day[4:6]+day[:4]+".txt","\n".join(
            ("60"+day+ags+ars[5:9]+name).ljust(177)+bufa+" "*39 for ags,ars,name,bufa in records)+"\n")

def wfs(p, coords, props):
    p.mkdir()
    prefix="ave_VerwaltungsEinheit"
    text=f"""<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:ave="urn:ave"><wfs:member><ave:VerwaltungsEinheit gml:id="obj1"><ave:ags>{props['ags']}</ave:ags><ave:rs>{props['rs']}</ave:rs><ave:geometrie><gml:MultiSurface srsName="urn:ogc:def:crs:EPSG::25832"><gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="2">{coords}</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember></gml:MultiSurface></ave:geometrie></ave:VerwaltungsEinheit></wfs:member></wfs:FeatureCollection>"""
    (p/(prefix+".gml")).write_text(text)
    a.write(p/(prefix+"-attributes.json"),[{"gml_id":"obj1","properties":props}]);sums(p)

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.data=self.root/"geodaten/verwaltungsgebiete"
        self.p=self.data/"gv-isys/snapshots/20261224T185651Z"
        self.p.mkdir(parents=True)
        self.dest=self.root/"audit";self.dest.mkdir()
        self.src={"archive_file":"gv100ad.zip","baseline_snapshot":str(self.p.relative_to(self.data)),"mode":"gv100ad_monthly"}
        self.b=("01057008","010570008008","Bönebüttel","2111")
        self.n=("01057008","010575785008","Bönebüttel","2111")
        gv(self.p/"gv100ad.zip","20261130",[self.b]);sums(self.p)
    def item(self):
        remote=self.dest/"remote-gv100ad.zip";gv(remote,"20261231",[self.n])
        return {"status":"inhalt_geaendert","local_snapshot":str(self.p.relative_to(self.data)),
                "local":{"reference_date":"2026-11-30"},"remote":{"reference_date":"2026-12-31"},
                "remote_zip_sha256":u.sha(remote),"download_url":"https://www.destatis.de/test.zip"}
    def test_exact_ags_ars(self):
        r=self.item()
        d=a.compare_gv(self.p/"gv100ad.zip",self.dest/"remote-gv100ad.zip")
        self.assertEqual(d["counts"],{"added":0,"removed":0,"changed":1})
        self.assertEqual(d["changed"][0]["fields"],{"ars":{"before":self.b[1],"after":self.n[1]}})
        self.assertEqual(d["changed"][0]["id"],"60:01057008")
    def test_date_only(self):
        gv(self.dest/"same.zip","20261231",[self.b])
        self.assertEqual(a.compare_gv(self.p/"gv100ad.zip",self.dest/"same.zip")["counts"]["changed"],0)
    def test_duplicate_gv(self):
        gv(self.dest/"bad.zip","20261231",[self.b,self.n])
        with self.assertRaises(ValueError): a.gv_records(self.dest/"bad.zip")
    def test_archive_atomic_dedup_selection(self):
        item=self.item()
        a.archive(self.root,"gv-isys",item,self.dest,"20261231T000000123456Z",self.src)
        new=self.data/item["archived_snapshot"]
        a.verified_folder(new)
        self.assertFalse((self.dest/"remote-gv100ad.zip").exists())
        self.assertEqual(u.verified_snapshot(self.data,self.src)[0],new)
        self.assertTrue((self.dest/"object-diff.json").is_file())
        self.assertFalse((self.data/"gv-isys/current").exists())
        (self.dest/"remote-gv100ad.zip").write_bytes((new/"gv100ad.zip").read_bytes())
        a.archive(self.root,"gv-isys",{"status":"inhalt_identisch"},self.dest,"20261231T000001123456Z",self.src)
        self.assertFalse((self.dest/"remote-gv100ad.zip").exists())
        self.assertEqual(len(list(new.parent.iterdir())),2)
    def test_corrupt_no_archive(self):
        item=self.item()
        (self.dest/"remote-gv100ad.zip").write_text("tampered")
        with self.assertRaises(ValueError):a.archive(self.root,"gv-isys",item,self.dest,"20261231T000000123456Z",self.src)
        self.assertEqual(list(self.p.parent.iterdir()),[self.p])
    def test_old_no_archive(self):
        item=self.item();item["status"]="quelle_aelter_als_lokal"
        a.archive(self.root,"gv-isys",item,self.dest,"20261231T000000123456Z",self.src)
        self.assertEqual(list(self.p.parent.iterdir()),[self.p])
    def test_failed_comparison_preserves_original(self):
        item=self.item()
        with patch.object(a,"compare_gv",side_effect=ValueError("test")):
            a.archive(self.root,"gv-isys",item,self.dest,"20261231T000000123456Z",self.src)
        self.assertIn("comparison_error",item)
        self.assertEqual(a.read(self.data/item["archived_snapshot"]/"archive-manifest.json")["comparison_status"],"vergleich_fehlgeschlagen")
    def test_wfs_geometry_change(self):
        try:a.geometry_loader()
        except ImportError:self.skipTest("GEOS Python binding unavailable")
        old,new=self.root/"old",self.root/"new"
        p={"ags":"01057008","rs":"010570008008"}
        wfs(old,"500000 6000000 500010 6000000 500010 6000010 500000 6000010 500000 6000000",p)
        wfs(new,"500000 6000000 500020 6000000 500020 6000010 500000 6000010 500000 6000000",{**p,"rs":"010575785008"})
        d=a.compare_wfs(old,new,"ave:VerwaltungsEinheit")
        self.assertEqual(d["counts"],{"added":0,"removed":0,"changed":1,"geometry_changed":1})
        self.assertAlmostEqual(d["geometry_changed"][0]["symmetric_difference_m2"],100)
        self.assertEqual(a.compare_wfs(old,old,"ave:VerwaltungsEinheit")["counts"]["geometry_changed"],0)
    def test_wfs_managed_baseline(self):
        land=self.data/"de.sh";old=land/"snapshots/20261224T192645Z-full";old.mkdir(parents=True)
        new=land/"snapshots/20261231T000000123456Z-v110";new.mkdir()
        src={"url":"https://test.invalid","layer":"ave:VerwaltungsEinheit"}
        a.write(new/"archive-manifest.json",{"source_id":"de.sh","source_url":src["url"],"layer":src["layer"]});sums(new)
        self.assertEqual(a.latest_wfs(land,old,src),new)
        (new/"archive-manifest.json").write_text("{}")
        with self.assertRaises(ValueError):a.latest_wfs(land,old,src)
    def test_vg_object_fingerprint(self):
        def vgzip(folder,geom):
            folder.mkdir(); p=folder/"DE_VG25.gpkg"
            with contextlib.closing(sqlite3.connect(p)) as c, c:
                c.execute("CREATE TABLE gpkg_geometry_columns(table_name,column_name)")
                for level in ("gem","vwg","krs","rbz","lan"):
                    t="vg25_"+level
                    c.execute("INSERT INTO gpkg_geometry_columns VALUES (?,?)",(t,"geom"))
                    c.execute(f"CREATE TABLE {t}(fid INTEGER, objid TEXT, ags TEXT, ars TEXT, geom BLOB)")
                    c.execute(f"INSERT INTO {t} VALUES (1,'id','01057008','010575785008',?)",(b"GP"+(geom if level=="gem" else b"same"),))
            z=folder/"vg.zip"
            with zipfile.ZipFile(z,"w") as out:out.write(p,p.name)
            return z
        old=vgzip(self.root/"one",b"old");new=vgzip(self.root/"two",b"new")
        d=a.compare_vg(old,new)
        self.assertEqual(d["counts"],{"added":0,"removed":0,"changed":1})
        self.assertEqual(set(d["changed"][0]["fields"]),{"geometry_blob_sha256"})
    def test_destatis_evidence(self):
        try: import openpyxl
        except ImportError:self.skipTest("openpyxl unavailable in this interpreter")
        import shutil
        import importlib.util
        parser=importlib.util.find_spec("parse_gebietsaenderungen").origin
        dest=self.root/"source/scripts/verwaltungsgebiete";dest.mkdir(parents=True)
        shutil.copy2(parser,dest/"parse_gebietsaenderungen.py")
        folder=self.data/"gebietsaenderungen/snapshots/20261231T000000Z";folder.mkdir(parents=True)
        book=openpyxl.Workbook();book.active.title="Deckblatt"
        ws=book.create_sheet("Gebietsaenderungen")
        for cell, label in {"A3":"Kennziffer","B3":"Regionaleinheit","C3":"Amtlicher Regionalschlüssel (ARS)","D3":"Amtlicher Gemeindeschlüssel (AGS)","F3":"Änderungsart 1)","I3":"Amtlicher Regionalschlüssel (ARS)","J3":"Amtlicher Gemeindeschlüssel (AGS)","L3":"juristisch","M3":"statistisch"}.items():ws[cell]=label
        ws.append(["01/2026/0001-R","Gemeinde",self.b[1],self.b[0],"Bönebüttel","3",None,None,self.n[1],self.n[0],"Bönebüttel","01.01.2026","01.01.2026"])
        name="gebietsaenderungen-2026.xlsx";book.save(folder/name);book.close()
        (folder/"source-url.txt").write_text("https://www.destatis.de/2026-12.xlsx")
        sums(folder);self.item()
        diff=a.compare_gv(self.p/"gv100ad.zip",self.dest/"remote-gv100ad.zip")
        r=a.evidence(self.root,folder,{"gv":diff},name)
        self.assertEqual(len(r["matches"]["gv"]),1)
        self.assertEqual(r["matches"]["gv"][0]["candidates"][0]["source_row"],4)
        self.assertEqual(r["matches"]["gv"][0]["candidates"][0]["valid_from_legal"],"2026-01-01")
    def test_download_workflow_report(self):
        conf=self.root/"source/config/verwaltungsgebiete";conf.mkdir(parents=True)
        a.write(conf/"update-sources.json",{"schema_version":1,"auto_activate":False,
            "reference_sources":{"gv-isys":self.src,"gebietsaenderungen":{},"vg25":{},"gemfa":{}}})
        def changed(data,source,dest):
            gv(dest/"remote-gv100ad.zip","20261231",[self.n])
            return {"status":"inhalt_geaendert","local_snapshot":str(self.p.relative_to(self.data)),
                "local":{"reference_date":"2026-11-30"},"remote":{"reference_date":"2026-12-31"},
                "remote_zip_sha256":u.sha(dest/"remote-gv100ad.zip"),"download_url":"https://www.destatis.de/test.zip"}
        same={"status":"inhalt_identisch"}
        with patch.object(u,"check_gv",side_effect=changed),patch.object(u,"check_changes",return_value=dict(same)),patch.object(u,"check_vg",return_value=dict(same)),patch.object(u,"check_gemfa",return_value=dict(same)),patch.object(u,"check_state",return_value={"status":"wfs_featureinhalt_identisch"}),contextlib.redirect_stdout(io.StringIO()):
            # No local evidence snapshot configured: archive completed, error explicitly reported.
            self.assertEqual(u.run(self.root,("de.sh",),True,archive=True),1)
        checks=self.data/"aktualitaetspruefungen"
        run=next(p for p in checks.iterdir() if p.is_dir())
        r=a.read(run/"report.json")
        self.assertEqual(r["sources"]["gv-isys"]["archive_status"],"original_archiviert_nicht_freigegeben")
        self.assertIn("evidence_error",r)
        self.assertTrue((run/"gv-isys/object-diff.json").is_file())
        a.verified_folder(run)
    def test_gemfa_delegate(self):
        a.archive(self.root,"gemfa",{"status":"inhalt_geaendert"},self.dest,"unused",{})
        self.assertFalse((self.data/"gemfa").exists())

if __name__=="__main__":unittest.main()
