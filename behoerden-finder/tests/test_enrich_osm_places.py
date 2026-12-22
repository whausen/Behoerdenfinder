"""Version and count safeguards for distinct place-address reference."""
import unittest
import copy
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))

from enrich_osm_places import AUDIT_KEYS,check_place_audit,verify_state_counts


class PlaceEnrichmentTest(unittest.TestCase):
    def setUp(self):
        self.report={k:{} for k in AUDIT_KEYS}
        self.report.update(source_table_unchanged=True,vg25_run_id="44",
            sources={"by":{"snapshot":"old"}},keys={"objects":3,"ambiguous_text_keys":1},
            states=[dict(state="09",eligible_candidates=3,source_city_candidates=2,
                         geographic_candidates=1),
                    dict(state="unassigned",eligible_candidates=0,source_city_candidates=0,
                         geographic_candidates=0)],totals={"eligible_candidates":3})
        self.rows=[dict(state="09",source_city_candidates=2,geographic_candidates=1)]

    def test_exact_audit(self):
        check_place_audit(self.report,copy.deepcopy(self.report))

    def test_version_or_count_change(self):
        for key in ("vg25_run_id","sources","totals","keys","locality_audit_generated_at"):
            changed=copy.deepcopy(self.report)
            changed[key]="changed"
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,key):
                check_place_audit(self.report,changed)

    def test_source_preservation(self):
        with self.assertRaisesRegex(ValueError,"preservation"):
            check_place_audit(dict(self.report,source_table_unchanged=False),self.report)

    def test_all_eligible_retained(self):
        self.assertEqual(verify_state_counts(self.report,self.rows),{"09":(2,1)})

    def test_wrong_state_or_class_or_total_fails(self):
        candidates=[dict(state="08",source_city_candidates=2,geographic_candidates=1),
                    dict(state="09",source_city_candidates=1,geographic_candidates=2),
                    dict(state="09",source_city_candidates=1,geographic_candidates=1)]
        for row in candidates:
            with self.subTest(row=row),self.assertRaisesRegex(ValueError,"state counts"):
                verify_state_counts(self.report,[row])

if __name__=="__main__":
    unittest.main()
