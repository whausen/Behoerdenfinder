import unittest
from unittest.mock import Mock, patch
from behoerden_finder import address_text as a, address_search_osm as o, address_suggest as s

def result(status="no_match",examined=0,matches=None):
    return dict(status=status,examined=examined,matches=matches or [],
                unresolved_postal_candidates=0,has_unresolved_postal_candidates=False)

def row(cls="source_city",id="way/1"):
    return dict(bundesland="09",quellregion="by",source_id=id,ort="Gemeinde",
                source_ort="Gemeinde" if cls=="source_city" else None,
                addr_place="Weiler",strasse=None,hausnummer="12",hausnummerzusatz=None,
                lizenz="ODbL-1.0",attribution="OSM",ags="09123456",ars="091234567890",
                alias_ags="09123456",alias_ars="091234567890",locality_class=cls,
                source_plz="12345",lon=11.,lat=48.,identity_conflict=False)

class PlaceFallbackTest(unittest.TestCase):
    def test_exact_place_keeps_distinct_designator(self):
        for cls in ("source_city","geographic_municipality"):
            c=Mock()
            c.execute.return_value.fetchall.return_value=[row(cls)]
            with patch.object(o,"resolve_postcode",return_value={"plz":"12345"}):
                r=o.search_osm_place(c,"Gemeinde","Weiler","12",plz="12345")
            self.assertEqual(r["status"],"unique_match")
            m=r["matches"][0]
            self.assertIsNone(m["strasse"])
            self.assertEqual(m["addr_place"],"Weiler")
            self.assertEqual(m["address_designator"],"addr:place")
            self.assertEqual(m["ort_method"],"osm_address_tag" if cls=="source_city" else "vg25_municipality_search_alias")
            self.assertEqual(c.execute.call_args.args[0],o.PLACE_SQL)

    def test_ambiguity_retained(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[row(),row(id="node/2")]
        with patch.object(o,"resolve_postcode",return_value={"plz":"12345"}):
            self.assertEqual(o.search_osm_place(c,"Gemeinde","Weiler","12")["status"],"ambiguous_match")

    def test_wrong_postcode_not_selected(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[row()]
        with patch.object(o,"resolve_postcode",return_value={"plz":"12345"}):
            self.assertEqual(o.search_osm_place(c,"Gemeinde","Weiler","12",plz="99999")["status"],"no_match")

    def test_search_priority_and_exact_only(self):
        m=dict(row(),address_designator="addr:place")
        with patch.object(a,"search",return_value=result()),patch.object(a,"osm_available",return_value=True), \
             patch.object(a,"search_osm",return_value=result()),patch.object(a,"alias_available",return_value=True), \
             patch.object(a,"search_osm_alias",return_value=result()),patch.object(a,"place_available",return_value=True), \
             patch.object(a,"search_osm_place",return_value=result("unique_match",1,[m])) as place:
            r=a.search_text_with_osm(None,"Weiler 12, Gemeinde")
            self.assertEqual(r["matches"][0]["place_match_method"],"exact")
            place.assert_called_once()
        with patch.object(a,"search",return_value=result("unique_match",1,[row()])), \
             patch.object(a,"search_osm_place") as place:
            a.search_text_with_osm(None,"Weiler 12, Gemeinde")
            place.assert_not_called()

    def test_no_override_of_examined_street_candidate(self):
        with patch.object(a,"search",return_value=result()),patch.object(a,"osm_available",return_value=True), \
             patch.object(a,"search_osm",return_value=result(examined=1)),patch.object(a,"search_osm_place") as place:
            a.search_text_with_osm(None,"Weiler 12, Gemeinde")
            place.assert_not_called()

    def test_place_suggestion_verified(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[dict(ort="Gemeinde",strasse="Weiler",hnr="12",suffix="")]
        m=dict(row(),address_designator="addr:place",address_inventory="osm",ort_method="osm_address_tag")
        with patch.object(a,"search_text_with_osm",return_value=result("unique_match",1,[m])):
            items=s.suggest_osm_houses(c,[("Weiler","Gemeinde","12",None)],[],6,place=True)
        self.assertEqual(items[0]["text"],"Weiler 12, Gemeinde")
        self.assertEqual(items[0]["address_designator"],"addr:place")
        self.assertIn("Ortsbezeichnung",items[0]["label"])

    def test_place_suggestion_not_street(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[dict(ort="Gemeinde",strasse="Weiler",hnr="12",suffix="")]
        m=dict(row(),address_inventory="osm",ort_method="osm_address_tag")
        with patch.object(a,"search_text_with_osm",return_value=result("unique_match",1,[m])):
            self.assertEqual(s.suggest_osm_houses(c,[("Weiler","Gemeinde","12",None)],[],6,place=True),[])

    def test_place_sql_snapshot_bound(self):
        self.assertIn("adressen_osm_place_current",o.PLACE_SQL)
        self.assertIn("o.strasse IS NULL",o.PLACE_SQL)
        self.assertIn("a.place_key=lower",o.PLACE_SQL)
        self.assertIn("ST_Covers",o.PLACE_SQL)
        self.assertIn("adressen_osm_place_current",s.OSM_PLACE_HOUSES)
