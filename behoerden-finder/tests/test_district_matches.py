import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"adressen"))
from audit_district_matches import classify_match, name_key, resolve_reused_candidates


def candidate(source_id="relation/1", kind="admin_9", same_ags=True,
              covers=True, distance_m=None):
    return dict(source_id=source_id, kind=kind, same_ags=same_ags,
                covers=covers, distance_m=distance_m)


class DistrictMatchTests(unittest.TestCase):
    def setUp(self):
        self.gn = {"vg25_ok":True}

    def status(self, *candidates):
        return classify_match(self.gn,candidates)[0]

    def test_name_normalization(self):
        self.assertEqual(name_key("  EBERSHEIM "),name_key("Ebersheim"))
        self.assertEqual(name_key("Mu\u0308nchen"),name_key("München"))
        self.assertNotEqual(name_key("Ebersheim"),name_key("Mainz-Ebersheim"))
        self.assertNotEqual(name_key("Ober-Olm"),name_key("Nieder-Olm"))

    def test_polygon(self):
        c = candidate("relation/4565454")
        self.assertEqual(classify_match(self.gn,[c]),("A_polygon_match",c))

    def test_polygon_precedes_point(self):
        self.assertEqual(self.status(candidate(),candidate("node/1","place_suburb",covers=False,distance_m=30)),
                         "A_polygon_match")

    def test_conflicting_cover(self):
        self.assertEqual(self.status(candidate(),candidate("relation/2",same_ags=False)),
                         "E_polygon_municipality_conflict")

    def test_multiple_polygons(self):
        self.assertEqual(self.status(candidate(),candidate("relation/2","admin_10")),"E_multiple_polygons")

    def test_polygon_noncovering_blocks_point_only(self):
        self.assertEqual(self.status(candidate(covers=False),candidate("node/1","place_suburb",covers=False,distance_m=1)),
                         "E_polygon_not_covering")

    def test_point_in_radius(self):
        self.assertEqual(self.status(candidate("node/1","place_hamlet",covers=False,distance_m=500)),"B_point_match")

    def test_far_point(self):
        self.assertEqual(self.status(candidate("node/1","place_hamlet",covers=False,distance_m=501)),"E_point_too_far")

    def test_wrong_ags_point(self):
        self.assertEqual(self.status(candidate("node/1","place_hamlet",False,False,20)),"E_point_municipality_conflict")

    def test_multiple_points(self):
        self.assertEqual(self.status(candidate("node/1","place_hamlet",True,False,20),
                                     candidate("node/2","place_village",True,False,30)),"E_multiple_points")

    def test_gn_only(self):
        self.assertEqual(self.status(),"C_gn250_only")

    def test_bad_gn(self):
        self.assertEqual(classify_match({"vg25_ok":False},[candidate()]),("E_gn250_vg25_conflict",None))

    def test_reused_identity(self):
        a,b = (dict(status="A_polygon_match",selected=candidate()) for _ in range(2))
        c = dict(status="A_polygon_match", selected=candidate("relation/2"))
        resolve_reused_candidates([a,b,c])
        self.assertEqual([r["status"] for r in (a,b,c)],
                         ["E_osm_identity_reused","E_osm_identity_reused","A_polygon_match"])
        self.assertIsNone(a["selected"])
        self.assertIsNone(b["selected"])

    def test_no_false_merge_across_kind(self):
        a = dict(status="A_polygon_match",selected=candidate("relation/1","admin_9"))
        b = dict(status="B_point_match",selected=candidate("node/1","place_suburb"))
        resolve_reused_candidates([a,b])
        self.assertIsNotNone(a["selected"])
        self.assertIsNotNone(b["selected"])


if __name__=="__main__":
    unittest.main()
