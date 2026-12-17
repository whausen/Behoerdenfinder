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

SOURCE = "https://bzst.de/DE/Service/Behoerdenwegweiser/Finanzamtsuche/GemFa/finanzamtsuche_node.html"
ROOT_TAG = "{http://www.itzbund.de/GEMFA/Export/01}GemfaExport"


def export_path():
    explicit = os.environ.get("GEMFA_EXPORT")
    if explicit:
        return Path(explicit)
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


def adresskandidaten(root, plz, strasse=None):
    """Return possible offices for a postal code and literal street.
    House-number ranges, parity, suffixes and task rules are NOT interpreted.
    A street match is a candidate, not an exclusive assignment.
    """
    if not re.fullmatch(r"[0-9]{5}", plz or ""):
        return []
    offices = {f.get("FinanzbehoerdeId"): f for f in root.findall("{*}FinanzamtListe/{*}Finanzamt")}
    ids = set()
    for e in root.findall("{*}AdressezustaendigkeitListe/*"):
        if e.get("PLZ") != plz:
            continue
        street = e.get("Strasse")
        if strasse and street and normalname(street) != normalname(strasse):
            continue
        ref = e.get("FinanzamtRef")
        if ref in offices:
            ids.add(ref)
    out = []
    for ref in sorted(ids):
        office = offices[ref]
        name = (office.get("Name") or "").strip()
        if not name:
            continue
        if not name.casefold().startswith("finanzamt"):
            name = "Finanzamt " + name
        out.append({"name": name, "gemfa_id": ref, "bufa_nr": office.get("BuFaNr")})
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
    if s.get("mehrdeutig"):
        return
    plzs = set(re.findall(r"(?<!\d)[0-9]{5}(?!\d)", text))
    if len(plzs) != 1 or s.get("genauigkeit") == "ort" and not re.search(r"(?<!\d)[0-9]{5}(?!\d)", result.get("adresse") or ""):
        return
    plz = next(iter(plzs))
    street = None
    if s.get("genauigkeit") in ("hausnummer", "strasse"):
        parts = [x.strip() for x in text.split(",")]
        if parts and re.fullmatch(r"\d+[a-zA-Z]?", parts[0]) and len(parts) > 1:
            street = parts[1]
        elif parts:
            street = re.sub(r"\s+\d+[a-zA-Z]?$", "", parts[0]).strip()
    path = export_path()
    if path is None or not path.is_file():
        info["status"] = "rohexport_fehlt"
        return
    try:
        root = load_export(str(path), path.stat().st_mtime_ns)
        info["kandidaten"] = adresskandidaten(root, plz, street)
        info["status"] = "adresskandidaten" if info["kandidaten"] else "keine_adressregel"
        info["plz"] = plz
        info["strasse"] = street
    except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile):
        info["status"] = "rohexport_nicht_lesbar"
