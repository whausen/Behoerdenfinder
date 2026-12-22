"""Accounting invariants for the read-only OSM locality audit."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "adressen"))
from audit_osm_localities import summarize


class LocalityAuditTest(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(state="07", examined=8, unique_municipality=8,
                 no_municipality=0, ambiguous_municipality=0,
                 named_municipality=8, missing_city_only=7,
                 municipality_alias_candidates=6, alias_with_source_plz=4),
            dict(state="unassigned", examined=2, unique_municipality=0,
                 no_municipality=1, ambiguous_municipality=1,
                 named_municipality=0, missing_city_only=2,
                 municipality_alias_candidates=0, alias_with_source_plz=0),
        ]
        self.identities = dict(identities=11, conflicting_ids=1)

    def test_conflicts_excluded_and_missing_assignments_counted(self):
        totals = summarize(self.rows, self.identities)
        self.assertEqual(totals["examined"], 10)
        self.assertEqual(totals["municipality_alias_candidates"], 6)
        self.assertEqual(totals["alias_with_source_plz"], 4)

    def test_identity_accounting_mismatch(self):
        with self.assertRaisesRegex(ValueError, "identity accounting"):
            summarize(self.rows, dict(identities=12, conflicting_ids=1))

    def test_municipality_accounting_mismatch(self):
        self.rows[1]["no_municipality"] = 0
        with self.assertRaisesRegex(ValueError, "Municipality accounting"):
            summarize(self.rows, self.identities)

    def test_alias_subset_mismatch(self):
        self.rows[0]["municipality_alias_candidates"] = 8
        self.rows[1]["missing_city_only"] = 0
        with self.assertRaisesRegex(ValueError, "Alias candidate"):
            summarize(self.rows, self.identities)


if __name__ == "__main__":
    unittest.main()
