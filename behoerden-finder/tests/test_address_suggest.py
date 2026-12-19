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
                if street and params["street"].startswith("lorenz schne") and params["city"] in ("%","mainz%"):
                    r.fetchall.return_value=[{"ort":"Mainz","strasse":"Lorenz-Schneider-Straße"}]
                elif sql==a.STREETS and params["street"].startswith("hubertusmuehle"):
                    r.fetchall.return_value=[{"ort":"Nieder-Olm","strasse":"An der Hubertusmühle"}]
            elif "FROM pg_index" in sql:
                r.fetchone.return_value={"ready":fuzzy}
            elif sql==a.FUZZY_CITIES:
                r.fetchall.return_value=[{"ort":"Mainz","matched_key":"mainz","score":0.65}] if params["exact"]=="mianz" else []
            elif sql==a.POSTAL_CITIES:
                r.fetchall.return_value=[{"ort":"Nieder-Olm","address_count":100,"source_plz_count":0}] if params["plz"]=="55268" and params["city"] in ("%","nieder%") else []
            elif sql==a.POSTAL_STREETS:
                r.fetchall.return_value=[]
                if params["plz"]=="55268" and params["street"]=="hubertus%":
                    r.fetchall.return_value=[{"ort":"Nieder-Olm","strasse":"An der Hubertusmühle",
                         "hnr":"3","suffix":"","has_source_plz":False,"matches_city":True}]
                if params["plz"]=="55268" and params["exact"]=="muehlweg":
                    if params["city"]=="ober olm%":
                        r.fetchall.return_value=[{"ort":"Ober-Olm","strasse":"Mühlweg",
                            "hnr":"25","suffix":"","has_source_plz":False,"matches_city":True}]
                    elif params["allow_other"] and params["number_exact"]=="25":
                        r.fetchall.return_value=[{"ort":"Ober-Olm","strasse":"Mühlweg",
                            "hnr":"25","suffix":"","has_source_plz":False,"matches_city":False}]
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

    def test_fuzzy_city(self):
        self.assertEqual(a.suggest(self.connection(fuzzy=True),"Mianz"),
            [{"text":"Mainz","genauigkeit":"ort"}])

    def test_misspelled_city_with_street(self):
        self.assertEqual(a.suggest(self.connection(fuzzy=True),"Mianz, Lorenz Schne"),
            [{"text":"Lorenz-Schneider-Straße, Mainz","genauigkeit":"strasse"}])

    def test_postal_parse(self):
        self.assertEqual(a.parse_postal("55268 Hubertus"),("55268","Hubertus","",True))
        self.assertEqual(a.parse_postal("Hubertus 3, 55268 Nieder-Olm"),("55268","Hubertus 3","Nieder-Olm",False))
        self.assertEqual(a.parse_postal("55268 Nieder-Olm, Hubertus"),("55268","Hubertus","Nieder-Olm",False))
        self.assertIsNone(a.parse_postal("Hubertus 3"))

    def test_postal_street(self):
        self.assertEqual(a.suggest(self.connection(),"55268 Hubertus"),
            [{"text":"An der Hubertusmühle, 55268 Nieder-Olm","genauigkeit":"strasse","plz_method":"osm_point_in_polygon"}])

    def test_postal_house(self):
        self.assertEqual(a.suggest(self.connection(),"Hubertus 3, 55268 Nieder-Olm"),
            [{"text":"An der Hubertusmühle 3, 55268 Nieder-Olm","genauigkeit":"hausnummer","plz_method":"osm_point_in_polygon"}])

    def test_postal_only(self):
        self.assertEqual(a.suggest(self.connection(),"55268"),
            [{"text":"55268 Nieder-Olm","label":"55268 – Gemeinde Nieder-Olm","genauigkeit":"ort","plz_method":"osm_address_points","address_count":100,"source_plz_count":0}])

    def test_postal_cities_require_address_evidence(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[
            {"ort":"Sliver","address_count":0,"source_plz_count":0},
            {"ort":"Quellort","address_count":20,"source_plz_count":20},
            {"ort":"Gemischt","address_count":20,"source_plz_count":10},
        ]
        rows=a.suggest_postal(c,("12345","","",True),6)
        self.assertEqual([r["text"] for r in rows],["12345 Quellort","12345 Gemischt"])
        self.assertEqual([r["plz_method"] for r in rows],
                         ["source_address_points","source_and_osm_address_points"])
        self.assertIn("JOIN points a",a.POSTAL_CITIES)
        self.assertIn("a.plz IS NULL",a.POSTAL_CITIES)
        self.assertIn("ORDER BY source_plz_count DESC,address_count DESC",a.POSTAL_CITIES)

    def test_postal_locality_alternative_exact_address(self):
        c=self.connection()
        self.assertEqual(a.suggest(c,"Mühlweg 25, 55268 Nieder-Olm"),[
            {"text":"Mühlweg 25, 55268 Ober-Olm",
             "label":"Mühlweg 25, 55268 – Adressort im Datenbestand: Ober-Olm",
             "genauigkeit":"hausnummer","plz_method":"osm_point_in_polygon",
             "ort_match_method":"alternative_address_place"}])
        c.execute.assert_any_call(a.POSTAL_STREETS,dict(plz="55268",city="nieder olm%",
            street="muehlweg%",word="% muehlweg%",exact="muehlweg",number="25%",
            number_exact="25",allow_other=True))

    def test_postal_locality_exact_source_place(self):
        self.assertEqual(a.suggest(self.connection(),"Mühlweg 25, 55268 Ober-Olm"),[
            {"text":"Mühlweg 25, 55268 Ober-Olm","genauigkeit":"hausnummer",
             "plz_method":"osm_point_in_polygon"}])

    def test_no_other_place_without_exact_house_number(self):
        self.assertEqual(a.suggest(self.connection(),"Mühlweg, 55268 Nieder-Olm"),[])
        self.assertEqual(a.suggest(self.connection(),"Mühlweg 2, 55268 Nieder-Olm"),[])
        self.assertIn('lower(hnr||suffix)=%(number_exact)s::text',a.POSTAL_STREETS)

    def test_missing_catalog(self):
        c=Mock()
        c.execute.return_value.fetchone.return_value={"ready":False}
        self.assertEqual(a.suggest(c,"Mainz"),[])

    def test_small_input(self):
        c=Mock()
        self.assertEqual(a.suggest(c,"Ma"),[])
        c.execute.assert_not_called()
