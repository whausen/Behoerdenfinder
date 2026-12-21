import unittest
from unittest.mock import MagicMock,patch
from behoerden_finder import address_suggest as a

class OSMSuggestionsTest(unittest.TestCase):
    def setUp(self):
        self.conn=MagicMock()
        self.conn.execute.return_value.fetchall.return_value=[
            dict(ort="Jugenheim in Rheinhessen",strasse="Holzweg",hnr="6",suffix=""),
            dict(ort="Jugenheim in Rheinhessen",strasse="Holzweg",hnr="60",suffix="")]
        self.conn.execute.return_value.fetchone.return_value={"osm_suggest_ready":True}
        self.query="Holzweg 6, 55270 Jugenheim in Rheinhessen"

    def test_exact_osm_before_prefix_existing(self):
        official=[dict(text="Holzweg 60, 55270 Jugenheim in Rheinhessen",genauigkeit="hausnummer")]
        hit=dict(status="unique_match",matches=[dict(address_inventory="osm",attribution="OSM",lizenz="ODbL-1.0")])
        with patch.object(a,"suggest_existing",return_value=official), \
             patch("behoerden_finder.address_text.search_text_with_osm",return_value=hit) as lookup:
            rows=a.suggest(self.conn,self.query)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["address_inventory"],"osm")
        self.assertEqual(rows[1],official[0])
        lookup.assert_called_once_with(self.conn,self.query)

    def test_ambiguous_or_official_not_advertised_as_osm(self):
        for hit in [dict(status="ambiguous_match",matches=[]),
                    dict(status="unique_match",matches=[dict(source_id="official")])]:
            with patch.object(a,"suggest_existing",return_value=[]), \
                 patch("behoerden_finder.address_text.search_text_with_osm",return_value=hit):
                self.assertEqual(a.suggest(self.conn,self.query),[])

    def test_no_indexes_keeps_existing(self):
        self.conn.execute.return_value.fetchone.return_value={"osm_suggest_ready":False}
        with patch.object(a,"suggest_existing",return_value=[]), \
             patch("behoerden_finder.address_text.search_text_with_osm") as lookup:
            self.assertEqual(a.suggest(self.conn,self.query),[])
            lookup.assert_not_called()

    def test_only_house_number_queries(self):
        self.assertEqual(a.osm_house_candidates("Holzweg"),[])
        self.assertEqual(a.osm_house_candidates("55270 Holzweg 6"),[("Holzweg","","6","55270")])
        self.assertEqual(a.osm_house_candidates("Holzweg 6"),[("Holzweg","","6",None)])

if __name__=="__main__":
    unittest.main()
