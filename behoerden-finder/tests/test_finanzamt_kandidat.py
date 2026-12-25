import json
from pathlib import Path
import tempfile
import unittest
import shutil
import subprocess
import sys
import os
try:
    from behoerden_finder import finanzamt_kandidat as f
except ImportError:
    import finanzamt_kandidat as f

BPATH=Path(os.environ.get("VG25_BUILDER", str(Path(__file__).resolve().parents[2]/"scripts/verwaltungsgebiete/build_vg25_gemfa.py")))
b=f.geom_backend(BPATH) if BPATH.is_file() else None

@unittest.skipIf(b is None, "VG25-GemFA Builder fehlt; VG25_BUILDER setzen")
class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.p=Path(self.temp.name)
        self.release=self.p/"vg25-release"; self.release.mkdir()
        self.gemfa=self.p/"gemfa.xml"
        ids=["01001000","01002000","01003000","01004000","01005000","10042999"]
        self.ids=ids
        municipalities="".join(f'<Gemeinde GemeindeId="G{i}" AGS="{a}" Name="Test {i}" PLZ="{10000+i}"/>' for i,a in enumerate(ids))
        self.gemfa.write_text(f"""<GemfaExport xmlns="urn:test"><BundeslandListe><Bundesland><GemeindeListe>{municipalities}</GemeindeListe></Bundesland></BundeslandListe><FinanzamtListe>
        <Finanzamt FinanzbehoerdeId="F1" BuFaNr="2101" Name="Amt 1"><GemeindeListe><Gemeinde GemeindeRef="G0"/><Gemeinde GemeindeRef="G1"/><Gemeinde GemeindeRef="G2"/><Gemeinde GemeindeRef="G3"/></GemeindeListe></Finanzamt>
        <Finanzamt FinanzbehoerdeId="F2" BuFaNr="2102" Name="Amt 2"><GemeindeListe><Gemeinde GemeindeRef="G2"/></GemeindeListe></Finanzamt>
        </FinanzamtListe><AdressezustaendigkeitListe><Adressezustaendigkeit FinanzamtRef="F2" PLZ="10003" Strasse="Teststr."/></AdressezustaendigkeitListe></GemfaExport>""")
        f.write_json(self.p/"manifest.json",{"xml_sha256":f.sha(self.gemfa),"export_date":"20261216_0631"})
        features=[]
        for i,a in enumerate(ids+["07000999"]):
            x=400000+i*100
            props={"AGS":a,"ARS":a[:5]+"0000"+a[5:],"GEN":"Test "+str(i),"OBJID":"B"+a,"GF":9,"BSG":2 if i>=5 else 1,"LKZ":"SH"}
            features.append({"type":"Feature","properties":props,"geometry":{"type":"Polygon","coordinates":[[[x,5500000],[x+100,5500000],[x+100,5500100],[x,5500100],[x,5500000]]]}})
        j=self.p/"original.geojson"
        f.write_json(j,{"type":"FeatureCollection","features":features})
        src=self.p/"original.gpkg"
        subprocess.run(["ogr2ogr","-f","GPKG",str(src),str(j),"-a_srs","EPSG:25832","-nln","vg25_gem","-nlt","MULTIPOLYGON"],check=True)
        vg=b.keyed(b.gpkg_rows(src,b.MAIN,["AGS","ARS","GEN","OBJID","GF","BSG","LKZ"]),"AGS")
        b.create_output(self.release/"VG25-GemFA.gpkg",src,vg,{a:a for a in ids},{},{},"2025-12-31")
        shutil.copy2(BPATH,self.release/"build_vg25_gemfa.py")
        f.write_json(self.release/"manifest.json",{"version":"1.0.2","sources":{str(self.gemfa):f.sha(self.gemfa)},"source_urls":{}})
        f.write_json(self.release/"qualitaetsbericht.json",{"version":"1.0.2","ags_abdeckung_prozent":100,
                    "gemfa_ags":6,"vg25_ags":7,"gemfa_export":"20261216_0631","vg25_geometriestand":"2025-12-31","gv_isys_stand":"2026-11-30",
                    "neuer_kandidat":{"originalgebiet_mengenidentisch":True,"keine_neuen_luecken_oder_ueberlappungen_gegenueber_original":True,
                    "null_oder_ungueltige_geometrien":0,"fehlende_ags":[],"doppelte_ags":0},"topologie":{"positive_ueberlappungen":0}})
        f.write_json(self.release/"schluesseltransformationen.json",{})
        (self.release/"SHA256SUMS").write_text("".join(f"{f.sha(p)}  {p.name}\n" for p in sorted(self.release.iterdir())))
    def tearDown(self):
        self.temp.cleanup()
    def test_build(self):
        report=f.build(self.release,self.gemfa,self.p/"out")
        self.assertEqual(report["zuordnungsklassen"],{f.ASSIGNED:2,f.MULTIPLE:1,f.CONFLICT:1,f.MISSING:1,f.SPECIAL:1})
        self.assertEqual(report["layer_counts"],{"finanzamtsgebiete":1,"gemeindezuordnungen":6,"ungeklaerte_gebiete":3,"sondergebiete":1,"weitere_vg25_gebiete":1,"gebietskulisse":6})
        self.assertAlmostEqual(report["flaechenabdeckung_prozent"],100*2/7)
        with f.ro(self.p/"out/Finanzamtsgebiete-DE.gpkg") as c:
            self.assertEqual(c.execute("select bufa_nr,gemeinden from finanzamtsgebiete").fetchall(),[("2101",2)])
            self.assertEqual(c.execute("select count(*) from datenstand").fetchone()[0],3)
    def test_source_tamper(self):
        (self.release/"manifest.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"SHA256"): f.build(self.release,self.gemfa,self.p/"out")
        self.assertFalse((self.p/"out").exists())
    def test_gemfa_tamper(self):
        self.gemfa.write_text(self.gemfa.read_text()+" ")
        with self.assertRaisesRegex(ValueError,"passende Export"): f.build(self.release,self.gemfa,self.p/"out")
    def test_unknown_reference(self):
        self.gemfa.write_text(self.gemfa.read_text().replace('GemeindeRef="G0"','GemeindeRef="BAD"'))
        with self.assertRaisesRegex(ValueError,"Gemeindereferenz"): f.catalog(self.gemfa)
    def test_duplicate_bufa(self):
        self.gemfa.write_text(self.gemfa.read_text().replace('BuFaNr="2102"','BuFaNr="2101"'))
        vg={a:{"BSG":1} for a in self.ids}
        rows=f.classify(vg,f.catalog(self.gemfa))
        self.assertEqual(rows[self.ids[0]]["zuordnungsstatus"],"bufa_ungeklaert")
        self.assertIsNone(rows[self.ids[0]]["bufa_nr"])
    def test_exact_key_guard(self):
        with self.assertRaisesRegex(ValueError,"AGS-Mengen"): f.classify({},f.catalog(self.gemfa))
if __name__=="__main__": unittest.main()
