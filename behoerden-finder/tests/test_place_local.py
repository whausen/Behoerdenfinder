import unittest
from unittest.mock import Mock, patch
from behoerden_finder.place_local import parse_place, search_place

class PlaceTest(unittest.TestCase):
    def test_place_only(self):
        self.assertEqual(parse_place("Mainz"),("Mainz",None))
        self.assertEqual(parse_place("55129 Mainz"),("Mainz","55129"))
        self.assertIsNone(parse_place("Mainz, Lorenz Schneider Str 24"))
        self.assertIsNone(parse_place("Lorenz Schneider Str 24"))

    def test_place_point(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[dict(ags="07315000",ars="073150000000",ort="Mainz",source_key="1",lizenz="CC-BY-4.0",lon=8.2,lat=50)]
        r=search_place(c,"Mainz")
        self.assertEqual(r["status"],"unique_match")
        self.assertIsNone(r["matches"][0]["hausnummer"])
        self.assertIsNone(r["matches"][0]["postal"]["plz"])
        self.assertEqual(r["matches"][0]["geometry_method"],"vg25_point_on_surface")

    def test_plz_intersection(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[dict(ags="07315000",ars="073150000000",ort="Mainz",source_key="1",lizenz="CC-BY-4.0",lon=8.2,lat=50)]
        with patch("behoerden_finder.place_local.resolve_postcode",return_value=dict(plz="55129")):
            r=search_place(c,"Mainz","55129")
        self.assertEqual(r["matches"][0]["geometry_method"],"vg25_plz_intersection_point")
        with patch("behoerden_finder.place_local.resolve_postcode",return_value=dict(plz=None)):
            self.assertEqual(search_place(c,"Mainz","55129")["status"],"postal_unresolved")

    def test_ambiguity(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[{},{}]
        self.assertEqual(search_place(c,"Neustadt")["status"],"ambiguous_match")
