import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from enrich_city_aliases import classify


class CityAliasTest(unittest.TestCase):
    def row(self,source,vg25,ags="03404000",state="03"):
        return dict(quellname=source,vg25_name=vg25,ags=ags,bundesland=state)

    def test_city(self):
        self.assertEqual(classify(self.row("Osnabrück, Stadt","Osnabrück")),"Osnabrück")

    def test_multiple_titles(self):
        self.assertEqual(classify(self.row("Kühlungsborn, Ostseebad, Stadt","Kühlungsborn","13072060","13")),"Kühlungsborn")

    def test_real_locality(self):
        self.assertIsNone(classify(self.row("Burkersdorf, Mulde","Reinsberg","14522480","14")))

    def test_unknown_suffix(self):
        self.assertIsNone(classify(self.row("Osnabrück, Nord","Osnabrück")))

    def test_differing_base(self):
        self.assertIsNone(classify(self.row("Hann. Münden, Stadt","Hann.Münden")))

    def test_mismatch_state(self):
        self.assertIsNone(classify(self.row("Osnabrück, Stadt","Osnabrück",state="01")))

    def test_no_suffix(self):
        self.assertIsNone(classify(self.row("Frankfurt (Oder)","Frankfurt (Oder)")))
