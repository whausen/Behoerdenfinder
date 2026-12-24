"""Regressionstests mit kleinem echten GDAL-GeoPackage (keine DEV-Daten)."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from release import activate, validate, state_status, sha

FIRST="20261224T200316Z-candidate"
SECOND="20261224T201000Z-candidate"
STATE="de.sh"

def write(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+"\n",encoding="utf-8")

def sums(folder):
    files={str(p.relative_to(folder)):sha(p) for p in sorted(folder.rglob("*")) if p.is_file() and p.name!="SHA256SUMS"}
    (folder/"SHA256SUMS").write_text("".join(f"{h}  {n}\n" for n,h in files.items()),encoding="utf-8")
    return files

class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.data=self.root/"geodaten/verwaltungsgebiete"
        self.land=self.data/STATE
        self.input=self.land/"geometriekonsolidierung"/"fixture"
        self.evidence=self.land/"konsolidierung"/"fixture"
        self.input.mkdir(parents=True);self.evidence.mkdir(parents=True)
        self.catalog=self.evidence/"gemeindekatalog-konsolidiert.json"
        write(self.catalog,[{"ags":"01055007","ars":"010550007007"}])
        (self.evidence/"nachweis.txt").write_text("Synthetischer Testnachweis")
        self.eh=sums(self.evidence)
        self.geo={"reference_date":"2026-11-30","geometry_crs":"EPSG:25832",
            "schluesseltest_bestanden":True,"geometriekonsolidierung_bestanden":True,
            "topologie":{"fixture":{"bestanden":True}},"gemeinden":1}
        write(self.input/"geometriekonsolidierung-bericht.json",self.geo)
        self.ih=sums(self.input)
        self.spec={"file":"gemeinden.gpkg","layer":"gemeinden","key":"ags",
                   "key_regex":"01[0-9]{6}","count_field":"gemeinden"}
        self.config={"schema_version":1,"state":STATE,"state_code":"01","status":"configured_candidate",
            "geometry_source":{"product":"synthetisches Testobjekt"},
            "statistical_key_rules":{"evidence_directory":str(self.evidence.relative_to(self.data))},
            "evidence":[{"file":"nachweis.txt"}],
            "release":{"crs":"EPSG:25832","topology_checks":["fixture"],"layers":[self.spec]}}
        self.live=self.root/"source/config/verwaltungsgebiete/de.sh.json"
        write(self.live,self.config)
        self.first=self.make_release(FIRST)
        self.second=self.make_release(SECOND)
    def make_release(self,rid):
        p=self.land/"releases"/rid;p.mkdir(parents=True)
        source=self.root/"fixture.geojson"
        write(source,{"type":"FeatureCollection","crs":{"type":"name","properties":{"name":"EPSG:25832"}},
            "features":[{"type":"Feature","properties":{"ags":"01055007","ars":"010550007007"},
            "geometry":{"type":"Polygon","coordinates":[[[500000,6000000],[500000,6000100],[500100,6000100],[500000,6000000]]]}}]})
        subprocess.run(["ogr2ogr","-f","GPKG",str(p/"gemeinden.gpkg"),str(source),"-nln","gemeinden",
                "-s_srs","EPSG:25832","-t_srs","EPSG:25832","-nlt","MULTIPOLYGON","-lco","SPATIAL_INDEX=YES"],check=True)
        shutil.copy2(self.catalog,p/"gemeindekatalog.json")
        shutil.copy2(self.live,p/"landeskonfiguration.json")
        shutil.copy2(self.input/"geometriekonsolidierung-bericht.json",p/"geometriekonsolidierung-bericht.json")
        shutil.copy2(self.input/"SHA256SUMS",p/"SHA256SUMS-eingabelauf")
        shutil.copy2(self.evidence/"SHA256SUMS",p/"SHA256SUMS-nachweise")
        (p/"build_release.py").write_text("# Test fixture")
        c={"objects":1,"unique_ags":1,"unique_ars":1,"keys_equal":True,
           "source":str(self.catalog.relative_to(self.data)),"sha256":sha(self.catalog)}
        layers={"gemeinden.gpkg":{"layer":"gemeinden","key":"ags","crs":"EPSG:25832",
            "geometry_type":"MULTIPOLYGON","valid":True,"keys_equal":True,
            "geometries_equal":True,"objects":1,"sha256":sha(p/"gemeinden.gpkg")}}
        common={"schema_version":1,"builder_version":"1.1.0","state":STATE,"reference_date":"2026-11-30",
            "geometry_crs":"EPSG:25832","status":"validated_candidate","freigabe":False,
            "finanzamtszuordnung_freigegeben":False,"layers":layers,"gemeindekatalog":c}
        q={**common,"topologie":self.geo["topologie"],"total_objects":1,"layer_count":1}
        for flag in ("schluesseltest_bestanden","geometriekonsolidierung_bestanden","topologie_bestanden",
                "exportvalidierung_bestanden","source_hashes_verified","evidence_hashes_verified"):
            q[flag]=True
        write(p/"qualitaetsbericht.json",q)
        m={**common,"geometry_snapshot":self.config["geometry_source"],"geometry_input":str(self.input.relative_to(self.data)),
           "input_hashes":self.ih,"evidence_hashes":self.eh,"source_hashes":[{"root":"data","path":c["source"],"sha256":c["sha256"]}],
           "config_sha256":sha(self.live),"geometry_report_sha256":sha(p/"geometriekonsolidierung-bericht.json"),
           "builder_sha256":sha(p/"build_release.py"),"quality_report":{"file":"qualitaetsbericht.json","sha256":sha(p/"qualitaetsbericht.json")}}
        write(p/"manifest.json",m);sums(p)
        return p
    def test_validate_read_only(self):
        before={x.name:sha(x) for x in self.first.iterdir()}
        self.assertTrue(validate(self.root,STATE,FIRST,False)["validated"])
        self.assertEqual(before,{x.name:sha(x) for x in self.first.iterdir()})
        self.assertFalse((self.land/"current").exists())
        self.assertFalse((self.land/"freigaben").exists())
    def test_activation_and_rollback(self):
        with contextlib.redirect_stdout(io.StringIO()):
            activate(self.root,STATE,FIRST,"Initialer Test")
            self.assertEqual(state_status(self.root,STATE)["status"],"intern_aktiv")
            self.assertEqual((self.land/"current").readlink(),Path("releases")/FIRST)
            activate(self.root,STATE,FIRST,"Wiederholung")
            self.assertEqual(len(list((self.land/"freigaben").glob("*-activated.json"))),1)
            activate(self.root,STATE,SECOND,"Neuer Kandidat")
            with self.assertRaisesRegex(ValueError,"Rückstufung"):
                activate(self.root,STATE,FIRST,"Älterer Kandidat")
            self.assertEqual((self.land/"current").readlink(),Path("releases")/SECOND)
            activate(self.root,STATE,FIRST,"Bewusste Rückstufung",True)
            self.assertEqual((self.land/"current").readlink(),Path("releases")/FIRST)
            self.assertEqual(len(list((self.land/"freigaben").glob("*-activated.json"))),3)
    def test_tamper_blocks_activation(self):
        with contextlib.redirect_stdout(io.StringIO()):
            activate(self.root,STATE,FIRST,"Test")
            (self.second/"qualitaetsbericht.json").write_text("{}")
            with self.assertRaisesRegex(ValueError,"Prüfsumme"):
                activate(self.root,STATE,SECOND,"Fehlerhafter Kandidat")
            self.assertEqual((self.land/"current").readlink(),Path("releases")/FIRST)
    def test_extra_file_blocks(self):
        (self.first/"not_manifested.txt").write_text("unexpected")
        with self.assertRaisesRegex(ValueError,"manifestierte"):
            validate(self.root,STATE,FIRST,False)
    def test_untracked_current_rejected(self):
        (self.land/"current").mkdir()
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError,"kein symbolischer Link"):
                activate(self.root,STATE,FIRST,"Test")
    def test_evidence_tamper(self):
        (self.evidence/"nachweis.txt").write_text("altered")
        with self.assertRaisesRegex(ValueError,"Prüfsumme"):
            validate(self.root,STATE,FIRST,False)

if __name__=="__main__":
    unittest.main()
