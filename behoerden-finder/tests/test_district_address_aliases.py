import sys
import unittest
from pathlib import Path
from copy import deepcopy
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from build_district_address_aliases import alias_names, validate_counts


class AliasTests(unittest.TestCase):
    def test_distinct_names(self):
        self.assertEqual(alias_names("Ebersheim","Mainz"),["Ebersheim","Mainz-Ebersheim"])

    def test_same_name(self):
        self.assertEqual(alias_names("Mainz","MAINZ"),["Mainz"])

    def test_already_qualified(self):
        self.assertEqual(alias_names("Mainz-Ebersheim","Mainz"),["Mainz-Ebersheim"])

    def test_preserve_spelling(self):
        self.assertEqual(alias_names("Alt-Ebersheim","Mainz"),["Alt-Ebersheim","Mainz-Alt-Ebersheim"])

    def test_empty(self):
        with self.assertRaises(ValueError):
            alias_names("","Mainz")


def coverage():
    return dict(records=4,classes={"unique":3,"no_A_polygon":1},unique_assignments=3,
                by_region={"07":{"records":4}},by_district=[{"nnid":"A","accepted":3}])


class CountTests(unittest.TestCase):
    def setUp(self):
        self.land=coverage()
        self.osm=dict(coverage(),identity_accounting={"unique_accepted_identities":2})
        self.old={"coverage":{"land":deepcopy(self.land),"osm":deepcopy(self.osm)}}

    def test_same(self):
        validate_counts(self.old,self.land,self.osm)

    def test_changed_district_distribution(self):
        self.land["by_district"][0]["nnid"]="B"
        with self.assertRaises(ValueError):
            validate_counts(self.old,self.land,self.osm)

    def test_changed_count(self):
        self.land["records"]=5
        with self.assertRaises(ValueError):
            validate_counts(self.old,self.land,self.osm)

    def test_changed_identities(self):
        self.osm["identity_accounting"]["unique_accepted_identities"]=1
        with self.assertRaises(ValueError):
            validate_counts(self.old,self.land,self.osm)
