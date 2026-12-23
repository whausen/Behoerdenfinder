import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts/adressen"))
from audit_dlm250_address_coverage import status_for, verify_audit, ADDITIONAL


class AdditionalCoverageTests(unittest.TestCase):
    def test_existing_A_always_protected(self):
        for n in (1,2):
            for inside in (True,False):
                self.assertEqual(status_for(True,n,inside,False,False),"protected_A_area")

    def test_conflicts(self):
        self.assertEqual(status_for(False,2,True,True),"multiple_DLM_polygons")
        self.assertEqual(status_for(False,1,False,True),"boundary_only")
        self.assertEqual(status_for(False,1,True,False),"vg25_conflict")
        self.assertEqual(status_for(False,1,True,True,False),"source_admin_conflict")

    def test_accepted(self):
        self.assertEqual(status_for(False,1,True,True),"unique")
        self.assertEqual(status_for(False,1,True,True,missing_ags=True),"unique_spatial_no_source_ags")

    def test_reproduction(self):
        a=dict(nnid="A",name="A",ags="07000000",ars="070000000000",
               layer="sie01_f",objid="X",status=ADDITIONAL)
        b=dict(nnid="B",status="existing_A_with_dlm_evidence")
        self.assertEqual(verify_audit({"A":a,"B":b},[a,b],1),[a])
        with self.assertRaises(ValueError):
            verify_audit({"A":a,"B":b},[dict(a,objid="Y"),b],1)
        with self.assertRaises(ValueError):
            verify_audit({"A":a,"B":b},[a,b],2)


if __name__=="__main__":
    unittest.main()
