import unittest
import xml.etree.ElementTree as ET
from behoerden_finder.gemfa_adresse import adresskandidaten, hausnummer, regel_passt

ROOT = ET.fromstring("""<GemfaExport xmlns="http://www.itzbund.de/GEMFA/Export/01"><FinanzamtListe>
<Finanzamt FinanzbehoerdeId="FA31" Name="Charlottenburg" BuFaNr="1113"/>
<Finanzamt FinanzbehoerdeId="FA35" Name="Schöneberg" BuFaNr="1118"/>
</FinanzamtListe><AdressezustaendigkeitListe>
<Adressezustaendigkeit FinanzamtRef="FA35" PLZ="10789" Strasse="Tauentzienstraße" HausNrVon="1" HausNrBis="7A" HausNrArt="B"/>
<Adressezustaendigkeit FinanzamtRef="FA31" PLZ="10789" Strasse="Tauentzienstraße" HausNrVon="7B" HausNrBis="18A" HausNrArt="B"/>
<Adressezustaendigkeit FinanzamtRef="FA35" PLZ="10789" Strasse="Tauentzienstraße" HausNrVon="19" HausNrBis="24" HausNrArt="B"/>
</AdressezustaendigkeitListe></GemfaExport>""")

class HausnummerTest(unittest.TestCase):
    def test_tauentzien(self):
        for number, bufa in [("7A","1118"),("7B","1113"),("12","1113"),("19","1118")]:
            rows=adresskandidaten(ROOT,"10789","Tauentzienstraße",number)
            self.assertEqual([x["bufa_nr"] for x in rows],[bufa])
            self.assertTrue(rows[0]["regel_eindeutig"])
        self.assertEqual(len(adresskandidaten(ROOT,"10789","Tauentzienstraße")),2)
    def test_parity(self):
        e=ET.fromstring('<rule HausNrArt="G" HausNrVon="2" HausNrBis="20B"/>')
        self.assertTrue(regel_passt(e,hausnummer("20B")))
        self.assertFalse(regel_passt(e,hausnummer("3")))
    def test_open_range_unresolved(self):
        e=ET.fromstring('<rule HausNrArt="B" HausNrVon="2"/>')
        self.assertIsNone(regel_passt(e,hausnummer("7")))
