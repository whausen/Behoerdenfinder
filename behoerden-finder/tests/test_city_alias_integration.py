import unittest
from unittest.mock import Mock, patch
from behoerden_finder import address_search, address_suggest, address_text, city_alias, street_local, place_local

class CityIntegrationTest(unittest.TestCase):
    def test_comma_address(self):
        for text in ("Hasestraße 59, Osnabrück, Stadt","Osnabrück, Stadt, Hasestraße 59",
                     "Hasestraße 59, 49074 Osnabrück, Stadt"):
            self.assertTrue(any(x["ort"]=="Osnabrück, Stadt" and x["hausnummer"]=="59"
                for x in address_text.parse_candidates(text)))

    def test_street_qualified_city(self):
        self.assertIn(("Osnabrück, Stadt","Hasestraße",None),
                      street_local.parse_street_candidates("Hasestraße, Osnabrück, Stadt"))

    def test_resolver_sql_scoped_and_union(self):
        for sql,number in ((address_search.SQL,True),(street_local.SQL,False)):
            query=city_alias.address_sql(sql,number=number)
            self.assertIn("FROM behoerden.adressen_de_city_alias_current c",query)
            self.assertIn("a.bundesland=c.bundesland AND a.ags=c.ags",query)
            self.assertIn("c.source_ort=v.ort",query)
            self.assertIn("coalesce(c.lookup_ort,v.ort_effective) AS ort",query)
            self.assertIn("OR lower(btrim(c.lookup_ort))=lower(%(ort)s)",query)
            self.assertIn("ort_source_name",query)
            self.assertIn("adressen_de_he_street_ref",query)

    def test_suggest_house_uses_row_name(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[{"ort":"Osnabrück","hnr":"59","suffix":""}]
        with patch.object(city_alias,"available",return_value=True):
            result={}
            address_suggest.add_street_rows(c,result,[{"ort":"Osnabrück, Stadt","strasse":"Hasestraße"}],"59",6)
        self.assertEqual(list(result),["Hasestraße 59, Osnabrück"])
        self.assertIn("c.ags=a.ags",c.execute.call_args.args[0])

    def test_suggest_street_uses_row_names(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[{"ort":"Osnabrück"}]
        with patch.object(city_alias,"available",return_value=True):
            result={}
            address_suggest.add_street_rows(c,result,[{"ort":"Osnabrück, Stadt","strasse":"Hasestraße"}],None,6)
        self.assertEqual(list(result),["Hasestraße, Osnabrück"])

    def test_unmapped_name_preserved(self):
        c=Mock()
        c.execute.return_value.fetchall.return_value=[{"ort":"Burkersdorf, Mulde"}]
        with patch.object(city_alias,"available",return_value=True):
            self.assertEqual(address_suggest.city_street_names(c,"Burkersdorf, Mulde","Dorfstraße"),
                ["Burkersdorf, Mulde"])

    def test_postal_sql_scoped(self):
        sql=address_suggest.postal_city_sql()
        self.assertIn("c.ags=a.ags",sql)
        self.assertIn("coalesce(c.lookup_ort,a.ort,m.municipality)",sql)
        self.assertIn("source_ort",sql)
        self.assertIn("ST_Covers",sql)
        self.assertEqual(address_suggest.parse_postal("Hasestraße 59, 49074 Osnabrück, Stadt"),
                        ("49074","Hasestraße 59","Osnabrück, Stadt",False))

    def test_no_alias_without_verified_reference(self):
        c=Mock()
        c.execute.return_value.fetchone.return_value={"city_alias_ready":False}
        self.assertEqual(address_suggest.city_street_names(c,"Osnabrück, Stadt","Hasestraße"),["Osnabrück, Stadt"])

    def test_place_alias_is_not_guessed(self):
        c=Mock()
        with patch.object(city_alias,"available",return_value=True):
            c.execute.return_value.fetchone.return_value={"found":True}
            self.assertEqual(city_alias.qualified_place(c,"49074 Osnabrück, Stadt"),("Osnabrück, Stadt","49074"))
            c.execute.return_value.fetchone.return_value={"found":False}
            self.assertIsNone(city_alias.qualified_place(c,"Hasestraße, Osnabrück"))

    def test_missing_reference_keeps_old_sql(self):
        c=Mock()
        c.execute.return_value.fetchone.return_value={"city_alias_ready":False}
        c.execute.return_value.fetchall.return_value=[]
        address_search.search(c,"Mainz","Dorfstraße","1")
        self.assertEqual(c.execute.call_args.args[0],address_search.SQL)
