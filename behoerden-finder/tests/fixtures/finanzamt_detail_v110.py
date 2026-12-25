"""Erweitere den bundesweiten Kandidaten um hausnummernbasierte Teilgebiete."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile

import shapely as s
from shapely.geometry import MultiPoint, MultiPolygon, mapping
from shapely.strtree import STRtree
try:
    from . import finanzamt_kandidat as base
except ImportError:
    import finanzamt_kandidat as base

VERSION = "1.1.0"
FIELDS = base.FA_FIELDS + ["methoden", "adresspunkte", "eindeutige_punkte"]
METHOD = "address_voronoi"
UNKNOWN = "adressabgleich_offen"
NOTE = ("Abgeleitete Kandidaten für allgemeine räumliche Zuständigkeit; "
        "Voronoi-Grenzen sind interpoliert, keine amtlichen Fachbezirksgrenzen. "
        "Nicht eindeutige Stützpunkte bleiben offene Flächen. "
        "Die unterschiedlichen Quellenstände sind nicht vollständig harmonisiert.")

def need(ok, msg):
    base.require(ok, msg)

def polygon(g):
    if g.is_empty:
        return MultiPolygon()
    if g.geom_type == "Polygon":
        return MultiPolygon([g])
    if g.geom_type == "MultiPolygon":
        return g
    if g.geom_type == "GeometryCollection":
        parts = [p for q in g.geoms for p in polygon(q).geoms]
        return MultiPolygon(parts)
    return MultiPolygon()

def union(geoms):
    return polygon(s.union_all(geoms)) if geoms else MultiPolygon()

def valid(g):
    return g.geom_type in ("Polygon", "MultiPolygon") and g.is_valid and not g.is_empty and math.isfinite(g.area) and g.area > 0

def partition_check(boundary, parts):
    """Prüfe flächige Vollständigkeit und keine Überschneidungen, numerische Toleranz."""
    need(parts and all(valid(g) for g in parts.values()), "Ungültige Teilflächen")
    u = union(list(parts.values()))
    need(valid(u), "Ungültige Vereinigung")
    gap = boundary.difference(u).area
    outside = u.difference(boundary).area
    overlap = max(0., sum(g.area for g in parts.values()) - u.area)
    # Subquadratm eter tolerances address floating point artifacts, not data gaps.
    tol = 0.1
    need(max(gap, outside, overlap) <= tol,
         f"Partition verletzt: Lücke {gap:.6f}, außerhalb {outside:.6f}, Überdeckung {overlap:.6f} m²")
    return {"luecken_m2": gap, "ausserhalb_m2": outside, "ueberdeckung_m2": overlap, "toleranz_m2":tol}

def decide(points, baseline, direct, minimum, fraction):
    labels = {xy: next(iter(codes)) if len(codes) == 1 and None not in codes else None
              for xy, codes in points.items()}
    counts = Counter(labels.values())
    observed = set(counts) - {None}
    n = len(labels)
    matched = n - counts[None]
    info = {"stuetzpunkte": n, "eindeutig": matched, "offen": counts[None],
            "koordinaten_konflikte": sum(len(x)>1 for x in points.values()),
            "eindeutige_bufa": dict(sorted((k,v) for k,v in counts.items() if k)),
            "deckung_prozent": 100*matched/n if n else 0.,
            "direkte_bufa": sorted(direct), "fehlende_direkte_bufa": sorted(direct-observed)}
    evidence = any(code for codes in points.values() for code in codes if code != baseline)
    if baseline and not evidence:
        return "basis_unveraendert", labels, info
    if n < minimum or matched < minimum or matched / n < fraction or len(observed) == 0:
        return "unzureichende_adressdeckung", labels, info
    # A missing known direct office cannot be erased by interpolation of another office.
    if direct - observed and len(observed) < 2:
        return "direkte_bufa_nicht_bestaetigt", labels, info
    return "teilgebiete_abgeleitet", labels, info

def make_partition(boundary, labels):
    # Stable ordered cells; unknown/conflicting coordinates participate in the tessellation.
    coords = sorted(labels)
    need(len(coords)>=3, "Zu wenige Stützpunkte")
    cells = s.get_parts(s.voronoi_polygons(MultiPoint(coords), extend_to=boundary.envelope, ordered=True))
    need(len(cells)==len(coords), "Voronoi-Anzahl stimmt nicht")
    groups = defaultdict(list)
    for xy, cell in zip(coords,cells,strict=True):
        groups[labels[xy]].append(cell)
    parts = {}
    for code, geoms in groups.items():
        # All cells tile one common space. Dissolve first, clip once per BUFA.
        try:
            merged = s.coverage_union_all(geoms)
            if not merged.is_valid:
                raise ValueError("coverage union invalid")
        except (s.GEOSException,ValueError):
            merged = s.union_all(geoms)
        g = polygon(merged.intersection(boundary))
        if not g.is_empty:
            parts[code] = g
    quality = partition_check(boundary, parts)
    # Check every seed against its area (boundary points can legitimately touch neighbors).
    for code in groups:
        xy = [xy for xy in coords if labels[xy] == code]
        need(code in parts, f"Kein Teilgebiet für Stützpunktgruppe {code}")
        arr = s.points(xy)
        s.prepare(parts[code])
        miss = int((~s.covers(parts[code],arr)).sum())
        # Exact boundary intersection can lose a point by a few floating-point ulps.
        if miss:
            missed = arr[~s.covers(parts[code],arr)]
            need(bool((s.distance(parts[code], missed)<=1e-5).all()), f"Stützpunkt nicht im eigenen Gebiet ({code})")
    return parts, quality

def records(conn, boundary):
    # Reuse the national audit's spatial address/PLZ query; use the validated candidate
    # boundary rather than the older VG25 table. Project candidates into the target CRS.
    return conn.execute("""
        WITH city AS (SELECT ST_Transform(ST_GeomFromWKB(%s,25832),4326) AS geom),
        addresses AS MATERIALIZED (
          SELECT a.bundesland,a.source_id,a.ags,a.plz,a.strasse,a.hausnummer,
                 a.hausnummerzusatz,a.datenstand,a.quelle,a.lizenz,a.geom
          FROM behoerden.adressen_de a CROSS JOIN city
          WHERE a.geom && ST_Expand(city.geom,0.00002)
            AND (ST_Covers(city.geom,a.geom) OR ST_DWithin(city.geom,a.geom,0.00002))
        )
        SELECT a.bundesland,a.source_id,a.ags,a.plz,a.strasse,a.hausnummer,
               a.hausnummerzusatz,a.datenstand,a.quelle,a.lizenz,
               ST_X(ST_Transform(a.geom,25832)) AS x,
               ST_Y(ST_Transform(a.geom,25832)) AS y,
               z.n AS plz_count,z.plz AS spatial_plz
        FROM addresses a
        LEFT JOIN LATERAL (
          SELECT count(DISTINCT p.plz) AS n,min(p.plz) AS plz
          FROM behoerden.plz_gebiete_osm p
          WHERE NOT(coalesce(a.plz,'') ~ '^[0-9]{5}$')
            AND p.geom && a.geom AND ST_Covers(p.geom,a.geom)
        ) z ON TRUE
        ORDER BY a.bundesland,a.source_id
    """, (s.to_wkb(boundary),))

def address_points(conn, boundary, ags, root, allowed):
    from .gemfa_abgleich import resolve_address
    from .gemfa_adresse import hausnummer
    from .gemfa_referenz import load_reference
    reference = load_reference(ags)
    points = defaultdict(set)
    counts, postal, sources, normal = Counter(), Counter(), Counter(), Counter()
    digest = hashlib.sha256()
    s.prepare(boundary)
    for row in records(conn,boundary):
        x,y = row["x"],row["y"]
        if x is None or y is None or not math.isfinite(x) or not math.isfinite(y) or not s.intersects_xy(boundary,x,y):
            counts["ausserhalb"] += 1
            continue
        counts["innerhalb"] += 1
        digest.update((base.compact(dict(row))+"\n").encode())
        sources[(row["bundesland"],row["quelle"],row["lizenz"],row["datenstand"])] += 1
        z = str(row["plz"] or "").strip()
        street = str(row["strasse"] or "").strip()
        number = (str(row["hausnummer"] or "")+str(row["hausnummerzusatz"] or "")).strip()
        if re.fullmatch(r"[0-9]{5}",z):
            postal["adressdaten"] += 1
        elif row["plz_count"]==1 and re.fullmatch(r"[0-9]{5}",str(row["spatial_plz"] or "")):
            z = str(row["spatial_plz"]); postal["osm_plz_geometrie"] += 1
        else:
            z = ""; postal["plz_fehlt"] += 1
        code = None
        if not z or not street or not hausnummer(number):
            status = "adresse_unvollstaendig"
        else:
            result = resolve_address(root,ags,z,street,number,reference=reference)
            comparison = result["vergleich"]
            status = comparison["status"]
            normal[result["gemfa"].get("normalization") or "unbekannt"] += 1
            candidate = comparison.get("bufa_nr")
            if result["allgemeine_adresszuordnung_eindeutig"] and candidate in allowed:
                code = candidate
            elif result["allgemeine_adresszuordnung_eindeutig"]:
                status = "bufa_nicht_eindeutig_im_gemfa_katalog"
        counts[status] += 1
        counts["adresszuordnung_eindeutig" if code else "adresszuordnung_offen"] += 1
        points[(x,y)].add(code)
    return points, {"adressstatistik":dict(counts),"plz_quellen":dict(postal),
                    "normalisierung":dict(normal),"adress_sha256":digest.hexdigest(),
                    "kommunale_referenz":reference is not None,
                    "adressquellen":[{"land":k[0],"quelle":k[1],"lizenz":k[2],"datenstand":k[3],"anzahl":v}
                        for k,v in sorted(sources.items(),key=lambda item:str(item[0]))]}

def verify_base(folder, gemfa_hash, vg_hashes):
    expected = {"Finanzamtsgebiete-DE.gpkg","finanzamt_kandidat.py","manifest.json","qualitaetsbericht.json","offene_zuordnungen.json"}
    hashes = {}
    for line in (folder/"SHA256SUMS").read_text().splitlines():
        h,n = line.split(maxsplit=1); n=n.lstrip("*").removeprefix("./")
        need(n in expected and n not in hashes and base.sha(folder/n)==h,"Basisrelease SHA256: "+n)
        hashes[n]=h
    need(set(hashes)==expected,"Unvollständiges Basisrelease")
    m=base.read_json(folder/"manifest.json"); q=base.read_json(folder/"qualitaetsbericht.json")
    need(m["version"]=="1.0.0" and q["version"]=="1.0.0" and q["status"]=="validierter_kandidat"
         and q["gebietskulisse_mengenidentisch_zur_vg25_referenz"] and q["ags_abdeckung_prozent"]==100
         and m["sources"]["gemfa_sha256"]==gemfa_hash
         and m["sources"]["vg25_gemfa_sha256"]==vg_hashes,"Basis passt nicht zu VG25/GemFA")
    return hashes,m,q

def targets(rows,audit,direct,zip_offices):
    found = {r["ags"]:r for r in audit["municipalities"]}
    need(len(found)==len(audit["municipalities"]), "Doppelte AGS im Audit")
    need(set(found)<=set(rows), "Audit enthält unbekannte AGS")
    # All already discovered audit cities, plus every unresolved municipality and
    # every municipality whose catalogue PLZ has address rules.
    reasons = defaultdict(set)
    for a in found: reasons[a].add("bundesweiter_audit")
    for a,r in rows.items():
        if r["zuordnungsstatus"]==base.SPECIAL: continue
        if r["zuordnungsstatus"]!=base.ASSIGNED: reasons[a].add("basis_offen")
        if any(zip_offices.get(z) for z in json.loads(r["plz_katalog"] or "[]")): reasons[a].add("gemfa_detail_plz")
    return {a:sorted(v) for a,v in reasons.items() if rows[a]["zuordnungsstatus"]!=base.SPECIAL}

def feature(key, code, name, status, method, ags, count, source, geom, methods=None, points=0, matched=0):
    return ({"gebiet_id":key,"bufa_nr":code,"name":name,"zuordnungsstatus":status,
             "geometry_status":method,"source_id":source,"ags":ags,"gemeinden":count,
             "case_competence_verified":0,"finanzflaeche_ok":0,
             "methoden":base.compact(sorted(methods or [method])),"adresspunkte":points,
             "eindeutige_punkte":matched},geom)

def export(dst, temp, layer, feats, backend):
    # Explicit GeoJSON property keys; all spatial layers use EPSG:25832.
    path=temp/(layer+".geojson")
    with path.open("w",encoding="utf-8") as f:
        f.write('{"type":"FeatureCollection","features":[')
        for i,(p,g) in enumerate(feats):
            if i:f.write(",")
            f.write(json.dumps({"type":"Feature","properties":p,"geometry":mapping(g)},ensure_ascii=False,separators=(",",":"),allow_nan=False))
        f.write("]}")
    if not feats:
        # Keep a properly typed empty layer when no open areas remain.
        subprocess.run(["ogr2ogr","-update","-overwrite",str(dst),str(dst),
            "-dialect","SQLite","-sql","SELECT * FROM gebietskulisse WHERE 0",
            "-nln",layer,"-nlt","MULTIPOLYGON","-lco","GEOMETRY_NAME=geom"],check=True)
    else:
        subprocess.run(["ogr2ogr","-update","-overwrite",str(dst),str(path),"-a_srs","EPSG:25832",
             "-nln",layer,"-nlt","MULTIPOLYGON","-lco","GEOMETRY_NAME=geom"],check=True)
    path.unlink()
    print("Export/Prüfung:",layer,len(feats),flush=True)
    result = backend.keyed(backend.gpkg_rows(dst,layer,FIELDS),"gebiet_id")
    need(set(result)=={p["gebiet_id"] for p,g in feats},f"Schlüsselabweichung {layer}")
    for p,g in feats:
        r=result[p["gebiet_id"]]
        other=s.from_wkb(backend.wkb(r["geometry_blob"]))
        need(valid(other) and other.equals(g),f"Geometrieabweichung {layer}/{p['gebiet_id']}")
        need(all(r[k]==v for k,v in p.items()),f"Attributabweichung {layer}/{p['gebiet_id']}")

def source_fingerprints():
    here=Path(__file__).resolve().parent
    files=[here/n for n in ("finanzamt_detail.py","finanzamt_kandidat.py","gemfa_flaechen.py","gemfa_abgleich.py",
                            "gemfa_adresse.py","gemfa_normalisierung.py","gemfa_referenz.py","municipal_streets.py")]
    result={str(x):base.sha(x) for x in files if x.exists()}
    # Exact reference/alias bytes are recorded, not just filenames.
    for env in ("GEMFA_ALIAS_DIR","GEMFA_REFERENCE_DIR"):
        p=os.environ.get(env)
        if p:
            for x in sorted(Path(p).rglob("*.json")):
                result[str(x.resolve())]=base.sha(x)
                cfg=base.read_json(x)
                if isinstance(cfg,dict) and cfg.get("data_path"):
                    d=Path(os.environ["GEMFA_DEV_ROOT"])/cfg["data_path"]
                    need(d.is_file(),"Referenzdatei fehlt: "+str(d))
                    result[str(d.resolve())]=base.sha(d)
    return result

def build(a, connect_fn=None, root_loader=None, point_reader=None):
    if connect_fn is None:
        from behoerden_resolver.db import connect as connect_fn
    if root_loader is None:
        from .gemfa_adresse import load_export as root_loader
    if point_reader is None:
        point_reader=address_points
    need(s.geos_version >= (3,12,0) and tuple(map(int,s.__version__.split(".")[:2])) >= (2,1),"Shapely >= 2.1 / GEOS >= 3.12 benötigt")
    release,vg_release,gemfa,summary,output=[Path(x).resolve() for x in (a.base_release,a.vg25_release,a.gemfa,a.audit_summary,a.output)]
    need(not output.exists(),"Ausgabe existiert bereits")
    hashes,vm,vq=base.verify_release(vg_release)
    gemfa_hash=base.sha(gemfa); audit_hash=base.sha(summary)
    need(gemfa_hash in vm["sources"].values(),"GemFA passt nicht zur VG25-GemFA-Quelle")
    bm,bmanifest,q=verify_base(release,gemfa_hash,hashes)
    audit=base.read_json(summary)
    need(audit["gemfa_sha256"]==gemfa_hash,"Audit gehört zu anderem GemFA-Export")
    gm=base.read_json(gemfa.parent/"manifest.json")
    need(gm["xml_sha256"]==gemfa_hash,"GemFA-Manifest abweichend")
    backend=base.geom_backend(vg_release/"build_vg25_gemfa.py")
    src=release/"Finanzamtsgebiete-DE.gpkg"
    data=base.catalog(gemfa)
    vg=backend.keyed(backend.gpkg_rows(vg_release/"VG25-GemFA.gpkg",base.MAIN,base.FIELDS),"AGS")
    rows=base.classify(vg,data)
    originals=backend.keyed(backend.gpkg_rows(src,"gemeindezuordnungen",["AGS"]+base.MAP_FIELDS[1:]),"AGS")
    need(set(originals)==set(rows),"Basis AGS abweichend")
    geom={}
    for ags,r in rows.items():
        orig=originals[ags]
        need(all(orig[k]==v for k,v in r.items() if k!="ags"),"Basisattribute abweichend: "+ags)
        g=s.from_wkb(backend.wkb(orig["geometry_blob"]))
        need(valid(g) and g.equals(s.from_wkb(backend.wkb(vg[ags]["geometry_blob"]))),"Basisgeometrie abweichend: "+ags)
        geom[ags]=g
    del vg,originals
    offices=data[1]
    nums=Counter(o.get("BuFaNr") for o in offices.values())
    names={o["BuFaNr"]:o["Name"] for o in offices.values()
           if re.fullmatch(r"[0-9]{4}",o.get("BuFaNr") or "") and nums[o["BuFaNr"]]==1 and o.get("Name")}
    target=targets(rows,audit,data[2],data[3])
    root=root_loader(str(gemfa),gemfa.stat().st_mtime_ns)
    fingerprints=source_fingerprints()
    print("Adressabgleich:",len(target),"Gemeinden /",len(rows),"bundesweit",flush=True)
    groups=defaultdict(list); details=[]; unresolved=[]; fixed=[]; reports={}
    order=sorted(target,key=lambda k:(-next((r["address_points"] for r in audit["municipalities"] if r["ags"]==k),0),k))
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".finanzamt-detail-",dir=output.parent) as td:
        tmp=Path(td); folder=tmp/"candidate"; folder.mkdir()
        with connect_fn(a.dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            imports=conn.execute("SELECT bundesland,metadata FROM behoerden.adressen_de_import ORDER BY bundesland").fetchall()
            need(imports,"Keine amtlichen Adressbestände")
            available={r["bundesland"] for r in imports}
            print("Adressdaten Länder:",sorted(available),flush=True)
            print("Beginne Adresspunkt-Auswertung (lesende Datenbanktransaktion)",flush=True)
            overrides={}
            for i,ags in enumerate(order,1):
                r=rows[ags]; g=geom[ags]; previous=r["bufa_nr"]
                print(f"[{i}/{len(order)}] {ags} {r['gemfa_name']}",flush=True)
                pts,report=point_reader(conn,g,ags,root,names)
                direct={offices[x].get("BuFaNr") for x in data[2][ags]}
                direct.discard(None)
                status,labels,stat=decide(pts,previous,direct,a.min_seeds,a.min_coverage)
                report.update(stat); report.update({"ags":ags,"name":r["gemfa_name"],"gruende":target[ags],
                                                      "status":status,"basis_bufa":previous})
                if status=="teilgebiete_abgeleitet":
                    try:
                        parts,quality=make_partition(g,labels)
                        report.update(quality)
                        report["qualitaetsklasse"]="erhoehter_pruefbedarf" if stat["deckung_prozent"]<85 or stat["fehlende_direkte_bufa"] else "hohe_stuetzpunktabdeckung"
                        report["teilflaechen"]={k or "offen":p.area for k,p in parts.items()}
                        overrides[ags]=parts
                    except (s.GEOSException,ValueError) as err:
                        report["status"]="geometriepruefung_nicht_bestanden"
                        report["fehler"]=str(err)
                        overrides[ags]={None:g}
                elif status!="basis_unveraendert":
                    overrides[ags]={None:g}
                reports[ags]=report
                print("  ",report["status"],stat["stuetzpunkte"],"Koordinaten;",round(stat["deckung_prozent"],2),"% eindeutige;",stat["eindeutige_bufa"],flush=True)
            conn.rollback()
        # Compose one disjoint nationwide coverage. Untouched municipality base features
        # and every original special/extra area are preserved. No polygons are fabricated
        # from a missing or ambiguous street match.
        for ags,r in rows.items():
            g=geom[ags]
            if ags in overrides:
                parts=overrides[ags]; rep=reports[ags]
                for code,p in parts.items():
                    label=METHOD if rep["status"]=="teilgebiete_abgeleitet" else "unresolved"
                    n=rep["eindeutige_bufa"].get(code,0) if code else rep["offen"]
                    f=feature("teil:"+ags+":"+(code or "offen"),code,names.get(code,r["gemfa_name"]),
                        ("adressbasiert_teilweise_abgeleitet" if rep.get("qualitaetsklasse")=="erhoehter_pruefbedarf" else "adressbasiert_abgeleitet") if code else UNKNOWN,label,ags,1,
                        "gemfa_adressen_de_vg25",p,points=n,matched=n if code else 0)
                    details.append(f)
                    if code: groups[code].append(f)
                    else: unresolved.append(f)
            elif r["bufa_nr"]:
                groups[r["bufa_nr"]].append(feature("ags:"+ags,r["bufa_nr"],r["name"],r["zuordnungsstatus"],
                    "municipality_assignment",ags,1,"gemfa_vg25",g))
            else:
                f=feature("ags:"+ags,None,r["gemfa_name"],r["zuordnungsstatus"],"unresolved",ags,1,"gemfa_vg25",g)
                (fixed if r["zuordnungsstatus"]==base.SPECIAL else unresolved).append(f)
        extras=backend.gpkg_rows(src,"weitere_vg25_gebiete",["AGS","GEN"])
        for r in extras:
            fixed.append(feature("vg25:"+r["AGS"],None,r["GEN"],"weiteres_vg25_gebiet","unresolved",r["AGS"],0,
                                 "vg25_gem",s.from_wkb(backend.wkb(r["geometry_blob"]))))
        dissolved=[]
        for code,features in sorted(groups.items()):
            g=union([g for _,g in features])
            need(valid(g),f"Ungültige BUFA-Vereinigung {code}")
            methods={p["geometry_status"] for p,_ in features}
            # Input is disjoint by validated municipality partition. Check no same-office overlap.
            need(abs(sum(p.area for _,p in features)-g.area)<=max(.1,len(features)*.01),"Dissolve-Flächenabweichung: "+code)
            dissolved.append(feature("bufa:"+code,code,names[code],"allgemeiner_gebietskandidat",
                next(iter(methods)) if len(methods)==1 else "mixed",None,len({p["ags"] for p,_ in features}),
                "gemfa_vg25_adressen_de",g,methods,sum(p["adresspunkte"] for p,_ in features),sum(p["eindeutige_punkte"] for p,_ in features)))
        combined=dissolved+unresolved+fixed
        total=sum(g.area for g in geom.values())+sum(g.area for p,g in fixed if p["gemeinden"]==0)
        assigned=sum(g.area for _,g in dissolved)
        # Numerical cumulative tolerance is capped per original municipality.
        delta=abs(total-sum(g.area for _,g in combined))
        need(delta<=max(.1,len(overrides)*.1),"Bundesweite Flächenbilanz abweichend")
        # No cross-office overlaps beyond numerical tolerance. STRtree avoids all pairs.
        gs=[g for _,g in combined]; tree=STRtree(gs)
        for i,g in enumerate(gs):
            for j in tree.query(g,predicate="intersects"):
                if j>i:
                    need(g.intersection(gs[j]).area<=.1,f"Gebietskulisse Überdeckung {combined[i][0]['gebiet_id']}/{combined[j][0]['gebiet_id']}")
        need(any(r["status"]=="teilgebiete_abgeleitet" for r in reports.values()),"Keine adressbasierten Teilflächen erzeugt; kein neues Release")
        dst=folder/"Finanzamtsgebiete-DE.gpkg"; shutil.copyfile(src,dst)
        for layer,feats in (("gebietskulisse",combined),("finanzamtsgebiete",dissolved),("ungeklaerte_gebiete",unresolved),("teilgebiete",details)):
            export(dst,tmp,layer,feats,backend)
        report={**q,"version":VERSION,"status":"validierter_kandidat","freigabe":False,
            "fachliche_finanzamtsfreigabe":False,"adressbasierte_teilgebiete_integriert":True,
            "gemeindezuordnungen_layer":"unveraenderte Basis 1.0.0; aktuelle Flaechen siehe gebietskulisse und teilgebiete",
            "amtliche_und_adressbasierte_teilgebiete_integriert":False,
            "amtliche_fachbezirksgrenzen_integriert":False,"methodik":"Voronoi / Clip / Dissolve",
            "adressabgleich_gemeinden":len(reports),"adressbasiert_abgeleitete_gemeinden":sum(r["status"]=="teilgebiete_abgeleitet" for r in reports.values()),
            "mehrere_adressbasierte_bufa":sum(r["status"]=="teilgebiete_abgeleitet" and len(r["eindeutige_bufa"])>1 for r in reports.values()),
            "adressabgleich_status":dict(Counter(r["status"] for r in reports.values())),
            "adresspunkte":sum(r["adressstatistik"].get("innerhalb",0) for r in reports.values()),
            "adresspunkte_eindeutig":sum(r["adressstatistik"].get("adresszuordnung_eindeutig",0) for r in reports.values()),
            "stuetzpunkte":sum(r["stuetzpunkte"] for r in reports.values()),"stuetzpunkte_eindeutig":sum(r["eindeutig"] for r in reports.values()),
            "eindeutige_bufa":len(dissolved),"vereinigungen_geprueft":len(dissolved),
            "basis_gemeindebasierte_zuordnung_prozent":q["gemeindebasierte_zuordnung_prozent"],
            "gemeindebasierte_zuordnung_prozent":100*sum(r["bufa_nr"] is not None and ags not in overrides for ags,r in rows.items())/len(rows),
            "zugeordnet_epsg25832_m2":assigned,
            "flaechenabdeckung_prozent":100*assigned/total,
            "offene_teilflaechen":len(unresolved),"partition_flaechendifferenz_m2":delta,
            "geometrie_prueftoleranz_m2":.1,"gebietskulisse_mengenidentisch_zur_vg25_referenz":False,
            "gebietskulisse_zur_vg25_referenz_validiert_mit_toleranz":True,
            "neue_luecken_oder_ueberlappungen_gegenueber_validierter_referenz":None,
            "layer_counts":{**q["layer_counts"],"finanzamtsgebiete":len(dissolved),"gebietskulisse":len(combined),
              "ungeklaerte_gebiete":len(unresolved),"teilgebiete":len(details),"detailpruefung":len(reports)}}
        manifest={**bmanifest,"version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
            "schema_version":2,"disclaimer":NOTE,
            "sources":{**bmanifest["sources"],"basis_release":str(release),"basis_sha256":bm,
                       "audit_summary":str(summary),"audit_sha256":audit_hash,"adressimporte":imports,
                       "referenz_und_code_sha256":fingerprints},
            "software":{"shapely":s.__version__,"geos":s.geos_version_string,"gdal":subprocess.check_output(["ogr2ogr","--version"],text=True).strip()},
            "method_config":{"min_seeds":a.min_seeds,"min_coverage":a.min_coverage,"unknown_seed_policy":"retain_as_unassigned",
                             "missing_direct_bufa_policy":"report; block single-office extrapolation if additional direct offices unobserved","crs":"EPSG:25832","area_tolerance_m2":.1},
            "builder_sha256":base.sha(Path(__file__))}
        # verify input immutability after the long calculation
        need(all(base.sha(release/n)==h for n,h in bm.items()) and all(base.sha(vg_release/n)==h for n,h in hashes.items())
             and base.sha(gemfa)==gemfa_hash and base.sha(summary)==audit_hash and source_fingerprints()==fingerprints,
             "Eingaben/Quellcode während Lauf verändert")
        with closing(sqlite3.connect(dst)) as c:
            c.execute("UPDATE gpkg_contents SET description=? WHERE table_name='gemeindezuordnungen'",
                      ("Unveränderte Referenz aus 1.0.0, aktuelle Zuständigkeitskarte: gebietskulisse",))
            c.execute("CREATE TABLE detailpruefung (id INTEGER PRIMARY KEY, ags TEXT UNIQUE NOT NULL, status TEXT NOT NULL, stuetzpunkte INTEGER, eindeutig INTEGER, bericht TEXT NOT NULL)")
            c.executemany("INSERT INTO detailpruefung(ags,status,stuetzpunkte,eindeutig,bericht) VALUES (?,?,?,?,?)",
                [(k,r["status"],r["stuetzpunkte"],r["eindeutig"],base.compact(r)) for k,r in sorted(reports.items())])
            c.execute("INSERT INTO gpkg_contents(table_name,data_type,identifier,description) VALUES (?,?,?,?)",
                      ("detailpruefung","attributes","detailpruefung","Adressabgleich je AGS; keine Einzeladressen"))
            for k,v in {"manifest":manifest,"qualitaetsbericht":report,"hinweis":NOTE}.items():
                c.execute("UPDATE datenstand SET wert=? WHERE schluessel=?",(base.compact(v),k))
            c.commit()
            need(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"GPKG integrity_check")
            need(not c.execute("PRAGMA foreign_key_check").fetchall(),"GPKG foreign_key_check")
        base.write_json(folder/"manifest.json",manifest)
        base.write_json(folder/"qualitaetsbericht.json",report)
        base.write_json(folder/"detailpruefung.json",reports)
        base.write_json(folder/"offene_zuordnungen.json",[p for p,g in unresolved])
        shutil.copy2(Path(__file__),folder/Path(__file__).name)
        (folder/"SHA256SUMS").write_text("".join(f"{base.sha(p)}  {p.name}\n" for p in sorted(folder.iterdir()) if p.is_file()))
        need(not output.exists(),"Ausgabe inzwischen vorhanden")
        folder.rename(output)
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    print("DATEI:",output/"Finanzamtsgebiete-DE.gpkg",flush=True)
    return report

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",action="version",version=VERSION)
    for k in ("base-release","vg25-release","gemfa","audit-summary","output"):
        p.add_argument("--"+k,required=True,type=Path)
    p.add_argument("--dsn")
    p.add_argument("--min-seeds",type=int,default=100)
    p.add_argument("--min-coverage",type=float,default=.5)
    a=p.parse_args(argv)
    need(a.min_seeds>=3 and 0<a.min_coverage<=1,"Ungültige Mindestqualität")
    build(a)

if __name__=="__main__":
    main()
