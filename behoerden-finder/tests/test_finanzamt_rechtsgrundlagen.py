import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
import subprocess
from collections import defaultdict
from shapely.geometry import box
try:
    from behoerden_finder import finanzamt_rechtsgrundlagen as r
except ImportError:
    import finanzamt_rechtsgrundlagen as r

class Tests(unittest.TestCase):
    def setUp(self):
        self.ags="01053012";self.g=box(0,0,100,100)
        self.names={"2127":"Ratzeburg","2244":"Hamburg-Ost"}
        self.states={"2127":{"01"},"2244":{"02"}}
        self.gv={"ags":self.ags,"gv_isys_bufa":"2127","status":"direkte_gemfa_referenz_enthalten"}
        self.rep={"adress_sha256":"a","eindeutige_bufa":{"2244":9},"deckung_prozent":0.5,"koordinaten_konflikte":0,"stuetzpunkte":1800}
        self.rule={"mode":"territorial","bufa":"2127","office":"Ratzeburg","valid_from":None,
                   "gebiet_id":"offen","name":"Test","area_m2":10000,"expected_direct":["2127"],
                   "expected_plz":["2244"],"expected_gv":self.gv,"expected_address_sha":"a",
                   "expected_observed":{"2244":9},"expected_coverage":0.5,"source":"amt"}
        self.row={"gemfa_name":"Test","zuordnungsstatus":r.b.CONFLICT,
                  "direkte_refs":'[{"bufa":"2127"}]',"plz_refs":'[{"bufa":"2244"}]'}
        self.p=r.d.feature("offen",None,"Test","adressabgleich_offen","unresolved",self.ags,1,"src",self.g)[0]
        self.evidence={"status":"belegt"}
    def gate(self,**changes):
        args=dict(rule=self.rule,ags=self.ags,p=self.p,g=self.g,muni=self.g,row=self.row,gv=self.gv,rep=self.rep,
                  names=self.names,states=self.states,refs={},evidence=self.evidence,successor=None,reference_date="2026-11-30")
        args.update(changes)
        return r.gate(**args)
    def test_territory_address_conflict_explicit(self):
        self.assertEqual(self.gate(),"ergaenzung_kandidat")
        add,un,dec=r.plan({"rules":{self.ags:self.rule},"reference_date":"2026-11-30"},[(self.p,self.g)],{self.ags:self.g},
            {self.ags:self.row},{self.ags:self.gv},{self.ags:self.rep},self.names,self.states,{},{"amt":self.evidence},None)
        self.assertFalse(un);self.assertEqual(add[0][0]["case_competence_verified"],0)
        self.assertTrue(dec[self.ags]["adresswiderspruch"])
        self.assertEqual(dec[self.ags]["adressbericht"],self.rep)
    def test_failure_and_change_guards(self):
        self.assertEqual(self.gate(evidence={"status":"nachweis_offen"}),"quellennachweis_offen")
        self.assertEqual(self.gate(muni=box(0,0,200,100)),"keine_vollstaendig_offene_gemeinde")
        self.assertEqual(self.gate(rep={**self.rep,"eindeutige_bufa":{}}),"adresseevidenz_geaendert")
        self.assertEqual(self.gate(row={**self.row,"plz_refs":"[]"}),"fachliche_evidenz_geaendert")
        self.assertEqual(self.gate(rule={**self.rule,"valid_from":"2027-01-01"}),"noch_nicht_wirksam")
    def test_historical_no_active_predecessor(self):
        a="03154501";ev={"gv_isys_bufa":"2328","gv_isys_finanzamt":["Helmstedt"]}
        rep={**self.rep,"eindeutige_bufa":{},"deckung_prozent":0.0,"stuetzpunkte":0}
        rule={**self.rule,"mode":"office_successor","bufa":"2313","office":"Braunschweig-Helmstedt",
              "predecessor":"2328","predecessor_name":"Helmstedt","expected_direct":[],"expected_plz":[],
              "expected_gv":ev,"expected_observed":{},"expected_coverage":0.0}
        kw=dict(ags=a,rule=rule,gv=ev,rep=rep,row={**self.row,"direkte_refs":"[]","plz_refs":"[]"},
                names={"2313":"Braunschweig-Helmstedt","2328":"Helmstedt"},states={"2313":{"03"}})
        self.assertEqual(self.gate(**kw),"ergaenzung_kandidat")
        self.assertEqual(self.gate(**kw,refs={"2328":{"123"}}),"historischer_bufa_nicht_eindeutig")
    def test_historical_municipality_rejects_missing_successor(self):
        ev={"status":"ags_nicht_in_vergleich"}
        rep={**self.rep,"eindeutige_bufa":{},"deckung_prozent":0.0}
        rule={**self.rule,"mode":"municipal_successor","bufa":"2343","office":"Stade","successor_ags":"03359041",
              "expected_direct":[],"expected_plz":[],"expected_gv":ev,"expected_observed":{},"expected_coverage":0.0}
        kw=dict(ags="03359004",rule=rule,gv=ev,rep=rep,row={**self.row,"direkte_refs":"[]","plz_refs":"[]"},
                names={"2343":"Stade"},states={"2343":{"03"}})
        self.assertEqual(self.gate(**kw),"historischer_ags_nicht_eindeutig")
        self.assertEqual(self.gate(**kw,successor={"ags":"03359041","bufa":"2343"}),"ergaenzung_kandidat")
        self.assertEqual(self.gate(**kw,successor={"ags":"03359041","bufa":"9999"}),"gv_nachfolger_abweichend")
    def test_dissolve_no_regression(self):
        oldg=box(100,0,200,100)
        oldfa=[r.d.feature("bufa:2127","2127","Ratzeburg","candidate","municipality_assignment",None,2,"src",oldg)]
        add=[r.d.feature("new","2127","Ratzeburg","candidate",r.LEGAL,self.ags,1,"src",self.g)]
        new=r.dissolve(oldfa,add)
        self.assertEqual(new[0][0]["gemeinden"],3)
        self.assertAlmostEqual(new[0][1].area,20000)
        self.assertEqual(r.h.compare_reference(oldfa,new,[(self.p,self.g)],[])["verlustsumme_m2"],0)
        with self.assertRaises(ValueError):r.dissolve(oldfa,[r.d.feature("bad","2127","Ratzeburg","candidate",r.LEGAL,self.ags,1,"src",oldg)])
    def test_gv_zip_exact_and_tamper(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t); z=p/"gv100ad.zip"
            line=list(" "*220)
            line[0:10]="6020261130";line[10:18]="03359041";line[18:22]="0041";line[22:35]="Nordkehdingen"
            line[177:181]="2343"
            with zipfile.ZipFile(z,"w") as f:f.writestr("GV100AD_30112026.txt","".join(line)+"\n")
            (p/"SHA256SUMS").write_text(r.b.sha(z)+"  gv100ad.zip\n")
            self.assertEqual(r.successor_from_gv({"katalog":str(p/"schluesselkatalog.json")})["bufa"],"2343")
            z.write_bytes(b"corrupt")
            with self.assertRaises(ValueError):r.successor_from_gv({"katalog":str(p/"schluesselkatalog.json")})
    def test_evidence_visible_and_replay_hash(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);old=p/"archive";old.mkdir();new=p/"next";new.mkdir()
            source={"url":"https://example.test/a","format":"html","checks":["amtliche zuständigkeit"]}
            f=old/"nachweis-a.html";f.write_text("<p>Amtliche <b>Zuständigkeit</b></p>",encoding="utf-8")
            r.b.write_json(old/"rechtsquellen.json",{"a":{"status":"belegt","url":source["url"],"effective_url":source["url"],"retrieved_at":"date","sha256":r.b.sha(f)}})
            self.assertEqual(r.fetch("a",source,new,old)["status"],"belegt")
            f.write_text("<script>amtliche zuständigkeit</script>")
            self.assertEqual(r.fetch("a",source,new,old)["status"],"nachweis_offen")
            with self.assertRaises(ValueError):r.verify_text(source,f)
    def test_gpkg_roundtrip(self):
        # Reuse the production backend in DEV (absolute fixture path set locally).
        import os
        backend_path=os.environ.get("VG25_TEST_BACKEND", "/opt/behoerdenfinder-dev/source/scripts/verwaltungsgebiete/build_vg25_gemfa.py")
        if not Path(backend_path).is_file(): self.fail("VG25 geometry test backend fehlt")
        backend=r.b.geom_backend(Path(backend_path))
        with tempfile.TemporaryDirectory() as t:
            p=Path(t); dst=p/"out.gpkg"
            # Seed a real GPKG before using the existing export function.
            f=p/"seed.geojson";f.write_text('{"type":"FeatureCollection","features":[]}')
            subprocess.run(["ogr2ogr","-f","GPKG",str(dst),str(f),"-a_srs","EPSG:25832","-nln","seed"],check=True)
            feat=r.d.feature("added","2127","Ratzeburg","candidate",r.LEGAL,self.ags,1,"src",self.g)
            r.d.export(dst,p,"rechtsgrundlage_ergaenzte_gebiete",[feat],backend)
            read=r.h.read_features(dst,"rechtsgrundlage_ergaenzte_gebiete",backend)
            self.assertTrue(read[0][1].equals(self.g));self.assertEqual(read[0][0],feat[0])
    def test_complete_pipeline(self):
        # Extend the existing synthetic 1.1.3 pipeline; use live GDAL and
        # actual manifest/checksum verification, but no external downloads.
        from unittest.mock import patch
        from types import SimpleNamespace
        import test_finanzamt_harmonisierung as prior_test
        import sqlite3
        real_build=r.h.build
        real_write=r.b.write_json
        ran=[]
        def write(path,value):
            if Path(path).name=="gemfa-gv-isys-abgleich.json":
                value=copy.deepcopy(value)
                if "gemeinden" in value and len(value["gemeinden"])==1:
                    value["gemeinden"].append({"ags":"01004000","gv_isys_bufa":"2101","gv_isys_finanzamt":["Amt 1"]})
            return real_write(path,value)
        def advance(args):
            q=real_build(args)
            prev=Path(args.output)
            if prev.name!="v113":return q
            a="01004000"
            cfgdir=prev.parent
            om=r.b.read_json(prev/"manifest.json");src=om["sources"]
            backend=r.b.geom_backend(Path(args.vg25_release)/"build_vg25_gemfa.py")
            rows=r.h.read_features(prev/"Finanzamtsgebiete-DE.gpkg","ungeklaerte_gebiete",backend)
            p,g=next((x,y) for x,y in rows if x["ags"]==a)
            rep=r.b.read_json(prev/"detailpruefung.json")[a]
            ev=r.b.read_json(prev/"gv-isys-vergleich.json")[a]
            rule={"mode":"territorial","bufa":"2101","office":"Amt 1","valid_from":None,
                  "gebiet_id":p["gebiet_id"],"name":p["name"],"area_m2":g.area,"expected_direct":["2101"],
                  "expected_plz":["2102"],"expected_gv":ev,"expected_address_sha":rep.get("adress_sha256"),
                  "expected_observed":rep["eindeutige_bufa"],"expected_coverage":rep["deckung_prozent"],"source":"amt"}
            evidence_dir=cfgdir/"proof";evidence_dir.mkdir()
            source={"url":"https://example.test/a","format":"html","checks":["amtliche zuständigkeit"]}
            proof=evidence_dir/"nachweis-amt.html";proof.write_text("<p>Amtliche Zuständigkeit</p>")
            real_write(evidence_dir/"rechtsquellen.json",{"amt":{"status":"belegt","url":source["url"],
                       "effective_url":source["url"],"retrieved_at":"date","sha256":r.b.sha(proof)}})
            conf=cfgdir/"v114.json"
            hashes={n:h for h,n in (x.split(maxsplit=1) for x in (prev/"SHA256SUMS").read_text().splitlines())}
            real_write(conf,{"schema_version":1,"version":r.VERSION,"reference_date":"2026-11-30",
                     "previous_sha256":hashes,"gemfa_sha256":src["gemfa_sha256"],
                     "vg25_gemfa_sha256":src["vg25_gemfa_sha256"],"rules":{a:rule},"sources":{"amt":source}})
            final=cfgdir/"v114"
            report=r.build(SimpleNamespace(previous=prev,output=final,config=conf,evidence_dir=evidence_dir))
            self.assertEqual(report["rechtsgrundlagen_ergaenzungen"],1)
            self.assertAlmostEqual(report["rechtsgrundlagen_flaeche_m2"],g.area)
            self.assertEqual(report["vergleich_v113"]["verlustsumme_m2"],0)
            self.assertEqual(report["rechtsgrundlagen_adresspruefung"],1)
            self.assertFalse(report["freigabe"])
            with sqlite3.connect(final/"Finanzamtsgebiete-DE.gpkg") as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM rechtsgrundlagenabgleich").fetchone()[0],1)
            ran.append(True)
            return q
        with patch.object(r.b,"write_json",side_effect=write),patch.object(r.h,"build",side_effect=advance):
            prior_test.Tests("test_whole_pipeline").test_whole_pipeline()
        self.assertEqual(ran,[True])
if __name__=="__main__":unittest.main()
