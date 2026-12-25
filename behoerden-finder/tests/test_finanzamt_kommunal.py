import os
import copy
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree.ElementTree import Element
from shapely.geometry import box
try:
    from behoerden_finder import finanzamt_kommunal as k
except ImportError:
    import finanzamt_kommunal as k

def conf():
    p=Path(__file__).with_name("finanzamt_kommunal.json")
    if not p.exists():p=Path(__file__).resolve().parents[2]/"config/gemfa/finanzamt_kommunal.json"
    return k.b.read_json(p)

class Tests(unittest.TestCase):
    def setUp(self):
        self.cfg=conf()
        self.city={"name":"Test","offices":{"1001":{"name":"A","districts":["A"]},
                                           "1002":{"name":"B","districts":["B"]}}}
        self.bound=box(0,0,100,100)
        self.districts={"a":("A","1001","Stadtteil","a",box(0,0,49.5,100)),
                        "b":("B","1002","Stadtteil","b",box(49.5,0,99.5,100))}
        self.oldfa=[({"bufa_nr":"1001"},box(0,0,40,100)),({"bufa_nr":"1002"},box(60,0,100,100))]
        self.oldopen=[({"ags":"01400000"},box(40,0,60,100))]
    def test_exact_counts(self):
        self.assertEqual({a:len(k.names(c)) for a,c in self.cfg["cities"].items()},
                         {"14511000":39,"14612000":19,"14713000":10})
        self.assertEqual(k.names(self.cfg["cities"]["14511000"])["kappel"][1],"3215")
    def test_partition_and_residual(self):
        legal,mask,residual,revised,un,changes,report=k.partition_city("01400000",self.city,self.districts,
                         self.bound,self.oldfa,self.oldopen,[],0.01)
        self.assertAlmostEqual(residual.area,50)
        self.assertAlmostEqual(report["offen_vorher_m2"],2000)
        self.assertEqual(un.area,0)
        self.assertEqual(report["offen_nachher_m2"],0)
        self.assertTrue(revised["1002"].covers(box(99.5,0,100,100)))
        self.assertAlmostEqual(sum(g.area for g in revised.values()),10000)
    def test_uncovered_open_not_filled(self):
        self.districts["b"]=("B","1002","Stadtteil","b",box(50,0,100,100))
        _,_,_,_,un,_,rep=k.partition_city("01400000",self.city,self.districts,self.bound,self.oldfa,self.oldopen,[],.01)
        self.assertAlmostEqual(un.area,50)
        self.assertAlmostEqual(rep["offen_nachher_m2"],50)
    def test_conflict_recorded(self):
        self.oldfa=[({"bufa_nr":"1001"},box(0,0,60,100)),({"bufa_nr":"1002"},box(70,0,100,100))]
        self.oldopen=[({"ags":"01400000"},box(60,0,70,100))]
        *_,changes,rep=k.partition_city("01400000",self.city,self.districts,self.bound,self.oldfa,self.oldopen,[],.01)
        self.assertAlmostEqual(rep["zuordnungswechsel_m2"],1050)
        self.assertTrue(any(a=="1001" and c=="1002" for a,c,g in changes))
    def test_large_border_diff_rejected(self):
        with self.assertRaises(ValueError):
            k.partition_city("01400000",self.city,self.districts,self.bound,self.oldfa,self.oldopen,[],.0001)
    def test_wrong_bufa_rejected(self):
        self.oldfa[1]=({"bufa_nr":"9999"},self.oldfa[1][1])
        with self.assertRaises(ValueError):
            k.partition_city("01400000",self.city,self.districts,self.bound,self.oldfa,self.oldopen,[],.01)
    def test_bad_topology_rejected(self):
        self.districts["b"]=("B","1002","Stadtteil","b",box(40,0,100,100))
        with self.assertRaises(ValueError):
            k.partition_city("01400000",self.city,self.districts,self.bound,self.oldfa,self.oldopen,[],.01)
    def test_no_blind_interval_reversal(self):
        def el(ref,art,state):
            return Element("r",{"FinanzamtRef":ref,"HausNrArt":art,"v":state})
        def judge(e,n):return {"yes":True,"unknown":None,"no":False}[e.get("v")]
        self.assertEqual(k.safe_ref([el("a","G","yes"),el("b","U","unknown")],(4,""),judge),"a")
        self.assertIsNone(k.safe_ref([el("a","G","yes"),el("b","G","unknown")],(4,""),judge))
        self.assertIsNone(k.safe_ref([el("a","G","yes")],(141,""),judge))
    def test_qualified_street(self):
        cat=k.QualifiedStreets([Element("r",{"PLZ":"09224","Strasse":"Dorfstraße (Grüna)"})])
        self.assertEqual(cat.qualified("09224","Dorfstraße","Grüna"),"Dorfstraße (Grüna)")
        self.assertIsNone(cat.qualified("09224","Dorfstraße","Mittelbach"))
    def test_law_mutation_guard(self):
        def html(cfg):
            rows=[]
            for city in cfg["cities"].values():
                for office in city["offices"].values():
                    head="Von der Kreisfreien Stadt "+city["name"]+" die "+("Stadtteile" if city["kind"]=="arcgis" else "Stadtbezirke")
                    if city["kind"]=="wfs":
                        def joined(x):return ", ".join(x[:-1])+" und "+x[-1]
                        head+=" "+joined(office["districts"])+" sowie die Ortschaften "+joined(office["villages"])
                    rows.append("<tr><td>"+office["name"]+", "+city["name"]+"</td><td>"+head+"</td><td></td><td></td><td></td><td></td></tr>")
                    if city["kind"]!="wfs":
                        rows.extend("<tr><td></td><td>"+n+"</td><td></td><td></td><td></td><td></td></tr>" for n in office["districts"])
            return "<h4>Rechtsbereinigt mit Stand vom 10. Juli 2025</h4><p>Fassung gültig ab: 10. Juli 2025</p><table>"+"".join(rows)+"</table>"
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"law.html"
            p.write_text(html(self.cfg))
            self.assertTrue(k.legal_verify(p,self.cfg))
            p.write_text(html(self.cfg).replace(">Kappel<",">Kappel X<"))
            with self.assertRaises(ValueError):k.legal_verify(p,self.cfg)
    def test_hk_transform(self):
        rows=[{"oid":"a","zone":"33","ostwert":"354330.303","nordwert":"5634651.954"},
              {"oid":"b","zone":"32","ostwert":"450000","nordwert":"5640000"}]
        xy=k.transform_hk(rows)
        self.assertAlmostEqual(xy["a"][0],776696.893053352,places=3)
        self.assertAlmostEqual(xy["a"][1],5639977.19172408,places=3)
        self.assertEqual(xy["b"],(450000.,5640000.))
        rows[0]["zone"]="99"
        with self.assertRaises(ValueError):k.transform_hk(rows)
    def test_gpkg_export_readback(self):
        backend_path=os.environ.get("VG25_TEST_BACKEND")
        if not backend_path:
            # The installed project carries the VG25 builder in scripts.
            candidate=Path(__file__).resolve().parents[2]/"scripts/verwaltungsgebiete/build_vg25_gemfa.py"
            if not candidate.is_file():self.skipTest("VG25-Backend nicht vorhanden")
            backend_path=candidate
        backend=k.b.geom_backend(Path(backend_path))
        import subprocess
        with tempfile.TemporaryDirectory() as t:
            t=Path(t)
            raw=t/"seed.geojson"
            raw.write_text(json.dumps({"type":"FeatureCollection","features":[{
                "type":"Feature","properties":{"id":"a"},"geometry":k.s.geometry.mapping(box(0,0,1,1))}]}))
            dst=t/"test.gpkg"
            subprocess.run(["ogr2ogr","-f","GPKG",str(dst),str(raw),"-a_srs","EPSG:25832"],check=True)
            feature=k.d.feature("rest:test",None,"Test","kommunalgrenze_abweichend","boundary_residual",
                                "14511000",1,"test",box(0,0,1,1))
            k.d.export(dst,t,"kommunale_restflaechen",[feature],backend)
            self.assertEqual(len(k.h.read_features(dst,"kommunale_restflaechen",backend)),1)
    def test_real_sources_optional(self):
        root=os.environ.get("KOMMUNAL_SOURCE_TEST")
        if not root:self.skipTest("Live-Quellarchive optional, Build prüft diese zwingend.")
        root=Path(root)
        backend=k.b.geom_backend(Path(os.environ["VG25_TEST_BACKEND"]))
        self.assertTrue(k.legal_verify(root/"law"/"fvwzuvo.html",self.cfg))
        for a,c in self.cfg["cities"].items():
            with tempfile.TemporaryDirectory() as t:
                districts,rep=k.read_districts(root/a,c,Path(t),backend)
                self.assertEqual(len(districts),len(k.names(c)))
                self.assertLessEqual(rep["overlap_m2"],.1)
    def test_real_chemnitz_pilot_optional(self):
        root=os.environ.get("KOMMUNAL_SOURCE_TEST")
        pilot=os.environ.get("CHEMNITZ_PILOT_GPKG")
        if not root or not pilot:self.skipTest("Chemnitz Originalpilot optional")
        backend=k.b.geom_backend(Path(os.environ["VG25_TEST_BACKEND"]))
        city=self.cfg["cities"]["14511000"]
        rows=backend.gpkg_rows(Path(pilot),"basis",["bufa"])
        geoms={x["bufa"]:k.s.from_wkb(backend.wkb(x["geometry_blob"])) for x in rows}
        boundary=k.d.union(list(geoms.values()))
        oldfa=[({"bufa_nr":c},g) for c,g in geoms.items() if c]
        oldopen=[({"ags":"14511000"},geoms[""])]
        with tempfile.TemporaryDirectory() as t:
            districts,rep=k.read_districts(Path(root)/"14511000",city,Path(t),backend)
            *_,report=k.partition_city("14511000",city,districts,boundary,oldfa,oldopen,[],.01)
        print("Originalpilot Chemnitz:",json.dumps(report,ensure_ascii=False),flush=True)
        self.assertLess(report["offen_nachher_m2"],100000)
        self.assertAlmostEqual(report["offen_vorher_m2"],37215084.58150325,places=1)
        self.assertGreater(report["zuordnungswechsel_m2"],1000000)
if __name__=="__main__":unittest.main()
