import gzip
import json
from pathlib import Path
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from behoerden_finder import finanzamt_adaptiv as run
from behoerden_finder import finanzamt_adaptiv_core as a
from behoerden_finder import finanzamt_inferenz_core as c

CFG={"radii_m":[50,100,250,500,1000],"max_radii_m":[250,500,1000],
     "k_values":[5,7,10],"support_values":[3,5],"score_values":[.95,.99,1.],
     "max_house_number_gap":20,"block_m":500,"max_validation_points":1000,
     "min_calibration_answered":3,"min_calibration_accuracy":.995,
     "min_city_answered":1,"min_city_accuracy":.98}
POL={"max_radius_m":500,"k":5,"min_support":3,"min_score":.95}


def pt(i,x,y=0,label="3215",district="D",nr=None,key=None,reference="3215"):
    return c.Point(str(i),float(x),float(y),"14511000","Straße "+str(key or i),
                   str(nr or int(i)*2+1),"09119",str(key or i),district,label,reference)


class Tests(unittest.TestCase):
    def predict(self,ps,q=None,boundary=1000,policy=POL):
        q=q or pt(0,0,label=None)
        return a.Query(q,a.Index(ps),CFG,boundary,{p.coord:{p.district} for p in ps}).predict(policy)

    def test_expansion(self):
        m7,m8=self.predict([pt(1,20),pt(2,70),pt(3,110)])
        self.assertEqual((m7["bufa"],m8["bufa"],m8["radius_m"]),("3215","3215",250))

    def test_no_radius_shopping(self):
        ps=[pt(1,10),pt(2,20,label="3216")]+[pt(i,100+i) for i in range(3,12)]
        m7,m8=self.predict(ps)
        self.assertIsNone(m8["bufa"])
        self.assertEqual(m7["radius_m"],50)
        self.assertEqual(m8["reason"],"nahbereich_widerspruch")

    def test_no_duplicate_house_or_site(self):
        q=pt(0,0,nr="17a",key="S",label=None)
        ps=[pt(1,5,nr="17b",key="S"),pt(2,6,nr="17c",key="S"),
            pt(3,10),pt(4,10),pt(5,20)]
        self.assertIsNone(self.predict(ps,q)[1]["bufa"])

    def test_reference_not_model_input(self):
        ps=[pt(i,i*10) for i in range(1,4)]
        self.assertEqual(self.predict(ps),self.predict([replace(p,reference="9999") for p in ps],pt(0,0,reference="9999")))

    def test_boundary_missing(self):
        m7,m8=self.predict([pt(i,i*10) for i in range(1,4)],boundary=None)
        self.assertEqual(m7["bufa"],"3215")
        self.assertEqual(m8["reason"],"stadtteilgrenze_unbekannt")

    def test_boundary_veto(self):
        ps=[pt(1,10),pt(2,20),pt(3,30),pt(4,15,district="E")]
        m7,m8=self.predict(ps,boundary=5)
        self.assertEqual(m7["bufa"],"3215")
        self.assertIsNone(m8["bufa"])
        self.assertEqual(m8["reason"],"grenznaehe_unsicher")

    def test_boundary_unanimous(self):
        m7,m8=self.predict([pt(i,i*10) for i in range(1,4)],boundary=5)
        self.assertEqual(m8["reason"],"grenznah_einstimmig")

    def test_street_no_extrapolation(self):
        q=pt(0,0,nr="11",key="S",label=None)
        ps=[pt(1,10,nr="9",key="S"),pt(2,20,nr="7",key="S"),pt(3,30,nr="12",key="S")]
        self.assertIsNone(a.Query(q,a.Index(ps),CFG,100).street(POL)["bufa"])
        ps.append(pt(4,35,nr="13",key="S"))
        self.assertEqual(a.Query(q,a.Index(ps),CFG,100).street(POL)["bufa"],"3215")

    def test_cohort_embargo(self):
        ps=[pt(i,(i%50)*110,(i//50)*150,key=i//3,nr="17a") for i in range(1,1000)]
        reserved=a.keyset(ps[:4]);prior=a.keyset(ps[4:8])
        for scenario in ("block","koord","strasse"):
            train,cal,test=a.cohort(ps,CFG,reserved,prior,scenario)
            self.assertTrue(train and cal and test)
            self.assertFalse(a.keyset(train)&a.keyset(cal+test))
            self.assertFalse(a.keyset(cal)&a.keyset(test))
            self.assertFalse(a.keyset(cal+test)&(reserved|prior))
            self.assertTrue(all(a.role(p,CFG)==1 for p in cal))
            self.assertTrue(all(a.role(p,CFG)==0 for p in test))
            if scenario=="strasse":
                self.assertFalse({p.street_group for p in train}&{p.street_group for p in test})

    def test_calibration_selection(self):
        ps=[POL,{**POL,"max_radius_m":250}]
        stats={"01":[Counter(n=10,correct=8,abstain=2),Counter(n=10,correct=9,abstain=1)],
               "02":[Counter(n=10,correct=8,abstain=2),Counter(n=10,correct=8,wrong=1,abstain=1)]}
        selected,grid=a.choose(stats,CFG,ps)
        self.assertEqual(selected["index"],0)
        self.assertFalse(grid[1]["passes"])
        self.assertIsNone(a.choose(stats,{**CFG,"min_calibration_answered":100},ps)[0])

    def test_archive_strict_count(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"a.gz"
            with gzip.open(f,"wt") as w:
                for ags,i in (("01",1),("01",2),("02",3)):
                    w.write(json.dumps({"ags":ags,"source_id":i})+"\n")
            reports={"01":{"input_records":2},"02":{"input_records":1}}
            self.assertEqual([x[0] for x in run.city_rows(f,["01","02"],reports)],["01","02"])
            with self.assertRaises(ValueError):list(run.city_rows(f,["01"],reports))

    def test_priority_aggregation(self):
        rows=[{"ags":"01","name":"A","vorschlag":"3215","flaeche_m2":10},
              {"ags":"01","name":"A","vorschlag":None,"flaeche_m2":5}]
        self.assertEqual(run.priorities(rows)[0]["flaeche_m2"],15)
        self.assertEqual(run.priorities(rows)[0]["hinweis_m2"],10)

    def test_spatial_context(self):
        try:import shapely
        except ImportError:self.skipTest("Shapely nicht verfügbar")
        if not hasattr(shapely,"points"):self.skipTest("Shapely 2 erforderlich")
        distances,sites=run.spatial_context([pt(1,5,5),pt(2,30,30)],
                                          {"D":shapely.box(0,0,10,10)})
        self.assertEqual(distances,{"1":5.0})
        self.assertEqual(sites[(30.,30.)],{"","D"})


if __name__=="__main__":unittest.main()
