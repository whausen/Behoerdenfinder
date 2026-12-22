import unittest
from unittest.mock import Mock, patch
from behoerden_finder.street_local import parse_street_candidates, search_street, search_national_street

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
        def execute(sql,p=None):
            r=Mock()
            if p is None:
                r.fetchone.return_value={"city_alias_ready":False}
                return r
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

    def test_national_unique_place(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[{"ort":"Mainz"}]
        with patch("behoerden_finder.street_local.national_index_ready",return_value=True), \
             patch("behoerden_finder.street_local.search_street",return_value={"status":"unique_match","matches":[item("1")]}) as scoped:
            r=search_national_street(conn,"Lorenz-Schneider-Straße")
        self.assertEqual(r["status"],"unique_match")
        scoped.assert_called_once_with(conn,[("Mainz","Lorenz-Schneider-Straße",None)])

    def test_national_ambiguous(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[{"ort":"Mainz"},{"ort":"Kassel"}]
        with patch("behoerden_finder.street_local.national_index_ready",return_value=True):
            r=search_national_street(conn,"Hauptstraße")
        self.assertEqual(r["status"],"ambiguous_match")
        self.assertEqual(r["places"],["Mainz","Kassel"])

    def test_missing_index_no_scan(self):
        conn=Mock()
        with patch("behoerden_finder.street_local.national_index_ready",return_value=False):
            r=search_national_street(conn,"Hauptstraße")
        self.assertEqual(r["status"],"national_index_missing")
        conn.execute.assert_not_called()
