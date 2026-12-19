import unittest
from unittest.mock import Mock
from behoerden_finder import address_suggest as a

class SuggestionsTest(unittest.TestCase):
    def connection(self,street=True,aliases=True,fuzzy=False,houses=True):
        c=Mock()
        def execute(sql,params=None):
            r=Mock()
            r.fetchone.return_value={"ready":True,"aliases_ready":aliases}
            if sql==a.CITIES:
                r.fetchall.return_value=[{"ort":"Mainz"}] if params["city"]=="main%" else []
            elif sql in (a.STREETS,a.STREETS_BASE):
                r.fetchall.return_value=[]
                if street and params["street"].startswith("lorenz schne"):
                    r.fetchall.return_value=[{"ort":"Mainz","strasse":"Lorenz-Schneider-Straße"}]
                elif sql==a.STREETS and params["street"].startswith("hubertusmuehle"):
                    r.fetchall.return_value=[{"ort":"Nieder-Olm","strasse":"An der Hubertusmühle"}]
            elif "FROM pg_index" in sql:
                r.fetchone.return_value={"ready":fuzzy}
            elif sql==a.FUZZY_STREETS:
                r.fetchall.return_value=[
                    {"ort":"Nieder-Olm","strasse":"An der Hubertusmühle","matched_key":"hubertusmuehle","score":0.8},
                    {"ort":"Nieder-Olm","strasse":"An der Hubertusmühle","matched_key":"hubertusmuehle","score":0.7},
                    {"ort":"Anderswo","strasse":"Hubertusweg","matched_key":"hubertusweg","score":0.5},
                ]
            elif sql==a.HOUSES:
                r.fetchall.return_value=([{"hnr":"3","suffix":""}] if params["street"]=="An der Hubertusmühle" else [{"hnr":"24","suffix":""}]) if houses else []
            else:
                r.fetchall.return_value=[]
            return r
        c.execute.side_effect=execute
        return c

    def test_normalization(self):
        self.assertEqual(a.prefix("Lorenz  Schne"),"lorenz schne%")
        self.assertEqual(a.key("Lorenz-Schneider-Str."),"lorenz schneider str")
        self.assertEqual(a.key("München"),"muenchen")
        self.assertEqual(a.prefix("a%_"),r"a\%\_%")

    def test_street_prefix(self):
        self.assertEqual(a.suggest(self.connection(),"Lorenz Schne"),
                         [{"text":"Lorenz-Schneider-Straße, Mainz","genauigkeit":"strasse"}])

    def test_internal_word_prefix(self):
        c=self.connection()
        self.assertEqual(a.suggest(c,"Hubertusmühle"),
                         [{"text":"An der Hubertusmühle, Nieder-Olm","genauigkeit":"strasse"}])
        c.execute.assert_any_call(a.STREETS,dict(street="hubertusmuehle%",city="%",exact="hubertusmuehle"))
        self.assertIn("alias_key LIKE",a.STREETS)

    def test_alias_with_city(self):
        self.assertEqual(a.suggest(self.connection(),"Nieder-Olm, Hubertusmühle"),
                         [{"text":"An der Hubertusmühle, Nieder-Olm","genauigkeit":"strasse"}])

    def test_old_catalog_without_aliases(self):
        self.assertEqual(a.suggest(self.connection(aliases=False),"Lorenz Schne"),
                         [{"text":"Lorenz-Schneider-Straße, Mainz","genauigkeit":"strasse"}])

    def test_city_prefix(self):
        self.assertEqual(a.suggest(self.connection(),"Main"),[{"text":"Mainz","genauigkeit":"ort"}])

    def test_house_prefix(self):
        self.assertEqual(a.suggest(self.connection(),"Mainz, Lorenz-Schneider-Straße 2"),
                         [{"text":"Lorenz-Schneider-Straße 24, Mainz","genauigkeit":"hausnummer"}])

    def test_edit_distance(self):
        for value in ("Hubertusmuhle","Hubertusmüle","Hubertusmühel"):
            self.assertEqual(a.edit_distance(a.key(value),a.key("Hubertusmühle")),1)
        self.assertEqual(a.edit_distance("abc","xyz"),3)
        self.assertEqual(a.fuzzy_budget("mainz"),0)
        self.assertEqual(a.fuzzy_budget("strase"),1)
        self.assertEqual(a.fuzzy_budget("hubertusmuhle"),2)

    def test_fuzzy_street_filters_and_deduplicates(self):
        c=self.connection(fuzzy=True)
        for value in ("Hubertusmuhle","Hubertusmüle"):
            self.assertEqual(a.suggest(c,value),
                [{"text":"An der Hubertusmühle, Nieder-Olm","genauigkeit":"strasse"}])

    def test_fuzzy_with_city(self):
        c=self.connection(fuzzy=True)
        self.assertEqual(a.suggest(c,"Hubertusmüle, Nieder-Olm"),
            [{"text":"An der Hubertusmühle, Nieder-Olm","genauigkeit":"strasse"}])
        c.execute.assert_any_call(a.FUZZY_STREETS,dict(exact="hubertusmuele",city="nieder olm%"))

    def test_fuzzy_keeps_house_number_prefix(self):
        c=self.connection(fuzzy=True)
        self.assertEqual(a.suggest(c,"Hubertusmüle 3"),
            [{"text":"An der Hubertusmühle 3, Nieder-Olm","genauigkeit":"hausnummer"}])
        c.execute.assert_any_call(a.HOUSES,dict(ort="Nieder-Olm",street="An der Hubertusmühle",number="3%"))

    def test_fuzzy_not_used_after_exact_match(self):
        c=self.connection(fuzzy=True)
        a.suggest(c,"Hubertusmühle")
        self.assertNotIn(a.FUZZY_STREETS,[call.args[0] for call in c.execute.call_args_list])

    def test_no_fuzzy_if_exact_street_without_house(self):
        c=self.connection(fuzzy=True,houses=False)
        self.assertEqual(a.suggest(c,"Hubertusmühle 99"),[])
        self.assertNotIn(a.FUZZY_STREETS,[call.args[0] for call in c.execute.call_args_list])

    def test_short_fuzzy_query_not_run(self):
        c=self.connection(fuzzy=True)
        self.assertEqual(a.suggest(c,"Huber"),[])
        self.assertNotIn(a.FUZZY_STREETS,[call.args[0] for call in c.execute.call_args_list])

    def test_fuzzy_indexes_optional(self):
        c=self.connection(fuzzy=False)
        self.assertEqual(a.suggest(c,"Hubertusmüle"),[])
        self.assertNotIn(a.FUZZY_STREETS,[call.args[0] for call in c.execute.call_args_list])

    def test_missing_catalog(self):
        c=Mock()
        c.execute.return_value.fetchone.return_value={"ready":False}
        self.assertEqual(a.suggest(c,"Mainz"),[])

    def test_small_input(self):
        c=Mock()
        self.assertEqual(a.suggest(c,"Ma"),[])
        c.execute.assert_not_called()
