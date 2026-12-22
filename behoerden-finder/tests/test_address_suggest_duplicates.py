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

class TwoStageDuplicateTest(unittest.TestCase):
    def setUp(self):
        self.land=dict(text="Schwaigfurter Mühle 3, Bad Schussenried",genauigkeit="hausnummer")
        self.osm=dict(OSM,text="Schwaigfurt 3, Bad Schussenried")
        self.lm=match(strasse="Schwaigfurter Mühle",hausnummer="3",bundesland="08",
                      ags="08426014",ars="084265002014",postal={"plz":"88427"},
                      lat=47.98019897105618,lon=9.662449797968481)
        self.om=match(True,addr_place="Schwaigfurt",hausnummer="3",bundesland="08",
                      ags="08426014",ars="084265002014",postal={"plz":"88427"},
                      lat=47.9801969,lon=9.6624443)

    def group(self,lm=None,om=None,land=None,osm=None):
        land=land or self.land
        osm=osm or self.osm
        lookup=Mock(return_value=result(lm or self.lm))
        rows=d.group_suggestions(None,[osm,land],{osm["text"]:om or self.om},lookup)
        return rows,lookup

    def test_real_frauenchiemsee_coordinates(self):
        lm=match(lat=47.873713845538454,lon=12.424921016726428,
                 ars="091875160123")
        om=match(True,lat=47.8736435,lon=12.4249588,ars="091875160123")
        rows=d.group_suggestions(None,[LAND,OSM],{OSM["text"]:om},Mock(return_value=result(lm)))
        self.assertEqual(len(rows),1)
        alt=rows[0]["alternative_suggestions"][0]
        self.assertAlmostEqual(alt["distance_m"],8.31,places=2)
        self.assertEqual(alt["duplicate_match_threshold_m"],10.0)
        self.assertEqual(alt["duplicate_match_method"],"cross_inventory_nearby")

    def test_real_schwaigfurt_coordinates(self):
        rows,lookup=self.group()
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["text"],self.osm["text"])
        alt=rows[0]["alternative_suggestions"][0]
        self.assertEqual(alt["text"],self.land["text"])
        self.assertAlmostEqual(alt["distance_m"],0.47,places=2)
        self.assertEqual(alt["duplicate_match_method"],"cross_inventory_related_place")
        self.assertEqual(alt["duplicate_match_threshold_m"],1.0)
        lookup.assert_called_once_with(None,self.land["text"])

    def test_thresholds(self):
        import math
        m2deg=180/(math.pi*6371000)
        for dist,expected in ((9.99,True),(10.01,False)):
            a=d.evidence(LAND,match(lat=47.87,lon=12.43))
            b=d.evidence(OSM,match(True,lat=47.87+dist*m2deg,lon=12.43))
            self.assertEqual(d.close(a,b),expected)
        for dist,expected in ((0.99,True),(1.01,False)):
            a=d.evidence(self.land,self.lm)
            b=d.evidence(self.osm,dict(self.om,lat=self.lm["lat"]+dist*m2deg,lon=self.lm["lon"]))
            self.assertEqual(d.close(a,b),expected)
            rows,_=self.group(om=dict(self.om,lat=self.lm["lat"]+dist*m2deg,lon=self.lm["lon"]))
            self.assertEqual(len(rows),1 if expected else 2)

    def test_no_arbitrary_prefixes_or_fuzzy_names(self):
        for name in ("Schwaigfurter Straße","Schwaigfurtstraße","Schwaigfurter Mühlenweg",
                     "Schwaigfurt Alte Mühle","Schweiger Mühle","Andere Mühle"):
            land=dict(self.land,text=name+" 3, Bad Schussenried")
            rows,lookup=self.group(lm=dict(self.lm,strasse=name),land=land)
            self.assertEqual(rows,[self.osm,land])
            lookup.assert_not_called()

    def test_stage_two_only_osm_place_and_land_street(self):
        osm=dict(self.osm)
        osm.pop("address_designator")
        om=dict(self.om,strasse="Schwaigfurt",address_designator=None)
        rows,lookup=self.group(om=om,osm=osm)
        self.assertEqual(rows,[osm,self.land])
        lookup.assert_not_called()

    def test_differing_admin_postcode_or_number_kept(self):
        for om in (dict(self.om,ags="08426015"),dict(self.om,ars="084265002015"),
                   dict(self.om,postal={"plz":"88428"}),dict(self.om,hausnummerzusatz="a")):
            rows,_=self.group(om=om)
            self.assertEqual(rows,[self.osm,self.land])

    def test_competing_exact_and_related_counterparts_kept(self):
        exact_land=dict(self.land,text="Schwaigfurt 3, Bad Schussenried (Land)")
        exact_match=dict(self.lm,source_id="land/2",strasse="Schwaigfurt")
        lookup=Mock(side_effect=[result(self.lm),result(exact_match)])
        items=[self.osm,self.land,exact_land]
        rows=d.group_suggestions(None,items,{self.osm["text"]:self.om},lookup)
        self.assertEqual(rows,items)

    def test_distinct_43a_osm_stays_separate(self):
        a=dict(OSM,text="Frauenchiemsee 43a, 83256 Chiemsee")
        b=dict(OSM,text="Frauenchiemsee 43a, 83256 Fraueninsel im Chiemsee")
        am=match(True,source_id="way/996211161",hausnummerzusatz="a",
                 lat=47.8738389,lon=12.425312684434317)
        bm=match(True,source_id="node/10015414801",hausnummerzusatz="a",
                 lat=47.8738807,lon=12.4248957)
        self.assertEqual(d.group_suggestions(None,[a,b],{a["text"]:am,b["text"]:bm},Mock()),[a,b])

if __name__=="__main__":
    unittest.main()
