import unittest
from unittest.mock import Mock
from behoerden_finder import address_suggest as a

class SuggestionsTest(unittest.TestCase):
    def connection(self,street=True,aliases=True):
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
            elif sql==a.HOUSES:
                r.fetchall.return_value=[{"hnr":"24","suffix":""}]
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

    def test_missing_catalog(self):
        c=Mock()
        c.execute.return_value.fetchone.return_value={"ready":False}
        self.assertEqual(a.suggest(c,"Mainz"),[])

    def test_small_input(self):
        c=Mock()
        self.assertEqual(a.suggest(c,"Ma"),[])
        c.execute.assert_not_called()
