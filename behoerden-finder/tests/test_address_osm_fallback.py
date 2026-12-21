import unittest
from unittest.mock import patch, Mock
from behoerden_finder import address_text, address_search_osm

def result(status, matches=(), examined=0):
    return dict(status=status, matches=list(matches), examined=examined,
                unresolved_postal_candidates=0)

class FallbackTest(unittest.TestCase):
    def test_existing_priority(self):
        for status, rows, examined in [
            ("unique_match",[{"bundesland":"07","source_id":"official"}],1),
            ("ambiguous_match",[{"bundesland":"07","source_id":"1"},{"bundesland":"07","source_id":"2"}],2),
            ("no_match",[],1)
        ]:
            with patch.object(address_text,"search",return_value=result(status,rows,examined)), \
                 patch.object(address_text,"osm_available") as ready:
                address_text.search_text_with_osm(None,"Holzweg 6, Jugenheim in Rheinhessen")
                ready.assert_not_called()

    def test_fallback_only_after_empty_existing(self):
        row={"bundesland":"07","source_id":"way/778865349","quellregion":"rp","address_inventory":"osm"}
        with patch.object(address_text,"search",return_value=result("no_match")), \
             patch.object(address_text,"osm_available",return_value=True), \
             patch.object(address_text,"search_osm",return_value=result("unique_match",[row],1)) as osm:
            r=address_text.search_text_with_osm(None,"Holzweg 6, 55270 Jugenheim in Rheinhessen")
            self.assertEqual(r["status"],"unique_match")
            self.assertEqual(r["matches"][0]["source_id"],row["source_id"])
            self.assertEqual(osm.call_args.kwargs["plz"],"55270")

    def test_overlapping_regions_not_silently_collapsed(self):
        rows=[{"bundesland":"07","source_id":"way/1","quellregion":r} for r in ("rp","by")]
        with patch.object(address_text,"search",return_value=result("no_match")), \
             patch.object(address_text,"osm_available",return_value=True), \
             patch.object(address_text,"search_osm",return_value=result("ambiguous_match",rows,2)):
            r=address_text.search_text_with_osm(None,"Holzweg 6, Jugenheim in Rheinhessen")
            self.assertEqual(r["status"],"ambiguous_match")

    def test_osm_postal_origin(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[dict(
            lizenz="ODbL-1.0",ags="07339031",ars="073395006031",lon=8.07,lat=49.89,
            source_plz="55270",attribution="OSM")]
        r=address_search_osm.search_osm(conn,"Jugenheim in Rheinhessen","Holzweg","6",plz="55270")
        self.assertEqual(r["status"],"unique_match")
        self.assertEqual(r["matches"][0]["postal"]["plz_method"],"osm_address_tag")
        self.assertFalse(r["matches"][0]["authoritative"])

if __name__=="__main__":
    unittest.main()
