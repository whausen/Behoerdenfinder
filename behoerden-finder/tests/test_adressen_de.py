import unittest
from behoerden_finder.adressen_de import BERLIN, normalize

class AddressTest(unittest.TestCase):
    def test_berlin(self):
        row=normalize({"adressid":"123","plz":"10117","str_name":"Unter den Linden","hnr":"7"},
                      (13.39,52.52),BERLIN,lambda x,y:(x,y))
        self.assertEqual(row[:6],("123","11000000","110000000000","10117","Berlin","Unter den Linden"))
    def test_missing_postcode(self):
        row=normalize({"adressid":"123","str_name":"Teststraße","hnr":"7"},
                      (13.39,52.52),BERLIN,lambda x,y:(x,y))
        self.assertIsNone(row[3])
    def test_invalid_point(self):
        with self.assertRaises(ValueError):
            normalize({"adressid":"123","str_name":"Teststraße","hnr":"7"},
                      (0,0),BERLIN,lambda x,y:(x,y))

    def test_incomplete_address_preserved(self):
        row=normalize({"adressid":"123","plz":"10117"},
                      (13.39,52.52),BERLIN,lambda x,y:(x,y))
        self.assertIsNone(row[5])
        self.assertIsNone(row[7])

    def test_missing_identifier_rejected(self):
        with self.assertRaises(ValueError):
            normalize({"plz":"10117"},(13.39,52.52),BERLIN,lambda x,y:(x,y))
