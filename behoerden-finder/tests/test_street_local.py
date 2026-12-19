import unittest
from unittest.mock import Mock
from behoerden_finder.street_local import parse_street_candidates, search_street

def item(id,lon=8.2,ags="07315000"):
    return dict(source_id=id,bundesland="07",ort="Mainz",strasse="Lorenz-Schneider-Straße",
                strassenschluessel="123",ags=ags,lon=lon,lat=49.99,source_plz=None)

class StreetLocalTest(unittest.TestCase):
    def test_parse(self):
        self.assertIn(("mainz","lorenz schneider -straße",None),parse_street_candidates("mainz, lorenz schneider -straße"))
        self.assertEqual(parse_street_candidates("Mainz, Lorenz Schneider Str 24"),[])
        self.assertEqual(parse_street_candidates("Mainz, Lorenz Schneider Str 24-26"),[])
        self.assertIn(("Mainz","Lorenz-Schneider-Straße","55129"),parse_street_candidates("55129 Mainz, Lorenz-Schneider-Straße"))

    def test_representative_not_house_number(self):
        conn=Mock()
        def execute(sql,p):
            r=Mock()
            r.fetchall.return_value=[item("1",8.21),item("2",8.22),item("3",8.5)] if "lorenz-schneider-straße" in p["streets"] else []
            return r
        conn.execute.side_effect=execute
        r=search_street(conn,[("Mainz","lorenz schneider -straße",None)])
        self.assertEqual(r["status"],"unique_match")
        m=r["matches"][0]
        self.assertEqual(m["source_id"],"2")
        self.assertIsNone(m["hausnummer"])
        self.assertIsNone(m["postal"]["plz"])
        self.assertEqual(m["street_match_method"],"street_separator_variant")

    def test_ambiguity(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[item("1"),item("2",ags="07315001")]
        self.assertEqual(search_street(conn,[("Mainz","Lorenz-Schneider-Straße",None)])["status"],"ambiguous_match")
