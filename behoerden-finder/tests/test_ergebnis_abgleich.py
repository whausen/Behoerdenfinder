import unittest
from behoerden_finder.ergebnis_abgleich import gemfa_abgleich, online_bereinigen

class AbgleichTest(unittest.TestCase):
    def test_conflict_no_confirmed_offices(self):
        g={"kandidaten":[{"name":"Finanzamt Charlottenburg"},{"name":"Finanzamt Schöneberg"}]}
        a=gemfa_abgleich(g,[{"name":"Finanzamt Wedding"},{"name":"Finanzamt Tempelhof"}])
        self.assertEqual(a["stellen"],[])
        self.assertEqual(len(a["abweichende"]),2)
    def test_match(self):
        g={"kandidaten":[{"name":"Finanzamt Charlottenburg"}]}
        a=gemfa_abgleich(g,[{"name":"Finanzamt Charlottenburg"},{"name":"Finanzamt Wedding"}])
        self.assertEqual(len(a["stellen"]),1)
    def test_no_gemfa(self):
        self.assertEqual(len(gemfa_abgleich(None,[{"name":"Standesamt"}])["stellen"]),1)
    def test_online(self):
        l={"titel":"Hund anmelden","details":{"online":{"moeglich":True,"links":[
            {"titel":"Online-Ausweisfunktion (eID) - PIN ändern","uri":"https://example.org/eid"},
            {"titel":"Hunderegister","uri":"https://example.org/hund"}]}}}
        online_bereinigen(l)
        self.assertEqual([x["titel"] for x in l["details"]["online"]["links"]],["Hunderegister"])
