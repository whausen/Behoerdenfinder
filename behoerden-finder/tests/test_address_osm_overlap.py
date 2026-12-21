import unittest
from unittest.mock import Mock,patch
from behoerden_finder import address_search_osm as a
from behoerden_finder import address_text

class ExtractOverlapTest(unittest.TestCase):
    def row(self,region,day,conflict=False):
        return dict(source_id="way/123",quellregion=region,datenstand=day,
                    identity_conflict=conflict,osm_extract_regions=["bb","be"],
                    lizenz="ODbL-1.0",ags="11000000",ars="110000000000",
                    lon=13.4,lat=52.5,source_plz="10115",attribution="OSM")

    def test_same_identity_and_equal_content(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[
            self.row("be","2026-12-19"),self.row("bb","2026-12-20")]
        result=a.search_osm(conn,"Berlin","Testweg","1")
        self.assertEqual(result["status"],"unique_match")
        self.assertEqual(result["examined"],2)
        self.assertEqual(result["matches"][0]["quellregion"],"bb")
        self.assertEqual(result["matches"][0]["osm_extract_regions"],["bb","be"])

    def test_conflict_even_if_other_copy_not_text_match(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[self.row("be","2026-12-19",True)]
        result=a.search_osm(conn,"Berlin","Testweg","1")
        self.assertTrue(result["unresolved_identity"])
        self.assertEqual(result["status"],"ambiguous_match")
        with patch.object(address_text,"search",return_value=dict(
             status="no_match",matches=[],examined=0,unresolved_postal_candidates=0)), \
             patch.object(address_text,"osm_available",return_value=True), \
             patch.object(address_text,"search_osm",return_value=result):
            hit=address_text.search_text_with_osm(conn,"Testweg 1, Berlin")
            self.assertEqual(hit["status"],"ambiguous_match")

    def test_different_osm_ids_still_ambiguous(self):
        conn=Mock()
        first=self.row("be","2026-12-19")
        second=dict(first,source_id="node/123")
        conn.execute.return_value.fetchall.return_value=[first,second]
        self.assertEqual(a.search_osm(conn,"Berlin","Testweg","1")["status"],"ambiguous_match")

if __name__=="__main__":
    unittest.main()
