"""Vollständige PVOG-Organisationsabfrage für LeBeZi."""

from concurrent.futures import ThreadPoolExecutor
import math
import re

import pvog


def koordinaten(lat, lon):
    try:
        lat, lon = float(lat), float(lon)
        if (
            math.isfinite(lat)
            and math.isfinite(lon)
            and -90 <= lat <= 90
            and -180 <= lon <= 180
        ):
            return lat, lon
    except (ValueError, TypeError):
        pass
    return None


def entfernung_km(lat1, lon1, lat2, lon2):
    a = koordinaten(lat1, lon1)
    b = koordinaten(lat2, lon2)

    if a is None or b is None:
        return None

    p1, l1 = map(math.radians, a)
    p2, l2 = map(math.radians, b)

    h = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2)
        * math.sin((l2 - l1) / 2) ** 2
    )

    return round(
        6371.0088 * 2 * math.asin(
            math.sqrt(min(1.0, max(0.0, h)))
        ),
        2
    )


def sortiere_stellen(stellen, standort):
    for s in stellen:
        s["entfernung_km"] = (
            entfernung_km(
                standort.get("lat"),
                standort.get("lon"),
                s.get("lat"),
                s.get("lon"),
            )
            if s.get("besuchbar") is True
            else None
        )

    return sorted(
        stellen,
        key=lambda s: (
            s["entfernung_km"] is None,
            s["entfernung_km"]
            if s["entfernung_km"] is not None
            else float("inf"),
            str(s.get("name") or "").casefold(),
        )
    )


def abfragen(ars, leika):
    if not re.fullmatch(r"[0-9]{12}", ars or ""):
        raise ValueError("Ungültiger ARS")
    if not re.fullmatch(r"[0-9]{14}", leika or ""):
        raise ValueError("Ungültiger LeiKa")

    beschreibungen = {}
    organisationen = {}
    virtuell = set()
    online = {}
    fehler = []
    vollstaendig = False

    # Alle Seiten der Leistungsbeschreibungen untersuchen.
    for page in range(20):
        data = pvog._get(
            "/v3/servicedescriptions/leikaid",
            leikaIds=leika,
            ars=ars,
            size=50,
            page=page,
        )

        if not isinstance(data, dict):
            fehler.append("Unerwartete PVOG-Suchantwort")
            break

        content = data.get("content") or []
        neu = 0

        for lb in content:
            lid = lb.get("id")
            if lid and lid not in beschreibungen:
                beschreibungen[lid] = lb
                neu += 1

        if (
            data.get("last") is True
            or not content
            or (
                data.get("totalPages") is not None
                and page + 1 >= int(data["totalPages"])
            )
        ):
            vollstaendig = True
            break

        if neu == 0:
            fehler.append("PVOG-Seite wiederholt sich")
            break

    if not vollstaendig:
        fehler.append(
            "Vollständigkeit der Leistungsbeschreibungen "
            "nicht bestätigt"
        )

    def online_sammeln(data):
        for o in pvog._onlinedienste(data):
            if o.get("url"):
                online[o["url"]] = o

    for lid, lb in beschreibungen.items():
        online_sammeln(lb)

        try:
            det = pvog._get(
                f"/v6/servicedescriptions/{lid}/detail",
                ars=ars
            )

            if not isinstance(det, dict) or not det:
                raise ValueError("Leistungsdetails fehlen")

            online_sammeln(det)

            for o in det.get("organisations") or []:
                oid = o.get("id")

                if not oid:
                    fehler.append(
                        "Organisation ohne PVOG-ID"
                    )
                    continue

                name = str(o.get("title") or "")

                if name.casefold().startswith(
                    "allzuständigkeit"
                ):
                    virtuell.add(oid)
                    continue

                eintrag = organisationen.setdefault(
                    oid, {
                        "zuordnungen": [],
                        "organisation": o,
                    }
                )

                eintrag["zuordnungen"].append({
                    "leistung_id": lid,
                    "rolle": o.get("role") or {},
                })

        except (pvog.PvogFehler, ValueError) as exc:
            fehler.append(
                f"Leistungsdetails nicht verfügbar: {lid}"
            )

    def details(item):
        oid, eintrag = item
        zuordnungen = eintrag["zuordnungen"]

        # Zuständigkeitsrollen vor reinen Ansprechpunkten.
        zuordnungen = sorted(
            zuordnungen,
            key=lambda x: {
                "01": 0, "02": 1, "03": 2
            }.get(x["rolle"].get("code"), 3)
        )

        for zuordnung in zuordnungen:
            lid = zuordnung["leistung_id"]
            rolle = zuordnung["rolle"]

            try:
                raw = pvog._get(
                    "/v5/organisationunits/detail",
                    q=oid,
                    ars=ars,
                    lbId=lid,
                )

                if not isinstance(raw, dict) or not raw:
                    continue

                raw = dict(raw)
                raw.setdefault("id", oid)
                raw.setdefault(
                    "title",
                    eintrag["organisation"].get("title")
                )

                s = pvog.stelle_aus_oe(raw, rolle)

                s["pvog_id"] = oid
                s["rolle_code"] = rolle.get("code")
                s["leistung_id"] = lid
                s["zuordnungen"] = zuordnungen

                return oid, s

            except (
                pvog.PvogFehler,
                ValueError,
                TypeError,
                KeyError,
            ):
                continue

        return oid, None

    stellen = []
    fehlende_ids = []

    with ThreadPoolExecutor(max_workers=4) as pool:
        for oid, s in pool.map(
            details, organisationen.items()
        ):
            if s is None:
                fehlende_ids.append(oid)
            else:
                stellen.append(s)

    statistik = {
        "leistungsbeschreibungen":
            len(beschreibungen),
        "organisationen_gesamt":
            len(organisationen),
        "virtuelle_organisationen_ausgeschlossen":
            len(virtuell),
        "organisationen_abgerufen":
            len(stellen),
        "organisationen_fehlend":
            len(fehlende_ids),
        "fehlende_organisation_ids":
            fehlende_ids,
        "vollstaendig":
            vollstaendig
            and not fehler
            and not fehlende_ids,
        "fehler": fehler,
    }

    lb = next(iter(beschreibungen.values()), {})
    portal = next(
        (
            p.get("uri")
            for p in lb.get("sourcePortals") or []
            if p.get("uri")
        ),
        None
    )

    return {
        "leistung": {
            "name": lb.get("name"),
            "pvog_id": lb.get("id"),
            "leika": leika,
            "portal_url": portal,
        },
        "stellen": stellen,
        "onlinedienste": list(online.values()),
        "statistik": statistik,
    }
