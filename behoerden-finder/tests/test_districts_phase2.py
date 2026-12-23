import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from audit_districts_weighted import assess
from download_gn_de import feature_types, page_ids, hits_count

class WeightedTests(unittest.TestCase):
    def test_slivers(self):
        self.assertEqual(assess([{"ags":"a","share":.98},{"ags":"b","share":.02}]),("dominant_candidate","a"))
    def test_border(self):
        self.assertEqual(assess([{"ags":"a","share":.8},{"ags":"b","share":.2}]),("no_dominant_municipality",None))
    def test_outside_not_renormalized(self):
        self.assertEqual(assess([{"ags":"a","share":.8}]),("no_dominant_municipality",None))
    def test_overlap_conflict(self):
        self.assertEqual(assess([{"ags":"a","share":.99},{"ags":"b","share":.02}]),("overlap_sum_conflict",None))
    def test_point_conflict(self):
        self.assertEqual(assess([{"ags":"a","share":.99}],name_ags=["b"]),("name_point_conflict",None))
    def test_point_agrees(self):
        self.assertEqual(assess([{"ags":"a","share":1}],name_ags=["a"]),("dominant_candidate","a"))
    def test_unmeasurable_intersection_blocks_winner(self):
        self.assertEqual(assess([{"ags":"a","share":.99}],geometry_issues=[{"ags":"b","reason":"invalid"}]),("geometry_review_required",None))
    def test_no_hits(self):
        self.assertEqual(assess([]),("no_overlap",None))
    def test_threshold(self):
        self.assertEqual(assess([{"ags":"a","share":.94}],.9),("dominant_candidate","a"))
        self.assertEqual(assess([{"ags":"a","share":.94}],.99),("no_dominant_municipality",None))

def page(ids,matched="12",returned=None):
    if returned is None:
        returned=len(ids)
    members="".join(f'<wfs:member><gn:GnObjekt gml:id="{i}"/></wfs:member>' for i in ids)
    return ET.fromstring(f'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:gn="http://example.test/gn" numberMatched="{matched}" numberReturned="{returned}">{members}</wfs:FeatureCollection>')

class GnTests(unittest.TestCase):
    def test_hits(self):
        self.assertEqual(hits_count(page([])),12)
    def test_unknown_hits(self):
        with self.assertRaises(ValueError):
            hits_count(page([],matched="unknown"))
    def test_page(self):
        self.assertEqual(page_ids(page(["a","b"]),"gn:GnObjekt",12,12,2),["a","b"])
    def test_duplicate(self):
        with self.assertRaises(ValueError):
            page_ids(page(["a","a"]),"gn:GnObjekt",12,12,2)
    def test_incomplete(self):
        with self.assertRaises(ValueError):
            page_ids(page(["a"],returned=2),"gn:GnObjekt",12,12,2)
    def test_changed_count(self):
        with self.assertRaises(ValueError):
            page_ids(page(["a"],matched="13"),"gn:GnObjekt",12,12,2)
    def test_empty_page(self):
        with self.assertRaises(ValueError):
            page_ids(page([]),"gn:GnObjekt",12,12,2)
    def test_capabilities(self):
        cap=ET.fromstring('<WFS_Capabilities xmlns="http://www.opengis.net/wfs/2.0"><FeatureTypeList><FeatureType><Name>gn:GnObjekt</Name></FeatureType><FeatureType><Name>gn:Endonym</Name></FeatureType></FeatureTypeList></WFS_Capabilities>')
        self.assertEqual(feature_types(cap),["gn:Endonym","gn:GnObjekt"])
