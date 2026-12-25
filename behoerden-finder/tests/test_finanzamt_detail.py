import os
from pathlib import Path
import tempfile
import unittest
import sqlite3
import subprocess
import sys
import json
from collections import defaultdict
from unittest.mock import patch
import shapely
from shapely.geometry import box
try:
    from behoerden_finder import finanzamt_detail as d
except ImportError:
    import finanzamt_detail as d

class Tests(unittest.TestCase):
    def setUp(self):
        self.b=box(0,0,100,100)
        self.points={(10.,10.):{"2101"},(10.,90.):{"2101"},(90.,10.):{"2102"},(90.,90.):{"2102"},(50.,50.):{None}}
    def test_cells_and_unknown(self):
        status,labels,rep=d.decide(self.points,None,{"2101","2102"},3,.5)
        self.assertEqual(status,"teilgebiete_abgeleitet")
        parts,quality=d.make_partition(self.b,labels)
        self.assertEqual(set(parts),{"2101","2102",None})
        self.assertGreater(parts[None].area,0)
        self.assertAlmostEqual(sum(g.area for g in parts.values()),self.b.area)
        self.assertAlmostEqual(quality["luecken_m2"],0)
    def test_inconsistent_coordinate(self):
        self.points[(50.,50.)]={"2101","2102"}
        _,labels,rep=d.decide(self.points,None,set(),3,.5)
        self.assertIsNone(labels[(50.,50.)]);self.assertEqual(rep["koordinaten_konflikte"],1)
    def test_low_coverage_blocks(self):
        status,_,_=d.decide(self.points,"2101",{"2101"},3,.9)
        self.assertEqual(status,d.RESTORED)
        status,_,_=d.decide(self.points,None,{"2101"},3,.9)
        self.assertEqual(status,"unzureichende_adressdeckung")
        status,_,_=d.decide(self.points,"2101",{"2101","2102"},3,.9)
        self.assertEqual(status,"unzureichende_adressdeckung")
        status,_,_=d.decide({xy:{"2102"} for xy in self.points},"2101",{"2101"},3,.5)
        self.assertEqual(status,"direkte_bufa_nicht_bestaetigt")
        status,_,_=d.decide(self.points,"2101",{"2101"},3,.5)
        self.assertEqual(status,"teilgebiete_abgeleitet")
    def test_unobserved_direct_office(self):
        points={xy:{"2101"} for xy in self.points}
        status,_,_=d.decide(points,None,{"2101","2102"},3,.5)
        self.assertEqual(status,"direkte_bufa_nicht_bestaetigt")
    def test_direct_unchanged(self):
        status,_,_=d.decide({(0.,0.):{"2101"},(0.,1.):{None}},"2101",{"2101"},3,.5)
        self.assertEqual(status,"basis_unveraendert")
    def test_missing_direct_report_not_suppressed(self):
        status,_,rep=d.decide(self.points,None,{"2101","2102","2103"},3,.5)
        self.assertEqual(status,"teilgebiete_abgeleitet")
        self.assertEqual(rep["fehlende_direkte_bufa"],["2103"])
    def test_reject_overlap(self):
        with self.assertRaisesRegex(ValueError,"Partition"):
            d.partition_check(self.b,{"a":self.b,"b":box(2,2,4,4)})
    def test_reject_gap(self):
        with self.assertRaisesRegex(ValueError,"Partition"):
            d.partition_check(self.b,{"a":box(0,0,50,100)})
    def test_targets(self):
        distinct={"00000001":{"zuordnungsstatus":d.base.ASSIGNED,"plz_katalog":'["12345"]'},
                  "00000002":{"zuordnungsstatus":d.base.ASSIGNED,"plz_katalog":"[]"},
                  "00000003":{"zuordnungsstatus":d.base.MISSING,"plz_katalog":"[]"},
                  "00000004":{"zuordnungsstatus":d.base.ASSIGNED,"plz_katalog":'["11111"]'}}
        out=d.targets(distinct,{"municipalities":[{"ags":"00000002"}]}, {},{"12345":{"F1"},"11111":set()})
        self.assertEqual(set(out),{"00000001","00000002","00000003"})
    def test_audit_alignment(self):
        rows={"06415000":{},"01001000":{}}
        vg={"06415000":{"AGS_ORIGINAL":"06435014","STATUS":"hanau_auskreisung"},
            "01001000":{"AGS_ORIGINAL":"01001000","STATUS":"unveraendert"}}
        extra={"01053105":{"GEN":"Sachsenwald"}}
        result,changes=d.audit_keys({"municipalities":[{"ags":"01053105"},{"ags":"06435014"},{"ags":"01001000"}]},rows,vg,extra)
        self.assertEqual([x["ags"] for x in result["municipalities"]],["06415000","01001000"])
        self.assertEqual([x["status"] for x in changes],["weiteres_vg25_gebiet","belegte_schluesselaenderung"])
        for unknown in ("01053106","06435015"):
            with self.assertRaisesRegex(ValueError,"ungeklärten AGS"):
                d.audit_keys({"municipalities":[{"ags":unknown}]},rows,vg,extra)
        with self.assertRaisesRegex(ValueError,"doppelt"):
            d.audit_keys({"municipalities":[{"ags":"06435014"},{"ags":"06415000"}]},rows,vg,extra)
    def test_gv_evidence_guards(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td); catalog=p/"catalog.json"; report=p/"report.json"
            d.base.write_json(catalog,{})
            data={"gemfa_sha256":"a","gv_isys_sha256":d.base.sha(catalog),"gv_isys_stand":"2026-11-30",
                  "gemeinden":[{"ags":"01001000","gv_isys_bufa":"2101","gv_isys_finanzamt":["A"]},
                               {"ags":"01002000","gv_isys_bufa":"9999"}]}
            d.base.write_json(report,data)
            def hashes():
                (p/"SHA256SUMS").write_text(f"{d.base.sha(report)}  {report.name}\n")
                (p/"SHA256SUMS-derived").write_text(f"{d.base.sha(catalog)}  {catalog.name}\n")
            hashes()
            rows={"01001000":{"direkte_refs":"[]"},"01002000":{"direkte_refs":'[{"bufa":"2101"}]'}}
            results,meta,_=d.gv_evidence(report,catalog,"a","2026-11-30",rows,{"2101":"A"})
            self.assertEqual(results["01001000"]["status"],"nur_gv_isys_hinweis")
            self.assertFalse(results["01001000"]["automatische_zuordnung"])
            self.assertEqual(results["01002000"]["status"],"gv_bufa_nicht_eindeutig_im_aktuellen_gemfa")
            with self.assertRaisesRegex(ValueError,"Quellenstand"):
                d.gv_evidence(report,catalog,"b","2026-11-30",rows,{"2101":"A"})
            report.write_text("{}")
            with self.assertRaisesRegex(ValueError,"SHA256"):
                d.gv_evidence(report,catalog,"a","2026-11-30",rows,{"2101":"A"})
    def test_export_and_readback(self):
        bpath=Path(os.environ.get("VG25_BUILDER",str(Path(__file__).resolve().parents[2]/"scripts/verwaltungsgebiete/build_vg25_gemfa.py")))
        self.assertTrue(bpath.is_file(),str(bpath))
        backend=d.base.geom_backend(bpath)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td); j=p/"one.geojson"; dst=p/"out.gpkg"
            j.write_text('{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"a":1},"geometry":{"type":"Polygon","coordinates":[[[0,0],[100,0],[100,100],[0,100],[0,0]]]}}]}')
            subprocess.run(["ogr2ogr","-f","GPKG",str(dst),str(j),"-a_srs","EPSG:25832","-nln","gebietskulisse"],check=True)
            a=d.feature("bufa:0101","0101","Amt","candidate","mixed",None,1,"gemfa",box(0,0,50,100))
            b=d.feature("teil:00000001:offen",None,"Stadt","offen","unknown","00000001",1,"gemfa",box(50,0,100,100))
            d.export(dst,p,"gebietskulisse",[a,b],backend)
            d.export(dst,p,"finanzamtsgebiete",[a],backend)
            d.export(dst,p,"ungeklaerte_gebiete",[b],backend)
            d.export(dst,p,"pruefbeduerftige_gemeindegebiete",[],backend)
            with sqlite3.connect(dst) as c:
                self.assertEqual(c.execute("select count(*) from pruefbeduerftige_gemeindegebiete").fetchone()[0],0)
                self.assertEqual(c.execute("select bufa_nr from finanzamtsgebiete").fetchall(),[("0101",)])
                self.assertEqual(c.execute("pragma integrity_check").fetchall(),[("ok",)])

    def test_complete_candidate(self):
        import test_finanzamt_kandidat as fixture
        from types import SimpleNamespace
        case=fixture.Tests("test_build")
        case.setUp()
        try:
            src=case.p/"base"
            d.base.build(case.release,case.gemfa,src)
            summary=case.p/"summary.json"
            d.base.write_json(summary,{"gemfa_sha256":d.base.sha(case.gemfa),"municipalities":[
                {"ags":case.ids[2],"address_points":5},{"ags":case.ids[0],"address_points":1},
                {"ags":"07000999","address_points":1}]})
            class Conn:
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def execute(self,sql):
                    if sql.startswith("SET TRANSACTION"):return None
                    assert sql.startswith("SELECT bundesland")
                    return self
                def fetchall(self):return [{"bundesland":"01","metadata":{"sha256":"synthetic"}}]
                def rollback(self):pass
            def points(conn,g,ags,root,names):
                x,y,_,_=g.bounds
                values=({(x+10,y+10):{"2101"},(x+10,y+90):{"2101"},
                         (x+90,y+10):{"2102"},(x+90,y+90):{"2102"},(x+50,y+50):{None}}
                        if ags==case.ids[2] else ({(x+10,y+10):{"2102"}} if ags==case.ids[0] else {}))
                return values,{"adressstatistik":{"innerhalb":len(values),"adresszuordnung_eindeutig":4 if ags==case.ids[2] else len(values)}}
            out=case.p/"detail"
            args=SimpleNamespace(base_release=src,vg25_release=case.release,gemfa=case.gemfa,
                                 audit_summary=summary,output=out,dsn=None,min_seeds=3,min_coverage=.5)
            report=d.build(args,lambda dsn:Conn(),lambda *_:None,points)
            self.assertEqual(report["mehrere_adressbasierte_bufa"],1)
            self.assertEqual(report["eindeutige_bufa"],2)
            self.assertEqual(report["ags_abdeckung_prozent"],100)
            self.assertGreater(report["layer_counts"]["teilgebiete"],2)
            with sqlite3.connect(out/"Finanzamtsgebiete-DE.gpkg") as c:
                self.assertEqual(c.execute("select distinct bufa_nr from finanzamtsgebiete order by bufa_nr").fetchall(),[("2101",),("2102",)])
                self.assertEqual(c.execute("select count(*) from detailpruefung").fetchone()[0],4)
                self.assertEqual(c.execute("select ags, bufa_nr from pruefbeduerftige_gemeindegebiete").fetchall(),[(case.ids[0],"2101")])
                self.assertEqual(c.execute("select status from detailpruefung where ags=?",(case.ids[0],)).fetchone()[0],d.RESTORED)
                self.assertEqual(c.execute("select count(*) from weitere_vg25_gebiete").fetchone()[0],1)
            self.assertEqual(report["basis_erhalten_adresskonflikt_gemeinden"],1)
            self.assertEqual(report["basis_erhalten_adresskonflikt_flaeche_m2"],10000)
            self.assertEqual(report["audit_ags_abweichungen"][0]["ags_original"],"07000999")
            with sqlite3.connect(out/"Finanzamtsgebiete-DE.gpkg") as c:
                self.assertEqual(c.execute("pragma integrity_check").fetchall(),[("ok",)])
            self.assertTrue((src/"Finanzamtsgebiete-DE.gpkg").exists())
            subprocess.run(["sha256sum","-c","SHA256SUMS"],cwd=out,check=True)
            # Build the exact earlier version with the manually corrected audit.
            # Replay must generate the same current geometry as a new calculation
            # and must never access the live address database.
            import importlib.util
            import shutil
            fixture_path=Path(__file__).resolve().parent/"finanzamt_detail_v110_fixture.py"
            if not fixture_path.is_file():
                fixture_path=Path(__file__).resolve().parent/"fixtures"/"finanzamt_detail_v110.py"
            self.assertEqual(d.base.sha(fixture_path),d.PREVIOUS_BUILDER_SHA)
            legacy_dir=case.p/"legacy-src"; legacy_dir.mkdir()
            legacy_file=legacy_dir/"finanzamt_detail.py"; shutil.copyfile(fixture_path,legacy_file)
            spec=importlib.util.spec_from_file_location(
                ((d.__package__+".") if d.__package__ else "")+"finanzamt_detail_legacy",legacy_file)
            legacy=importlib.util.module_from_spec(spec); spec.loader.exec_module(legacy)
            legacy.source_fingerprints=lambda: {**{k:v for k,v in d.source_fingerprints().items() if Path(k).name!="finanzamt_detail.py"},
                                                  str(legacy_file):d.PREVIOUS_BUILDER_SHA}
            oldsummary=case.p/"audit-old.json"
            original=d.base.read_json(summary)
            d.base.write_json(oldsummary,{**original,"municipalities":[r for r in original["municipalities"] if r["ags"]!="07000999"]})
            oldout=case.p/"old-detail"
            oldargs=SimpleNamespace(**{**vars(args),"audit_summary":oldsummary,"output":oldout})
            oldreport=legacy.build(oldargs,lambda dsn:Conn(),lambda *_:None,points)
            self.assertAlmostEqual(report["zugeordnet_epsg25832_m2"]-oldreport["zugeordnet_epsg25832_m2"],10000)
            replay_out=case.p/"replay"
            replay_args=SimpleNamespace(**{**vars(args),"output":replay_out,"previous_detail_release":oldout})
            def no_db(*args):
                raise AssertionError("Replay darf keine Datenbank/Adressabfrage auslösen")
            replay_report=d.build(replay_args,no_db,no_db,no_db)
            self.assertEqual(replay_report["basis_erhalten_adresskonflikt_gemeinden"],1)
            self.assertEqual(replay_report["offene_teilflaechen"],report["offene_teilflaechen"])
            self.assertEqual(replay_report["adressauswertung"],"archivierte_auswertung_1.1.0")
            self.assertAlmostEqual(replay_report["zugeordnet_epsg25832_m2"],report["zugeordnet_epsg25832_m2"])
            backend=d.base.geom_backend(case.release/"build_vg25_gemfa.py")
            for layer in ("gebietskulisse","finanzamtsgebiete","teilgebiete","ungeklaerte_gebiete","pruefbeduerftige_gemeindegebiete"):
                new=backend.keyed(backend.gpkg_rows(out/"Finanzamtsgebiete-DE.gpkg",layer,d.FIELDS),"gebiet_id")
                replayed=backend.keyed(backend.gpkg_rows(replay_out/"Finanzamtsgebiete-DE.gpkg",layer,d.FIELDS),"gebiet_id")
                self.assertEqual(set(new),set(replayed))
                for k,r in new.items():
                    self.assertTrue(shapely.from_wkb(backend.wkb(r["geometry_blob"])).equals(
                        shapely.from_wkb(backend.wkb(replayed[k]["geometry_blob"]))))
            replay_args.output=case.p/"blocked"
            (oldout/"detailpruefung.json").write_text("{}")
            with self.assertRaisesRegex(ValueError,"SHA256"):
                d.build(replay_args,no_db,no_db,no_db)
            self.assertFalse(replay_args.output.exists())
        finally:
            case.tearDown()

if __name__=="__main__":unittest.main()
