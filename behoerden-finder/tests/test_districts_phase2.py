import sys
import json
import tempfile
from unittest.mock import patch
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from audit_districts_weighted import assess
from download_gn_de import feature_types, page_ids, hits_count, check_end_page, download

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
    def test_page_local_count_requires_opt_in(self):
        with self.assertRaises(ValueError):
            page_ids(page(["a","b"],matched="2"),"gn:GnObjekt",12,12,2)
    def test_page_local_count_first_and_last(self):
        self.assertEqual(page_ids(page(["a","b"],matched="2"),"gn:GnObjekt",11,11,2,True),["a","b"])
        self.assertEqual(page_ids(page(["z"],matched="1"),"gn:GnObjekt",11,1,2,True),["z"])
    def test_compatibility_rejects_other_count(self):
        with self.assertRaises(ValueError):
            page_ids(page(["a","b"],matched="3"),"gn:GnObjekt",12,12,2,True)
    def test_compatibility_cannot_hide_missing_members(self):
        with self.assertRaises(ValueError):
            page_ids(page(["a"],matched="2",returned=2),"gn:GnObjekt",12,12,2,True)
    def test_empty_end(self):
        for matched in ("0","12","unknown"):
            check_end_page(page([],matched=matched),"gn:GnObjekt",12)
    def test_nonempty_end(self):
        with self.assertRaises(ValueError):
            check_end_page(page(["a"],matched="1"),"gn:GnObjekt",12)
    def test_unexpected_end_count(self):
        with self.assertRaises(ValueError):
            check_end_page(page([],matched="13"),"gn:GnObjekt",12)
    def test_empty_page(self):
        with self.assertRaises(ValueError):
            page_ids(page([]),"gn:GnObjekt",12,12,2)
    def test_capabilities(self):
        cap=ET.fromstring('<WFS_Capabilities xmlns="http://www.opengis.net/wfs/2.0"><FeatureTypeList><FeatureType><Name>gn:GnObjekt</Name></FeatureType><FeatureType><Name>gn:Endonym</Name></FeatureType></FeatureTypeList></WFS_Capabilities>')
        self.assertEqual(feature_types(cap),["gn:Endonym","gn:GnObjekt"])

    def test_complete_compatibility_download(self):
        cap=ET.fromstring('<WFS_Capabilities xmlns="http://www.opengis.net/wfs/2.0"><FeatureTypeList><FeatureType><Name>gn:GnObjekt</Name></FeatureType></FeatureTypeList></WFS_Capabilities>')
        def fake_fetch(folder,filename,**params):
            if params["request"]=="GetCapabilities":
                root=cap
            elif params["request"]=="DescribeFeatureType":
                root=ET.Element("schema")
            elif params.get("resultType")=="hits":
                root=page([],matched="5")
            else:
                start=params["startIndex"]
                ids=list("abcde")[start:start+params["count"]]
                root=page(ids,matched=str(len(ids)))
            ET.ElementTree(root).write(folder/filename,encoding="utf-8")
            return root,{"file":filename}
        with tempfile.TemporaryDirectory() as tmp, patch("download_gn_de.fetch",side_effect=fake_fetch), patch("download_gn_de.time.sleep"):
            folder=Path(tmp)
            download(folder,2,True)
            result=json.loads((folder/"manifest.json").read_text())
            self.assertEqual(result["status"],"count_verified")
            info=result["types"]["gn:GnObjekt"]
            self.assertTrue(info["page_local_number_matched"])
            self.assertEqual(info["unique_ids"],5)
            self.assertEqual(info["expected_after"],5)
            self.assertEqual(info["end_page_check"]["start_index"],5)
            self.assertEqual([p["number_matched"] for p in info["pages"]],[2,2,1])
