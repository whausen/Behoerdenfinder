import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
import sqlite3
import shutil
from shapely.geometry import box
try:
    from behoerden_finder import finanzamt_harmonisierung as a, finanzamt_amtlich as prior
except ImportError:
    import finanzamt_harmonisierung as a
    import finanzamt_amtlich as prior

class Tests(unittest.TestCase):
    def setUp(self):
        self.row={"ags":"09000001","zuordnungsstatus":a.b.MISSING,"direkte_refs":"[]","plz_refs":"[]"}
        self.names={"9101":"Amt A","9102":"Amt B"}
        self.states={"9101":{"09"},"9102":{"09"}}
        self.ev={"ags":self.row["ags"],"gv_isys_bufa":"9101","status":"nur_gv_isys_hinweis",
                 "gemfa_katalog_bufa_eindeutig":True,"gv_isys_finanzamt":["Amt A"]}
        self.rep={"eindeutige_bufa":{},"koordinaten_konflikte":0}
    def group(self,mode="single",different=False):
        rules={"groups":{},"legal_source":{"url":"https://example.test/"}}
        rec=[]
        for i in range(2):
            attrs={"dienststellenSchluesselLfdnr":str(i)}
            rec.append({"id":str(i),"source":"de.by","source_key":"999","name":"Amt"+str(i),
                "subgroup":"finanzaemter" if i==0 else "finanzaemter-aussenstellen",
                "attributes":attrs,"source_date":"2026-12-01","bufa":None,"status":"offen",
                "geometry":box(i if different else 0,0,100,100)})
        rules["groups"]["999"]={"mode":mode,"legal_entry":1,"bufa_names":{"9101":"Amt A"} if mode=="single" else self.names,
           "members":{r["id"]:{"name":r["name"],"subgroup":r["subgroup"],"lfdnr":r["attributes"]["dienststellenSchluesselLfdnr"],
                                "stand":r["source_date"]} for r in rec}}
        return rec,rules
    def test_exact_single_group(self):
        rec,rules=self.group();res=a.harmonize(rec,rules,self.names,self.states)
        self.assertEqual(res["999"]["status"],"eindeutige_dienststelle")
        self.assertEqual({r["bufa"] for r in rec},{"9101"})
    def test_changed_branch_geometry_keeps_open(self):
        rec,rules=self.group(different=True);res=a.harmonize(rec,rules,self.names,self.states)
        self.assertEqual(res["999"]["status"],"aussenstellen_geometrie_abweichend")
        self.assertTrue(all(r["bufa"] is None for r in rec))
    def test_changed_name_keeps_open(self):
        rec,rules=self.group();res=a.harmonize(rec,rules,{"9101":"Other"},self.states)
        self.assertEqual(res["999"]["status"],"gemfa_identitaet_oder_landesbezug_offen")
    def test_changed_snapshot_refused(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"r.json"
            a.b.write_json(p,{"schema_version":1,"version":a.VERSION,"gemfa_sha256":"a","wfs_by_sha256":"b","groups":{}})
            with self.assertRaisesRegex(ValueError,"Quellenstand"):a.review_config(p,"a","c")
    def test_multi_never_official(self):
        rec,rules=self.group("gv_only");a.harmonize(rec,rules,self.names,self.states)
        self.assertTrue(all(r["bufa"] is None for r in rec))
        parts,report=a.split_open(box(0,0,100,100),self.row,self.ev,self.rep,True,a.official_index(rec),self.names,self.states)
        self.assertEqual(set(parts),{("9101",a.STATISTICAL)})
        self.assertEqual(report["gv_gate"],"gv_wfs_organisationsbezirk_kandidat")
    def test_multi_other_unknown_retained(self):
        rec,rules=self.group("gv_only");a.harmonize(rec,rules,self.names,self.states)
        rec.append({"id":"other","bufa":None,"status":"unknown","geometry":box(50,0,100,100)})
        parts,_=a.split_open(box(0,0,100,100),self.row,self.ev,self.rep,True,a.official_index(rec),self.names,self.states)
        self.assertAlmostEqual(parts[("9101",a.STATISTICAL)].area,5000)
        self.assertAlmostEqual(parts[(None,"unresolved")].area,5000)
    def test_multi_not_for_urban_residual_or_conflict(self):
        rec,rules=self.group("gv_only");a.harmonize(rec,rules,self.names,self.states)
        for full,rep in [(False,self.rep),(True,{"eindeutige_bufa":{"9102":1}})]:
            parts,_=a.split_open(box(0,0,100,100),self.row,self.ev,rep,full,a.official_index(rec),self.names,self.states)
            self.assertEqual(set(parts),{(None,"unresolved")})
    def test_no_regression(self):
        old=[({"bufa_nr":"9101"},box(0,0,50,100))]
        new=[({"bufa_nr":"9101"},box(0,0,60,100))]
        oo=[({},box(50,0,100,100))];nn=[({},box(60,0,100,100))]
        self.assertEqual(a.compare_reference(old,new,oo,nn)["reduzierung_offene_flaeche_m2"],1000)
        with self.assertRaisesRegex(ValueError,"Regression"):a.compare_reference(old,[({"bufa_nr":"9102"},new[0][1])],oo,nn)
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
            prior.write_sums(gvcat.parent)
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
            report=prior.build(args)
            self.assertGreater(report["amtlich_ergaenzte_flaeche_m2"],0)
            self.assertEqual(report["gv_isys_kandidaten_flaeche_m2"],10000)
            self.assertGreater(report["flaechenabdeckung_prozent"],q["flaechenabdeckung_prozent"])
            self.assertTrue(report["basiszuordnungen_unveraendert_erhalten"])
            self.assertFalse(report["freigabe"])
            with sqlite3.connect(out/"Finanzamtsgebiete-DE.gpkg") as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
                self.assertEqual(db.execute("SELECT bufa_nr FROM gv_isys_kandidaten").fetchall(),[("2101",)])
                self.assertEqual(db.execute("SELECT bufa_nr FROM amtlich_ergaenzte_gebiete").fetchall(),[("2102",)])
            mapping=p/"review.json"
            a.b.write_json(mapping,{"schema_version":1,"version":a.VERSION,"gemfa_sha256":a.b.sha(case.gemfa),
                "wfs_by_sha256":a.b.sha(by/"features.gml"),"groups":{},"legal_source":{"url":"https://example.test/"}})
            args.reference_v112=out;args.harmonization=mapping;args.output=p/"v113"
            qnew=a.build(args)
            self.assertTrue(qnew["vergleich_v112"]["basis_bufa_flaechen_erhalten"])
            self.assertAlmostEqual(qnew["flaechenabdeckung_prozent"],report["flaechenabdeckung_prozent"])
            self.assertFalse(qnew["freigabe"])
            (by/"features.gml").write_text("bad");args.output=p/"blocked"
            with self.assertRaisesRegex(ValueError,"SHA256"):a.build(args)
            self.assertFalse(args.output.exists())
        finally:case.tearDown()

if __name__=="__main__":unittest.main()
