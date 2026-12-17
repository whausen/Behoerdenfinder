import unittest
from behoerden_finder.ars_gebiete import fachkategorie, passende_fachflaechen

class FachkategorieTest(unittest.TestCase):
    def test_finanzamt(self):
        self.assertEqual(fachkategorie([{"name":"Finanzamt Wedding"},{"name":"Finanzamt Tempelhof"}]),"finanzamt")
    def test_mixed(self):
        self.assertIsNone(fachkategorie([{"name":"Finanzamt Wedding"},{"name":"Standesamt Mainz"}]))
    def test_unknown(self):
        self.assertIsNone(fachkategorie([{"name":"Sachgebiet Hundesteuer"}]))
    def test_polygon_requires_matching_name(self):
        result={"standort":{"lat":52.5,"lon":13.4}}
        rows=[{"authority_name":"Finanzamt Wedding","territorial_match_verified":True,"geometry":{"type":"Polygon"}},
              {"authority_name":"Finanzamt Mainz","territorial_match_verified":True,"geometry":{"type":"Polygon"}}]
        z=passende_fachflaechen(result,[{"name":"Finanzamt Wedding"}],"finanzamt",None,lambda *a,**kw:{"matches":rows})
        self.assertEqual(len(z["matches"]),1)
        self.assertEqual(z["matches"][0]["authority_name"],"Finanzamt Wedding")
