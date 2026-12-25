from pathlib import Path
import tempfile
from argparse import Namespace
import json
import unittest

from behoerden_finder import finanzamt_mehrquellen as m
try:
    from osgeo import ogr
except ImportError:
    ogr = None


def box(x1,y1,x2,y2):
    return m.poly(ogr.CreateGeometryFromWkt(f"POLYGON (({x1} {y1},{x2} {y1},{x2} {y2},{x1} {y2},{x1} {y1}))"))


def point(x,y):
    p=ogr.Geometry(ogr.wkbPoint)
    p.AddPoint_2D(x,y)
    return p


class Checksums(unittest.TestCase):
    def test_nested_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"meta").mkdir()
            (root/"meta/a").write_text("a")
            (root/"SHA256SUMS").write_text(m.sha(root/"meta/a")+"  ./meta/a\n")
            self.assertEqual(len(m.checksums(root)),1)
            (root/"meta/a").write_text("b")
            with self.assertRaises(ValueError):m.checksums(root)

    def test_extra_file_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"SHA256SUMS").write_text("")
            (root/"extra").write_text("x")
            with self.assertRaises(ValueError):m.checksums(root)


def wfs_xml(matched, returned, member_ids=(), extra=""):
    features = "".join(f'<wfs:member><gz:fa_gebiete gml:id="{id_}"/></wfs:member>'
                       for id_ in member_ids)
    return (f'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            f'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:gz="urn:fixture" '
            f'numberMatched="{matched}" numberReturned="{returned}" {extra}>'
            f'{features}</wfs:FeatureCollection>')


def wfs_count_fixture(folder, matched="unknown", returned=2, ids=("4079","4081"),
                      before=2, after=2, extra=""):
    (folder/"hits-before.xml").write_text(wfs_xml(before,0))
    (folder/"hits-after.xml").write_text(wfs_xml(after,0))
    (folder/"finanzamtsgebiete.gml").write_text(wfs_xml(matched,returned,ids,extra))


class WFSCounts(unittest.TestCase):
    cfg = {"count":2,"wfs_layer":"gz:fa_gebiete"}

    def test_unknown_gml_with_confirmed_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            wfs_count_fixture(p)
            evidence=m.verify_wfs_counts(p,self.cfg)
            self.assertEqual(evidence["numberMatched_gml"],"unknown")
            self.assertEqual(evidence["hits_vorher"],2)
            self.assertEqual(evidence["hits_nachher"],2)
            self.assertEqual(evidence["gml_member"],2)
            self.assertEqual(evidence["gml_ids"],["4079","4081"])

    def test_numeric_gml(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            wfs_count_fixture(p,matched=2)
            self.assertEqual(m.verify_wfs_counts(p,self.cfg)["numberMatched_gml"],2)

    def test_unknown_or_wrong_hits_rejected(self):
        for kwargs in ({"before":"unknown"},{"after":"unknown"},{"before":1},{"after":3}):
            with self.subTest(kwargs=kwargs), tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);wfs_count_fixture(p,**kwargs)
                with self.assertRaises(ValueError):m.verify_wfs_counts(p,self.cfg)

    def test_incomplete_or_wrong_gml_rejected(self):
        for kwargs in ({"matched":3},{"matched":"invalid"},{"returned":1},
                       {"returned":"unknown"},{"ids":("4079",)},{"ids":("4079","4079")},
                       {"ids":("4079","")},{"extra":'next="https://example.invalid/page2"'}):
            with self.subTest(kwargs=kwargs), tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);wfs_count_fixture(p,**kwargs)
                with self.assertRaises(ValueError):m.verify_wfs_counts(p,self.cfg)

    def test_gpkg_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);wfs_count_fixture(p)
            evidence=m.verify_wfs_counts(p,self.cfg)
            valid=[({"gml_id":c,"fa_name":name},None) for c,name in m.NAMES.items()]
            self.assertTrue(m.verify_wfs_rows(valid,evidence)["gpkg_gml_ids_identisch"])
            wrong=[valid[0],({"gml_id":"foreign","fa_name":"Fremd"},None)]
            with self.assertRaises(ValueError):m.verify_wfs_rows(wrong,evidence)
            with self.assertRaises(ValueError):m.verify_wfs_rows(valid[:1],evidence)


