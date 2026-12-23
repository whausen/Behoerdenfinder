import csv
import gzip
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts/adressen"
sys.path.insert(0, str(SCRIPTS))
from import_dlm250 import archive_meta, csv_rows, sha256


class DLMImportTests(unittest.TestCase):
    def test_hash_and_missing_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"bad.zip"
            with ZipFile(p,"w") as z:
                z.writestr("dokumentation/aktualitaet.txt","2025-12")
            with self.assertRaisesRegex(ValueError,"SHA-256"):
                archive_meta(p,"0"*64,"dlm")
            with self.assertRaisesRegex(ValueError,"incomplete"):
                archive_meta(p,sha256(p),"dlm")

    def test_gn_csv_preserves_duplicate_link_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"gn.zip"
            with ZipFile(p,"w") as z:
                z.writestr("dokumentation/aktualitaet.txt","31.12.2024")
                z.writestr("dokumentation/gn250.pdf","test")
                z.writestr("dokumentation/nutzungsbedingungen_gn250.pdf","test")
                z.writestr("gn250/GN250.csv","NNID;NAME;GEMTEIL\nN1;Ebersheim;Ja\n")
                z.writestr("gn250/GN_DLMLink.csv","UI_ID;NNID\nID1;N1\nID1;N1\n")
            self.assertEqual(archive_meta(p,sha256(p),"gn")["datenstand"],"2024-12-31")
            with ZipFile(p) as z:
                rows=list(csv_rows(z,"gn250/GN_DLMLink.csv"))
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[0],rows[1])

    def test_native_shapes_and_selection(self):
        system="/usr/bin/python3"
        if subprocess.run([system,"-c","import osgeo"],capture_output=True).returncode:
            self.skipTest("System GDAL unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            subprocess.run([system,"-c",'''
from osgeo import ogr,osr
from pathlib import Path
import sys
folder=Path(sys.argv[1])
srs=osr.SpatialReference()
srs.ImportFromEPSG(25832)
for name,kind,code in (("sie01_f",ogr.wkbPolygon,"52001"),
                       ("sie01_p",ogr.wkbPoint,"52001"),
                       ("sie02_f",ogr.wkbPolygon,"41010")):
    ds=ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(folder/(name+".shp")))
    layer=ds.CreateLayer(name,srs,kind)
    for k in ("OBJID","OBJART","NAM"):
        layer.CreateField(ogr.FieldDefn(k,ogr.OFTString))
    for i,typ in enumerate((code,"99999") if name=="sie02_f" else (code,)):
        f=ogr.Feature(layer.GetLayerDefn())
        f.SetField("OBJID", name+str(i))
        f.SetField("OBJART",typ)
        f.SetField("NAM","Ebersheim")
        f.SetGeometry(ogr.CreateGeometryFromWkt("POINT (445584 5529218)" if kind==ogr.wkbPoint else
          "POLYGON ((445583 5529217,445585 5529217,445585 5529219,445583 5529219,445583 5529217))"))
        assert layer.CreateFeature(f)==0
        f=None
    layer=None
    ds=None
''',tmp],check=True)
            zpath=base/"dlm.zip"
            with ZipFile(zpath,"w") as z:
                for p in base.glob("sie*"):
                    z.write(p,"dlm250_ebenen/"+p.name)
                for name in ("sie01_f","sie01_p","sie02_f"):
                    if not (base/(name+".cpg")).exists():
                        z.writestr("dlm250_ebenen/"+name+".cpg","UTF-8")
                for name in ("dlm250.pdf","nutzungsbedingungen_dlm250.pdf"):
                    z.writestr("dokumentation/"+name,"test")
                z.writestr("dokumentation/aktualitaet.txt","2025-12")
            self.assertEqual(archive_meta(zpath,sha256(zpath),"dlm")["datenstand"],"2025-12")
            for name in ("sie01_f","sie01_p","sie02_f"):
                out=base/(name+".gz")
                meta=json.loads(subprocess.check_output([system,str(SCRIPTS/"import_dlm250.py"),
                    "_extract",str(zpath),str(out),name],text=True))
                self.assertEqual(meta["count"],1)
                with gzip.open(out,"rt") as f:
                    rows=[json.loads(line) for line in f]
                self.assertEqual(rows[0][1]["OBJID"],name+"0")
                self.assertTrue(rows[0][2])


if __name__=="__main__":
    unittest.main()
