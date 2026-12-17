import unittest
import xml.etree.ElementTree as ET
from behoerden_finder.gemfa_adresse import adresskandidaten, ROOT_TAG

class GemfaAdresseTest(unittest.TestCase):
    def test_street_candidates_not_exclusive_house_number(self):
        root=ET.fromstring("""<GemfaExport xmlns="http://www.itzbund.de/GEMFA/Export/01"><FinanzamtListe>
        <Finanzamt FinanzbehoerdeId="F1" Name="Wedding"/><Finanzamt FinanzbehoerdeId="F2" Name="Mitte"/>
        </FinanzamtListe><AdressezustaendigkeitListe>
        <Adressezustaendigkeit FinanzamtRef="F1" PLZ="13359" Strasse="Teststraße" HausNrVon="1"/>
        <Adressezustaendigkeit FinanzamtRef="F2" PLZ="13359" Strasse="Teststraße" HausNrVon="2"/>
        <Adressezustaendigkeit FinanzamtRef="F2" PLZ="10115" Strasse="Andere Straße"/>
        </AdressezustaendigkeitListe></GemfaExport>""")
        self.assertEqual(root.tag, ROOT_TAG)
        self.assertEqual(len(adresskandidaten(root,"13359","Teststraße")),2)
        self.assertEqual(adresskandidaten(root,"13359","Andere Straße"),[])
        self.assertEqual(adresskandidaten(root,"10115")[0]["name"],"Finanzamt Mitte")
