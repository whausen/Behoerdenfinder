"""Conservative address candidate search in the existing official GEMFA export.

Never constructs jurisdiction polygons, never treats an address candidate as
proof of service-specific jurisdiction. Unknown rule fields remain unresolved.
"""
import gzip
import io
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from .ars_gebiete import normalname
from .gemfa_normalisierung import export_street_index, match_address

SOURCE = "https://bzst.de/DE/Service/Behoerdenwegweiser/Finanzamtsuche/GemFa/finanzamtsuche_node.html"
ROOT_TAG = "{http://www.itzbund.de/GEMFA/Export/01}GemfaExport"


def export_path():
    explicit = os.environ.get("GEMFA_EXPORT")
    if explicit:
        return Path(explicit)
    current=Path('/opt/behoerdenfinder-dev/geodaten/adressen/finanzaemter/gemfa/current/gemfa.xml')
    if current.is_file():
        import hashlib, json
        manifest=json.loads((current.parent/'manifest.json').read_text())
        if hashlib.sha256(current.read_bytes()).hexdigest()!=manifest['xml_sha256']:
            raise ValueError('GemFA snapshot checksum mismatch')
        return current
    for parent in Path(__file__).resolve().parents:
        folder = parent / "behoerden-resolver/data/snapshots"
        candidates = sorted(folder.glob("gemfa_vg25--*/raw/gemfa.gz"), reverse=True)
        if candidates:
            return candidates[0]
    return None


@lru_cache(maxsize=2)
def load_export(path, mtime):
    if Path(path).stat().st_size > 100_000_000:
        raise ValueError("GEMFA export too large")
    data = Path(path).read_bytes()
    if data.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            data = stream.read(100_000_001)
    if len(data) > 100_000_000:
        raise ValueError("GEMFA export too large")
    if data.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [x for x in archive.infolist() if x.filename.lower().endswith(".xml")]
            if len(members) != 1 or members[0].file_size > 100_000_000:
                raise ValueError("Unexpected GEMFA archive")
            data = archive.read(members[0])
    root = ET.fromstring(data)
    if root.tag != ROOT_TAG:
        raise ValueError("Unbekanntes GEMFA-Schema")
    return root


def hausnummer(value):
    m = re.fullmatch(r"(\d+)\s*([a-z]?)", str(value or "").strip().casefold())
    return (int(m[1]), m[2]) if m else None


def regel_passt(e, nummer):
    """Match GemFA address rules conservatively.

    DEV 0.8.0:
    Ende is interpreted as an open upper boundary.
    HausNrVon without HausNrBis is interpreted as
    one exact house number, inferred from source data.
    """
    art = e.get("HausNrArt")
    if art not in ("B", "G", "U", None):
        return None

    raw_lo = (e.get("HausNrVon") or "").strip()
    raw_hi = (e.get("HausNrBis") or "").strip()

    if art is None and (
        e.get("Strasse") or raw_lo or raw_hi
    ):
        return None

    lo = hausnummer(raw_lo)
    hi = hausnummer(raw_hi)

    open_end = raw_hi.casefold() == "ende"

    if raw_lo and lo is None:
        return None

    if raw_hi and hi is None and not open_end:
        return None

    if raw_hi and lo is None:
        return None

    if lo is not None and hi is not None and lo > hi:
        return None

    if art == "G" and nummer[0] % 2:
        return False

    if art == "U" and nummer[0] % 2 == 0:
        return False

    if open_end:
        return nummer >= lo

    if lo is not None and not raw_hi:
        return nummer == lo

    return (
        (lo is None or nummer >= lo)
        and (hi is None or nummer <= hi)
    )


