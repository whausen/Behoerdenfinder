
"""Gemeinsamer Quellenabgleich der allgemeinen Finanzamtszustaendigkeit."""

import math
import re

from functools import lru_cache

from .gemfa_adresse import (
    ergaenze as gemfa_ergaenze,
    export_path,
    load_export,
    hausnummer
)

from .gemfa_normalisierung import (
    StreetIndex,
    export_street_index,
    match_address,
    literal_key
)

from .gemfa_referenz import (
    load_reference, compare_sources
)


@lru_cache(maxsize=2)
def gemfa_index(root):

    from .gemfa_flaechen import index_rules

    return index_rules(root)


@lru_cache(maxsize=16)
def municipal_street_index(reference):

    return StreetIndex(
        (record["plz"], record["strasse"])
        for rows in reference.index.values()
        for record, rule in rows
    )


def gemeindeschluessel(result, dsn=None):

    s = result.get("standort") or {}

    if s.get("mehrdeutig"):
        return None

    existing = str(
        s.get("ags") or result.get("ags") or ""
    )

    if re.fullmatch(r"[0-9]{8}", existing):
        return existing

    lat = s.get("lat")
    lon = s.get("lon")

    if lat is None:
        lat = s.get("latitude")

    if lon is None:
        lon = s.get("longitude")

    try:

        lat = float(lat)
        lon = float(lon)

    except (TypeError, ValueError):
        return None

    if not (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90 <= lat <= 90
        and -180 <= lon <= 180
    ):
        return None

    from behoerden_resolver.db import connect

    try:

        with connect(dsn) as conn:

            conn.execute("SET TRANSACTION READ ONLY")

            rows = conn.execute("""
                SELECT DISTINCT properties->>'ags' AS ags
                FROM behoerden.boundaries

                WHERE source_id='vg25_gem'

                  AND ST_Covers(
                      geom,
                      ST_SetSRID(ST_Point(%s,%s),4326)
                  )
            """, (lon, lat)).fetchall()

            conn.rollback()

        codes = {
            str(row["ags"])
            for row in rows
            if re.fullmatch(
                r"[0-9]{8}",
                str(row["ags"] or "")
            )
        }

        return next(iter(codes)) if len(codes) == 1 else None

    except Exception:

        # Keine Gemeinde erfinden, falls die DB nicht erreichbar ist.
        return None


def resolve_address(
    root, ags, plz, street, number,
    reference=None
):

    from .gemfa_flaechen import assign

    index, offices = gemfa_index(root)

    gemfa = assign(
        index, offices, plz, street, number,
        ags=ags
    )

    selected, method = index.streets.find(
        plz, street, ags
    )

    gemfa_data = {
        "source": "GemFA (BZSt)",
        "bufa_nr": gemfa[0] if gemfa else None,
        "name": gemfa[1] if gemfa else None,
        "street_reference": selected,
        "normalization": method
    }

    if reference is None and ags:

        reference = load_reference(ags)

    municipal = (
        reference.resolve(plz, street, number)
        if reference is not None
        else None
    )

    comparison = compare_sources(
        gemfa_data["bufa_nr"], municipal
    )

    # Nur kommunale Kandidaten nicht als eindeutiges
    # Ergebnis zurueckgeben.
    if comparison["status"] == "kommunaler_zuordnungskandidat":

        comparison["candidate_bufa_nr"] = comparison["bufa_nr"]
        comparison["bufa_nr"] = None

    # Abweichende amtliche PLZ dokumentieren,
    # aber nicht stillschweigend korrigieren.
    if municipal and municipal.get("postal_code"):

        if str(municipal["postal_code"]) != str(plz):

            comparison["status"] = "plz_abweichung"
            comparison["bufa_nr"] = None

    return {
        "ags": ags,
        "plz": plz,
        "strasse": street,
        "hausnummer": number,
        "gemfa": gemfa_data,
        "kommunal": municipal,
        "vergleich": comparison,
        "allgemeine_adresszuordnung_eindeutig": bool(
            comparison.get("bufa_nr")
        ),
        "verbindliche_zuordnung": False
    }


def ergaenze(result, dsn=None):

    if (result.get("kategorie") or {}).get("id") != "finanzamt":
        return

    standort = result.get("standort") or {}

    if standort.get("mehrdeutig"):
        gemfa_ergaenze(result)
        return

    ags = gemeindeschluessel(result, dsn)

    if ags and result.get("standort") is not None:
        result["standort"]["ags"] = ags

    gemfa_ergaenze(result)

    info = result.get("gemfa_adresse")

    if not info:
        return

    info["ags"] = ags

    plz = info.get("plz")

    if not re.fullmatch(r"[0-9]{5}", str(plz or "")):
        return

    path = export_path()

    if path is None or not path.is_file():
        return

    root = load_export(
        str(path), path.stat().st_mtime_ns
    )

    raw = result.get("adresse") or ""

    try:

        reference = load_reference(ags) if ags else None

    except (OSError, ValueError, KeyError) as exc:

        info["referenz_status"] = "nicht_verfuegbar"
        info["referenz_fehler"] = type(exc).__name__

        return

    metadata=standort.get('adressdaten') or {}
    municipal_address=metadata.get('municipal_street_reference')
    if municipal_address and metadata.get('ags')==ags and standort.get('genauigkeit')=='hausnummer':
        if metadata.get('municipal_postal_conflict'):
            info.update(status='plz_abweichung',allgemeine_adresszuordnung_eindeutig=False,kandidaten=[])
            return
        from .gemfa_adresse import adresskandidaten
        street=municipal_address['street']
        number=str(metadata.get('hausnummer') or '')+str(metadata.get('hausnummerzusatz') or '')
        plz=municipal_address['plz']
        if hausnummer(number):
            comparison=resolve_address(root,ags,plz,street,number,reference=reference)
            candidates=adresskandidaten(root,plz,street,number,ags=ags)
            unique=comparison['allgemeine_adresszuordnung_eindeutig']
            info.update(plz=plz,strasse=street,hausnummer=number,quellenabgleich=comparison,
                        kommunale_strassenreferenz=municipal_address,kandidaten=candidates,
                        allgemeine_adresszuordnung_eindeutig=unique)
            info['allgemeine_adresszuordnung_eindeutig']=unique
            info['status']='adressregel_eindeutig' if unique else comparison['vergleich']['status']
            return

    g = match_address(
        export_street_index(root, plz),
        plz, raw, ags
    )

    m = (
        match_address(
            municipal_street_index(reference),
            plz, raw, ags
        )
        if reference is not None else None
    )

    if g and m:

        if (
            literal_key(g[0]) != literal_key(m[0])
            or hausnummer(g[1]) != hausnummer(m[1])
        ):

            info["quellenabgleich"] = {
                "vergleich": {
                    "status": "adresse_mehrdeutig",
                    "bufa_nr": None
                }
            }

            info["allgemeine_adresszuordnung_eindeutig"] = False

            return

    parsed = g or m

    if parsed:

        street, number = parsed[:2]

    else:

        street = (
            info.get("strasse_original")
            or info.get("strasse")
        )

        number = info.get("hausnummer")

    if not street or not hausnummer(number):
        return

    comparison = resolve_address(
        root, ags, plz, street, number,
        reference=reference
    )

    info["quellenabgleich"] = comparison

    status = comparison["vergleich"]["status"]

    if status in ("quellenkonflikt", "plz_abweichung"):

        info["status"] = status

        info["allgemeine_adresszuordnung_eindeutig"] = False