@unittest.skipIf(ogr is None,"GDAL-Python fehlt")
class Geometry(unittest.TestCase):
    def test_exclude_competing_office(self):
        legal={"4079":box(0,0,10,10),"4081":box(10,0,20,10)}
        wfs={"4079":box(0,0,12,10),"4081":box(9,0,20,10),"other":box(2,0,3,10)}
        safe=m.exclusive_consensus(legal,wfs)
        self.assertAlmostEqual(m.area(safe["4079"]),80)
        self.assertAlmostEqual(m.area(safe["4081"]),80)

    def test_conflict_veto(self):
        original=box(0,0,10,10)
        safe={"4079":box(0,0,5,10),"4081":box(5,0,10,10)}
        cuts,rest,veto,err=m.split_open(original,safe,[("x",point(2,2),"4081")])
        self.assertEqual(set(cuts),{"4081"})
        self.assertAlmostEqual(m.area(rest),50)
        self.assertEqual(veto[0][2],["x"])
        self.assertAlmostEqual(err,0)

    def test_no_conflict(self):
        original=box(0,0,10,10)
        cuts,rest,veto,err=m.split_open(original,{"4079":box(0,0,5,10)},[("x",point(2,2),"4079")])
        self.assertEqual(set(cuts),{"4079"})
        self.assertAlmostEqual(m.area(rest),50)
        self.assertFalse(veto)

    def test_gap_and_overlap_block(self):
        original=box(0,0,10,10)
        for pieces in ([box(0,0,2,10)],[box(0,0,6,10),box(5,0,10,10)]):
            with self.assertRaises(ValueError):m.partition(original,pieces)

    def test_export_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"test.gpkg"
            ds=ogr.GetDriverByName("GPKG").CreateDataSource(str(p));ds=None
            m.export(p,"original",[({"id":"001","status":"basis","flaeche":100.0},box(0,0,10,10))],ogr.wkbMultiPolygon)
            before=m.layer_digests(p)
            m.export(p,"candidate",[({"id":"002","code":"4079","flaeche":50.0},box(0,0,5,10))],ogr.wkbMultiPolygon)
            m.export(p,"audit",[({"id":"003","code":"","status":"offen"},point(2,2))],ogr.wkbPoint)
            self.assertEqual(m.layer_digests(p)["original"],before["original"])


    def test_build_with_synthetic_archives(self):
        def seal(folder):
            (folder/"SHA256SUMS").write_text("".join(
                f"{m.sha(p)}  ./{p.relative_to(folder).as_posix()}\n"
                for p in sorted(folder.rglob("*")) if p.is_file() and p.name!="SHA256SUMS"))
            return m.checksums(folder)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            basis=root/"base";basis.mkdir()
            snap=root/"law";snap.mkdir();(snap/"law.txt").write_text("fixture")
            sh=seal(snap)
            path=basis/"Finanzamtsgebiete-DE.gpkg"
            ds=ogr.GetDriverByName("GPKG").CreateDataSource(str(path));ds=None
            attrs=lambda id_,ags,bufa: {"id":id_,"gebiet_id":id_,"ags":ags,"bufa_nr":bufa,"name":"fixture"}
            old=[(attrs("O",m.AGS,""),box(0,0,10,10)),(attrs("B","00000001","1234"),box(10,0,20,10))]
            m.export(path,"gebietskulisse",old,ogr.wkbMultiPolygon)
            m.export(path,"ungeklaerte_gebiete",old[:1],ogr.wkbMultiPolygon)
            before=m.layer_digests(path)
            legal=[({"id":c,"ags":m.AGS,"bufa":c},g) for c,g in zip(m.NAMES,[box(0,0,5,10),box(5,0,10,10)])]
            m.export(path,"rechtsmodell_kandidaten",legal,ogr.wkbMultiPolygon)
            m.export(path,"rechtsmodell_adressprueffaelle",[({"id":"a","ags":m.AGS,"status":"gemfa_offen","rechtskandidat_bufa":"4081","gemfa_bufa":""},point(8,3))],ogr.wkbPoint)
            m.write(basis/"rechtsmodell-basislayer.json",before)
            m.write(basis/"manifest.json",{"version":"1.2.0","automatic_assignment":False,"snapshot":str(snap),"snapshot_sha256":sh})
            m.write(basis/"qualitaetsbericht.json",{"version":"1.2.0","freigabe":False,"basislayer_unveraendert":True,"basis_offene_flaeche_m2":100.,"basis_flaechenabdeckung_prozent":50.})
            seal(basis)
            wfs=root/"wfs";wfs.mkdir();(wfs/"metadaten").mkdir()
            cfg={"version":m.VERSION,"automatic_assignment":False,"ags":m.AGS,"offices":m.NAMES,
                 "wfs_date":"2022-01-01","url":"https://example.invalid/wfs","count":2,
                 "metadata_id":"dataset","service_metadata_id":"service","wfs_layer":"gz:fa_gebiete"}
            cf=root/"config.json";m.write(cf,cfg)
            wfs_count_fixture(wfs,ids=tuple(m.NAMES))
            for id_ in ("dataset","service"):
                (wfs/"metadaten"/(id_+".xml")).write_text(f"<root><fileIdentifier><CharacterString>{id_}</CharacterString></fileIdentifier><otherConstraints>dl-zero-de/2.0</otherConstraints></root>")
            (wfs/"metadaten/wfs-capabilities.xml").write_text("<root><FeatureTypeList><FeatureType><Name>gz:fa_gebiete</Name></FeatureType></FeatureTypeList></root>")
            (wfs/"source-url.txt").write_text(cfg["url"])
            wgp=wfs/"Finanzamtsgebiete-MV.gpkg"
            ds=ogr.GetDriverByName("GPKG").CreateDataSource(str(wgp));ds=None
            m.export(wgp,"finanzamtsgebiete_mv",[
                ({"id":c,"gml_id":c,"fa_name":m.NAMES[c]},g) for (p,g),c in zip(legal,m.NAMES)],ogr.wkbMultiPolygon)
            seal(wfs)
            out=root/"out"
            m.build(Namespace(previous=basis,wfs=wfs,output=out,config=cf))
            q=m.read(out/"qualitaetsbericht.json")
            self.assertEqual(q["hypothetischer_gewinn_m2"],100.)
            self.assertEqual(q["tatsaechliche_neuzuordnung_m2"],0.)
            self.assertEqual(q["adressvergleich"]["gemfa_offen"],{"wfs_und_rechtsmodell_gleich":1})
            self.assertFalse(q["freigabe"])
            self.assertEqual(q["wfs_objektpruefung"]["numberMatched_gml"],"unknown")
            self.assertTrue(q["wfs_objektpruefung"]["gpkg_gml_ids_identisch"])
            self.assertEqual(m.layer_digests(out/path.name)["gebietskulisse"],before["gebietskulisse"])
            m.checksums(out)


if __name__=="__main__":
    unittest.main()
