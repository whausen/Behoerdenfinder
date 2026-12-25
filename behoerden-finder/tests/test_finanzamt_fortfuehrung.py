import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import zipfile
from behoerden_finder import finanzamt_fortfuehrung as f
from behoerden_finder import finanzamt_kommunal_nrw as n
from behoerden_finder import finanzamt_kommunal as k

CFG=Path(__file__).resolve().parents[2]/"config/gemfa"
class Tests(unittest.TestCase):
    def setUp(self):
        self.conf=f.b.read_json(CFG/"gemfa-konflikte-de.sn.json")
        self.nrw=f.b.read_json(CFG/"finanzamt_kommunal_nrw.json")
    def test_conflict_registry(self):
        self.assertEqual(len(self.conf["cases"]),11)
        self.assertEqual(len({(x["plz"],x["strasse"],x["hausnummer"]) for x in self.conf["cases"]}),11)
        self.assertEqual(sum(x["strasse"]=="Parkstraße" for x in self.conf["cases"]),9)
        a={self.conf["ags"]:{"counts":{"widerspruch":11},"conflict_examples":self.conf["cases"]}}
        f.verify_conflict_catalog(self.conf,a)
        bad=copy.deepcopy(a);bad[self.conf["ags"]]["conflict_examples"][0]["kommunal_bufa"]="0000"
        with self.assertRaises(ValueError):f.verify_conflict_catalog(self.conf,bad)
    def test_recheck_each_export(self):
        root=ET.Element("GemFA")
        offices=ET.SubElement(root,"FinanzamtListe"); rules=ET.SubElement(root,"AdressezustaendigkeitListe")
        for code in ("3214","3215"):
            ET.SubElement(offices,"Finanzamt",FinanzbehoerdeId="F"+code,BuFaNr=code,Name=code)
        for street,plz,code in (("Parkstraße","09120","3214"),("Haydnstraße","09119","3214"),("An der Heideschänke","09127","3215")):
            ET.SubElement(rules,"Adressezustaendigkeit",FinanzamtRef="F"+code,PLZ=plz,Strasse=street,HausNrArt="B")
        old=f.recheck(root,self.conf,self.conf["gemfa_sha256"])
        self.assertEqual(old["counts"],{"widerspruch_unveraendert":11})
        rules[0].set("FinanzamtRef","F3215");rules.remove(rules[-1])
        new=f.recheck(root,self.conf,"new")
        self.assertEqual(new["counts"],{"stimmt_mit_archivierter_rechtszuordnung_ueberein":9,"widerspruch_unveraendert":1,"offen_keine_eindeutige_regel":1})
        with self.assertRaises(ValueError):f.recheck(root,self.conf,self.conf["gemfa_sha256"])
    def test_remote_not_stale(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);raw=b"<GemFA/>";z=p/"remote-gemfa.zip"
            with zipfile.ZipFile(z,"w") as a:a.writestr("GemFA_20270101_0000.xml",raw)
            r={"status":"inhalt_geaendert","remote":{"export_date":"20270101_0000","zip_sha256":f.b.sha(z),"xml_sha256":hashlib.sha256(raw).hexdigest()}}
            self.assertEqual(f.extract_remote(r,p,p)[0],raw)
            z.unlink()
            with self.assertRaises(ValueError):f.extract_remote(r,p,p)
    def test_monitor_runs_and_archives_quick(self):
        import shutil
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);c=root/"source/config/gemfa";shutil.copytree(CFG,c)
            previous=root/"baseline";previous.mkdir()
            f.b.write_json(previous/"kommunal-adressabgleich.json",{self.conf["ags"]:{"counts":{"widerspruch":11},"conflict_examples":self.conf["cases"]}})
            raw=b'<GemfaExport xmlns="http://www.itzbund.de/GEMFA/Export/01"><FinanzamtListe/><AdressezustaendigkeitListe/></GemfaExport>';result={"export_date":"20261216_0631","xml_sha256":self.conf["gemfa_sha256"]}
            manifest={"sources":{"gemfa_sha256":self.conf["gemfa_sha256"]}}
            with patch.object(f,"find_release",return_value=previous), patch.object(f,"release",return_value=({"manifest.json":"m","kommunal-adressabgleich.json":"a"},manifest,{})), patch.object(f,"extract_remote",return_value=(raw,result)), patch.object(f,"recheck",return_value={"counts":{"widerspruch_unveraendert":11}}), patch.object(f.k,"address_fingerprints",return_value={"matcher":"hash"}):
                out=root/"check"
                report=f.monitor(root,out,{},root,False)
            self.assertEqual(report["gemfa_conflicts"],{"widerspruch_unveraendert":11})
            self.assertFalse(report["auto_activate"])
            self.assertTrue((out/"gemfa-konfliktpruefung.json").is_file())
            self.assertTrue((out/"finanzamt_kommunal_nrw.json").is_file())
    def test_nrw_partition_preserves_outside(self):
        from shapely.geometry import box
        boundary=box(0,0,10,10)
        city={"name":"Test","offices":{"1000":{},"2000":{}}}
        districts={"a":("A","1000","Stadtteil","a",box(0,0,5,10)),
                   "b":("B","2000","Stadtteil","b",box(5,0,10,10))}
        old=[({"bufa_nr":"1000"},box(-5,0,4,10)),({"bufa_nr":"2000"},box(6,0,10,10))]
        opened=[({"ags":"01"},box(4,0,6,10))]
        legal,mask,residual,revised,remaining,changes,report=n.partition_city("01",city,districts,boundary,old,opened,[],.01)
        self.assertAlmostEqual(report["offen_vorher_m2"],20.)
        self.assertTrue(remaining.is_empty);self.assertTrue(residual.is_empty)
        self.assertAlmostEqual(sum(g.area for g in revised.values()),100.)
        self.assertAlmostEqual(old[0][1].difference(boundary).area,50.)
    def test_foreign_bufa_mask_and_national_preservation(self):
        from shapely.geometry import box
        boundary=box(0,0,10,10)
        city={"name":"Test","offices":{"1000":{},"2000":{}}}
        districts={"a":("A","1000","Stadtteil","a",box(0,0,5,10)),
                   "b":("B","2000","Stadtteil","b",box(5,0,9,10))}
        def feat(code,g):
            return ({"bufa_nr":code,"methoden":'["address_voronoi"]'},g)
        old=[feat("1000",box(0,0,4,10)),feat("2000",box(5,0,8,10)),
             feat("3000",box(8,0,15,10)),feat("4000",box(20,0,21,10))]
        opened=[({"ags":"01"},box(4,0,5,10))]
        with self.assertRaisesRegex(ValueError,"Unbelegte fremde BUFA"):
            n.partition_city("01",city,districts,boundary,old,opened,[],.2)
        with self.assertRaises(ValueError):
            n.partition_city("01",city,districts,boundary,old,opened,[],.2,{"3000":box(8,0,9,10)})
        legal,mask,residual,revised,remaining,changes,report=n.partition_city(
            "01",city,districts,boundary,old,opened,[],.2,{"3000":box(8,0,10,10)})
        self.assertAlmostEqual(report["fremdbufa"]["3000"]["korrigiert_m2"],10.)
        self.assertAlmostEqual(report["fremdbufa"]["3000"]["rest_ausserhalb_rechtsmaske_m2"],10.)
        self.assertTrue(revised["3000"].equals(box(9,0,10,10)))
        self.assertTrue(remaining.is_empty)
        rebuilt,proof=n.rebuild_offices(old,{"01":legal},{"01":mask},{"01":(revised,remaining)},{"01":boundary})
        current={p["bufa_nr"]:(p,g) for p,g in rebuilt}
        self.assertTrue(current["3000"][1].equals(box(9,0,15,10)))
        self.assertTrue(current["4000"][1].equals(old[-1][1]))
        self.assertEqual(current["4000"][0],old[-1][0])
        self.assertAlmostEqual(proof["3000"]["verlust_m2"],10.)
        self.assertEqual(proof["3000"]["differenz_ausserhalb_rechtsmasken_m2"],0.)
        # Full transfer inside the city must still retain the national office outside it.
        districts["b"]=("B","2000","Stadtteil","b",box(5,0,10,10))
        legal,mask,_,revised,remaining,_,report=n.partition_city(
            "01",city,districts,boundary,old,opened,[],.2,{"3000":box(8,0,10,10)})
        self.assertTrue(revised["3000"].is_empty)
        rebuilt,_=n.rebuild_offices(old,{"01":legal},{"01":mask},{"01":(revised,remaining)},{"01":boundary})
        self.assertTrue(dict((p["bufa_nr"],g) for p,g in rebuilt)["3000"].equals(box(10,0,15,10)))
    def test_foreign_bufa_historical_evidence(self):
        from shapely.geometry import box
        city={"offices":{"1000":{},"2000":{}}}
        original=box(8,0,10,10)
        old=[({"bufa_nr":"3000"},box(8,0,15,10))]
        p={"ags":"01","bufa_nr":"3000","gebiet_id":"teil:01:3000","geometry_status":"address_voronoi",
           "source_id":"gemfa_adressen_de_vg25","adresspunkte":1,"eindeutige_punkte":1}
        hist=[(p,original)]
        report={"ags":"01","status":"teilgebiete_abgeleitet","direkte_bufa":["1000","2000"],
                "eindeutige_bufa":{"3000":1},"teilflaechen":{"3000":20.},"adress_sha256":"a"*64}
        auth={"3000":{"rule":{"expected_historical_support_points":1}}}
        proof,geoms=n.foreign_evidence("01",city,box(0,0,10,10),old,hist,report,auth)
        self.assertEqual(proof["3000"]["historische_stuetzpunkte"],1)
        self.assertTrue(geoms["3000"].equals(original))
        with self.assertRaises(ValueError):
            n.foreign_evidence("01",city,box(0,0,10,10),old,[(p,box(6,0,8,10))],report,auth)
        with self.assertRaises(ValueError):
            n.foreign_evidence("01",city,box(0,0,10,10),old,hist,{**report,"eindeutige_bufa":{"3000":2}},auth)
        with self.assertRaises(ValueError):
            n.foreign_evidence("01",city,box(0,0,10,10),old,[(dict(p,geometry_status="official"),original)],report,auth)
    def test_foreign_bufa_identity(self):
        cfg={"cities":{"01":{"offices":{"1000":{},"2000":{}},"foreign_offices":{"3000":{
             "name":"Test","finanzbehoerde_id":"F3","general_ags":"02",
             "policy":"only_archived_address_voronoi_geometry_inside_verified_legal_mask"}}}}}
        vals=({"01":{},"02":{}},{"F1":{"BuFaNr":"1000"},"F2":{"BuFaNr":"2000"},
              "F3":{"BuFaNr":"3000","Name":"Test"}},{"01":{"F1","F2"},"02":{"F3"}},None,None,None)
        with patch.object(n.b,"catalog",return_value=vals):
            self.assertEqual(n.foreign_office_verify(None,cfg)["01"]["3000"]["gemfa_id"],"F3")
            vals[2]["01"].add("F3")
            with self.assertRaises(ValueError):n.foreign_office_verify(None,cfg)
    def test_foreign_law_fingerprint(self):
        cfg=copy.deepcopy(self.nrw)
        rule=cfg["cities"]["05911000"]["foreign_offices"]["5314"]
        self.assertEqual(rule["general_ags"],"05913000")
        self.assertEqual(rule["name"],"Dortmund-West")
        self.assertEqual(rule["clause_sha256"],"9a37c413160d5c4496ca75e7b9a17f8465329ddd41011ea4fd78b74f969a96de")
        synthetic={"reference_date":"2026-11-30","law":{"citation":"test","version_date":"2026-01-01",
          "valid_until":"2026-12-31","known_versions":["2026-01-01"]},"cities":{"01":{
          "name":"Test","offices":{},"foreign_offices":{"3000":{"name":"Test B","number":18,
          "general_city":"Other","citation":"Test scope","clause_sha256":hashlib.sha256(b"bezirk b,").hexdigest()}}}}}
        raw="Fassungen aktuellste Fassungen weitere Fassungen vom 01.01.2026 weitere Funktionen Fassung gültig ab 01.01.2026 gültig bis 31.12.2026 18. der Bezirk des Finanzamts Test B mit Sitz in Other Bezirk B, 19. der Bezirk"
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"law.html";p.write_text(raw)
            self.assertIn("3000",n.legal_verify(p,synthetic)["foreign_clauses"]["01"])
            p.write_text(raw.replace("Bezirk B,","Bezirk C,"))
            with self.assertRaises(ValueError):n.legal_verify(p,synthetic)
    def test_catalogue_license_guard(self):
        city=self.nrw["cities"]["05911000"]
        data={"success":True,"result":{"license_id":"http://dcat-ap.de/def/licenses/dl-zero-de/2.0","resources":[{"id":city["catalogue_resource"],"url":city["url"]+"/query?f=geojson"}]}}
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"cat.json";f.b.write_json(p,data);n.catalogue_verify(p,city)
            data["result"]["license_id"]="unknown";f.b.write_json(p,data)
            with self.assertRaises(ValueError):n.catalogue_verify(p,city)
    def test_nrw_complete_district_mapping(self):
        self.assertEqual({a:c["count"] for a,c in self.nrw["cities"].items()},{"05315000":86,"05911000":6})
        col=self.nrw["cities"]["05315000"]["offices"]
        self.assertEqual({code for code,x in col.items() if "Brück" in x["districts"]},{"5216"})
        self.assertEqual({code for code,x in col.items() if "Bocklemünd/Mengenich" in x["districts"]},{"5223"})
        self.assertEqual({code for code,x in col.items() if "Sülz" in x["districts"]},{"5219"})
    def test_city_id_name_guard(self):
        city={"count":1,"id_field":"id","name_field":"n","offices":{"1000":{"district_ids":{"1":"A"}}}}
        obj={"type":"FeatureCollection","features":[{"properties":{"id":1,"n":"A"},"geometry":{"type":"Polygon","coordinates":[]}}]}
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"a.json";f.b.write_json(p,obj);n.city_signature(p,city)
            obj["features"][0]["properties"]["n"]="B";f.b.write_json(p,obj)
            with self.assertRaises(ValueError):n.city_signature(p,city)
    def test_law_change_guard(self):
        # Synthetic version list/declared clauses: no dependency on live network.
        cfg={"reference_date":"2026-11-30","law":{"citation":"test","version_date":"2026-01-01","valid_until":"2026-12-31","known_versions":["2027-01-01"]},"cities":{"01":{"name":"Test","offices":{"1000":{"name":"Test A","number":1,"clause_sha256":hashlib.sha256(b"bezirk a,").hexdigest()}}}}}
        text="Fassungen aktuellste Fassungen weitere Fassungen vom 01.01.2027 vom 01.01.2026 weitere Funktionen Fassung gültig ab 01.01.2026 gültig bis 31.12.2026 1. der Bezirk des Finanzamts Test A mit Sitz in Test Bezirk A, 2. der Bezirk"
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"law.html";p.write_text(text);self.assertEqual(n.legal_verify(p,cfg)["new_versions"],[])
            p.write_text(text.replace("Bezirk A,","Bezirk B,"))
            with self.assertRaises(ValueError):n.legal_verify(p,cfg)
    @unittest.skipUnless(os.environ.get("NRW_SOURCECHECK"),"Optionale Originalquellen-Prüfung")
    def test_original_nrw(self):
        base=Path(os.environ["NRW_SOURCECHECK"]);backend=f.b.geom_backend(Path(os.environ["VG25_TEST_BACKEND"]))
        n.legal_verify(base/"law.html",self.nrw)
        for ags,fn in [("05315000","koeln"),("05911000","bochum")]:
            city=self.nrw["cities"][ags]
            with tempfile.TemporaryDirectory() as t:
                root=Path(t);snap=root/"snapshot";snap.mkdir();work=root/"work";work.mkdir()
                import shutil
                raw=snap/"stadtteile.geojson";shutil.copyfile(base/(fn+".geojson"),raw)
                if ags=="05315000":
                    cat=snap/"catalogue.html";shutil.copyfile(base/"koeln-catalogue.html",cat)
                else:
                    # Geometry fixture has no archived CKAN response; supply a
                    # minimal catalogue fixture (actual build downloads CKAN).
                    cat=snap/"catalogue.json";f.b.write_json(cat,{"success":True,"result":{
                        "license_id":"http://dcat-ap.de/def/licenses/dl-zero-de/2.0",
                        "resources":[{"id":city["catalogue_resource"],"url":city["url"]+"/query?f=geojson"}]}})
                proof=n.catalogue_verify(cat,city)
                f.b.write_json(snap/"manifest.json",{"raw":raw.name,"requests":{
                    raw.name:{"sha256":f.b.sha(raw)},cat.name:{"sha256":f.b.sha(cat)}},
                    "metadata":{"signature":n.city_signature(raw,city),"license_proof":proof}})
                f.h.write_sums(snap);data,report,_=n.read_city(snap,city,work,backend)
                self.assertEqual(len(data),city["count"]);self.assertLessEqual(report["cross_bufa_overlap_m2"],k.TOL)

if __name__=="__main__":unittest.main()
