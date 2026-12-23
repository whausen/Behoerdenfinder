import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts/adressen"))
from audit_dlm250_reference import classify, read_rows


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(dlm_class="D3_geometrisch_identisch",osm_status="B_point_match",
                        shared=False,vg25_ok=True,valid_polygon=True,point_covered=True,
                        ags="07315000")
        self.overlaps = [dict(ags="07315000",share=.99),dict(ags="07339042",share=.01)]

    def check(self, expected, overlaps=None, issues=(), **kw):
        self.assertEqual(classify(dict(self.row,**kw),
                         self.overlaps if overlaps is None else overlaps,issues),expected)

    def test_candidate(self):
        self.check("additional_settlement_candidate")
        self.check("additional_settlement_candidate",osm_status="C_gn250_only",
                   dlm_class="D1_nur_ortslage")
        self.check("additional_settlement_candidate",dlm_class="D2_nur_siedlungsflaeche")

    def test_existing_A(self):
        self.check("existing_A_with_dlm_evidence",osm_status="A_polygon_match")

    def test_conflict_class(self):
        self.check("review_osm_conflict",osm_status="E_multiple_polygons")
        self.check("not_simple_area",dlm_class="D4_geometrisch_unterschiedlich")
        self.check("not_simple_area",dlm_class="D5_mehrere_flaechen")
        self.check("not_simple_area",dlm_class="D6_nur_punktreferenz")

    def test_shared_and_admin(self):
        self.check("review_shared_dlm_object",shared=True)
        self.check("review_gn_vg25_conflict",vg25_ok=False)

    def test_polygon_and_point(self):
        self.check("review_geometry_or_name_point",valid_polygon=False)
        self.check("review_geometry_or_name_point",point_covered=False)

    def test_area(self):
        self.check("review_no_overlap",overlaps=[])
        self.check("review_no_dominant_municipality",overlaps=[
            dict(ags="07315000",share=.94),dict(ags="07339042",share=.06)])
        self.check("review_name_point_conflict",overlaps=[dict(ags="07339042",share=.99)])
        self.check("review_overlap_sum_conflict",overlaps=[
            dict(ags="07315000",share=.99),dict(ags="07339042",share=.1)])
        self.check("review_geometry_review_required",issues=["07315000"])

    def test_duplicate_identity_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"test.jsonl"
            p.write_text('{"nnid":"A"}\n{"nnid":"A"}\n')
            with self.assertRaises(ValueError):
                read_rows(p)


if __name__=="__main__":
    unittest.main()
