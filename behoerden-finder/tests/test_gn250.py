import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

SCRIPTS=Path(__file__).resolve().parents[2]/"scripts/adressen"
sys.path.insert(0,str(SCRIPTS))
from import_gn250 import CONFIG, archive_info, structural_ok
from import_addresses_osm import sha256


class GN250Tests(unittest.TestCase):
    def test_structural(self):
        q=dict(objects=2,unique_fid=2,unique_nnid=2,missing_nnid=0,invalid_geom=0)
        self.assertTrue(structural_ok(q,2))
        for key in ("unique_fid","unique_nnid","objects"):
            self.assertFalse(structural_ok(dict(q,**{key:1}),2))
        for key in ("missing_nnid","invalid_geom"):
            self.assertFalse(structural_ok(dict(q,**{key:1}),2))

    def test_archive_missing_members_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"bad.zip"
            with ZipFile(p,"w") as z:
                z.writestr("dokumentation/aktualitaet.txt","31.12.2024")
            cfg=json.loads(CONFIG.read_text())
            with self.assertRaisesRegex(ValueError,"SHA-256"):
                archive_info(p,"0"*64,cfg)
            with self.assertRaisesRegex(ValueError,"Incomplete"):
                archive_info(p,sha256(p),cfg)

    def test_native_shapefile_extract(self):
        # Actual GDAL reader, synthetic fixture, no PostGIS required.
        system="/usr/bin/python3"
        if subprocess.run([system,"-c","import osgeo"],capture_output=True).returncode:
            self.skipTest("System python GDAL bindings unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            subprocess.run([system,"-c",'''
from osgeo import ogr,osr
import sys
from pathlib import Path
folder=Path(sys.argv[1])
srs=osr.SpatialReference()
srs.ImportFromEPSG(25832)
for kind,geomtype in (("p",ogr.wkbPoint),("b",ogr.wkbPolygon)):
    ds=ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(folder/f"GN250_{kind}.shp"))
    layer=ds.CreateLayer(f"GN250_{kind}",srs,geomtype)
    values={"NNID":"DE_TEST_1","NAME":"Ebersheim","AGS":"07315000","ARS":"073150000000","OBA":"AX_Ortslage","GEMTEIL":"Ja","GEMEINDE":"Mainz","BUNDESLAND":"Rheinland-Pfalz","VIRTUELL":"Nein"}
    for k in values:
        layer.CreateField(ogr.FieldDefn(k,ogr.OFTString))
    f=ogr.Feature(layer.GetLayerDefn())
    for k,v in values.items():
        f.SetField(k,v)
    f.SetGeometry(ogr.CreateGeometryFromWkt("POINT (445584 5529218)" if kind=="p" else "POLYGON ((445583 5529217,445585 5529217,445585 5529219,445583 5529219,445583 5529217))"))
    assert layer.CreateFeature(f)==0
    f=None
    ds=None
''',tmp],check=True)
            zpath=base/"fixture.zip"
            with ZipFile(zpath,"w") as z:
                for p in base.glob("GN250_*"):
                    z.write(p,"gn250/"+p.name)
                for name in ("gn250.pdf","nutzungsbedingungen_gn250.pdf","datenquellen_gn250.pdf"):
                    z.writestr("dokumentation/"+name,"test")
                z.writestr("dokumentation/aktualitaet.txt","31.12.2024")
                for kind in ("p","b"):
                    if not (base/f"GN250_{kind}.cpg").exists():
                        z.writestr(f"gn250/GN250_{kind}.cpg","UTF-8")
            self.assertEqual(archive_info(zpath,sha256(zpath),json.loads(CONFIG.read_text()))["datenstand"],"2024-12-31")
            for kind,short in (("points","p"),("bbox","b")):
                out=base/(kind+".gz")
                meta=json.loads(subprocess.check_output([system,str(SCRIPTS/"gn250_extract.py"),str(zpath),f"gn250/GN250_{short}.shp",str(out),kind],text=True))
                self.assertEqual(meta["count"],1)
                self.assertEqual(meta["crs"],25832)
                with gzip.open(out,"rt") as f:
                    fid,attrs,wkb=json.loads(f.readline())
                self.assertEqual(attrs["AGS"],"07315000")
                self.assertTrue(wkb)
