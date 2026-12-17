import unittest
import karten


class TestStandorte(unittest.TestCase):
    def test_frankfurt(self):
        a = dict(name="Stadt Frankfurt - Kassen- und Steueramt", organisation_id="A", adresse="Stephanstraße 15, 60313 Frankfurt am Main", lat=50.116264356681306, lon=8.682460384442216, quelle="Portalverbund (PVOG)", rolle="Zuständige Stelle")
        b = dict(a, name=a["name"]+" Hundesteuer", organisation_id="B", lat=50.116264, lon=8.68246)
        result = karten.ergaenze_karte({"fachstellen":[a,b]})
        self.assertEqual(len(result["fachstellen"]),2)
        self.assertEqual(result["karten_metadaten"]["anzahl_behoerdenstandorte"],1)
        self.assertEqual(result["karten_metadaten"]["anzahl_organisationen_an_standorten"],2)
        s = result["behoerdenstandorte"][0]
        self.assertEqual(s["organisation_id"],"B")
        self.assertEqual({x["organisation_id"] for x in s["organisationen"]},{"A","B"})

    def test_no_merge_different_addresses_or_far(self):
        a=dict(name="A",organisation_id="A",adresse="Straße 1, 12345 Ort",lat=50,lon=8)
        b=dict(a,organisation_id="B",adresse="Straße 2, 12345 Ort")
        c=dict(a,organisation_id="C",lat=50.001)
        d=dict(a,organisation_id="D",adresse=None)
        e=dict(d,organisation_id="E")
        f=dict(a,organisation_id="F",adresstyp="Postanschrift")
        r=karten.ergaenze_karte({"fachstellen":[a,b,c,d,e,f]})
        self.assertEqual(r["karten_metadaten"]["anzahl_behoerdenstandorte"],5)
