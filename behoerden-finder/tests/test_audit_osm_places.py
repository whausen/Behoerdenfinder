"""Accounting checks for place-address audit."""
import unittest
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from audit_osm_places import summarize


class PlaceAuditTest(unittest.TestCase):
    def setUp(self):
        self.row=dict(state="09",examined=10,normalized_house_number=9,
                      nonstandard_number=1,unresolved_municipality=2,missing_locality=1,
                      source_city_candidates=4,geographic_candidates=2,
                      eligible_candidates=6,unique_text_key_objects=4,ambiguous_text_key_objects=2,
                      eligible_with_source_plz=3,eligible_without_source_plz=3,
                      place_equals_lookup_city=1,place_differs_from_lookup_city=5)

    def test_accounting(self):
        total=summarize([self.row],{"place_number_without_street":9})
        self.assertEqual(total["eligible_candidates"],6)
        self.assertEqual(total["ambiguous_text_key_objects"],2)

    def test_mismatch_rejected(self):
        for key in ("examined","normalized_house_number","source_city_candidates",
                    "unique_text_key_objects","eligible_with_source_plz","place_equals_lookup_city"):
            with self.subTest(key=key):
                row=dict(self.row)
                row[key]+=1
                with self.assertRaises(ValueError):
                    summarize([row],{"place_number_without_street":9})

    def test_prior_audit_mismatch(self):
        with self.assertRaisesRegex(ValueError,"differs from locality audit"):
            summarize([self.row],{"place_number_without_street":10})


if __name__=="__main__":
    unittest.main()
