"""Shared web/MCP display rules; never turn a general GemFA assignment into a service-specific confirmation."""
import re
import unicodedata


def normalname(value):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", str(value or "")).casefold()))


def gemfa_abgleich(gemfa, stellen):
    names = {normalname(f.get("name")) for f in (gemfa or {}).get("kandidaten") or []}
    names.discard("")
    if not names:
        return {"aktiv": False, "stellen": list(stellen), "abweichende": []}
    return {"aktiv": True,
            "stellen": [s for s in stellen if normalname(s.get("name")) in names],
            "abweichende": [s for s in stellen if normalname(s.get("name")) not in names]}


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
        det["online"] = {"moeglich": bool(links), "links": links, "hinweis": None}
