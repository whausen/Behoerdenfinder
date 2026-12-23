import unittest
from unittest.mock import Mock, patch
from behoerden_finder import address_search_district as d, address_text as t, address_suggest as s


def row(inventory="land",cls="A",source="land/1", **changes):
    m=dict(bundesland="07",source_id=source,ort="Mainz",strasse="Lorenz-Schneider-Straße",
           hausnummer="24",hausnummerzusatz=None,lon=8.2,lat=49.9,source_plz="55129",
           ags="07315000",ars="073150000000",district_ags="07315000",district_ars="073150000000",
           district_name="Ebersheim",district_municipality="Mainz",district_alias="Ebersheim",
           district_nnid="DEBKGGND000002CB",district_reference_id=cls,district_class=cls,
           lizenz="dl-de/by-2-0")
    if inventory=="osm":
        m.update(quellregion="rp",identity_conflict=False,lizenz="ODbL-1.0",attribution="OSM")
    return dict(m,**changes)


class DistrictTests(unittest.TestCase):
    def setUp(self):
        self.conn=Mock()
        self.conn.execute.return_value.fetchone.return_value={"distance":8.0}
    def resolve(self,rows,plz=None):
        return d.resolve_rows(self.conn,rows,plz)
    def test_pair_keeps_official_and_original_osm_evidence(self):
        for cls in ("A","S"):
            r=self.resolve([row(cls=cls),row("osm",cls,"node/1")],"55129")
            self.assertEqual(r["status"],"unique_match")
            m=r["matches"][0]
            self.assertEqual(m["ort"],"Mainz")
            self.assertEqual(m["ortsteil_quality_class"],cls)
            self.assertEqual(m["duplicate_sources"][0]["source_id"],"node/1")
            self.assertFalse(m["ortsteil_postal_authoritative"])
    def test_pair_rejected_when_distance_postal_class_or_district_differs(self):
        for change in (dict(source_plz="55555"),dict(district_class="S"),dict(district_nnid="different")):
            self.assertEqual(self.resolve([row(),row("osm",source="node/1",**change)])["status"],"ambiguous_match")
        self.conn.execute.return_value.fetchone.return_value={"distance":10.01}
        self.assertEqual(self.resolve([row(),row("osm",source="node/1")])["status"],"ambiguous_match")
    def test_multiple_candidates_never_pair(self):
        r=self.resolve([row(),row(source="land/2"),row("osm",source="node/1")])
        self.assertEqual(len(r["matches"]),3)
        self.assertEqual(r["status"],"ambiguous_match")
        self.conn.execute.assert_not_called()
    def test_osm_identical_copies_and_conflicts(self):
        o=row("osm",source="node/1")
        self.assertEqual(self.resolve([o,dict(o,quellregion="he")])["status"],"unique_match")
        self.assertTrue(self.resolve([o,dict(o,identity_conflict=True)])["unresolved_identity"])
        self.assertTrue(self.resolve([o,dict(o,district_nnid="different")])["unresolved_identity"])
    def test_postcode_and_admin_protection(self):
        self.assertEqual(self.resolve([row()],"99999")["status"],"no_match")
        self.assertTrue(self.resolve([row(ags="07339031")])["unresolved_admin"])
        with patch.object(d,"resolve_postcode",return_value={"plz":None}):
            self.assertEqual(self.resolve([row()],"55129")["status"],"postal_unresolved")
    def test_osm_place_and_missing_city_preserved(self):
        m=self.resolve([row("osm",ort=None,strasse=None,addr_place="Weiler")])["matches"][0]
        self.assertIsNone(m["strasse"])
        self.assertIsNone(m["source_ort"])
        self.assertEqual(m["ort"],"Mainz")
        self.assertEqual(m["address_designator"],"addr:place")
    def test_only_current_views_and_index_keys(self):
        for sql in (d.land_sql(("A","S"),True),d.osm_sql(("A","S"))):
            self.assertIn("ortsteil_suchnamen_current",sql)
            self.assertIn("siedlungsref_suchnamen_current",sql)
            self.assertIn("a.number_key=lower",sql)
            self.assertIn("a.suffix_key=lower",sql)
            self.assertIn("LIMIT 1001",sql)
        self.assertIn("ST_Covers",d.osm_sql(("A",)))
        self.assertNotIn("siedlungsref",d.land_sql(("A",),False))
    def test_fallback_only_after_zero_candidates(self):
        base=dict(status="no_match",examined=0)
        m=self.resolve([row()])["matches"][0]
        hit=dict(status="unique_match",examined=1,matches=[m],unresolved_postal_candidates=0)
        with patch.object(t,"district_available",return_value=("A","S")),patch.object(t,"search_district",return_value=hit) as lookup:
            for text in ("Lorenz-Schneider-Straße 24, Ebersheim","Lorenz-Schneider-Straße 24, 55129 Mainz-Ebersheim"):
                self.assertEqual(t.district_fallback(self.conn,text,base)["matches"][0]["ort"],"Mainz")
            for prior in (dict(base,examined=1),dict(base,status="ambiguous_match")):
                self.assertIs(t.district_fallback(self.conn,"Lorenz-Schneider-Straße 24, Ebersheim",prior),prior)
            self.assertEqual(lookup.call_count,2)
    def test_complete_pipeline_reaches_district_only_after_existing_paths(self):
        empty=dict(status="no_match",examined=0,matches=[],unresolved_postal_candidates=0)
        m=self.resolve([row()])["matches"][0]
        district=dict(empty,status="unique_match",examined=1,matches=[m])
        with patch.object(t,"search",return_value=empty),patch.object(t,"osm_available",return_value=True), \
             patch.object(t,"search_osm",return_value=empty),patch.object(t,"alias_available",return_value=True), \
             patch.object(t,"search_osm_alias",return_value=empty),patch.object(t,"place_available",return_value=True), \
             patch.object(t,"search_osm_place",return_value=empty) as place, \
             patch.object(t,"district_available",return_value=("A","S")),patch.object(t,"search_district",return_value=district) as lookup:
            query="Lorenz-Schneider-Straße 24, Ebersheim"
            self.assertEqual(t.search_text_with_osm(self.conn,query)["fallback_inventory"],"district")
            lookup.assert_called_once()
            place.return_value=dict(empty,examined=1)
            self.assertEqual(t.search_text_with_osm(self.conn,query)["status"],"no_match")
            lookup.assert_called_once()
    def test_suggestion_verifies_alias_and_displays_municipality(self):
        m=self.resolve([row()])["matches"][0]
        hit=dict(status="unique_match",matches=[m])
        keys=[dict(street_key="lorenz-schneider-straße",number_key="24",suffix_key="",district_alias="Ebersheim")]
        with patch.object(d,"suggestion_keys",return_value=keys),patch.object(t,"search_text_with_osm",return_value=hit):
            items=s.suggest_districts(self.conn,[("Lorenz-Schneider-Straße","Eber","24",None)],[],6,("A",))
        self.assertEqual(items[0]["text"],"Lorenz-Schneider-Straße 24, Ebersheim")
        self.assertIn("Mainz",items[0]["label"])
        self.assertEqual(items[0]["ortsteil_quality_class"],"A")
        with patch.object(d,"suggestion_keys",return_value=keys),patch.object(t,"search_text_with_osm",return_value=dict(status="ambiguous_match",matches=[])):
            self.assertEqual(s.suggest_districts(self.conn,[("Lorenz-Schneider-Straße","Eber","24",None)],[],6,("A",)),[])
    def test_prefix_escapes_sql_wildcards(self):
        self.assertEqual(d.like_prefix("A%_"),r"a\%\_%")
