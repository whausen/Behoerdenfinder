"""Regression tests for exact-first free-text street suffix handling."""
import unittest
from unittest.mock import patch
from behoerden_finder import address_text

def mock_search(streets, unresolved=False):
    def lookup(conn, **p):
        items=streets.get(p["strasse"].lower(),[])
        return dict(status=("unique_match" if len(items)==1 else "ambiguous_match" if items
                            else "postal_unresolved" if unresolved else "no_match"),
                    matches=items,examined=len(items),
                    unresolved_postal_candidates=int(unresolved))
    return lookup

def row(id):
    return {"bundesland":"07","source_id":id}

class StreetVariantsTest(unittest.TestCase):
    def test_expands_abbreviation_without_changing_other_fields(self):
        with patch.object(address_text,"search",side_effect=mock_search({"lorenz-schneider-straße":[row("1")]})) as search:
            result=address_text.search_text(None,"Lorenz-Schneider-Str. 24, 55129 Mainz")
        self.assertEqual(result["status"],"unique_match")
        self.assertEqual(result["matches"][0]["street_match_method"],"street_suffix_variant")
        for call in search.call_args_list:
            self.assertEqual(call.kwargs["hausnummer"],"24")
            self.assertEqual(call.kwargs["suffix"],"")
            self.assertEqual(call.kwargs["plz"],"55129")
            self.assertEqual(call.kwargs["ort"],"Mainz")

    def test_exact_preferred(self):
        with patch.object(address_text,"search",side_effect=mock_search({"hauptstraße":[row("1")],"hauptstrasse":[row("2")]})) as search:
            result=address_text.search_text(None,"Hauptstraße 1, Mainz")
        self.assertEqual(result["matches"][0]["street_match_method"],"exact")
        self.assertEqual(search.call_count,1)

    def test_alternate_ambiguity_is_not_hidden(self):
        with patch.object(address_text,"search",side_effect=mock_search({"hauptstraße":[row("1")],"hauptstrasse":[row("2")]})):
            result=address_text.search_text(None,"Hauptstr. 1, Mainz")
        self.assertEqual(result["status"],"ambiguous_match")
        self.assertEqual(len(result["matches"]),2)

    def test_unresolved_postcode_no_fallback(self):
        with patch.object(address_text,"search",side_effect=mock_search({},unresolved=True)) as search:
            result=address_text.search_text(None,"Hauptstr. 1, 55129 Mainz")
        self.assertEqual(result["status"],"postal_unresolved")
        self.assertEqual(search.call_count,1)

    def test_no_other_words_changed(self):
        self.assertEqual(address_text.street_variants("Straße des 17. Juni"),[])
        self.assertEqual(address_text.street_variants("Am Markt"),[])

    def test_ss_variant(self):
        with patch.object(address_text,"search",side_effect=mock_search({"hauptstraße":[row("1")]})):
            result=address_text.search_text(None,"Hauptstrasse 1, Mainz")
        self.assertEqual(result["status"],"unique_match")
        self.assertEqual(result["matches"][0]["street_match_method"],"street_suffix_variant")

    def test_hyphen_variants_with_suffix(self):
        for value in ("Mainz, Lorenz Schneider Straße 24","Mainz, Lorenz Schneider Str 24"):
            with patch.object(address_text,"search",side_effect=mock_search({"lorenz-schneider-straße":[row("1")]})):
                r=address_text.search_text(None,value)
            self.assertEqual(r["status"],"unique_match")
            self.assertEqual(r["matches"][0]["street_match_method"],"street_separator_variant")

    def test_separator_variants_bounded(self):
        self.assertEqual(address_text.separator_variants("a b c d e f"),[])

if __name__=="__main__":
    unittest.main()
