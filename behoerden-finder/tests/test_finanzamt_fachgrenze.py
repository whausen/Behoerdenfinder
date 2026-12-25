from dataclasses import replace
import unittest

from behoerden_finder import finanzamt_fachgrenze_core as f
from behoerden_finder import finanzamt_fachgrenze as run
from behoerden_finder import finanzamt_adaptiv_core as a
from behoerden_finder import finanzamt_inferenz_core as c
from test_finanzamt_adaptiv import CFG, pt

POL={"max_radius_m":1000,"k":5,"min_support":3,"min_score":1.0}


def query(ps,q=None):
    q=q or pt(0,0,label=None)
    return a.Query(q,a.Index(ps),CFG,5,{p.coord:{p.district} for p in ps})


def empirical(q):
    m7,_=q.predict(POL)
    return f.empirical_guard(q.q,m7,q.near,1000,1.0)


class Tests(unittest.TestCase):
    def test_internal_boundary_recovery(self):
        q=query([pt(1,10),pt(2,20),pt(3,30),pt(4,15,district="E")])
        m7,m8=q.predict(POL)
        self.assertIsNone(m8["bufa"])
        self.assertEqual(empirical(q)["bufa"],m7["bufa"])

    def test_empirical_close_foreign_veto(self):
        q=query([pt(1,10),pt(2,20),pt(3,30),pt(4,51,label="3216")])
        self.assertEqual(q.predict(POL)[0]["bufa"],"3215")
        self.assertEqual(empirical(q)["reason"],"empirische_fachgrenze_unsicher")

    def test_empirical_distant_foreign(self):
        q=query([pt(1,10),pt(2,20),pt(3,30),pt(4,800,label="3216")])
        self.assertEqual(empirical(q)["bufa"],"3215")

    def test_unseen_foreign_distance_bound(self):
        q=query([pt(1,400),pt(2,451),pt(3,480)])
        m=empirical(q)
        self.assertIsNone(m["bufa"])
        self.assertEqual(m["grenzdistanz_untergrenze_m"],300)

    def test_no_override_conflict(self):
        q=query([pt(1,10),pt(2,20,label="3216"),pt(3,30)])
        self.assertEqual(empirical(q)["reason"],"nahbereich_widerspruch")

    def test_reference_not_model_input(self):
        ps=[pt(1,10),pt(2,20),pt(3,30),pt(4,800,label="3216")]
        self.assertEqual(empirical(query(ps)),empirical(query([replace(p,reference="9999") for p in ps],
                                                              pt(0,0,label=None,reference="9999"))))

    def test_fresh_block_embargo(self):
        ps=[pt(i,(i%61)*111,(i//61)*133,key=i//3,nr="17a") for i in range(1,2500)]
        reserved=a.keyset(ps[:6]);old=a.keyset(ps[6:60])
        train,test=f.fresh_cohort(ps,CFG,reserved,old,100)
        self.assertEqual(len(test),100)
        self.assertFalse(a.keyset(train)&a.keyset(test))
        self.assertFalse(a.keyset(test)&(reserved|old))
        self.assertFalse({c.group(p,"block",CFG["block_m"]) for p in train}&
                         {c.group(p,"block",CFG["block_m"]) for p in test})
        self.assertEqual((train,test),f.fresh_cohort(ps,CFG,reserved,old,100))

    def test_summary_separates_recovery_and_veto(self):
        rows=[{"M8_vorschlag":None,"models":{"M8":{"reason":"grenznaehe_unsicher"},
               "M10a":{"bufa":"3215","reason":"fachgebiet_intern"},"M10b":{"bufa":None,"reason":"unsicher"}},
               "M10a_befund":"referenz_konsistent","M10b_befund":"enthaltung"}]
        r=run.summary(rows)
        self.assertEqual(r["M10a"]["wiedergewonnen_grenznaehe"],1)
        self.assertEqual(r["M10b"]["enthaltungen"],1)

    def geometry(self):
        try:import shapely as s
        except ImportError:self.skipTest("Shapely 2 nicht verfügbar")
        if not hasattr(s,"union_all"):self.skipTest("Shapely 2 nicht verfügbar")
        return s

    def test_dissolve_internal_boundary(self):
        s=self.geometry()
        offices=run.dissolve({"D":s.box(-100,-100,5,100),"E":s.box(5,-100,100,100)},
                             {"D":"3215","E":"3215"})
        ps=[pt(1,10),pt(2,20),pt(3,30),pt(4,15,district="E")]
        q=query(ps);m7,_=q.predict(POL)
        r=f.legal_guard(q.q,m7,offices,run.site_membership(ps,offices),1.)
        self.assertEqual(r["bufa"],"3215")
        self.assertEqual(r["grenzdistanz_m"],100.)

    def test_legal_guard_foreign_support(self):
        s=self.geometry()
        ps=[pt(1,10),pt(2,20),pt(3,30)]
        q=query(ps);m7,_=q.predict(POL)
        offices={"3215":s.box(-100,-100,15,100),"3216":s.box(15,-100,100,100)}
        self.assertEqual(f.legal_guard(q.q,m7,offices,run.site_membership(ps,offices),1.)["reason"],
                         "fachgrenze_stuetzpunkte_unsicher")

    def test_legal_guard_crossing_enclave(self):
        s=self.geometry()
        ps=[pt(1,10),pt(2,20),pt(3,30)]
        q=query(ps);m7,_=q.predict(POL)
        hole=s.box(4,-2,6,2)
        offices={"3215":s.box(-100,-100,100,100).difference(hole),"3216":hole}
        self.assertEqual(f.legal_guard(q.q,m7,offices,run.site_membership(ps,offices),1.)["reason"],
                         "fachgrenze_stuetzpfad_unsicher")

    def test_legal_guard_overlapping_foreign_interior(self):
        s=self.geometry()
        ps=[pt(1,10),pt(2,20),pt(3,30)]
        q=query(ps);m7,_=q.predict(POL)
        offices={"3215":s.box(-100,-100,100,100),"3216":s.box(4,-2,6,2)}
        self.assertEqual(f.legal_guard(q.q,m7,offices,run.site_membership(ps,offices),1.)["reason"],
                         "fachgrenze_stuetzpfad_unsicher")

    def test_legal_guard_wrong_reference(self):
        s=self.geometry()
        ps=[pt(1,10),pt(2,20),pt(3,30)]
        q=query(ps);m7,_=q.predict(POL)
        offices={"3216":s.box(-100,-100,100,100)}
        self.assertEqual(f.legal_guard(q.q,m7,offices,run.site_membership(ps,offices),1.)["reason"],
                         "fachreferenz_widerspruch")

    def test_legal_guard_shared_boundary_target(self):
        s=self.geometry()
        ps=[pt(1,10),pt(2,20),pt(3,30)]
        q=query(ps);m7,_=q.predict(POL)
        offices={"3215":s.box(0,-100,100,100),"3216":s.box(-100,-100,0,100)}
        self.assertEqual(f.legal_guard(q.q,m7,offices,run.site_membership(ps,offices),1.)["reason"],
                         "fachreferenz_unbekannt_oder_mehrdeutig")


if __name__=="__main__":unittest.main()
