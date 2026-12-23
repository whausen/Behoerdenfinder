#!/usr/bin/env python3
"""Read native GN250 Shapefiles using the system GDAL Python bindings."""
import argparse
import gzip
import json
from pathlib import Path


def extract(archive, member, output, kind):
    from osgeo import gdal, ogr, osr
    gdal.UseExceptions()
    ogr.UseExceptions()
    ds = ogr.Open(f"/vsizip/{archive.resolve()}/{member}", 0)
    if ds is None or ds.GetLayerCount()!=1:
        raise ValueError(f"Cannot open exactly one layer: {member}")
    layer=ds.GetLayer(0)
    crs=layer.GetSpatialRef()
    expected=osr.SpatialReference()
    expected.ImportFromEPSG(25832)
    expected.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if crs is None or not crs.IsSame(expected):
        raise ValueError(f"Unexpected CRS: {member}")
    fields=[f.GetName() for f in layer.schema]
    required={"NNID","NAME","AGS","ARS","OBA","GEMTEIL","GEMEINDE","BUNDESLAND","VIRTUELL"}
    if not required.issubset(fields):
        raise ValueError(f"Missing GN250 attributes: {required-set(fields)}")
    expected_count=layer.GetFeatureCount(1)
    actual=0
    with gzip.open(output,"wt",encoding="utf-8") as sink:
        for f in layer:
            geom=f.GetGeometryRef()
            attrs={name:f.GetField(name) for name in fields}
            # Preserve native 2D WKB and all source field values, including nulls.
            wkb=bytes(geom.ExportToWkb()).hex() if geom is not None else None
            sink.write(json.dumps([f.GetFID(),attrs,wkb],ensure_ascii=False,allow_nan=False)+"\n")
            actual+=1
    if actual!=expected_count or not actual:
        raise ValueError(f"Feature count mismatch: {member}: {actual}/{expected_count}")
    return dict(member=member,kind=kind,count=actual,fields=fields,crs=25832,
                gdal=gdal.VersionInfo("--version"))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("member")
    parser.add_argument("output",type=Path)
    parser.add_argument("kind",choices=("points","bbox"))
    a=parser.parse_args()
    print(json.dumps(extract(a.archive,a.member,a.output,a.kind),ensure_ascii=False))
