import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from build_district_reference import classify_hit, verify_matches, A


class CoverageTests(unittest.TestCase):
    def hit(self,**kwargs):
        args=dict(n=1,inside=True,spatial_ags=["07315000"],district_ags="07315000",
                  source_ags="07315000",source_ars="073150000000",
                  district_ars="073150000000",state="07")
        args.update(kwargs)
        return classify_hit(**args)

    def test_ebersheim(self):
        self.assertEqual(self.hit(),"unique")

    def test_no_polygon(self):
        self.assertEqual(self.hit(n=0),"no_A_polygon")

    def test_overlap_even_between_levels(self):
        self.assertEqual(self.hit(n=2),"multiple_A_polygons")

    def test_boundary(self):
        self.assertEqual(self.hit(inside=False),"boundary_only")

    def test_municipal_sliver(self):
        self.assertEqual(self.hit(spatial_ags=["07339047"]),"vg25_conflict")

    def test_two_vg25_candidates(self):
        self.assertEqual(self.hit(spatial_ags=["07315000","07339047"]),"vg25_conflict")

    def test_no_vg25(self):
        self.assertEqual(self.hit(spatial_ags=None),"vg25_conflict")

    def test_source_ags_conflict(self):
        self.assertEqual(self.hit(source_ags="07339047"),"source_admin_conflict")

    def test_source_ars_conflict(self):
        self.assertEqual(self.hit(source_ars="073395006047"),"source_admin_conflict")

    def test_state_conflict(self):
        self.assertEqual(self.hit(state="06"),"source_admin_conflict")

    def test_missing_source_ags(self):
        self.assertEqual(self.hit(source_ags=None,source_ars=None),"unique_spatial_no_source_ags")

    def test_osm(self):
        self.assertEqual(self.hit(source_ags=None,source_ars=None,state=None),"unique")


def record(nnid="x",status=A,source="relation/4565454"):
    return dict(nnid=nnid,status=status,name="Ebersheim",ags="07315000",ars="073150000000",
        selected={"source_id":source,"kind":"admin_9"} if status==A else None)


class MatchVerificationTests(unittest.TestCase):
    def test_order_independent(self):
        a,b=record(),record("y","C_gn250_only")
        self.assertEqual(verify_matches([a,b],[b,a],1),1)
    def test_missing_record(self):
        with self.assertRaises(ValueError):
            verify_matches([record(),record("y","C_gn250_only")],[record()],1)
    def test_changed_identity(self):
        with self.assertRaises(ValueError):
            verify_matches([record()],[record(source="relation/2")],1)
    def test_changed_class(self):
        with self.assertRaises(ValueError):
            verify_matches([record()],[record(status="C_gn250_only")],1)
    def test_duplicate_identity(self):
        with self.assertRaises(ValueError):
            verify_matches([record(),record()],[record(),record()],2)
    def test_expected_count(self):
        with self.assertRaises(ValueError):
            verify_matches([record()],[record()],2)


if __name__=="__main__":
    unittest.main()
