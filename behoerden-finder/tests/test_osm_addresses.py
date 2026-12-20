import gzip
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

PATH = Path(__file__).resolve().parents[2] / "scripts/adressen/import_addresses_osm.py"
SPEC = importlib.util.spec_from_file_location("osm_addresses_import", PATH)
osm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(osm)


def feature(kind="way", oid=1, raw="6 A"):
    return {"type":"Feature","properties":{"@type":kind,"@id":oid,"addr:city":"Testort",
            "addr:street":"Teststraße","addr:housenumber":raw,"addr:postcode":"01234"},
            "geometry":{"type":"Polygon","coordinates":[[[8,50],[8.001,50],
               [8.001,50.001],[8,50.001],[8,50]]]}}


class OsmAddressImportTests(unittest.TestCase):
    def test_polygon_address(self):
        row = osm.normalize(feature())
        self.assertEqual(row[:3], ("way/1", "way", 1))
        self.assertEqual(row[6:11], ("6 A", "6", "A", "01234", "point_on_surface"))
        self.assertEqual(row[-1]["addr:housenumber"], "6 A")
        from shapely.geometry import Point, shape
        self.assertTrue(shape(feature()["geometry"]).covers(Point(row[11], row[12])))

    def test_nonstandard_and_missing_fields_not_invented(self):
        f = feature(raw="1-3")
        f["properties"].pop("addr:city")
        f["properties"]["addr:postcode"] = "not valid"
        row = osm.normalize(f)
        self.assertIsNone(row[3])
        self.assertIsNone(row[7])
        self.assertIsNone(row[9])
        self.assertEqual(row[-1]["addr:postcode"], "not valid")
        self.assertEqual(row[6], "1-3")

    def test_geometry_and_source_identity(self):
        f = feature(kind="node")
        f["geometry"] = {"type":"Point","coordinates":[8,50]}
        row = osm.normalize(f)
        self.assertEqual(row[0], "node/1")
        self.assertEqual(row[10], "osm_point")
        self.assertEqual(row[11:13], (8,50))
        f["properties"]["@id"] = None
        with self.assertRaises(ValueError):
            osm.normalize(f)

    def test_sequence_and_missing_geometry_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            exported = folder / "test.geojsonseq"
            exported.write_text("\x1e" + json.dumps(feature()) + "\n", encoding="utf-8")
            report = {"expected_address_objects": 1}
            path = osm.extract_records(exported, folder, report)
            self.assertEqual(report["status"], "validated")
            self.assertEqual(report["counts"]["accepted"], 1)
            with gzip.open(path, "rt", encoding="utf-8") as src:
                self.assertEqual(json.loads(src.readline())[0], "way/1")
            with self.assertRaises(ValueError):
                osm.extract_records(exported, folder, {"expected_address_objects": 2})
            self.assertEqual(json.loads((folder/"manifest.json").read_text())["status"],
                             "validation_failed")

    def test_duplicate_source_object_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            exported = folder / "test.geojsonseq"
            exported.write_text((json.dumps(feature())+"\n") * 2, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                osm.extract_records(exported, folder, {"expected_address_objects": 2})


if __name__ == "__main__":
    unittest.main()
