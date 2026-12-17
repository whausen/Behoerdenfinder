"""Standardkonforme GeoJSON-Kartendaten für MCP."""

import math


KARTENHINWEIS = (
    "Nutze primär die eigene eingebettete Behördenfinder-MCP-App mit BKG TopPlusOpen. "
    "Sie zeichnet die gelieferten Point-, Polygon- und MultiPolygon-Features aus karten_geojson. "
    "Erzeuge keine zusätzliche reine Punktkarte als Ersatz für Zuständigkeitsflächen. "
    "Zuständigkeitsflächen als Flächen und nicht als Mittelpunkt darstellen. "
    "Nenne Anzahl, Geodatenquelle und Lizenz der Flächen getrennt von der Hintergrundkarte. "
    "Falls Flächen nicht visualisiert werden können, sage dies ausdrücklich. "
    "Unterscheide Ausgangspunkt, Fachstellen, Ansprechpunkte "
    "und räumliche Gebietszuordnungen. "
    "Erfinde keine Standorte oder Zuständigkeitsflächen. "
    "Räumliche Nähe belegt keine rechtliche Zuständigkeit. "
    "Falls die MCP-App nicht unterstützt wird, verlinke die DEV-Webanwendung "
    "und bitte darum, Anliegen und Adresse dort erneut einzugeben. "
    "Standort-Kartenlinks sind kein Ersatz für die Fläche."
)


def punkt(lat, lon):
    try:
        lat = float(lat)
        lon = float(lon)

        if (
            math.isfinite(lat)
            and math.isfinite(lon)
            and -90 <= lat <= 90
            and -180 <= lon <= 180
        ):
            return {
                "type": "Point",
                "coordinates": [lon, lat],
            }

    except (ValueError, TypeError):
        pass

    return None


def feature(geometry, properties):
    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            k: v for k, v in properties.items()
            if v is not None
        },
    }


def erstelle_karte(ergebnis):
    features = []
    gesehen = set()

    standort = (
        ergebnis.get("standort")
        or ergebnis.get("ort")
        or {}
    )

    geometry = punkt(
        standort.get("lat"),
        standort.get("lon")
    )

    if geometry:
        features.append(feature(geometry, {
            "typ": "ausgangspunkt",
            "name": (
                standort.get("anzeige_name")
                or standort.get("gefunden_als")
                or "Ausgangspunkt"
            ),
            "genauigkeit": standort.get("genauigkeit"),
            "quelle": standort.get("quelle"),
        }))

    for feld, typ in (
        ("fachstellen", "fachstelle"),
        ("weitere_ansprechstellen", "ansprechpunkt"),
        ("stellen", "behoerdenstandort"),
    ):
        for rang, s in enumerate(
            ergebnis.get(feld) or [], 1
        ):
            if s.get("besuchbar") is False:
                continue

            anschrift = s.get("anschrift") or {}

            if not isinstance(anschrift, dict):
                anschrift = {}

            if str(
                s.get("adresstyp")
                or anschrift.get("art")
                or ""
            ).casefold() == "postanschrift":
                continue

            geometry = punkt(
                s.get("lat", anschrift.get("lat")),
                s.get("lon", anschrift.get("lon")),
            )

            if not geometry:
                continue

            key = s.get("organisation_id") or (
                s.get("name"),
                tuple(geometry["coordinates"]),
            )

            if key in gesehen:
                continue

            gesehen.add(key)

            adresse = s.get("adresse") or ", ".join(
                str(x) for x in (
                    anschrift.get("strasse"),
                    anschrift.get("ort"),
                ) if x
            )

            features.append(feature(geometry, {
                "typ": typ,
                "name": s.get("name"),
                "rang": rang,
                "adresse": adresse,
                "rolle": s.get("rolle"),
                "rolle_code": s.get("rolle_code"),
                "organisation_id": s.get("organisation_id"),
                "entfernung_km": s.get("entfernung_km"),
                "besuchbar": s.get("besuchbar"),
                "telefon": s.get("telefon"),
                "email": s.get("email"),
                "web": s.get("web"),
                "oeffnungszeiten": s.get("oeffnungszeiten"),
                "kartenlink": s.get("kartenlink"),
                "quelle": s.get("quelle") or s.get("quellen"),
                "einzelfallzustaendigkeit_bestaetigt": False,
            }))

    # Ausschließlich belegte Zuständigkeitsflächen übernehmen.
    raum = ergebnis.get("raeumliche_zustaendigkeit") or {}

    for m in raum.get("matches") or []:
        geometry = m.get("geometry") or {}

        if geometry.get("type") not in (
            "Polygon", "MultiPolygon"
        ):
            continue

        if m.get("territorial_match_verified") is not True:
            continue

        if not geometry.get("coordinates"):
            continue

        features.append(feature({
            "type": geometry["type"],
            "coordinates": geometry["coordinates"],
        }, {
            "typ": "zustaendigkeitsflaeche",
            "name": m.get("authority_name"),
            "quelle": m.get("source_id"),
            "quellenvermerk": m.get("attribution"),
            "lizenz": m.get("license"),
            "evidence_url": m.get("evidence_url"),
            "datenabruf": m.get("fetched_at"),
            "match_type": m.get("match_type"),
            "territorial_match_verified": True,
            "einzelfallzustaendigkeit_bestaetigt": False,
        }))

    return {
        "type": "FeatureCollection",
        "features": features,
    }


def ergaenze_karte(ergebnis):
    geojson = erstelle_karte(ergebnis)

    ergebnis["karten_geojson"] = geojson

    ergebnis["karten_metadaten"] = {
        "standard": "RFC 7946",
        "koordinatenreferenzsystem": "WGS84",
        "koordinatenreihenfolge": "longitude, latitude",
        "entfernungseinheit": "km",
        "entfernungsmethode": "Luftlinie",
        "anzahl_features": len(geojson["features"]),
        "anzahl_zustaendigkeitsflaechen": sum(
            f["properties"]["typ"] == "zustaendigkeitsflaeche"
            for f in geojson["features"]
        ),
        "anzahl_behoerdenstandorte": sum(
            f["properties"]["typ"] in (
                "fachstelle",
                "ansprechpunkt",
                "behoerdenstandort",
            )
            for f in geojson["features"]
        ),
        "informationsdienst": (
            "https://behoerdenfinder-dev.hack4gdi.de"
        ),
        "kartenanwendung": "Behördenfinder MCP-App / Leaflet / BKG TopPlusOpen",
        "web_fallback": "https://behoerdenfinder-dev.hack4gdi.de/",
        "hinweis": KARTENHINWEIS,
    }

    return ergebnis
