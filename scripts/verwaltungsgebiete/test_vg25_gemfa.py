import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess
import xml.etree.ElementTree as ET
import build_vg25_gemfa as b

def feat(ags, x1, x2, bsg=1, ars=None):
    return {"type":"Feature","properties":{"AGS":ags,"ARS":ars or ags[:5]+"0000"+ags[5:],"GEN":"Test","OBJID":"id"+ags,"GF":9,"BSG":bsg,"LKZ":"HE"},
            "geometry":{"type":"Polygon","coordinates":[[[x1,5500000],[x2,5500000],[x2,5500100],[x1,5500100],[x1,5500000]]]}}

def gpkg(folder,name,features):
    j=folder/(name+".geojson")
    j.write_text(json.dumps({"type":"FeatureCollection","features":features}))
    out=folder/(name+".gpkg")
    subprocess.run(["ogr2ogr","-f","GPKG",str(out),str(j),"-a_srs","EPSG:25832","-nln","vg25_gem","-nlt","MULTIPOLYGON"],check=True,capture_output=True)
    return out

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.p=Path(self.tmp.name)
        self.old=gpkg(self.p,"original",[feat("06435014",400000,400100),feat("06435015",400100,400200),feat("06435999",400200,400300,2)])
        self.vg=b.keyed(b.gpkg_rows(self.old,b.MAIN,["AGS","ARS","GEN","OBJID","GF","BSG","LKZ"]),"AGS")
        self.mapping={"06415000":"06435014","06435015":"06435015"}
        self.proof={"06415000":{"regel":"hanau_auskreisung"}}
        self.gv={"06415000":{"ars":"064150000000","name":"Hanau"}}
    def tearDown(self): self.tmp.cleanup()
    def build(self):
        out=self.p/"candidate.gpkg"
        b.create_output(out,self.old,self.vg,self.mapping,self.proof,self.gv,"2025-12-31")
        return out
    def test_build_and_validate(self):
        out=self.build()
        r=b.validate(out,self.vg,self.mapping,validate_attributes=True,gv=self.gv,proof=self.proof,vg_date="2025-12-31")
        self.assertEqual(r["geometrien_einzeln_identisch"],3)
        self.assertEqual(r["weitere_gebiete"],1)
        self.assertEqual(r["gemeinden"],2)
        self.assertTrue(r["originalgebiet_mengenidentisch"])
    def test_overlap_audit(self):
        self.assertEqual(b.geometry_audit(self.vg)["positive_ueberlappungen"],0)
        overlap=gpkg(self.p,"overlap",[feat("06435014",400000,400100),feat("06435015",400099,400200)])
        vg=b.keyed(b.gpkg_rows(overlap,b.MAIN,["AGS","BSG"]),"AGS")
        self.assertEqual(b.geometry_audit(vg)["regulaere_ueberlappungen_ueber_1m2"],1)
    def test_bad_geometry_cannot_pass(self):
        out=self.build()
        altered=gpkg(self.p,"altered",[feat("06435014",400000,400099),feat("06435015",400100,400200),feat("06435999",400200,400300,2)])
        vg=b.keyed(b.gpkg_rows(altered,b.MAIN,["AGS"]),"AGS")
        with self.assertRaisesRegex(ValueError,"Geometrieabweichung"): b.validate(out,vg,self.mapping)
    def test_unknown_key_fails(self):
        with self.assertRaisesRegex(ValueError,"Unbelegte GemFA-AGS"): b.plan(self.vg,{"11111111":{}},{},{},None,None,"2025-12-31","2026-11-30")
    def test_duplicate_key_fails(self):
        with self.assertRaises(ValueError): b.keyed([{"AGS":"01"},{"AGS":"01"}],"AGS")

    def test_gemfa_references_excluded(self):
        f = self.p / "gemfa-references.xml"
        f.write_text(
            '<GemfaExport xmlns="urn:test">'
            '<BundeslandListe>'
            '<Bundesland Name="Testland">'
            '<GemeindeListe>'
            '<Gemeinde GemeindeId="G1" AGS="01001000"/>'
            '</GemeindeListe>'
            '</Bundesland>'
            '</BundeslandListe>'
            '<AdressezustaendigkeitListe>'
            '<Adressezustaendigkeit FinanzamtRef="FA1">'
            '<GemeindeListe>'
            '<Gemeinde GemeindeRef="G1"/>'
            '</GemeindeListe>'
            '</Adressezustaendigkeit>'
            '</AdressezustaendigkeitListe>'
            '</GemfaExport>'
        )
        self.assertEqual(
            set(b.gemfa_keys(f)),
            {"01001000"}
        )

    def test_gemfa_namespace(self):
        f=self.p/"gemfa.xml"
        f.write_text('<Root xmlns="urn:test"><BundeslandListe><Bundesland><GemeindeListe><Gemeinde AGS="01001000"/></GemeindeListe></Bundesland></BundeslandListe></Root>')
        self.assertEqual(set(b.gemfa_keys(f)),{"01001000"})
    def test_preserve_exact_keys(self):
        m,ev=b.plan(self.vg,{"06435014":{},"06435015":{}},{},{},None,None,"2025-12-31","2026-11-30")
        self.assertEqual(m,{"06435014":"06435014","06435015":"06435015"})
        self.assertEqual(ev,{})
    def test_hanau_evidence_and_date_guard(self):
        src=self.vg["06435014"]
        events={"events":[{"rows":[{"ags_before":"06435014","ags_after":"06415000","level":"Gemeinde","change_type":"schluesselaenderung","valid_from_legal":"2026-01-01","valid_from_statistical":"2026-01-01","ars_before":src["ARS"],"ars_after":"064150000000"}]}]}
        row={"GMDE_NR":"415000","GMDE_BZ":"Hanau","KREIS_NR":"415","REGBEZ_NR":"4","ERZEUGT_AM":"17.06.2026","geometry_blob":src["geometry_blob"]}
        with patch.object(b,"gpkg_rows",return_value=[row]):
            proof=b.hanau_evidence(src,self.gv,events,None,"2025-12-31","2026-11-30")
            self.assertAlmostEqual(proof["ueberdeckung_vg25_prozent"],100)
            with self.assertRaisesRegex(ValueError,"Datum"):
                b.hanau_evidence(src,self.gv,events,None,"2026-01-02","2026-11-30")
    def test_saar_evidence_and_ambiguity_guard(self):
        old,new=b.SL
        vg={old:{"BSG":2,"ARS":"109420115115","LKZ":"SL","GEN":"Deutsch-Luxemburgisches Hoheitsgebiet [Perl]"}}
        gemfa={new:{"Name":"Deutsch-luxemburgisches Hoheitsgebiet"}}
        gv={new:{"ars":"100429999999","type":"66","bufa":""}}
        pdf=self.p/"annex.pdf";pdf.write_bytes(b"fixture")
        text="Der saarländische Bereich wird in statistischen Verzeichnissen unter 10 0 42 999 geführt. 109420115115 10942115 100420115115 Deutsch-Luxemburgisches Hoheitsgebiet [Perl]"
        with patch.object(b.subprocess,"check_output",return_value=text):
            m,ev=b.plan(vg,gemfa,gv,{},None,pdf,"2025-12-31","2026-11-30")
            self.assertEqual(m,{new:old})
            self.assertTrue(ev[new]["keine_finanzamtsableitung"])
            vg["10942000"]=vg[old]
            with self.assertRaisesRegex(ValueError,"Weitere"):
                b.plan(vg,gemfa,gv,{},None,pdf,"2025-12-31","2026-11-30")
        with patch.object(b.subprocess,"check_output",return_value="kein Nachweis"):
            with self.assertRaisesRegex(ValueError,"nicht nachgewiesen"):
                b.annex_evidence(pdf)
    def test_rekey_with_current_source(self):
        v={"06415000":{},"10042999":{}}
        m,ev=b.plan(v,v,{},{},None,None,"2026-12-31","2026-12-31")
        self.assertEqual(m,{"06415000":"06415000","10042999":"10042999"})
        self.assertEqual(ev,{})
if __name__=="__main__": unittest.main()
