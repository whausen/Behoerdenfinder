"""MCP-Anbindung an die bestehende LeBeZi-DEV-Anwendung."""

import math
import re
from urllib.parse import urlencode

import requests
import pvog
import pvog_vollstaendig as pv_full
import zustaendigkeit as zf

BACKEND = "http://127.0.0.1:8766"


def _post(pfad, daten):
    r = requests.post(
        BACKEND + pfad,
        json=daten,
        timeout=45,
    )
    r.raise_for_status()
    return r.json()


def _fachstelle(stelle):
    s = dict(stelle)
    art = str(s.get("adresstyp") or "").casefold()

    s["besuchbar"] = (
        True if art == "hausanschrift"
        else False if art == "postanschrift"
        else None
    )

    if s["besuchbar"] and s.get("adresse"):
        s["kartenlink"] = (
            "https://www.google.com/maps/search/?"
            + urlencode({
                "api": "1",
                "query": s["adresse"]
            })
        )

    return s


def finde_verwaltungsleistung(
    anliegen,
    adresse=None,
    lat=None,
    lon=None,
    geocoder="nominatim",
    geometrien=True,
):
    anliegen = (anliegen or "").strip()

    if not anliegen:
        raise ValueError("Bitte ein Anliegen angeben.")

    if not adresse and lat is None:
        raise ValueError("Bitte Adresse oder Koordinaten angeben.")

    if (lat is None) != (lon is None):
        raise ValueError("lat und lon gemeinsam angeben.")

    if lat is not None and not (
        math.isfinite(lat) and math.isfinite(lon)
        and -90 <= lat <= 90 and -180 <= lon <= 180
    ):
        raise ValueError("Ungültige Koordinaten.")

    if geocoder not in ("nominatim", "photon"):
        raise ValueError("Unbekannter Geocoder.")

    d = _post("/api/suche", {
        "anliegen": anliegen,
        "adresse": adresse,
        "lat": lat,
        "lon": lon,
        "geocoder": geocoder,
    })

    leistung = d.get("leistung") or {}
    standort = d.get("standort") or {}
    kategorie = d.get("kategorie") or {}
    z = d.get("zustaendigkeit") or {}

    leika = leistung.get("leistungsschluessel")
    matches = z.get("matches") or []

    fachstellen = []
    weitere_stellen = []
    onlinedienste = []
    zusatzinfos = []
    hinweise = list(d.get("hinweise") or [])

    weitere_pvog_stellen = 0
    pvog_statistik = None
    ars = None
    pvog_id = None

    # Amtliche Leistungsseite aus der Leistungsbeschreibung.
    portal = (leistung.get("details") or {}).get("portal") or []
    if portal:
        leistung["amtliche_url"] = portal[0].get("uri")

    # Bei fehlenden Flächen oder Näherungstreffern:
    # amtliche Fachstellen unabhängig von der Fläche abfragen.
    if z.get("fallback_used") or not matches or any(m.get("derived_spatial_match") for m in matches):
        kandidaten = [{
            "authority_name":
                kategorie.get("label") or kategorie.get("id")
        }]
    else:
        kandidaten = matches[:3]

    if standort and leika:
        for m in kandidaten:
            kontakt = m.get("kontakt") or {}
            zentrum = m.get("zentrum") or standort

            try:
                g = _post("/api/behoerde-details", {
                    "name": m.get("authority_name") or "",
                    "adresse": None,
                    "lat": zentrum.get("lat"),
                    "lon": zentrum.get("lon"),
                    "punkt": False,
                    "leika": leika,
                    "leistung_name": leistung.get("titel"),
                    "standort_lat": standort.get("lat"),
                    "standort_lon": standort.get("lon"),
                    "web": kontakt.get("web"),
                })
            except requests.RequestException:
                hinweise.append(
                    "Zusatzinformationen konnten nicht "
                    "vollständig abgerufen werden."
                )
                continue

            ars = g.get("ars") or ars
            pvog_id = g.get("pvog_leistung_id") or pvog_id

            stellen = g.get("fachstellen") or (
                [g["fachstelle"]] if g.get("fachstelle") else []
            )

            for f in stellen:
                f = _fachstelle(f)
                if f.get("rolle") in ("Zuständige Stelle", "Zuständige Stelle und Ansprechpunkt"):
                    if f not in fachstellen:
                        fachstellen.append(f)
                elif f not in weitere_stellen:
                    weitere_stellen.append(f)

            for o in g.get("online_dienste") or []:
                if o not in onlinedienste:
                    onlinedienste.append(o)

            zusatzinfos.append({
                "behoerde": m.get("authority_name"),
                "daten": g,
            })


    # Amtlichen ARS aus dem VG25-Gemeindetreffer verwenden.
    ars_kandidaten = {
        str((b.get("properties") or {}).get("ars"))
        for b in z.get("boundary_references") or []
        if b.get("source_id") == "vg25_gem"
        and re.fullmatch(
            r"[0-9]{12}",
            str((b.get("properties") or {}).get("ars"))
        )
    }

    if len(ars_kandidaten) == 1:
        ars = next(iter(ars_kandidaten))


    # Unabhängige Gemeindeermittlung über VG250.
    # Auch für Kategorien ohne eigene VG25-Grenzreferenz.
    if not ars and standort:
        try:
            erg = zf.finde_zustaendigkeit(
                lat=standort["lat"],
                lon=standort["lon"],
                typen=["gemeinde"]
            )

            rs = {
                str(t.get("attribute", {}).get("ars"))
                for e in erg.get("ergebnisse", [])
                if e.get("typ") == "gemeinde"
                for t in e.get("treffer", [])
                if re.fullmatch(
                    r"[0-9]{12}",
                    str(t.get("attribute", {}).get("ars"))
                )
            }

            if len(rs) == 1:
                ars = next(iter(rs))
                hinweise.append(
                    "ARS ergänzend über VG250 (BKG) ermittelt."
                )
            elif len(rs) > 1:
                hinweise.append(
                    "Gemeindezuordnung mehrdeutig."
                )

        except Exception:
            hinweise.append(
                "Ergänzende Gemeindeermittlung nicht verfügbar."
            )

    # Direkte PVOG-Abfrage mit exaktem LeiKa-Schlüssel,
    # falls die Webabfrage keine Fachstelle geliefert hat.
    if ars and leika:
        try:
            pv = pv_full.abfragen(ars, leika)
        except (pvog.PvogFehler, ValueError):
            pv = None
            hinweise.append(
                "Direkte PVOG-Abfrage nicht erfolgreich."
            )

        if pv:
            pvog_statistik = pv["statistik"]
            weitere_pvog_stellen = pvog_statistik[
                "organisationen_fehlend"
            ]

            # Direkte PVOG-Ergebnisse ersetzen die begrenzte
            # Web-Auswahl, wenn der Abruf vollständig war.
            if pvog_statistik["vollstaendig"]:
                fachstellen = [
                    f for f in fachstellen
                    if f.get("quelle") != "Portalverbund (PVOG)"
                ]
                weitere_stellen = [
                    f for f in weitere_stellen
                    if f.get("quelle") != "Portalverbund (PVOG)"
                ]

            if not pvog_statistik["vollstaendig"]:
                hinweise.append(
                    "PVOG-Organisationsabfrage unvollständig."
                )

            pl = pv.get("leistung") or {}
            pvog_id = pl.get("pvog_id") or pvog_id

            if pl.get("portal_url"):
                leistung["amtliche_url"] = pl["portal_url"]

            for stelle in pv.get("stellen") or []:
                a = stelle.get("anschrift") or {}

                f = {
                    "name": stelle.get("name"),
                    "rolle": stelle.get("rolle"),
                    "traeger": stelle.get("traeger"),
                    "adresse": ", ".join(
                        str(x) for x in
                        (a.get("strasse"), a.get("ort"))
                        if x
                    ),
                    "adresstyp": a.get("art"),
                    "lat": a.get("lat"),
                    "lon": a.get("lon"),
                    "telefon": stelle.get("telefon"),
                    "email": stelle.get("email"),
                    "web": stelle.get("web"),
                    "oeffnungszeiten":
                        stelle.get("oeffnungszeiten"),
                    "organisation_id": stelle.get("pvog_id"),
                    "quelle": "Portalverbund (PVOG)",
                    "leistung_id": stelle.get("leistung_id") or pvog_id,
                    "rolle_code": stelle.get("rolle_code"),
                    "zuordnungen": stelle.get("zuordnungen"),
                }

                f = _fachstelle({
                    k: v for k, v in f.items()
                    if v is not None
                })

                if f.get("rolle") in ("Zuständige Stelle", "Zuständige Stelle und Ansprechpunkt"):
                    if f not in fachstellen:
                        fachstellen.append(f)
                elif f not in weitere_stellen:
                    weitere_stellen.append(f)

            for o in pv.get("onlinedienste") or []:
                uri = o.get("url") or o.get("uri")
                if uri and not any(
                    x.get("uri") == uri
                    for x in onlinedienste
                ):
                    onlinedienste.append({
                        "titel": o.get("titel"),
                        "uri": uri
                    })

    if not fachstellen:
        hinweise.append(
            "Keine amtlich bestätigte Fachstelle ermittelt."
        )

    # Only use links from the matching regional LeiKa description; PVOG search
    # links may contain unrelated service links, pending explicit validation.
    det = leistung.get("details") or {}
    onlinedienste = [] if det.get("fallback") else [
        {"titel": o.get("titel"), "uri": o.get("uri") or o.get("url")}
        for o in (det.get("online") or {}).get("links") or []
        if o.get("uri") or o.get("url")
    ]
    # Online-Verfügbarkeit mit konkreten Diensten abgleichen.
    if onlinedienste:
        det = leistung.get("details") or {}
        online = det.setdefault("online", {})
        online["moeglich"] = True
        online["links"] = onlinedienste


    # Virtuelle Einheiten nicht als Anlaufstelle anzeigen.
    def bereinigen(stellen):
        out = []
        gesehen = set()

        for f in stellen:
            name = str(f.get("name") or "")

            if name.casefold().startswith("allzuständigkeit"):
                continue

            key = f.get("organisation_id") or (
                name, f.get("adresse")
            )

            if key not in gesehen:
                gesehen.add(key)
                out.append(f)

        return out

    fachstellen = bereinigen(fachstellen)
    weitere_stellen = bereinigen(weitere_stellen)
    abweichende_pvog = []
    gemfa = d.get("gemfa_adresse") or {}
    if gemfa.get("kandidaten"):
        try:
            ab = _post("/api/abgleich", {"gemfa_adresse": gemfa, "stellen": fachstellen})
            fachstellen = ab["stellen"]
            abweichende_pvog = ab["abweichende"]
            ab2 = _post("/api/abgleich", {"gemfa_adresse": gemfa, "stellen": weitere_stellen})
            weitere_stellen = ab2["stellen"]
            abweichende_pvog.extend(ab2["abweichende"])
        except (requests.RequestException, ValueError, KeyError):
            abweichende_pvog = fachstellen + weitere_stellen
            fachstellen, weitere_stellen = [], []
        if not fachstellen:
            hinweise.append("Keine mit GemFA übereinstimmende fachliche PVOG-Stelle bestätigt.")
        else:
            hinweise.append("PVOG-Anzeige anhand allgemeiner GemFA-Adressregeln eingegrenzt.")

    if len(fachstellen) > 1 or weitere_pvog_stellen:
        hinweise.append(
            "Mehrere amtlich zugeordnete Stellen. "
            "Keine eindeutige Einzelfallzuständigkeit "
            "allein aus der Reihenfolge ableiten."
        )

    if weitere_pvog_stellen:
        hinweise.append(
            f"PVOG enthält {weitere_pvog_stellen} "
            "weitere Organisationszuordnungen."
        )


    # Räumliche Sortierung nur nach belegten Hausanschriften.
    fachstellen = pv_full.sortiere_stellen(
        fachstellen, standort
    )
    weitere_stellen = pv_full.sortiere_stellen(
        weitere_stellen, standort
    )

    if any(
        f.get("entfernung_km") is not None
        for f in fachstellen + weitere_stellen
    ):
        hinweise.append(
            "Entfernungen sind Luftlinien vom geokodierten "
            "Ausgangspunkt. Nähe belegt keine Zuständigkeit."
        )

    # Keine ungesicherten Rohdaten an den KI-Client liefern.
    zusatzinfos = []

    # Nur tatsächlich relevante Geodatenquellen ausgeben.
    genutzt = {
        m.get("source_id") for m in matches
    } | {
        b.get("source_id")
        for b in z.get("boundary_references") or []
    }

    z["configured_sources"] = [
        q for q in z.get("configured_sources") or []
        if q.get("source_id") in genutzt
    ]

    # Näherungstreffer nicht als bestätigte Zuständigkeit ausgeben.
    if z.get("fallback_used") and fachstellen:
        hinweise = [
            h for h in hinweise
            if not h.startswith("Nahegelegener Standort.")
        ]

    if fachstellen and (z.get("fallback_used") or not matches):
        hinweise.append(
            "Amtliche fachliche Zuordnung vorhanden; "
            "keine belegte eigene Zuständigkeitsfläche."
        )

    # Geometrien standardmäßig liefern; bei explizitem Opt-out weglassen.
    if not geometrien:
        for m in matches:
            geom = m.get("geometry") or {}
            if geom.get("type") not in (None, "Point"):
                m["geometry_type"] = geom["type"]
                m["geometry"] = None

    return {
        "anliegen": anliegen,
        "status": d.get("status"),
        "leistung": leistung,
        "leika": leika,
        "ars": ars,
        "pvog_leistung_id": pvog_id,
        "standort": standort,
        "kategorie": kategorie,
        "gemfa_adresse": d.get("gemfa_adresse"),
        "finanzamtsgebiete_de": d.get("finanzamtsgebiete_de"),
        "abweichende_pvog_quellenhinweise": [{"name": f.get("name"), "organisation_id": f.get("organisation_id")} for f in abweichende_pvog],
        "pvog_abfrage": pvog_statistik,
        "entfernungsmethode": "Luftlinie (Haversine), km",
        "fachstellen": fachstellen,
        "weitere_ansprechstellen": weitere_stellen,
        "onlinedienste": onlinedienste,
        "raeumliche_zustaendigkeit": z,
        "zusatzinformationen": zusatzinfos,
        "hinweise": list(dict.fromkeys(hinweise)),
        "fehler": d.get("fehler"),
        "quelle": "LeBeZi – gemeinsames Web-Backend",
    }
