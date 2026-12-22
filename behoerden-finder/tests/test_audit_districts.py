import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from audit_districts import classify

class DistrictClassificationTests(unittest.TestCase):
    def test_admin_polygon(self):
        p = {"@type":"relation","boundary":"administrative","admin_level":"9","name":"Ebersheim"}
        self.assertEqual(classify(p,"MultiPolygon"),"admin_9")
        self.assertIsNone(classify(p,"Point"))
    def test_admin_other_levels(self):
        p = {"@type":"relation","boundary":"administrative","admin_level":"8","name":"Mainz"}
        self.assertIsNone(classify(p,"Polygon"))
    def test_place(self):
        self.assertEqual(classify({"@type":"node","name":"Ebersheim","place":"suburb"},"Point"),"place_suburb")
    def test_no_name(self):
        self.assertIsNone(classify({"place":"village","name":" "},"Point"))
    def test_no_admin_boundary(self):
        self.assertIsNone(classify({"@type":"way","admin_level":"10","name":"X"},"Polygon"))
    def test_not_city(self):
        self.assertIsNone(classify({"@type":"node","place":"city","name":"Mainz"},"Point"))
