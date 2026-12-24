#!/usr/bin/env python3
"""Geprüfte, unveränderliche Landes-Releases aus konsolidierten Geometrien."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile

VERSION = "1.1.0"

def sha(p):
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))

def write(p, data):
    Path(p).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)+"\n", encoding="utf-8")

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def checked_manifest(folder, name="SHA256SUMS"):
    manifest = folder/name
    require(manifest.is_file(), f"Prüfsummen fehlen: {manifest}")
    files = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        # GNU sha256sum format: two spaces, or space + binary marker.
        m = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
        require(m is not None, f"Ungültige Prüfsummenzeile: {line}")
        raw = Path(m[2])
        require(not raw.is_absolute() and ".." not in raw.parts, f"Unsicherer Pfad: {raw}")
        p = folder/raw
        require(p.resolve().is_relative_to(folder.resolve()), f"Pfad außerhalb Snapshot: {p}")
        require(p.is_file() and sha(p)==m[1], f"Prüfsumme falsch: {p}")
        require(str(raw) not in files, f"Doppelter Pfad: {raw}")
        files[str(raw)]=m[1]
    require(bool(files), f"Leeres Manifest: {manifest}")
    return files

def crs_code(value):
    return int(str(value).split(":")[-1])

def geometry_engine():
    try:
        from shapely.geometry import shape
        from shapely import from_wkb
        return (shape, from_wkb, lambda g: g.is_valid and not g.is_empty,
                lambda a,b: a.equals(b), lambda g: g.geom_type)
    except ImportError:
        from osgeo import ogr
        return (lambda g: ogr.CreateGeometryFromJson(json.dumps(g)),
                lambda wkb: ogr.CreateGeometryFromWkb(wkb),
                lambda g: g is not None and g.IsValid() and not g.IsEmpty(),
                lambda a,b: a.SymDifference(b).IsEmpty(),
                lambda g: g.GetGeometryName().title())

def gpkg_wkb(blob, expected_srs):
    require(isinstance(blob, bytes) and len(blob)>8 and blob[:2]==b"GP" and blob[2]==0,
            "Ungültiger GeoPackage-Geometrieheader")
    flags = blob[3]
    require(not (flags & 0x10), "Leere GeoPackage-Geometrie")
    endian = "<" if flags&1 else ">"
    require(struct.unpack(endian+"i",blob[4:8])[0]==expected_srs, "Falsche Geometrie-SRID")
    envelope = (flags>>1)&7
    require(envelope in (0,1,2,3,4), "Ungültiger Envelope")
    return blob[8+{0:0,1:32,2:48,3:48,4:64}[envelope]:]

def ident(s):
    require(re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*",s) is not None, f"Ungültiger SQL-Bezeichner: {s}")
    return '"'+s+'"'

def load_features(path, spec, srid, expected_count=None):
    raw = read(path)
    require(raw.get("type")=="FeatureCollection", f"Keine FeatureCollection: {path}")
    if raw.get("crs"):
        require(crs_code(raw["crs"]["properties"]["name"])==srid, f"Falsches CRS: {path}")
    key = spec["key"]
    shape, _, valid, _, geomtype = geometry_engine()
    records = {}
    for f in raw["features"]:
        props=f["properties"]
        k=props.get(key)
        require(isinstance(k,str) and bool(k) and k not in records, f"Fehlender/doppelter Schlüssel {k}: {path}")
        if spec.get("key_regex"):
            require(re.fullmatch(spec["key_regex"], k) is not None, f"Ungültiger Schlüssel {k}: {path}")
        require(f["geometry"] is not None, f"Fehlende Geometrie {k}")
        g=shape(f["geometry"])
        require(valid(g) and geomtype(g).lower() in ("polygon","multipolygon"), f"Ungültige Polygongeometrie {k}")
        attrs={}
        for field in spec.get("preserve_fields",[]):
            require(field in props and isinstance(props[field],str), f"Fehlendes/nicht textuelles Attribut {field}: {k}")
            attrs[field]=props[field]
        records[k]=(g,attrs)
    require(bool(records), f"Leere Ebene: {path}")
    if expected_count is not None:
        require(len(records)==expected_count, f"Objektzahl {path}: {len(records)} != {expected_count}")
    return records

def verify_gpkg(path, spec, srid, records):
    layer=spec["layer"]
    key=spec["key"]
    _, from_wkb, valid, equals, geomtype = geometry_engine()
    conn=sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
    try:
        require(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)], f"SQLite Integrität: {path}")
        g=conn.execute("SELECT column_name, geometry_type_name, srs_id, z, m FROM gpkg_geometry_columns WHERE table_name=?", (layer,)).fetchall()
        require(len(g)==1 and g[0][1:] == ("MULTIPOLYGON",srid,0,0), f"Falsche Geometriedeklaration: {g}")
        c=conn.execute("SELECT data_type,srs_id FROM gpkg_contents WHERE table_name=?", (layer,)).fetchall()
        require(c==[("features",srid)], f"Falscher Layer/CRS: {c}")
        require(conn.execute("SELECT 1 FROM gpkg_extensions WHERE table_name=? AND extension_name='gpkg_rtree_index'",(layer,)).fetchone() is not None, "RTree fehlt")
        col=g[0][0]
        seen=set()
        fields=spec.get("preserve_fields",[])
        extra="".join(", "+ident(f)+", typeof("+ident(f)+")" for f in fields)
        for k, dtype, blob, *values in conn.execute(f"SELECT {ident(key)}, typeof({ident(key)}), {ident(col)}{extra} FROM {ident(layer)}"):
            require(dtype=="text" and k in records and k not in seen, f"Schlüsselverlust, Typänderung oder Duplikat: {k}")
            geom=from_wkb(gpkg_wkb(blob,srid))
            require(valid(geom) and geomtype(geom).lower()=="multipolygon", f"Ungültige Ausgabegeometrie {k}")
            require(equals(records[k][0],geom), f"Geometrie durch Export verändert: {k}")
            for i,field in enumerate(fields):
                require(values[2*i+1]=="text" and values[2*i]==records[k][1][field],
                        f"Attribut durch Export verändert: {k} / {field}")
            seen.add(k)
        require(seen==set(records), f"Fehlende Schlüssel in {layer}")
    finally:
        conn.close()
    return {"layer":layer,"objects":len(seen),"crs":f"EPSG:{srid}",
            "geometry_type":"MULTIPOLYGON","key":key,"keys_equal":True,
            "geometries_equal":True,"preserved_text_fields":spec.get("preserve_fields",[]),"valid":True,"sha256":sha(path)}

def verify_sources(input_dir, report, data, source):
    verified=[]
    for name,digest in sorted(report["sources"].items()):
        path=Path(name)
        require(path.is_absolute(), f"Unerwarteter Quellpfad: {name}")
        # Der beim historischen Lauf benutzte Quellcode liegt im Laufarchiv.
        # Er darf im Repository inzwischen weiterentwickelt worden sein.
        if path.suffix==".py" and path.parent==source/"scripts/verwaltungsgebiete":
            archived=input_dir/path.name
            require(archived.is_file(), f"Archivierter Algorithmus fehlt: {archived}")
            p=archived
        else:
            require(path.resolve().is_relative_to(data.resolve()) or
                    path.resolve().is_relative_to(source.resolve()), f"Unbekannter Quellpfad: {path}")
            p=path
        require(p.is_file() and sha(p)==digest, f"Quellstand nicht reproduzierbar: {p}")
        root=data if p.resolve().is_relative_to(data.resolve()) else source
        verified.append({"path":str(p.relative_to(root)),"root":"data" if root==data else "repository","sha256":digest})
    require(bool(verified),"Quellenverzeichnis leer")
    return verified

def preflight(root, state, input_dir, config_path):
    source=root/"source"
    data=root/"geodaten/verwaltungsgebiete"
    cfg=read(config_path)
    require(cfg.get("state")==state and cfg.get("status")=="configured_candidate", "Land noch nicht vollständig konfiguriert")
    require(input_dir.resolve().is_relative_to((data/state/"geometriekonsolidierung").resolve()), "Eingabe nicht im Landes-Geometriearchiv")
    hashes=checked_manifest(input_dir)
    report_name=cfg["release"]["report"]
    require(report_name in hashes,"Geometriebericht nicht im Manifest")
    report=read(input_dir/report_name)
    require(report.get("schluesseltest_bestanden") is True and report.get("geometriekonsolidierung_bestanden") is True,
            "Schlüssel- oder Geometriekonsolidierung nicht bestanden")
    require(report.get("geometry_crs")==cfg["release"]["crs"],"CRS-Konflikt")
    require(isinstance(report.get("reference_date"),str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}",report["reference_date"])),"Stichtag fehlt")
    topology=report.get("topologie",{})
    require(set(cfg["release"]["topology_checks"])<=set(topology),"Topologieprüfungen fehlen")
    require(all(v.get("bestanden") is True for v in topology.values()),"Topologie nicht bestanden")
    # Regeln werden gegen die tatsächlich für diesen Lauf dokumentierten Sonderfälle geprüft.
    cases=report.get("sonderfallzuordnungen",[])
    require(len(cases)==len(cfg.get("administrative_targets",{})),"Abweichende Sonderfallzahl")
    require({c["ags"]:c["administrative_parent"] for c in cases}==cfg.get("expected_administrative_parents",{}),
            "Sonderfallzuordnungen stimmen nicht mit Landesregelwerk überein")
    sources=verify_sources(input_dir,report,data,source)
    companion=source/cfg["statistical_key_rules"]["path"]
    require(companion.is_file() and sha(companion)==cfg["statistical_key_rules"]["sha256"],
            "Statistische Sonderfallkonfiguration geändert")
    # Vorzugsweise liegen Nachweise im signierten Konsolidierungsarchiv.
    evidence_dir=data/cfg["statistical_key_rules"]["evidence_directory"]
    evidence_hashes=checked_manifest(evidence_dir)
    require(evidence_hashes.get(companion.name)==sha(companion),"Statistische Regeldatei nicht im Nachweisarchiv")
    for entry in cfg["evidence"]:
        require(entry["file"] in evidence_hashes, f"Nachweis fehlt im Archiv: {entry['file']}")
    required=[s["input"] for s in cfg["release"]["layers"]]+cfg["release"]["attachments"]
    require(set(required)<=set(hashes),f"Dateien nicht im Laufmanifest: {set(required)-set(hashes)}")
    return cfg,report,hashes,sources,evidence_hashes


def build_catalog(stage, rootdir, state, report, sources, results):
    candidates = [
        entry for entry in sources
        if entry["root"] == "data"
        and Path(entry["path"]).name == "gemeindekatalog-konsolidiert.json"
    ]

    require(len(candidates) == 1,
            "Konsolidierter Gemeindekatalog nicht eindeutig")

    entry = candidates[0]
    source_path = rootdir / entry["path"]

    require(source_path.resolve().is_relative_to(
        (rootdir/state).resolve()), "Katalog außerhalb Landesarchiv")

    require(sha(source_path) == entry["sha256"],
            "Prüfsumme Gemeindekatalog falsch")

    raw = read(source_path)

    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict):
        rows = raw.get("gemeinden")
    else:
        rows = None

    require(isinstance(rows, list),
            "Unbekanntes Gemeindekatalogformat")

    expected = {}

    for row in rows:
        ags = row.get("ags")
        ars = row.get("ars")

        require(isinstance(ags, str)
                and re.fullmatch(r"[0-9]{8}", ags),
                f"Ungültiger AGS: {ags}")

        require(isinstance(ars, str)
                and re.fullmatch(r"[0-9]{12}", ars),
                f"Ungültiger ARS: {ars}")

        require(ags == ars[:5] + ars[-3:],
                f"AGS/ARS inkonsistent: {ags}")

        require(ags not in expected,
                f"Doppelter AGS: {ags}")

        expected[ags] = ars

    require(len(set(expected.values())) == len(expected),
            "Doppelte ARS im Gemeindekatalog")

    conn = sqlite3.connect(
        (stage/"gemeinden.gpkg").resolve().as_uri()
        + "?mode=ro", uri=True
    )

    try:
        records = conn.execute(
            "SELECT ags, ars FROM gemeinden"
        ).fetchall()
    finally:
        conn.close()

    require(len(records) == len(expected),
            "Abweichende Objektzahl im Gemeindekatalog")

    require(dict(records) == expected,
            "AGS/ARS-Abweichung zwischen Katalog und GeoPackage")

    require(len(expected) == results["gemeinden.gpkg"]["objects"],
            "Abweichung vom Exportbericht")

    target = stage/"gemeindekatalog.json"
    shutil.copy2(source_path, target)

    require(sha(target) == entry["sha256"],
            "Gemeindekatalog beim Kopieren verändert")

    return {
        "objects": len(expected),
        "unique_ags": len(expected),
        "unique_ars": len(set(expected.values())),
        "keys_equal": True,
        "source": entry["path"],
        "sha256": sha(target)
    }


def build(root,state,input_dir,config_path,check_only=False):
    cfg,report,hashes,sources,evidence_hashes=preflight(root,state,input_dir,config_path)
    srid=crs_code(cfg["release"]["crs"])
    print(f"{state}: Geometrie- und Quellenprüfung bestanden; Stichtag {report['reference_date']}",flush=True)
    if check_only:
        for spec in cfg["release"]["layers"]:
            n=report[spec["count_field"]] if spec.get("count_field") else spec["count"]
            data=load_features(input_dir/spec["input"],spec,srid,n)
            print(f"{spec['layer']}: {len(data)} geprüfte Eingabeobjekte",flush=True)
            del data
        return
    rootdir=root/"geodaten/verwaltungsgebiete"
    release_dir=rootdir/state/"releases"
    release_dir.mkdir(parents=True,exist_ok=True)
    stamp=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest=release_dir/f"{stamp}-candidate"
    require(not dest.exists(), f"Release existiert: {dest}")
    stage=Path(tempfile.mkdtemp(prefix=".building-",dir=release_dir))
    try:
        results={}
        for spec in cfg["release"]["layers"]:
            print("Export/Validierung:",spec["layer"],flush=True)
            inp=input_dir/spec["input"]
            expected=report[spec["count_field"]] if spec.get("count_field") else spec["count"]
            records=load_features(inp,spec,srid,expected)
            target=stage/spec["file"]
            subprocess.run(["ogr2ogr","-f","GPKG",str(target),str(inp),"-nln",spec["layer"],
                "-s_srs",f"EPSG:{srid}","-t_srs",f"EPSG:{srid}","-nlt","MULTIPOLYGON",
                "-lco","SPATIAL_INDEX=YES","-oo","ARRAY_AS_STRING=YES"],check=True)
            results[spec["file"]]=verify_gpkg(target,spec,srid,records)
            print(f"  {len(records)} Objekte, Schlüssel/Geometrien identisch.",flush=True)
            del records
        for name in cfg["release"]["attachments"]:
            shutil.copy2(input_dir/name,stage/name)
        shutil.copy2(config_path,stage/"landeskonfiguration.json")
        companion=root/"source"/cfg["statistical_key_rules"]["path"]
        shutil.copy2(companion,stage/"statistische-schluesselregeln.json")
        shutil.copy2(input_dir/"SHA256SUMS",stage/"SHA256SUMS-eingabelauf")
        shutil.copy2(rootdir/cfg["statistical_key_rules"]["evidence_directory"]/"SHA256SUMS",stage/"SHA256SUMS-nachweise")
        shutil.copy2(Path(__file__),stage/"build_release.py")
        require(all(sha(input_dir/name)==digest for name,digest in hashes.items()),"Eingabelauf während Export verändert")
        manifest={
            "schema_version":1,"builder_version":VERSION,"state":state,
            "status":"validated_candidate","freigabe":False,"finanzamtszuordnung_freigegeben":False,
            "created_at":dt.datetime.now(dt.timezone.utc).isoformat(),
            "reference_date":report["reference_date"],"reference_date_kind":"statistischer Schlüsselstichtag",
            "geometry_snapshot":cfg["geometry_source"],"geometry_crs":cfg["release"]["crs"],
            "geometry_input":str(input_dir.relative_to(rootdir)),"geometry_report_sha256":hashes[cfg["release"]["report"]],
            "source_hashes":sources,"input_hashes":hashes,"evidence_hashes":evidence_hashes,
            "config_sha256":sha(config_path),"gdal":subprocess.check_output(["ogr2ogr","--version"],text=True).strip(),
            "git_head":subprocess.check_output(["git","-C",str(root/"source"),"rev-parse","HEAD"],text=True).strip(),
            "layers":results,"note":"Abgeleitete Geometrien, keine amtliche Neuausgabe; keine automatische Aktivierung."
        }

        catalog = build_catalog(
            stage, rootdir, state, report, sources, results
        )

        quality = {
            "schema_version": 1,
            "builder_version": VERSION,
            "state": state,
            "reference_date": report["reference_date"],
            "created_at": manifest["created_at"],
            "geometry_crs": cfg["release"]["crs"],
            "status": "validated_candidate",
            "schluesseltest_bestanden": True,
            "geometriekonsolidierung_bestanden": True,
            "gemeindekatalog": catalog,
            "topologie": report["topologie"],
            "topologie_bestanden": all(
                v.get("bestanden") is True
                for v in report["topologie"].values()
            ),
            "layer_count": len(results),
            "total_objects": sum(
                v["objects"] for v in results.values()
            ),
            "layers": results,
            "exportvalidierung_bestanden": all(
                v["valid"]
                and v["keys_equal"]
                and v["geometries_equal"]
                for v in results.values()
            ),
            "source_hashes_verified": True,
            "evidence_hashes_verified": True,
            "freigabe": False,
            "finanzamtszuordnung_freigegeben": False
        }

        require(quality["topologie_bestanden"],
                "Topologieprüfung nicht bestanden")

        require(quality["exportvalidierung_bestanden"],
                "Exportprüfung nicht bestanden")

        write(stage/"qualitaetsbericht.json", quality)

        manifest["gemeindekatalog"] = catalog
        manifest["quality_report"] = {
            "file": "qualitaetsbericht.json",
            "sha256": sha(stage/"qualitaetsbericht.json")
        }

        manifest["builder_sha256"] = sha(
            stage/"build_release.py"
        )

        manifest["git_worktree_dirty"] = bool(
            subprocess.check_output(
                ["git", "-C", str(root/"source"),
                 "status", "--porcelain"],
                text=True
            ).strip()
        )

        print("Gemeindekatalog und Qualitätsbericht validiert.",
              flush=True)

        write(stage/"manifest.json",manifest)
        with (stage/"SHA256SUMS").open("w",encoding="utf-8") as f:
            for p in sorted(stage.iterdir()):
                require(p.is_file(),"Unerwartetes Verzeichnis im Release")
                if p.name!="SHA256SUMS":
                    f.write(f"{sha(p)}  {p.name}\n")
        checked_manifest(stage)
        require(not dest.exists(),f"Release bereits vorhanden: {dest}")
        stage.rename(dest)
        print(f"RELEASE-KANDIDAT: {dest}",flush=True)
        print("Keine Freigabe, kein current-Wechsel, kein Datenbankimport.",flush=True)
    except BaseException:
        shutil.rmtree(stage,ignore_errors=True)
        raise

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("/opt/behoerdenfinder-dev"))
    p.add_argument("--state",required=True)
    p.add_argument("--input",required=True,type=Path)
    p.add_argument("--check",action="store_true",help="Nur lesen/prüfen, keine Ausgabe schreiben")
    a=p.parse_args()
    require(re.fullmatch(r"de\.[a-z]{2}",a.state) is not None,"Ungültiger Landescode")
    root=a.root.resolve()
    build(root,a.state,a.input.resolve(),root/"source/config/verwaltungsgebiete"/f"{a.state}.json",a.check)

if __name__=="__main__":
    main()
