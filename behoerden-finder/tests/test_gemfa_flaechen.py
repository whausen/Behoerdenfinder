import unittest
import xml.etree.ElementTree as ET
from behoerden_finder.gemfa_flaechen import index_rules, assign

class DerivationTest(unittest.TestCase):
    def test_address_rules(self):
        root=ET.fromstring("""<GemfaExport><FinanzamtListe>
        <Finanzamt FinanzbehoerdeId="A" BuFaNr="1113" Name="Charlottenburg"/>
        <Finanzamt FinanzbehoerdeId="B" BuFaNr="1118" Name="Schöneberg"/>
        </FinanzamtListe><AdressezustaendigkeitListe>
        <Adressezustaendigkeit FinanzamtRef="A" PLZ="10789" Strasse="Tauentzienstraße" HausNrVon="7B" HausNrBis="18A" HausNrArt="B"/>
        <Adressezustaendigkeit FinanzamtRef="B" PLZ="10789" Strasse="Tauentzienstraße" HausNrVon="1" HausNrBis="7A" HausNrArt="B"/>
        </AdressezustaendigkeitListe></GemfaExport>""")
        i,o=index_rules(root)
        self.assertEqual(assign(i,o,"10789","Tauentzienstraße","7A")[0],"1118")
        self.assertEqual(assign(i,o,"10789","Tauentzienstraße","7B")[0],"1113")
        self.assertIsNone(assign(i,o,"10789","Tauentzienstraße","40"))
