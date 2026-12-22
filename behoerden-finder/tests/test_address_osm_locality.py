"""Geographic municipality aliases are a last resort and never postal localities."""
import unittest
from unittest.mock import Mock, MagicMock, patch
from behoerden_finder import address_text as t, address_search_osm as a, address_suggest as s

QUERY="Testweg 7, Testgemeinde"
METHOD="vg25_municipality_search_alias"


def empty(examined=0, status="no_match"):
    return dict(status=status,matches=[],examined=examined,unresolved_postal_candidates=0)


class AliasSearchTest(unittest.TestCase):
    def row(self):
        return dict(source_id="node/123",quellregion="ni",identity_conflict=False,
                    lizenz="ODbL-1.0",ags="01001000",ars="010010000000",
                    alias_ags="01001000",alias_ars="010010000000",
                    ort="Testgemeinde",source_ort=None,municipality_name="Testgemeinde",
                    locality_vg25_run_id="44",lon=9.4,lat=52.5,
                    source_plz="12345",attribution="OSM")

    def test_alias_metadata_and_lookup_sql(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[self.row()]
        result=a.search_osm_alias(conn,"Testgemeinde","Testweg","7",plz="12345")
        self.assertEqual(result["status"],"unique_match")
        m=result["matches"][0]
        self.assertEqual(m["ort_method"],METHOD)
        self.assertIsNone(m["source_ort"])
        self.assertFalse(m["ort_postal_authoritative"])
        self.assertEqual(m["locality_vg25_run_id"],"44")
        self.assertEqual(m["postal"]["plz_method"],"osm_address_tag")
        self.assertIn("adressen_osm_locality_current",conn.execute.call_args.args[0])

    def test_admin_conflict_rejected(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[dict(self.row(),alias_ags="02000000")]
        self.assertTrue(a.search_osm_alias(conn,"Testgemeinde","Testweg","7")["unresolved_admin"])

    def test_conflicting_identity_rejected(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[dict(self.row(),identity_conflict=True)]
        self.assertTrue(a.search_osm_alias(conn,"Testgemeinde","Testweg","7")["unresolved_identity"])

    def test_postcode_conflict(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[self.row()]
        self.assertEqual(a.search_osm_alias(conn,"Testgemeinde","Testweg","7",plz="98765")["status"],"no_match")

    def test_different_ids_ambiguous(self):
        conn=Mock()
        conn.execute.return_value.fetchall.return_value=[self.row(),dict(self.row(),source_id="way/123")]
        self.assertEqual(a.search_osm_alias(conn,"Testgemeinde","Testweg","7")["status"],"ambiguous_match")

    def test_fallback_only_after_empty_direct_osm(self):
        hit=dict(status="unique_match",matches=[dict(bundesland="01",source_id="node/123",
                  ort_method=METHOD)],examined=1,unresolved_postal_candidates=0)
        with patch.object(t,"search",return_value=empty()), \
             patch.object(t,"osm_available",return_value=True), \
             patch.object(t,"search_osm",return_value=empty()), \
             patch.object(t,"alias_available",return_value=True), \
             patch.object(t,"search_osm_alias",return_value=hit) as alias:
            self.assertEqual(t.search_text_with_osm(None,QUERY)["matches"][0]["ort_method"],METHOD)
            alias.assert_called_once()

    def test_direct_osm_rejected_or_ambiguous_blocks_alias(self):
        for result in (empty(1),empty(2,"ambiguous_match"),empty(1,"postal_unresolved")):
            with patch.object(t,"search",return_value=empty()), \
                 patch.object(t,"osm_available",return_value=True), \
                 patch.object(t,"search_osm",return_value=result), \
                 patch.object(t,"alias_available") as ready:
                t.search_text_with_osm(None,QUERY)
                ready.assert_not_called()

    def test_missing_view_keeps_no_match(self):
        with patch.object(t,"search",return_value=empty()), \
             patch.object(t,"osm_available",return_value=True), \
             patch.object(t,"search_osm",return_value=empty()), \
             patch.object(t,"alias_available",return_value=False), \
             patch.object(t,"search_osm_alias") as alias:
            self.assertEqual(t.search_text_with_osm(None,QUERY)["status"],"no_match")
            alias.assert_not_called()


class AliasSuggestionTest(unittest.TestCase):
    def test_verified_alias_label_and_original_selection_text(self):
        conn=MagicMock()
        conn.execute.return_value.fetchall.return_value=[
            dict(ort="Testgemeinde",strasse="Testweg",hnr="7",suffix="")]
        hit=dict(status="unique_match",matches=[dict(address_inventory="osm",
            ort_method=METHOD,attribution="OSM",lizenz="ODbL-1.0")])
        with patch.object(t,"search_text_with_osm",return_value=hit) as lookup:
            rows=s.suggest_osm_houses(conn,[("Testweg","Testgem","7",None)],[],6,alias=True)
        self.assertEqual(rows[0]["text"],QUERY)
        self.assertIn("Gemeinde (VG25)",rows[0]["label"])
        self.assertFalse(rows[0]["ort_postal_authoritative"])
        lookup.assert_called_once_with(conn,QUERY)

    def test_alias_not_advertised_when_resolver_returns_direct_match(self):
        conn=MagicMock()
        conn.execute.return_value.fetchall.return_value=[
            dict(ort="Testgemeinde",strasse="Testweg",hnr="7",suffix="")]
        hit=dict(status="unique_match",matches=[dict(address_inventory="osm",
            ort_method="osm_address_tag",attribution="OSM",lizenz="ODbL-1.0")])
        with patch.object(t,"search_text_with_osm",return_value=hit):
            self.assertEqual(s.suggest_osm_houses(
                conn,[("Testweg","Testgem","7",None)],[],6,alias=True),[])

if __name__=="__main__":
    unittest.main()
