"""Explicit service-specific PVOG ARS linked to existing local BKG boundaries."""
from concurrent.futures import ThreadPoolExecutor

ROLES = {"Zuständige Stelle", "Zuständige Stelle und Ansprechpunkt"}
LAYERS = ("vg25_gem", "vg25_krs", "vg25_rbz")


def lokale_gebiete(ars, lon, lat, dsn=None):
    from behoerden_resolver.db import connect
    with connect(dsn) as conn:
        return conn.execute("""WITH p AS (SELECT ST_SetSRID(ST_Point(%s,%s),4326) AS geom)
            SELECT b.area_name AS authority_name,b.source_id,b.source_key,b.properties,
                   ST_AsGeoJSON(b.geom)::jsonb AS geometry,
                   i.manifest->'source'->>'license' AS license,
                   i.manifest->'source'->>'attribution' AS attribution,
                   i.manifest->>'completed_at' AS fetched_at
            FROM behoerden.boundaries b JOIN behoerden.import_runs i ON i.run_id=b.run_id CROSS JOIN p
            WHERE b.source_id=ANY(%s::text[]) AND b.properties->>'ars'=ANY(%s::text[])
              AND b.geom && p.geom AND ST_Covers(b.geom,p.geom)
            ORDER BY b.source_id,b.source_key""", (lon, lat, list(LAYERS), list(ars))).fetchall()


def ergaenze(result, pvog, dsn=None, gebiete=lokale_gebiete):
    z = result.get("zustaendigkeit")
    s = result.get("standort") or {}
    leika = (result.get("leistung") or {}).get("leistungsschluessel")
    if not isinstance(z, dict) or not leika or not s or pvog is None:
        return
    if any(m.get("territorial_match_verified") is True or
           (m.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon")
           for m in z.get("matches") or []):
        return
    if (result.get("kategorie") or {}).get("id") in (
        "rentenversicherung", "krankenkasse", "pflegekasse", "bundesverwaltungsamt"):
        return
    try:
        pv = pvog.zustaendig(leika, s["lat"], s["lon"])
    except Exception:
        return
    fach = [f for f in pv.get("stellen") or [] if f.get("rolle") in ROLES and f.get("organisation_id")]
    if not fach:
        return
    z["standortkandidaten"] = z.get("matches") or []
    z["matches"] = []
    z["fallback_used"] = False
    z["ars_verknuepfung"] = {"status": "keine_bestaetigte_flaeche", "umfang": "Gebiete am Anfrageort; keine vollständige Bezirksabgrenzung"}
    result["hinweise"] = [h for h in result.get("hinweise") or [] if not h.startswith("Nahegelegener Standort.")]
    def keys(f):
        try:
            return f, pvog.zustaendigkeits_ars(f["organisation_id"], leika)
        except Exception:
            return f, []
    with ThreadPoolExecutor(max_workers=4) as pool:
        zuordnungen = list(pool.map(keys, fach))
    ars = sorted({a for _, aa in zuordnungen for a in aa})
    z["ars_verknuepfung"]["zustaendigkeits_ars"] = ars
    if not ars:
        return
    try:
        rows = gebiete(ars, s["lon"], s["lat"], dsn)
    except Exception:
        z["ars_verknuepfung"]["status"] = "geodatenabruf_fehlgeschlagen"
        return
    from shapely.geometry import shape
    by_ars = {}
    for row in rows:
        a = (row.get("properties") or {}).get("ars")
        if a in ars and (row.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon"):
            by_ars.setdefault(a, []).append(row)
    matches = []
    for a, candidates in by_ars.items():
        first = candidates[0]
        if any(not shape(first["geometry"]).equals(shape(r["geometry"])) for r in candidates[1:]):
            continue
        row = dict(first)
        row.update(category=(result.get("kategorie") or {}).get("id"), kind="boundary_reference",
                   match_type="pvog_ars_boundary", territorial_match_verified=True,
                   case_competence_verified=False, geometry_completeness="reported_ars_at_query_point",
                   zustaendigkeits_ars=a, leika=leika,
                   pvog_organisation_ids=[f["organisation_id"] for f, aa in zuordnungen if a in aa],
                   evidence_url="https://produktportal.pvog.fitko.de/api/suchdienst/find-ars-by-oe-id-and-leika-id/")
        matches.append(row)
    if matches:
        z["matches"] = matches
        z["data_status"] = "pvog_ars_boundary_match"
        z["ars_verknuepfung"]["status"] = "gebietsreferenz_am_anfrageort"
        result["hinweise"].append("PVOG-Meldegebiet am Anfrageort, über ARS mit BKG-Verwaltungsgrenzen verknüpft; keine vollständige Abgrenzung des Fachbezirks oder Bestätigung der Einzelfallzuständigkeit.")
