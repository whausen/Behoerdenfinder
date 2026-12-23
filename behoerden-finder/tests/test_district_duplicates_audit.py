import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts/adressen"))
from audit_district_duplicates import pair_status,classify_key,prepare_a,get_s


class DuplicateAuditTests(unittest.TestCase):
    def test_strict_pair(self):
        self.assertEqual(pair_status(True,10,"55129","55129"),"one_to_one_duplicate_candidate")
        self.assertEqual(pair_status(True,10.01,"55129","55129"),"distance_over_limit")
        self.assertEqual(pair_status(False,0,"55129","55129"),"district_conflict")
        self.assertEqual(pair_status(True,0,None,"55129"),"postal_unresolved")
        self.assertEqual(pair_status(True,0,"55129","55130"),"postal_conflict")

    def test_key_ambiguity_is_retained(self):
        self.assertEqual(classify_key(1,0),"unique_identity")
        self.assertEqual(classify_key(2,1),"unique_after_candidate_grouping")
        self.assertEqual(classify_key(2,0),"multiple_remaining")
        self.assertEqual(classify_key(3,1),"multiple_remaining")
        self.assertEqual(classify_key(4,2),"multiple_remaining")
        with self.assertRaises(ValueError):
            classify_key(3,2)

    @patch("audit_district_duplicates.ready",return_value=True)
    @patch("audit_district_duplicates.rows",return_value=[{"metadata":{
        "reference_id":"A","applied":True,"counts":{"land":{"records":3}}}}])
    def test_use_current_a_aliases(self,*_):
        conn=MagicMock()
        self.assertEqual(prepare_a(conn,{},"A"),("materialized",{"land":{"records":3}}))
        with self.assertRaises(ValueError):
            prepare_a(conn,{},"B")

    @patch("audit_district_duplicates.ready",return_value=False)
    @patch("audit_district_duplicates.coverage",side_effect=[{"land":1},{"osm":1}])
    @patch("audit_district_duplicates.validate_counts")
    @patch("audit_district_duplicates.stage",return_value={"land":{"records":1}})
    def test_reproduce_a_if_aliases_missing(self,stage,validate,coverage,ready):
        conn=MagicMock()
        self.assertEqual(prepare_a(conn,{},"A"),("reproduced",{"land":{"records":1}}))
        validate.assert_called_once_with({},{"land":1},{"osm":1})
        stage.assert_called_once_with(conn,{"land":1},{"osm":1})

    @patch("audit_district_duplicates.ready",return_value=True)
    @patch("audit_district_duplicates.rows",return_value=[{"class_a_reference_id":"A","metadata":{
        "status":"imported","applied":True,"quality_class":"S","land_sources":{"x":1},
        "osm_sources":{"y":2},"counts":{"reference_objects":4368}}}])
    def test_reject_stale_s(self,*_):
        with self.assertRaisesRegex(ValueError,"snapshot mismatch"):
            get_s(MagicMock(),"A",4368,{"x":2},{"y":2})


if __name__=="__main__":
    unittest.main()
