import unittest
from unittest.mock import Mock,MagicMock,patch
from behoerden_finder import address_suggest as s
from behoerden_finder import address_suggest_duplicates as d

LAND=dict(text="Frauenchiemsee 43, Chiemsee",genauigkeit="hausnummer")
OSM=dict(text="Frauenchiemsee 43, 83256 Fraueninsel im Chiemsee",genauigkeit="hausnummer",
         address_inventory="osm",license="ODbL-1.0",attribution="OSM",address_designator="addr:place")
ALT=dict(OSM,text="Frauenchiemsee 43, 83256 Chiemsee")
def match(osm=False,**kw):
    m=dict(source_id="land/1",bundesland="09",ags="09187123",ars="091870000123",
           strasse="Frauenchiemsee",hausnummer="43",hausnummerzusatz=None,
           lat=47.87,lon=12.43,postal={"plz":"83256"})
    if osm:
        m.update(address_inventory="osm",source_id="node/1",identity_conflict=False,
                 address_designator="addr:place",strasse=None,addr_place="Frauenchiemsee",
                 lizenz="ODbL-1.0",attribution="OSM")
    m.update(kw)
    return m
def result(m):
    return dict(status="unique_match",matches=[m])

class DuplicateTest(unittest.TestCase):
    def group(self,land=None,osm=None,items=None):
        items=items or [LAND,OSM]
        lookup=Mock(return_value=result(land if land is not None else match()))
        rows=d.group_suggestions(None,items,{OSM["text"]:osm if osm is not None else match(True)},lookup)
        return rows,lookup

    def test_cross_inventory_nearby_same_address(self):
        rows,lookup=self.group(osm=match(True,lon=12.43002))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["text"],LAND["text"])
        alt=rows[0]["alternative_suggestions"][0]
        self.assertEqual(alt["text"],OSM["text"])
        self.assertEqual(alt["license"],"ODbL-1.0")
        self.assertEqual(alt["duplicate_match_method"],"cross_inventory_nearby")
        self.assertLess(alt["distance_m"],5)
        self.assertNotIn("alternative_suggestions",LAND)
        lookup.assert_called_once_with(None,LAND["text"])

    def test_ranked_primary_not_replaced(self):
        rows,_=self.group(items=[OSM,LAND])
        self.assertEqual(rows[0]["text"],OSM["text"])
        self.assertEqual(rows[0]["alternative_suggestions"][0]["text"],LAND["text"])

    def test_conflicts_and_missing_evidence(self):
        for m in (match(True,lon=12.431),match(True,ags="09187124"),match(True,ars="091870000124"),
                  match(True,postal={"plz":"83257"}),match(True,postal={"plz":None}),
                  match(True,lat=None),match(True,lat=float("nan")),match(True,identity_conflict=True),
                  match(True,source_id=None),match(True,addr_place="Andere Straße"),
                  match(True,hausnummerzusatz="a")):
            with self.subTest(m=m):
                self.assertEqual(self.group(osm=m)[0],[LAND,OSM])

    def test_distinct_number_not_even_looked_up(self):
        other=dict(LAND,text="Frauenchiemsee 43a, Chiemsee")
        rows,lookup=self.group(items=[other,OSM])
        self.assertEqual(rows,[other,OSM])
        lookup.assert_not_called()

    def test_ambiguous_official_or_unexpected_fallback_kept(self):
        for hit in (dict(status="ambiguous_match",matches=[match(),match(source_id="land/2")]),
                    result(match(True)),dict(status="unique_match",matches=[match()],unresolved_identity=True)):
            lookup=Mock(return_value=hit)
            self.assertEqual(d.group_suggestions(None,[LAND,OSM],{OSM["text"]:match(True)},lookup),[LAND,OSM])

    def test_distinct_osm_ids_kept_even_at_same_point(self):
        lookup=Mock()
        rows=d.group_suggestions(None,[OSM,ALT],{OSM["text"]:match(True),ALT["text"]:match(True,source_id="way/2")},lookup)
        self.assertEqual(rows,[OSM,ALT])
        lookup.assert_not_called()

    def test_identical_source_identity_grouped(self):
        lookup=Mock()
        rows=d.group_suggestions(None,[OSM,ALT],{OSM["text"]:match(True),ALT["text"]:match(True)},lookup)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["alternative_suggestions"][0]["duplicate_match_method"],"same_source_identity")
        lookup.assert_not_called()

    def test_two_possible_osm_counterparts_do_not_choose_one(self):
        lookup=Mock(return_value=result(match()))
        rows=d.group_suggestions(None,[LAND,OSM,ALT],{OSM["text"]:match(True),ALT["text"]:match(True,source_id="way/2")},lookup)
        self.assertEqual(rows,[LAND,OSM,ALT])

    def test_two_possible_land_counterparts_do_not_choose_one(self):
        alt_land=dict(LAND,text="Frauenchiemsee 43, Anderer Ort")
        lookup=Mock(side_effect=[result(match()),result(match(source_id="land/2"))])
        rows=d.group_suggestions(None,[LAND,alt_land,OSM],{OSM["text"]:match(True)},lookup)
        self.assertEqual(rows,[LAND,alt_land,OSM])

    def test_suggest_wires_expensive_resolution_only_for_matching_display_keys(self):
        conn=MagicMock()
        def execute(sql,params=None):
            r=MagicMock()
            r.fetchone.return_value={"osm_suggest_ready":True}
            r.fetchall.return_value=[dict(ort="Fraueninsel im Chiemsee",strasse="Frauenchiemsee",
                      hnr="43",suffix="",source_plz="83256")] if sql==s.OSM_PLACE_NATIONAL_HOUSES else []
            return r
        conn.execute.side_effect=execute
        with patch.object(s,"suggest_existing",return_value=[LAND]), \
             patch.object(s,"place_suggestions_ready",return_value=True), \
             patch.object(s,"national_place_suggestions_ready",return_value=True), \
             patch("behoerden_finder.address_text.search_text_with_osm",side_effect=[result(match(True)),result(match())]) as lookup:
            rows=s.suggest(conn,"Frauenchiemsee 43")
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["alternative_suggestions"][0]["text"],OSM["text"])
        self.assertEqual(lookup.call_count,2)

if __name__=="__main__":
    unittest.main()
