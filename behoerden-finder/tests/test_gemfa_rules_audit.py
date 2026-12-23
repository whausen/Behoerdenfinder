import importlib.util
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

PATH = Path(__file__).resolve().parents[2] / "scripts/finanzaemter/audit_gemfa_rules.py"
spec = importlib.util.spec_from_file_location("audit_gemfa_rules", PATH)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class AuditTest(unittest.TestCase):
    def test_rule_shapes(self):
        for attrs, expected in [
            ({}, "plz_only"),
            ({"Strasse": "A", "HausNrArt": "B"}, "street_all"),
            ({"Strasse": "A", "HausNrArt": "G"}, "street_parity_only"),
            ({"Strasse": "A", "HausNrArt": "U", "HausNrVon": "1", "HausNrBis": "ENDE"}, "range_end_literal"),
            ({"Strasse": "A", "HausNrArt": "B", "HausNrVon": "1"}, "review_one_sided_range"),
            ({"Strasse": "A", "HausNrArt": "B", "HausNrVon": "2a", "HausNrBis": "2b"}, "closed_range"),
            ({"Strasse": "A", "HausNrArt": "B", "HausNrVon": "3", "HausNrBis": "2"}, "review_reversed_range"),
            ({"Strasse": "A", "HausNrArt": "X"}, "review_unknown_number_type"),
        ]:
            with self.subTest(attrs=attrs):
                self.assertEqual(audit.rule_kind(attrs), expected)

    def test_inventory_and_conflicts(self):
        root = ET.fromstring('''<GemfaExport xmlns="http://www.itzbund.de/GEMFA/Export/01">
          <FinanzamtListe><Finanzamt FinanzbehoerdeId="F1" BuFaNr="0001"><GemeindeListe>
            <Gemeinde GemeindeRef="G1"/><Gemeinde GemeindeRef="missing"/>
          </GemeindeListe></Finanzamt><Finanzamt FinanzbehoerdeId="F2" BuFaNr="0002"/></FinanzamtListe>
          <BundeslandListe><Bundesland><GemeindeListe><Gemeinde GemeindeId="G1" AGS="01001000"/>
          <Gemeinde GemeindeId="G2" AGS="01002000"/></GemeindeListe></Bundesland></BundeslandListe>
          <AdressezustaendigkeitListe>
            <Adressezustaendigkeit PLZ="01234" FinanzamtRef="F1"/>
            <Adressezustaendigkeit PLZ="01234" FinanzamtRef="F1"/>
            <Adressezustaendigkeit PLZ="01234" FinanzamtRef="F2"/>
            <Adressezustaendigkeit PLZ="bad" FinanzamtRef="missing"/>
          </AdressezustaendigkeitListe></GemfaExport>''')
        q = audit.audit(root)
        for k, v in {"office_records": 2, "municipalities_without_office_links":1,
                     "orphan_municipality_links":1, "address_rules":4, "orphan_address_rules":1,
                     "invalid_rule_postcodes":1, "exact_duplicate_rule_rows":1,
                     "identical_literal_scope_multiple_offices":1}.items():
            self.assertEqual(q[k], v, k)
        self.assertEqual(sum(q["rule_kinds"].values()), 4)

    def test_load_zip_and_namespace(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"test.zip"
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("gemfa.xml", '<GemfaExport xmlns="http://www.itzbund.de/GEMFA/Export/01"/>')
            root, source = audit.load(p)
            self.assertEqual(root.tag, audit.NS + "GemfaExport")
            self.assertEqual(source["xml_member"], "gemfa.xml")
            self.assertEqual(len(source["archive_sha256"]), 64)
            with self.assertRaises(ValueError):
                audit.audit(root)
            p.write_text("<wrong/>")
            with self.assertRaises(ValueError):
                audit.load(p)


if __name__ == "__main__":
    unittest.main()
