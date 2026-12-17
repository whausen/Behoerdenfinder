"""Shared web/MCP display rules; never turn a general GemFA assignment into a service-specific confirmation."""
import re
import unicodedata


def normalname(value):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", str(value or "")).casefold()))


def office_name(value):
    return normalname(re.sub(r"\s*\(Hundesteuerstelle\)\s*$", "", str(value or ""), flags=re.I))


def gemfa_abgleich(gemfa, stellen):
    names = {office_name(f.get("name")) for f in (gemfa or {}).get("kandidaten") or []}
    names.discard("")
    if not names:
        return {"aktiv": False, "stellen": list(stellen), "abweichende": []}
    return {"aktiv": True,
            "stellen": [s for s in stellen if office_name(s.get("name")) in names],
            "abweichende": [s for s in stellen if office_name(s.get("name")) not in names]}


def sichere_online(leistung):
    """Conservative title screening, not proof of legal applicability."""
    det = (leistung or {}).get("details") or {}
    online = det.get("online") or {}
    title = normalname((leistung or {}).get("titel"))
    stop = {"anmelden", "beantragen", "anzeigen", "abmelden", "ummelden", "ändern",
            "erledigen", "online", "dienstleistung", "lassen", "einer", "eines", "einen",
            "einem", "antrag", "anmeldung", "beantragung", "erteilung", "erhalten",
            "verlängern", "bescheinigung", "ausstellen", "meldung"}
    tokens = {w for w in title.split() if len(w) >= 3 and w not in stop}
    out = []
    for link in online.get("links") or []:
        label = normalname(link.get("titel"))
        uri = link.get("uri") or link.get("url") or ""
        if not det.get("fallback") and uri.startswith(("https://", "http://")) and any(
                w in label.split() or (len(w) >= 4 and any(x.startswith(w) for x in label.split()))
                for w in tokens):
            out.append({**link, "uri": uri})
    return out


def online_bereinigen(leistung):
    det = (leistung or {}).get("details") or {}
    if "online" in det:
        links = sichere_online(leistung)
        det["online"] = {"moeglich": bool(links) or (not det.get("fallback") and (det.get("online") or {}).get("moeglich") is True), "links": links, "hinweis": None}


def berlin_hund_online(result):
    """Regional official service reference, not a generic guessed online link."""
    leistung = result.get("leistung") or {}
    standort = result.get("standort") or {}
    if standort.get("mehrdeutig") or "berlin" not in normalname(standort.get("anzeige_name")).split():
        return
    if not (13.08 < float(standort.get("lon") or 0) < 13.77 and 52.33 < float(standort.get("lat") or 0) < 52.68):
        return
    if normalname(leistung.get("titel")) not in {"hund anmelden", "hund steuerlich anmelden", "hundehaltung hund steuerlich anmelden"}:
        return
    det = leistung.setdefault("details", {})
    # The official portal confirms registration also fulfils the tax notification.
    online = det.setdefault("online", {})
    links = online.setdefault("links", [])
    uri = "https://service.berlin.de/dienstleistung/330785/"
    if not any(x.get("uri") == uri for x in links):
        links.append({"titel":"Hund im Berliner Hunderegister anmelden (amtliche Leistungsseite)",
                      "uri":uri,"quelle":"Service Berlin"})
    online["moeglich"] = True
    det["gefunden"] = True
    det["fallback"] = False
