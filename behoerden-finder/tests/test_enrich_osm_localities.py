"""Guards for separate, version-bound OSM municipality aliases."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "adressen"))
from enrich_osm_localities import AUDIT_KEYS, check_audit, expected_counts, verify_counts


class LocalityEnrichmentTest(unittest.TestCase):
    def setUp(self):
        self.report = {key: {} for key in AUDIT_KEYS}
        self.report.update(source_table_unchanged=True, vg25_run_id="44",
                           sources={"rp": {"snapshot": "2026-12-18", "sha256": "abc"}},
                           states=[{"state": "07", "municipality_alias_candidates": 3},
                                   {"state": "unassigned", "municipality_alias_candidates": 0}],
                           totals={"municipality_alias_candidates": 3})

    def test_exact_snapshot(self):
        check_audit(self.report, copy.deepcopy(self.report))

    def test_changed_osm_snapshot(self):
        current = copy.deepcopy(self.report)
        current["sources"]["rp"]["snapshot"] = "2026-12-22"
        with self.assertRaisesRegex(ValueError, "sources"):
            check_audit(self.report, current)

    def test_changed_vg25(self):
        current = copy.deepcopy(self.report)
        current["vg25_run_id"] = "48"
        with self.assertRaisesRegex(ValueError, "vg25_run_id"):
            check_audit(self.report, current)

    def test_changed_counts(self):
        current = copy.deepcopy(self.report)
        current["totals"]["municipality_alias_candidates"] = 4
        with self.assertRaisesRegex(ValueError, "totals"):
            check_audit(self.report, current)

    def test_counts_ignore_unassigned_zero(self):
        expected = expected_counts(self.report)
        self.assertEqual(expected, {"07": 3})
        self.assertEqual(verify_counts(expected, [{"state": "07", "n": 3}], 3),
                         expected)

    def test_wrong_state_and_total_rejected(self):
        expected = expected_counts(self.report)
        for actual, total in [([{"state": "08", "n": 3}], 3),
                              ([{"state": "07", "n": 2}], 3),
                              ([{"state": "07", "n": 3}], 4)]:
            with self.subTest(actual=actual, total=total):
                with self.assertRaisesRegex(ValueError, "Alias counts"):
                    verify_counts(expected, actual, total)

if __name__ == "__main__":
    unittest.main()
