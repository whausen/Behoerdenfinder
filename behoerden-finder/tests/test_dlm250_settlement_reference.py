import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts/adressen"))
from build_dlm250_settlement_reference import verify_coverage,stage_aliases,TABLES,REF,NAMES,IMPORTS


class SettlementReferenceTests(unittest.TestCase):
    def setUp(self):
        self.audit=dict(status="audited",source_tables_unchanged=True,search_integration=False,
            reference_id="A",dlm_sha256="dlm",gn_csv_sha256="csv",vg25_run_id="44",
            land_sources={"07":{"sha256":"land"}},osm_sources={"rp":{"sha256":"osm"}},
            existing_A=14293,additional_candidates=1,coverage={
                "land":{"additional_units":1,"searchable_raw_units":1},
                "osm":{"additional_units":1,"searchable_raw_units":1,
                       "identity_accounting":{"accepted_single_copy_identities":0}}},
            input_sha256={"/old/path":"hash"})

    def test_exact_reproduction(self):
        current=copy.deepcopy(self.audit)
        current["input_sha256"]={"/new/path":"hash"}
        verify_coverage(self.audit,current)

    def test_reject_coverage_and_source_changes(self):
        for field,value in (("coverage",{}),("reference_id","B"),("land_sources",{}),
                            ("osm_sources",{}),("vg25_run_id","45"),("dlm_sha256","other"),
                            ("gn_csv_sha256","other"),("input_sha256",{"x":"changed"}),
                            ("additional_candidates",2),("existing_A",0)):
            with self.subTest(field=field),self.assertRaises(ValueError):
                verify_coverage(self.audit,dict(self.audit,**{field:value}))

    def test_reject_unfinished_audit(self):
        for update in ({"status":"failed"},{"search_integration":True},{"source_tables_unchanged":False}):
            with self.subTest(update=update),self.assertRaises(ValueError):
                verify_coverage(dict(self.audit,**update),self.audit)

    def fake_connection(self,land_rows=1,osm_rows=2,overlap=False):
        conn=MagicMock()
        def execute(sql,*args):
            result=MagicMock()
            if "count(*) AS n FROM settlement_ref_stage" in sql:
                result.fetchone.return_value={"n":1}
            elif "JOIN district_ref_stage" in sql:
                result.fetchone.return_value={"exists":1} if overlap else None
            elif "count(*) AS n FROM settlement_names_stage" in sql:
                result.fetchone.return_value={"n":2}
            elif "FROM s_land_alias_stage" in sql:
                result.fetchone.return_value={"rows":land_rows,"units":1,"searchable_raw":1}
            elif "FROM s_osm_alias_stage" in sql:
                result.fetchone.return_value={"rows":osm_rows,"units":1,"searchable_raw":1}
            elif "FROM district_osm_repeated_review" in sql:
                result.fetchone.return_value={"n":2}
            return result
        conn.execute.side_effect=execute
        return conn

    @patch("build_dlm250_settlement_reference.rows",
           return_value=[dict(nnid="X",name="Ebersheim",municipality="Mainz")])
    def test_stage_preserves_osm_copy_count(self,_):
        counts=stage_aliases(self.fake_connection(),self.audit)
        self.assertEqual(counts["reference_objects"],1)
        self.assertEqual(counts["search_names"],2)
        self.assertEqual(counts["osm"],{"rows":2,"units":1,"searchable_raw":1})

    @patch("build_dlm250_settlement_reference.rows",
           return_value=[dict(nnid="X",name="Ebersheim",municipality="Mainz")])
    def test_reject_missing_duplicate_copy(self,_):
        with self.assertRaisesRegex(ValueError,"OSM eligible copy rows"):
            stage_aliases(self.fake_connection(osm_rows=1),self.audit)

    def test_reject_class_a_overlap(self):
        with self.assertRaisesRegex(ValueError,"Class A NNID overlap"):
            stage_aliases(self.fake_connection(overlap=True),self.audit)

    def test_separate_destination_tables(self):
        self.assertEqual({REF,NAMES,IMPORTS,*(r[3] for r in TABLES)},{
            "siedlungsref","siedlungsref_suchnamen","siedlungsref_imports",
            "adressen_de_siedlungsref","adressen_osm_siedlungsref"})


if __name__=="__main__":
    unittest.main()