def adresskandidaten(root, plz, strasse=None, nummer=None, ags=None):
    """Return offices with matching or unresolved address rules; never infer special competence."""
    if not re.fullmatch(r"[0-9]{5}", plz or ""):
        return []
    offices = {f.get("FinanzbehoerdeId"): f for f in root.findall("{*}FinanzamtListe/{*}Finanzamt")}
    ids = {}

    if strasse:
        selected, method = export_street_index(root, plz).find(
            plz, strasse, ags
        )
        if method in ("strassenname_mehrdeutig", "alias_mehrdeutig"):
            return []
        if selected:
            strasse = selected

    nummer = hausnummer(nummer)
    for e in root.findall("{*}AdressezustaendigkeitListe/*"):
        if e.get("PLZ") != plz:
            continue
        street = e.get("Strasse")
        if strasse and street and normalname(street) != normalname(strasse):
            continue
        ref = e.get("FinanzamtRef")
        if ref in offices:
            status = regel_passt(e, nummer) if nummer and strasse else None
            if status is not False:
                ids.setdefault(ref, []).append(status)
    out = []
    for ref in sorted(ids):
        office = offices[ref]
        name = (office.get("Name") or "").strip()
        if not name:
            continue
        if not name.casefold().startswith("finanzamt"):
            name = "Finanzamt " + name
        out.append({"name": name, "gemfa_id": ref, "bufa_nr": office.get("BuFaNr"),
                    "regel_eindeutig": bool(ids[ref]) and all(x is True for x in ids[ref])})
    return out


def ergaenze(result):
    if (result.get("kategorie") or {}).get("id") != "finanzamt":
        return
    z = result.get("zustaendigkeit") or {}
    if any(m.get("territorial_match_verified") is True and
           m.get("match_type") != "pvog_ars_boundary" for m in z.get("matches") or []):
        return
    s = result.get("standort") or {}
    info = {"quelle": "GemFA (BZSt)", "url": SOURCE, "status": "adresse_erforderlich",
            "kandidaten": [], "verbindliche_zuordnung": False}
    result["gemfa_adresse"] = info
    text = s.get("anzeige_name") or result.get("adresse") or ""
    if not re.search(r"(?<!\d)[0-9]{5}(?!\d)", text):
        text = result.get("adresse") or text
    if s.get("mehrdeutig"):
        return
    plzs = set(re.findall(r"(?<!\d)[0-9]{5}(?!\d)", text))
    if len(plzs) != 1 or s.get("genauigkeit") == "ort" and not re.search(r"(?<!\d)[0-9]{5}(?!\d)", result.get("adresse") or ""):
        return
    plz = next(iter(plzs))
    street, nummer = None, None
    # Match against actual street names in the export, rather than assuming
    # that the first comma-separated component is a street.
    # House numbers must come from the supplied address, not a street centroid.
    raw = result.get("adresse") or text
    path = export_path()
    if path is None or not path.is_file():
        info["status"] = "rohexport_fehlt"
        return
    try:
        root = load_export(str(path), path.stat().st_mtime_ns)
        street_names = {e.get("Strasse") for e in root.findall("{*}AdressezustaendigkeitListe/*")
                        if e.get("PLZ") == plz and e.get("Strasse")}
        found = []
        for name in sorted(street_names):
            pattern = r"(?<!\w)" + re.escape(name) + r"(?!\w)(?:\s+(\d{1,4}\s*[a-zA-Z]?)(?!\w))?"
            m = re.search(pattern, raw, re.IGNORECASE)
            if m:
                found.append((name, m[1]))
        ags = s.get("ags") or result.get("ags")

        normalized_match = match_address(
            export_street_index(root, plz), plz, raw, ags
        )

        if normalized_match:
            original, nummer, street, method = normalized_match
            info["strasse_original"] = original
            info["normalisierung"] = method

        elif len(found) == 1:
            street, nummer = found[0]
            info["normalisierung"] = "direkt" 
        if not street:
            # Nominatim may return a normalized street spelling; don't use
            # inferred house numbers from geocoding.
            normalized = [(name, None) for name in street_names if re.search(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE)]
            if len(normalized) == 1:
                street, nummer = normalized[0]
        info["kandidaten"] = adresskandidaten(root, plz, street, nummer)
        info["hausnummer"] = nummer
        eindeutige_regel = bool(street and hausnummer(nummer) and len(info["kandidaten"]) == 1
                               and info["kandidaten"][0]["regel_eindeutig"])
        info["status"] = ("adressregel_eindeutig" if eindeutige_regel else
                          "adresskandidaten" if info["kandidaten"] else "keine_adressregel")
        info["allgemeine_adresszuordnung_eindeutig"] = eindeutige_regel
        info["plz"] = plz
        info["strasse"] = street
    except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile):
        info["status"] = "rohexport_nicht_lesbar"
