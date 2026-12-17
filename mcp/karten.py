"""Standardkonforme GeoJSON-Kartendaten für MCP."""

import math
import re
import unicodedata


KARTENHINWEIS = (
    "Nutze primär die eigene eingebettete Behördenfinder-MCP-App mit BKG TopPlusOpen. "
    "Sie zeichnet die gelieferten Point-, Polygon- und MultiPolygon-Features aus karten_geojson. "
    "Erzeuge keine zusätzliche reine Punktkarte als Ersatz für Zuständigkeitsflächen. "
    "Zuständigkeitsflächen als Flächen und nicht als Mittelpunkt darstellen. "
    "Nenne Anzahl, Geodatenquelle und Lizenz der Flächen getrennt von der Hintergrundkarte. "
    "Falls Flächen nicht visualisiert werden können, sage dies ausdrücklich. "
    "Nutze behoerdenstandorte für die standortbezogene Darstellung: mehrere Organisationen an derselben Anschrift als einen Standort ausgeben, weitere Organisationen aufklappbar oder kurz nennen. "
    "Die bevorzugte Anzeige ist keine amtliche Rangfolge; alle PVOG-Zuordnungen bleiben erhalten. "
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



def normalisierte_anschrift(value):
    # Hausnummernzusätze und Trennzeichen wie 12/14 bleiben erhalten.
    value = unicodedata.normalize("NFKC", str(value or "")).lower()
    value = re.sub(r"[,\s]+", " ", value).strip()
    return value


def _name(value):
    return " ".join(re.sub(r"[^\w]+", " ", str(value or "").lower()).split())


def _pvog(p):
    return p.get("quelle") == "Portalverbund (PVOG)" and p.get("rolle") in (
        "Zuständige Stelle", "Zuständige Stelle und Ansprechpunkt"
    )


def _distanz(a, b):
    lon1, lat1 = map(math.radians, a)
    lon2, lat2 = map(math.radians, b)
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 6371000 * 2 * math.asin(min(1, math.sqrt(h)))


def gruppiere_standorte(features):
    """Gleiche belegte Anschrift UND max. 25 m Abstand; keine fachliche Deduplikation."""
    gruppen = []
    for f in features:
        p = f["properties"]
        addr = normalisierte_anschrift(p.get("adresse"))
        # Nur ausreichend konkrete Anschriften gruppieren; ohne Hausnummer keine Annahme.
        konkret = bool(addr and re.search(r"\d", addr.split(" ", 1)[0] if " " not in addr else re.sub(r"\b\d{5}\b", "", addr)))
        gruppe = next((g for g in gruppen if konkret and g["adresse"] == addr
                       and all(_distanz(f["geometry"]["coordinates"], x["geometry"]["coordinates"]) <= 25
                               for x in g["features"])), None)
        if gruppe is None:
            gruppe = {"adresse": addr if konkret else None, "features": []}
            gruppen.append(gruppe)
        gruppe["features"].append(f)

    out = []
    for g in gruppen:
        fs = g["features"]
        def rang(f):
            p = f["properties"]
            n = _name(p.get("name"))
            # Nur sprachlich erkennbare Untereinheit bevorzugen; keine rechtliche Rangfolge.
            spezifisch = any(
                n.startswith(_name(x["properties"].get("name")) + " ")
                for x in fs if x is not f and _pvog(x["properties"])
                and _name(x["properties"].get("name"))
            )
            return (int(_pvog(p)), int(spezifisch))
        prim = max(fs, key=rang)
        orgs = [prim["properties"]] + [x["properties"] for x in fs if x is not prim]
        out.append(feature(prim["geometry"], {
            **prim["properties"],
            "organisationen": orgs,
            "anzahl_organisationen": len(orgs),
            "anzeigeprioritaet": "Darstellung, keine amtliche Rangfolge",
        }))
    return out


def erstelle_karte(ergebnis):
    features = []
    gesehen = set()
    stellen_features = []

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

            key = (s.get("organisation_id") or s.get("name"),
                   normalisierte_anschrift(s.get("adresse")),
                   tuple(geometry["coordinates"]))

            if key in gesehen:
                continue

            gesehen.add(key)

            adresse = s.get("adresse") or ", ".join(
                str(x) for x in (
                    anschrift.get("strasse"),
                    anschrift.get("ort"),
                ) if x
            )

            stellen_features.append(feature(geometry, {
                "typ": typ,
                "name": s.get("name"),
                "rang": rang,
                "adresse": adresse,
                "rolle": s.get("rolle"),
                "rolle_code": s.get("rolle_code"),
                "organisation_id": s.get("organisation_id"),
                "entfernung_km": s.get("entfernung_km"),
                "besuchbar": s.get("besuchbar"),
                "adresstyp": s.get("adresstyp"),
                "telefon": s.get("telefon"),
                "email": s.get("email"),
                "web": s.get("web"),
                "oeffnungszeiten": s.get("oeffnungszeiten"),
                "kartenlink": s.get("kartenlink"),
                "quelle": s.get("quelle") or s.get("quellen"),
                "einzelfallzustaendigkeit_bestaetigt": False,
            }))

    features.extend(gruppiere_standorte(stellen_features))

    # Ausschließlich belegte Zuständigkeitsflächen übernehmen.
    raum = ergebnis.get("raeumliche_zustaendigkeit") or {}

    for m in raum.get("matches") or []:
        geometry = m.get("geometry") or {}

        if geometry.get("type") not in (
            "Polygon", "MultiPolygon"
        ):
            continue

        if m.get("territorial_match_verified") is not True and m.get("derived_spatial_match") is not True:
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
            "territorial_match_verified": m.get("territorial_match_verified") is True,
            "derived_spatial_match": m.get("derived_spatial_match") is True,
            "geometry_status": m.get("geometry_status"),
            "einzelfallzustaendigkeit_bestaetigt": False,
        }))

    return {
        "type": "FeatureCollection",
        "features": features,
    }


def ergaenze_karte(ergebnis):
    geojson = erstelle_karte(ergebnis)

    ergebnis["karten_geojson"] = geojson
    ergebnis["behoerdenstandorte"] = [
        {"geometry": f["geometry"], **f["properties"]}
        for f in geojson["features"]
        if f["properties"]["typ"] in ("fachstelle", "ansprechpunkt", "behoerdenstandort")
    ]

    ergebnis["karten_metadaten"] = {
        "standard": "RFC 7946",
        "koordinatenreferenzsystem": "WGS84",
        "koordinatenreihenfolge": "longitude, latitude",
        "entfernungseinheit": "km",
        "entfernungsmethode": "Luftlinie",
        "anzahl_features": len(geojson["features"]),
        "anzahl_organisationen_an_standorten": sum(s["anzahl_organisationen"] for s in ergebnis["behoerdenstandorte"]),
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
