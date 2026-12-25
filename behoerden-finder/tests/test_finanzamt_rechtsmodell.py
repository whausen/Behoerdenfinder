import copy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from behoerden_finder import finanzamt_rechtsmodell as r

CFG=Path(__file__).resolve().parents[2]/"config/gemfa/finanzamt_rechtsmodell.json"
CONFIG=json.loads(CFG.read_text())
CITY=CONFIG["cities"]["13003000"]


def law():
    return "Finanzamtszuständigkeitsverordnung M-V\nVom 25. April 2019\n" + "\n".join(
        f"{i}  {name}  Kreisfreie Hansestadt Rostock\n" + "\n".join("    - des Ortsteils "+d+"," for d in ds)
        for i,(name,ds) in enumerate(CITY["office_districts"].items(),5))+"\n7  Schwerin\n"


def raw():
    names=list(CITY["district_ids"])
    names[names.index("Brinkmansdorf")]="Brinckmansdorf"
    names[names.index("Hohe Düne")]="Seebad Hohe Düne"
    return {"type":"FeatureCollection","features":[{"type":"Feature",
        "properties":{"ortsteil":n,"nummer":str(i+1)},"geometry":{"type":"Polygon","coordinates":[]}}
        for i,n in enumerate(names)]}


def catalogue():
    return {"type":"DATASET","title":"Ortsteile","description":"Hanse- und Universitätsstadt Rostock",
        "id":"fixture","resources":[{"id":CITY["resource_id"],"formatShort":"GEOJSON",
        "url":"https://geo.sv.rostock.de/test/ortsteile.geojson",
        "license":{"id":"http://dcat-ap.de/def/licenses/cc-zero","open":True,"active":True}}]}


class Tests(unittest.TestCase):
    def test_config(self):
        r.config_check(CONFIG)
        self.assertEqual(len(CONFIG["bzst_cities"]),23)
        self.assertEqual(len(CITY["district_ids"]),31)

    def test_no_automatic(self):
        c=copy.deepcopy(CONFIG);c["automatic_assignment"]=True
        with self.assertRaises(ValueError):r.config_check(c)

    def test_legal_rows(self):
        self.assertEqual(r.verify_law(law(),CITY),CITY["office_districts"])

    def test_legal_crossed(self):
        text=law().replace("des Ortsteils Gehlsdorf,","des Ortsteils Biestow,")
        with self.assertRaises(ValueError):r.verify_law(text,CITY)

    def test_district_alias_and_field(self):
        self.assertEqual(r.district_field(raw(),CITY),"ortsteil")

    def test_district_missing(self):
        a=raw();a["features"].pop()
        with self.assertRaises(ValueError):r.district_field(a,CITY)

    def test_district_duplicate(self):
        a=raw();a["features"][0]["properties"]["ortsteil"]=a["features"][1]["properties"]["ortsteil"]
        with self.assertRaises(ValueError):r.district_field(a,CITY)

    def test_catalogue_proof(self):
        with patch("behoerden_finder.govdata_catalogue.models",return_value=[catalogue()]):
            self.assertEqual(r.catalogue_proof("",CITY)["resource_id"],CITY["resource_id"])

    def test_catalogue_license_guard(self):
        c=catalogue();c["resources"][0]["license"]["open"]=False
        with patch("behoerden_finder.govdata_catalogue.models",return_value=[c]):
            with self.assertRaises(ValueError):r.catalogue_proof("",CITY)

    def test_catalogue_host_guard(self):
        c=catalogue();c["resources"][0]["url"]="https://example.com/ortsteile.geojson"
        with patch("behoerden_finder.govdata_catalogue.models",return_value=[c]):
            with self.assertRaises(ValueError):r.catalogue_proof("",CITY)

    def test_bzst_list(self):
        cities=list(CONFIG["bzst_cities"].values())
        html="<p>Für die Gemeinden "+", ".join(cities[:-1])+" und "+cities[-1]+" wurden seitens der Landesfinanzverwaltungen</p>"
        self.assertEqual(set(r.verify_bzst(html,CONFIG)),set(cities))
        with self.assertRaises(ValueError):r.verify_bzst(html.replace("Berlin","Potsdam"),CONFIG)

    def test_offices(self):
        ags="13003000";data=({ags:{}},{"a":{"Name":"Rostock","BuFaNr":"4079"},
            "b":{"Name":"Ribnitz-Damgarten","BuFaNr":"4081"}},{ags:{"a","b"}},{},{},0)
        self.assertEqual(r.office_codes(data,ags,CITY)["Rostock"]["bufa"],"4079")
        data[1]["c"]={"Name":"Andere","BuFaNr":"4079"}
        with self.assertRaises(ValueError):r.office_codes(data,ags,CITY)

    def test_registry(self):
        municipalities={a:{"Name":n} for a,n in CONFIG["bzst_cities"].items()}
        municipalities["01111111"]={"Name":"Test"}
        data=(municipalities,{"a":{"BuFaNr":"4079"},"b":{"BuFaNr":"4081"}},
              {"01111111":{"a"}},{"12345":{"b"}},{"12345":{"01111111"}},1)
        cities,extra=r.city_registry(CONFIG,data,{"13003000":100.})
        self.assertEqual(cities[0]["ags"],"13003000")
        self.assertEqual(extra[0]["exklusive_plz_refs"],["b"])

    @unittest.skipUnless(importlib.util.find_spec("shapely"),"Shapely unavailable")
    def test_geometry_plan_and_alternate(self):
        from shapely.geometry import box
        from behoerden_finder.finanzamt_detail import polygon
        a,b,c=map(polygon,[box(0,0,10,10),box(10,0,20,10),box(0,0,20,10)])
        districts={"A":("A","4079","Ortsteil","01",a),"B":("B","4081","Ortsteil","02",b)}
        base=[({"gebiet_id":"a","bufa_nr":"4081","name":"Alt","ags":"13003000"},a),
              ({"gebiet_id":"b","bufa_nr":None,"name":"Offen","ags":"13003000"},b)]
        _,legal,residual,changes,report=r.geometry_plan(c,districts,base)
        self.assertTrue(residual.is_empty)
        self.assertEqual(report["rechtskandidat_abdeckung_prozent"],100.)
        self.assertEqual({p["status"] for p,g in changes},{"abweichung","bisher_offen"})
        codes={"A":{"bufa":"4079","name":"A"},"B":{"bufa":"4081","name":"B"}}
        out,report=r.candidate_map(base,{"b"},legal,"13003000",codes)
        self.assertEqual(report["hypothetischer_gewinn_m2"],100.)
        preserved=[(p,g) for p,g in out if p["id"]=="basis:a"][0]
        self.assertEqual(preserved[0]["bufa"],"4081")
        self.assertTrue(preserved[1].equals(a))

    @unittest.skipUnless(importlib.util.find_spec("shapely"),"Shapely unavailable")
    def test_geometry_overlap_blocks(self):
        from shapely.geometry import box
        from behoerden_finder.finanzamt_detail import polygon
        a,b,c=map(polygon,[box(0,0,11,10),box(10,0,20,10),box(0,0,20,10)])
        districts={"A":("A","4079","Ortsteil","01",a),"B":("B","4081","Ortsteil","02",b)}
        with self.assertRaises(ValueError):r.geometry_plan(c,districts,[])


if __name__=="__main__":
    unittest.main()
