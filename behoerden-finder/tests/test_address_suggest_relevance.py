"""Regression tests for local suggestion relevance and national addr:place lookup."""
import unittest
from unittest.mock import MagicMock, Mock, patch
from behoerden_finder import address_suggest as s

def item(text,osm=False):
    row=dict(text=text,genauigkeit="hausnummer")
    if osm:
        row["address_inventory"]="osm"
    return row

def osm_place_result():
    return dict(status="unique_match",matches=[dict(address_inventory="osm",
        address_designator="addr:place",ort_method="osm_address_tag",
        attribution="OSM",lizenz="ODbL-1.0")])

class SuggestRelevanceTest(unittest.TestCase):
    def test_exact_municipality_stops_unrelated_street_lookup(self):
        conn=Mock()
        def execute(sql,params=None):
            r=Mock()
            r.fetchone.return_value={"ready":True,"aliases_ready":True}
            r.fetchall.return_value=[{"ort":"Hannover"}] if sql==s.CITIES else []
            return r
        conn.execute.side_effect=execute
        with patch.object(s.city_alias,"qualified_place",return_value=None):
            self.assertEqual(s.suggest(conn,"Hannover"),[dict(text="Hannover",genauigkeit="ort")])
        self.assertNotIn(s.STREETS,[c.args[0] for c in conn.execute.call_args_list])

    def test_exact_place_name_before_official_prefix(self):
        official=item("Schwaigfurter Mühle 3, Bad Schussenried")
        osm=item("Schwaigfurt 3, Bad Schussenried",True)
        for query in ("Schwaigfurt 3, Bad Schussenried","Bad Schussenried, Schwaigfurt 3"):
            self.assertEqual(s.rank_houses([official,osm],s.osm_house_candidates(query),6),[osm,official])

    def test_exact_house_suffix_and_source_tie(self):
        q=s.osm_house_candidates("Frauenchiemsee 43")
        exact=item("Frauenchiemsee 43, Chiemsee")
        other=item("Frauenchiemsee 43, Anderer Ort",True)
        suffix=item("Frauenchiemsee 43a, 83256 Fraueninsel im Chiemsee",True)
        self.assertEqual(s.rank_houses([suffix,other,exact],q,6),[exact,other,suffix])

    def test_exact_municipality_before_prefix_municipality(self):
        q=s.osm_house_candidates("Testweg 3, Mainz")
        exact=item("Testweg 3, Mainz",True)
        prefix=item("Testweg 3, Mainz-Kastel")
        self.assertEqual(s.rank_houses([prefix,exact],q,6),[exact,prefix])

    def test_full_list_of_inexact_streets_does_not_block_exact_osm(self):
        conn=MagicMock()
        conn.execute.return_value.fetchall.return_value=[dict(ort="Bad Schussenried",
            strasse="Schwaigfurt",hnr="3",suffix="")]
        existing=[item("Schwaigfurter Mühle 3, Bad Schussenried")]
        with patch("behoerden_finder.address_text.search_text_with_osm",return_value=osm_place_result()):
            rows=s.suggest_osm_houses(conn,[("Schwaigfurt","Bad Schussenried","3",None)],existing,1,place=True)
        self.assertEqual(rows[0]["text"],"Schwaigfurt 3, Bad Schussenried")

    def national(self,ready=True,hit=None):
        conn=MagicMock()
        conn.execute.return_value.fetchone.return_value={"osm_suggest_ready":True}
        def fetch(sql,params=None):
            r=MagicMock()
            r.fetchone.return_value={"osm_suggest_ready":True}
            r.fetchall.return_value=[dict(ort="Fraueninsel im Chiemsee",strasse="Frauenchiemsee",
                  hnr="43",suffix="a",source_plz="83256")] if sql==s.OSM_PLACE_NATIONAL_HOUSES else []
            return r
        conn.execute.side_effect=fetch
        existing=[item("Frauenchiemsee 43, Chiemsee")]
        with patch.object(s,"suggest_existing",return_value=existing), \
             patch.object(s,"place_suggestions_ready",return_value=True), \
             patch.object(s,"national_place_suggestions_ready",return_value=ready), \
             patch("behoerden_finder.address_text.search_text_with_osm",return_value=hit or osm_place_result()) as lookup:
            rows=s.suggest(conn,"Frauenchiemsee 43")
        return conn,lookup,rows

    def test_national_place_with_source_postcode_and_verified_selection(self):
        conn,lookup,rows=self.national()
        self.assertEqual([r["text"] for r in rows],["Frauenchiemsee 43, Chiemsee",
            "Frauenchiemsee 43a, 83256 Fraueninsel im Chiemsee"])
        self.assertEqual(rows[1]["address_designator"],"addr:place")
        self.assertEqual(rows[1]["license"],"ODbL-1.0")
        lookup.assert_called_once_with(conn,rows[1]["text"])
        self.assertIn("LIMIT 48",s.OSM_PLACE_NATIONAL_HOUSES)
        self.assertIn("OFFSET 0",s.OSM_PLACE_NATIONAL_HOUSES)
        self.assertIn("adressen_osm_place_current",s.OSM_PLACE_NATIONAL_HOUSES)

    def test_no_national_index_keeps_existing(self):
        conn,lookup,rows=self.national(ready=False)
        self.assertEqual(rows,[item("Frauenchiemsee 43, Chiemsee")])
        lookup.assert_not_called()
        self.assertNotIn(s.OSM_PLACE_NATIONAL_HOUSES,[c.args[0] for c in conn.execute.call_args_list])

    def test_ambiguous_or_higher_priority_result_not_advertised_as_osm(self):
        for hit in (dict(status="ambiguous_match",matches=[]),
                    dict(status="unique_match",matches=[dict(source_id="official")])):
            _,_,rows=self.national(hit=hit)
            self.assertEqual(rows,[item("Frauenchiemsee 43, Chiemsee")])

    def test_index_is_separate_and_idempotent(self):
        conn=Mock()
        s.prepare_osm_place(conn)
        sql="\n".join(c.args[0] for c in conn.execute.call_args_list)
        self.assertIn("CREATE INDEX IF NOT EXISTS adressen_osm_place_suggest_name_idx",sql)
        self.assertIn("ON behoerden.adressen_osm_place_ref",sql)
        self.assertNotIn("UPDATE ",sql)

if __name__=="__main__":
    unittest.main()
