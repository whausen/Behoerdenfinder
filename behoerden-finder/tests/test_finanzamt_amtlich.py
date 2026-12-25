import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
import sqlite3
import shutil
import os
from shapely.geometry import box
try:
    from behoerden_finder import finanzamt_amtlich as a
except ImportError:
    import finanzamt_amtlich as a

class Tests(unittest.TestCase):
    def setUp(self):
        self.row={"ags":"09000001","zuordnungsstatus":a.b.MISSING,"direkte_refs":"[]","plz_refs":"[]"}
        self.names={"9101":"Amt A","9102":"Amt B"}
        self.states={"9101":{"09"},"9102":{"09"}}
        self.ev={"ags":self.row["ags"],"gv_isys_bufa":"9101","status":"nur_gv_isys_hinweis",
                 "gemfa_katalog_bufa_eindeutig":True,"gv_isys_finanzamt":["Amt A"]}
        self.rep={"eindeutige_bufa":{},"koordinaten_konflikte":0}
    def test_exact_identity(self):
        c={"mapping":"by","ags_prefix":"09"}
        self.assertEqual(a.identity({"behoerdenUntergruppe":"finanzaemter","bezeichnung":"Finanzamt Amt A","dienststellenSchluessel":"9102"},c,self.names,self.states)[0],"9101")
        self.assertIsNone(a.identity({"behoerdenUntergruppe":"finanzaemter-aussenstellen","bezeichnung":"Finanzamt Amt A Außenstelle X"},c,self.names,self.states)[0])
        self.assertEqual(a.identity({"behoerdenUntergruppe":"landesfinanzschule","bezeichnung":"Amt A"},c,self.names,self.states)[1],"nicht_allgemeines_finanzamt")
        c["mapping"]="hh"
        self.assertIsNone(a.identity({"finanzamt_nr":"9101","finanzamt_name":"Amt B"},c,self.names,self.states)[0])
    def test_gv_gates(self):
        self.assertEqual(a.gv_gate(self.row,self.ev,self.rep,self.names,self.states)[0],"9101")
        for ev in ({**self.ev,"ags":"09000002"},{**self.ev,"gv_isys_finanzamt":["Alt"]},{**self.ev,"gemfa_katalog_bufa_eindeutig":False}):
            self.assertIsNone(a.gv_gate(self.row,ev,self.rep,self.names,self.states)[0])
        self.assertIsNone(a.gv_gate(self.row,self.ev,{"eindeutige_bufa":{"9102":1}},self.names,self.states)[0])
        self.assertIsNone(a.gv_gate({**self.row,"plz_refs":'[{"bufa":"9102"}]'},self.ev,self.rep,self.names,self.states)[0])
    def test_overlap_and_unknown(self):
        features=[{"bufa":"9101","status":"matched","geometry":box(0,0,60,100)},
                  {"bufa":"9102","status":"matched","geometry":box(40,0,80,100)},
                  {"bufa":None,"status":"unknown","geometry":box(70,0,90,100)}]
        parts,rep=a.split_open(box(0,0,100,100),self.row,{},self.rep,True,a.official_index(features),self.names,self.states)
        self.assertAlmostEqual(parts[("9101",a.OFFICIAL)].area,4000)
        self.assertAlmostEqual(parts[("9102",a.OFFICIAL)].area,1000)
        self.assertAlmostEqual(parts[(None,"unresolved")].area,5000)
    def test_gv_never_urban_residual(self):
        parts,_=a.split_open(box(0,0,100,100),self.row,self.ev,self.rep,False,None,self.names,self.states)
        self.assertEqual(set(parts),{(None,"unresolved")})
    def test_gv_conflicting_official(self):
        features=[{"bufa":"9102","status":"matched","geometry":box(0,0,50,100)}]
        parts,_=a.split_open(box(0,0,100,100),self.row,self.ev,self.rep,True,a.official_index(features),self.names,self.states)
        self.assertEqual(set(parts),{(None,"unresolved")})
    def test_official_confirmed(self):
        features=[{"bufa":"9101","status":"matched","geometry":box(0,0,50,100)}]
        parts,_=a.split_open(box(0,0,100,100),self.row,self.ev,self.rep,True,a.official_index(features),self.names,self.states)
        self.assertAlmostEqual(parts[("9101",a.OFFICIAL)].area,5000)
        self.assertAlmostEqual(parts[("9101",a.STATISTICAL)].area,5000)
    def test_whole_pipeline(self):
        import test_finanzamt_kandidat as fixture
        if fixture.b is None:self.fail("VG25-Builder fehlt; VG25_BUILDER setzen")
        case=fixture.Tests("test_build");case.setUp()
        try:
            p=case.p
            base=p/"base";a.b.build(case.release,case.gemfa,base)
            summary=p/"audit.json";a.b.write_json(summary,{"gemfa_sha256":a.b.sha(case.gemfa),"municipalities":[{"ags":case.ids[2],"address_points":5}]})
            gvcat=p/"gv"/"schluesselkatalog.json";gvcat.parent.mkdir()
            a.b.write_json(gvcat,{})
            gvrep=p/"gv"/"gemfa-gv-isys-abgleich.json"
            a.b.write_json(gvrep,{"gemfa_sha256":a.b.sha(case.gemfa),"gv_isys_sha256":a.b.sha(gvcat),
               "gv_isys_stand":"2026-11-30","gemeinden":[{"ags":case.ids[4],"gv_isys_bufa":"2101","gv_isys_finanzamt":["Amt 1"]}]})
            a.write_sums(gvcat.parent)
            class Conn:
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def execute(self,sql):
                    if sql.startswith("SET TRANSACTION"):return None
                    assert sql.startswith("SELECT bundesland");return self
                def fetchall(self):return [{"bundesland":"01","metadata":{"sha256":"synthetic"}}]
                def rollback(self):pass
            def points(conn,g,ags,root,names):
                x,y,_,_=g.bounds
                values=({(x+10,y+10):{"2101"},(x+10,y+90):{"2101"},
                         (x+90,y+10):{"2102"},(x+90,y+90):{"2102"},(x+50,y+50):{None}}
                        if ags==case.ids[2] else {})
                return values,{"adressstatistik":{"innerhalb":len(values),"adresszuordnung_eindeutig":4 if values else 0}}
            old=p/"detail"
            args=SimpleNamespace(base_release=base,vg25_release=case.release,gemfa=case.gemfa,
                                 audit_summary=summary,output=old,dsn=None,min_seeds=3,min_coverage=.5,
                                 gv_isys_report=gvrep,gv_isys_catalog=gvcat)
            q=a.d.build(args,lambda dsn:Conn(),lambda *_:None,points)
            config_path=Path(os.environ.get("FA112_CONFIG",Path(__file__).with_name("finanzamt_amtlich.json")))
            if not config_path.is_file():
                config_path=Path(__file__).resolve().parents[2]/"config/gemfa/finanzamt_amtlich.json"
            cfg=a.b.read_json(config_path);cfg["sources"]["de.by"]["ags_prefix"]="01"
            conf=p/"config.json";a.b.write_json(conf,cfg)
            def snap(state,c,coords,attributes):
                folder=p/state;folder.mkdir()
                ns=c["namespace"];tag=c["typename"].split(":")[-1]
                xmin,ymin,xmax,ymax=coords
                pos=f"{xmin} {ymin} {xmax} {ymin} {xmax} {ymax} {xmin} {ymax} {xmin} {ymin}"
                fields="".join(f"<f:{k}>{v}</f:{k}>" for k,v in attributes.items())
                root=f'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:f="{ns}" numberMatched="1" numberReturned="1">'
                content=f'<wfs:member><f:{tag} gml:id="obj1">{fields}<f:geometry><gml:Polygon srsName="EPSG:25832"><gml:exterior><gml:LinearRing><gml:posList>{pos}</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></f:geometry></f:{tag}></wfs:member>'
                (folder/"features.gml").write_text(root+content+"</wfs:FeatureCollection>")
                for file in ("hits-before.xml","hits-after.xml"):(folder/file).write_text(root+"</wfs:FeatureCollection>")
                (folder/"capabilities.xml").write_text("<caps/>");(folder/"schema.xsd").write_text("<schema/>")
                _,h=a.raw_members(folder/"features.gml",c)
                a.b.write_json(folder/"manifest.json",{"state":state,"source":c,"features":1,"response_metadata":h})
                a.write_sums(folder);return folder
            by=snap("de.by",cfg["sources"]["de.by"],(400300,5500000,400350,5500100),
                    {"bezeichnung":"Finanzamt Amt 2","behoerdenUntergruppe":"finanzaemter","dienststellenSchluessel":"991"})
            # 2102 is a PLZ candidate for the entire unresolved G3 but conflicts
            # with direct reference 2101; the official gate correctly blocks.
            # Use a source area instead within the partial city G2.
            shutil.rmtree(by)
            by=snap("de.by",cfg["sources"]["de.by"],(400245,5500040,400255,5500060),
                    {"bezeichnung":"Finanzamt Amt 2","behoerdenUntergruppe":"finanzaemter","dienststellenSchluessel":"991"})
            hh=snap("de.hh",cfg["sources"]["de.hh"],(500000,5500000,500010,5500010),
                    {"finanzamt_nr":"9999","finanzamt_name":"Nicht gemappt"})
            out=p/"final"
            args=SimpleNamespace(config=conf,previous=old,vg25_release=case.release,gemfa=case.gemfa,
                                 output=out,by_snapshot=by,hh_snapshot=hh)
            report=a.build(args)
            self.assertGreater(report["amtlich_ergaenzte_flaeche_m2"],0)
            self.assertEqual(report["gv_isys_kandidaten_flaeche_m2"],10000)
            self.assertGreater(report["flaechenabdeckung_prozent"],q["flaechenabdeckung_prozent"])
            self.assertTrue(report["basiszuordnungen_unveraendert_erhalten"])
            self.assertFalse(report["freigabe"])
            with sqlite3.connect(out/"Finanzamtsgebiete-DE.gpkg") as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
                self.assertEqual(db.execute("SELECT bufa_nr FROM gv_isys_kandidaten").fetchall(),[("2101",)])
                self.assertEqual(db.execute("SELECT bufa_nr FROM amtlich_ergaenzte_gebiete").fetchall(),[("2102",)])
            # Tampering must prevent creating a candidate.
            (by/"features.gml").write_text("bad");args.output=p/"blocked"
            with self.assertRaisesRegex(ValueError,"SHA256"):a.build(args)
            self.assertFalse(args.output.exists())
        finally:case.tearDown()

if __name__=="__main__":unittest.main()
