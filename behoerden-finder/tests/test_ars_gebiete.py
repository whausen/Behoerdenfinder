import unittest
from behoerden_finder.ars_gebiete import ergaenze, LAYERS

ARS = "110000000000"
GEOM = {"type":"Polygon","coordinates":[[[13,52],[14,52],[14,53],[13,53],[13,52]]]}
class FakePvog:
    def zustaendig(self,*args):
        return {"ars": ARS, "stellen":[{"rolle":"Zuständige Stelle","organisation_id":"oe1"}]}
    def zustaendigkeits_ars(self,*args):
        return [ARS]

def result():
    return {"leistung":{"leistungsschluessel":"99000000000000"},
            "kategorie":{"id":"stadtverwaltung"},"standort":{"lat":52.5,"lon":13.5},
            "hinweise":[],"zustaendigkeit":{"fallback_used":True,"matches":[{"authority_name":"Nachbargemeinde","geometry":{"type":"Point","coordinates":[14,53]}}]}}

class ArsTests(unittest.TestCase):
    def test_explicit_ars_replaces_nearby_candidate(self):
        d=result()
        ergaenze(d,FakePvog(),gebiete=lambda *a:[{"authority_name":"Berlin","source_id":"vg25_gem","properties":{"ars":ARS},"geometry":GEOM}])
        z=d["zustaendigkeit"]
        self.assertEqual(z["matches"][0]["match_type"],"pvog_ars_boundary")
        self.assertFalse(z["matches"][0]["case_competence_verified"])
        self.assertEqual(z["standortkandidaten"][0]["authority_name"],"Nachbargemeinde")
    def test_query_ars_not_used_as_evidence(self):
        d=result()
        pv=FakePvog()
        pv.zustaendigkeits_ars=lambda *a:[]
        ergaenze(d,pv,gebiete=lambda *a:self.fail("No explicit ARS"))
        self.assertEqual(d["zustaendigkeit"]["matches"],[])
    def test_existing_polygon_preserved(self):
        d=result()
        d["zustaendigkeit"]["matches"]=[{"geometry":GEOM,"territorial_match_verified":True}]
        ergaenze(d,FakePvog(),gebiete=lambda *a:self.fail("Do not replace existing polygon"))
        self.assertEqual(d["zustaendigkeit"]["matches"][0]["geometry"],GEOM)

    def test_explicit_verwaltungsgemeinschaft_ars(self):
        self.assertIn("vg25_vwg", LAYERS)
        d = result()
        pv = FakePvog()
        vwg_ars = "073395006000"
        pv.zustaendigkeits_ars = lambda *a: [vwg_ars]
        def gebiete(keys, *args):
            self.assertEqual(keys, [vwg_ars])
            return [
                {"authority_name": "Nieder-Olm", "source_id": "vg25_gem",
                 "properties": {"ars": "073395006042"}, "geometry": GEOM},
                {"authority_name": "Nieder-Olm", "source_id": "vg25_vwg",
                 "properties": {"ars": vwg_ars}, "geometry": GEOM},
            ]
        ergaenze(d, pv, gebiete=gebiete)
        matches = d["zustaendigkeit"]["matches"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["source_id"], "vg25_vwg")
        self.assertEqual(matches[0]["zustaendigkeits_ars"], vwg_ars)
        self.assertFalse(matches[0]["case_competence_verified"])
