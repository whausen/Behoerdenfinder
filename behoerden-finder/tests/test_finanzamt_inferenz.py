import json
from pathlib import Path
from dataclasses import replace
import sqlite3
import tempfile
import unittest

from behoerden_finder import finanzamt_inferenz_core as c
from behoerden_finder import finanzamt_inferenz as inf

CFG=json.loads((Path(__file__).resolve().parents[2]/"config/gemfa/finanzamt_inferenz.json").read_text())

def p(i,x=0,y=0,bufa="1001",district="A",nr=None,key="X",ref="1001"):
    return c.Point(str(i),x,y,"14511000","Teststraße",str(nr or i),"09119",key,district,bufa,ref)

class Tests(unittest.TestCase):
    def test_vote_and_hybrid(self):
        q=p(12,nr=12,bufa=None,ref="1002")
        neighbors=[p(i,i,0,nr=i) for i in (2,4,6,14,16)]
        r=c.predict(q,c.Index(neighbors,250),CFG)
        self.assertEqual(r["M6"]["bufa"],"1001")
        self.assertEqual(r["M4"]["bufa"],"1001")
        # No model may read the held-out legal or GemFA label.
        self.assertEqual(r,c.predict(replace(q,reference="1001",label="9999"),c.Index(neighbors,250),CFG))
    def test_district_guard(self):
        q=p(12,nr=12,bufa=None)
        r=c.predict(q,c.Index([p(i,i,district="B") for i in (2,4,6,8,10)],250),CFG)
        self.assertEqual(r["M3"]["bufa"],"1001"); self.assertIsNone(r["M6"]["bufa"])
    def test_coincident_or_conflicting_sites(self):
        q=p(12,nr=12,bufa=None)
        neighbors=[p(1,0),p(2,1),p(3,1),p(4,2),p(5,2,bufa="1002")]
        r=c.predict(q,c.Index(neighbors,250),CFG)
        self.assertEqual(r["M3"]["support"],1)
        self.assertIsNone(r["M6"]["bufa"])
    def test_tied_nearest(self):
        q=p(12,bufa=None)
        r=c.predict(q,c.Index([p(1,-1),p(2,1,bufa="1002")],250),CFG)
        self.assertIsNone(r["M1"]["bufa"])
    def test_other_parity_no_bracket(self):
        q=p(12,nr=12)
        r=c.predict(q,c.Index([p(1,1,nr=11),p(2,2,nr=13)],250),CFG)
        self.assertIsNone(r["M4"]["bufa"])
    def test_no_street_extrapolation(self):
        q=p(12,nr=12)
        r=c.predict(q,c.Index([p(1,1,nr=10),p(2,2,nr=8)],250),CFG)
        self.assertIsNone(r["M4"]["bufa"])
    def test_m4_conflict_blocks_hybrid(self):
        q=p(12,nr=12)
        neighbors=[p(i,i,nr=13+i,key="Y") for i in (1,2,3,4,5)]
        neighbors += [p(100,50,nr=2,bufa="1002"),p(101,60,nr=14,bufa="1002")]
        r=c.predict(q,c.Index(neighbors,250),CFG)
        self.assertEqual(r["M4"]["bufa"],"1002")
        self.assertIsNone(r["M6"]["bufa"])
    def test_radius(self):
        q=p(12)
        r=c.predict(q,c.Index([p(1,251)],250),CFG)
        self.assertIsNone(r["M1"]["bufa"])
    def test_duplicate_address_different_coords(self):
        q=p(12,nr=12)
        r=c.predict(q,c.Index([p(99,1,nr=12)],250),CFG)
        self.assertEqual(r["M1"]["support"],0)
    def test_validation_deterministic(self):
        points=[p(i,i*5,0,key=str(i//8),nr=i) for i in range(1,2000)]
        a=c.validate(points,CFG,set())
        b=c.validate(list(reversed(points)),CFG,set())
        self.assertEqual(a,b)
        for group in a.values():
            self.assertGreater(group["test_coordinates"],0)
            for rec in group["methods"].values():
                self.assertEqual(rec["n"],rec["correct"]+rec["wrong"]+rec["abstain"])
    def test_case_verdict(self):
        case={"plz":"09119","strasse":"Teststraße","hausnummer":"17a","gemfa_bufa":"1001","kommunal_bufa":"1002"}
        row={**case,"source_id":"A"}
        r=inf.cases_result([case],[row],{"A":{"M6":{"bufa":"1002"}}})
        self.assertEqual(r[0]["befund"],"nachbarschaft_stuetzt_rechtszuordnung")
        r=inf.cases_result([case],[row,row],{"A":{"M6":{"bufa":"1002"}}})
        self.assertEqual(r[0]["befund"],"nicht_eindeutig_auswertbar")
    def test_eleven_cases_holdout(self):
        cases=json.loads((Path(__file__).resolve().parents[2]/"config/gemfa/gemfa-konflikte-de.sn.json").read_text())["cases"]
        rows=[]
        for i,case in enumerate(cases):
            rows.append({**case,"source_id":"known"+str(i),"source_ags":"14511000",
                         "in_vg25":True,"street_key":case["strasse"],"locality_key":"",
                         "district_id":"A","x":float(i),"y":0.0})
        # Include the same base house number without suffix, also withheld.
        rows.append({**rows[2],"source_id":"base17","hausnummer":"17","x":15.0})
        for i in range(5):
            rows.append({**rows[2],"source_id":"support"+str(i),"hausnummer":str(21+2*i),
                         "gemfa_bufa":"3215","kommunal_bufa":"3215","x":20.0+i})
        report,results,verdicts=inf.analyze("14511000",rows,CFG,cases)
        self.assertEqual(len(verdicts),11)
        self.assertEqual(report["held_out_known_sites"],12)
        for verdict in verdicts:
            for pred in verdict["modelle"].values():
                self.assertTrue(all(not e["id"].startswith("known") and e["id"]!="base17"
                                    for e in pred["evidence"]))
    def test_spatial_export_readback(self):
        try:
            from shapely.geometry import Point,box
        except ImportError:
            self.skipTest("Shapely 2.x unavailable")
        from behoerden_finder.finanzamt_kandidat import geom_backend
        import subprocess
        backend=geom_backend(Path(__file__).resolve().parents[2]/"scripts/verwaltungsgebiete/build_vg25_gemfa.py")
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);dst=folder/"test.gpkg";src=folder/"base.geojson"
            src.write_text(json.dumps({"type":"FeatureCollection","features":[
                {"type":"Feature","properties":{"name":"original"},"geometry":box(500000,5700000,500010,5700010).__geo_interface__}]}))
            subprocess.run(["ogr2ogr","-f","GPKG",str(dst),str(src),"-a_srs","EPSG:25832","-nln","basis"],check=True)
            before=inf.layer_digests(dst)
            inf.export(dst,folder,"adressinferenz",[({"id":"p:1","ags":"01001000","score":0.9},Point(500001,5700001))],"POINT",backend)
            inf.export(dst,folder,"flaecheninferenz",[({"id":"g:1","ags":"01001000","score":None},box(500000,5700000,500010,5700010))],"MULTIPOLYGON",backend)
            self.assertEqual(before["basis"],inf.layer_digests(dst)["basis"])
    def test_layer_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"test.gpkg"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE gpkg_contents(table_name,data_type,description,srs_id)")
                db.execute("INSERT INTO gpkg_contents VALUES('base','attributes','test',NULL)")
                db.execute("CREATE TABLE base(id INTEGER PRIMARY KEY,geom BLOB)")
                db.execute("INSERT INTO base VALUES(1,X'AB')")
            before=inf.layer_digests(path)
            with sqlite3.connect(path) as db: db.execute("UPDATE base SET geom=X'AC'")
            self.assertNotEqual(before,inf.layer_digests(path))
    def test_polygon_neighbor(self):
        try:
            from shapely.geometry import box
        except ImportError:
            self.skipTest("Shapely 2.x unavailable")
        target=box(0,0,10,10)
        areas=inf.polygon_candidates([({"gebiet_id":"u","ags":"12345678","name":"x"},target)],
                                    [({"bufa_nr":"1001"},box(-10,-10,20,20).difference(target))],CFG)
        self.assertEqual(areas[0][0]["vorschlag"],"1001")
        self.assertEqual(areas[0][0]["kontaktanteil"],1.0)
        areas=inf.polygon_candidates([({"gebiet_id":"u","ags":"12345678","name":"x"},target)],
                                    [({"bufa_nr":"1001"},box(10,10,20,20))],CFG)
        self.assertIsNone(areas[0][0]["vorschlag"])

if __name__=="__main__":
    unittest.main()
