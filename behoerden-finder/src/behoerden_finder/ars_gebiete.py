"""Explicit service-specific PVOG ARS linked to existing local BKG boundaries."""
from concurrent.futures import ThreadPoolExecutor
import re
import unicodedata

ROLES = {"Zuständige Stelle", "Zuständige Stelle und Ansprechpunkt"}
LAYERS = ("vg25_gem", "vg25_vwg", "vg25_krs", "vg25_rbz")


def vwg_quellschluessel(ars):
    """PVOG 12-digit ARS for actual associations -> VG25 9-digit ARS."""
    return sorted({a[:9] for a in ars if isinstance(a, str)
                   and re.fullmatch(r"[0-9]{5}5[0-9]{3}000", a)})


def pvog_ars(row):
    """Convert only genuine VG25 association keys, never municipality prefixes."""
    key = (row.get("properties") or {}).get("ars")
    if (row.get("source_id") == "vg25_vwg" and isinstance(key, str)
            and re.fullmatch(r"[0-9]{5}5[0-9]{3}", key)):
        return key + "000"
    return key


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
            WHERE b.source_id=ANY(%s::text[])
              AND (b.properties->>'ars'=ANY(%s::text[])
                   OR (b.source_id='vg25_vwg' AND b.properties->>'ars'=ANY(%s::text[])))
              AND b.geom && p.geom AND ST_Covers(b.geom,p.geom)
            ORDER BY b.source_id,b.source_key""", (lon, lat, list(LAYERS), list(ars), vwg_quellschluessel(ars))).fetchall()


def normalname(name):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", str(name or "")).casefold()))


def fachkategorie(stellen):
    """Conservative inference from explicit organisation names, not an official classification."""
    muster = {"finanzamt": r"^finanzamt\b", "amtsgericht": r"^amtsgericht\b",
              "landgericht": r"^landgericht\b", "verwaltungsgericht": r"^verwaltungsgericht\b",
              "standesamt": r"^standesamt\b", "jobcenter": r"^jobcenter\b",
              "arbeitsagentur": r"^agentur für arbeit\b", "gesundheitsamt": r"^gesundheitsamt\b",
              "jugendamt": r"^jugendamt\b", "auslaenderbehoerde": r"^ausländerbehörde\b",
              "familienkasse": r"^familienkasse\b", "staatsanwaltschaft": r"^staatsanwaltschaft\b",
              "zoll": r"^hauptzollamt\b"}
    gruppen = [{k for k, m in muster.items() if re.search(m, normalname(f.get("name")))} for f in stellen]
    if gruppen and all(len(g) == 1 and g == gruppen[0] for g in gruppen):
        return next(iter(gruppen[0]))
    return None


def passende_fachflaechen(result, fach, category, dsn, resolve_fn=None):
    if resolve_fn is None:
        from behoerden_resolver.resolver import resolve as resolve_fn
    s = result["standort"]
    z = resolve_fn(category, s["lon"], s["lat"], dsn=dsn, backend="local", point_fallback=False)
    names = {normalname(f.get("name")) for f in fach}
    # Require explicit matching organisation name, not merely a polygon in the same category.
    rows = [m for m in z.get("matches") or [] if m.get("territorial_match_verified") is True
            and normalname(m.get("authority_name")) in names
            and (m.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon")]
    if not rows:
        return None
    return {**z, "matches": rows, "fallback_used": False}


def ergaenze(result, pvog, dsn=None, gebiete=lokale_gebiete, resolve_fn=None):
    z = result.get("zustaendigkeit")
    s = result.get("standort") or {}
    leika = (result.get("leistung") or {}).get("leistungsschluessel")
    if not isinstance(z, dict) or not leika or not s or pvog is None:
        return
    vorhandene_flaeche = any(m.get("territorial_match_verified") is True or
           (m.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon")
           for m in z.get("matches") or [])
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
    kat = result.get("kategorie") or {}
    neue_kat = fachkategorie(fach)
    if neue_kat and neue_kat != kat.get("id") and kat.get("quelle") != "vorgegeben":
        from behoerden_resolver.catalog import category
        result["kategorie"] = {**kat, "id": neue_kat, "label": category(neue_kat)["label"],
                               "quelle": "pvog_organisation", "urspruengliche_kategorie": kat}
        try:
            fachz = passende_fachflaechen(result, fach, neue_kat, dsn, resolve_fn)
        except Exception:
            fachz = None
        if fachz:
            result["zustaendigkeit"] = fachz
            result["hinweise"] = [h for h in result.get("hinweise") or [] if not h.startswith("Nahegelegener Standort.")]
            result["hinweise"].append("Fachfläche mit PVOG-Organisationsnamen abgeglichen; keine Bestätigung der Einzelfallzuständigkeit.")
            return
        vorhandene_flaeche = False
    if vorhandene_flaeche:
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
        a = pvog_ars(row)
        if a in ars and (row.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon"):
            by_ars.setdefault(a, []).append(row)
    matches = []
    for a, candidates in by_ars.items():
        first = candidates[0]
        if any(not shape(first["geometry"]).equals(shape(r["geometry"])) for r in candidates[1:]):
            continue
        row = dict(first)
        original_ars = (row.get("properties") or {}).get("ars")
        if row.get("source_id") == "vg25_vwg":
            bez = str((row.get("properties") or {}).get("bez") or "").strip()
            name = row.get("authority_name") or ""
            if bez and bez != "--" and not normalname(name).startswith(normalname(bez) + " "):
                row["authority_name"] = f"{bez} {name}".strip()
        row.update(vg25_ars=original_ars,
                   ars_match_method="vg25_vwg_zero_padded" if original_ars != a else "exact",
                   category=(result.get("kategorie") or {}).get("id"), kind="boundary_reference",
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
