
"""Gemeinsame konservative GemFA-Strassennormalisierung."""

import json
import os
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from .ars_gebiete import normalname

ABBREVIATIONS = {
    "kl": "klein",
    "buergerm": "buergermeister",
    "bahnhf": "bahnhof",
    "fallersl": "fallersleben",
    "kol": "kolonie"
}

def literal_key(value):
    s = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"\s+", " ", s.strip())

def key1(value):
    s = literal_key(value)
    return re.sub(r"(?:strasse|str\.?)$", "strasse", s)

def key2(value):
    s = key1(value)
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[\s.\-]+", "", s)

def key3(value):
    s = key1(value)
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    s = "".join(
        c for c in unicodedata.normalize("NFKD", s)
        if not unicodedata.combining(c)
    )
    tokens = re.split(r"[\s.\-,;/]+", s)
    return "".join(ABBREVIATIONS.get(t, t) for t in tokens)

KEYS = (literal_key, normalname, key1, key2, key3)

METHODS = (
    "direkt",
    "normalname",
    "strassenendung",
    "umlaute_und_trennzeichen",
    "abkuerzungen_und_sonderzeichen"
)

@lru_cache(maxsize=128)
def read_alias_file(path, mtime):
    return json.loads(Path(path).read_text())

def aliases_for(ags, plz, street):
    if not re.fullmatch(r"[0-9]{8}", str(ags or "")):
        return []

    folder = Path(os.environ.get(
        "GEMFA_ALIAS_DIR",
        str(Path(__file__).resolve().parents[3] /
            "config/gemfa/aliases")
    ))

    entries = []

    for p in sorted(folder.glob(f"*/{ags}.json")):

        data = read_alias_file(str(p), p.stat().st_mtime_ns)

        if data.get("ags") != str(ags):
            continue

        for e in data.get("aliases", []):
            if (
                e.get("status") == "verified"
                and e.get("postal_code") == str(plz)
                and key1(e.get("current_name")) == key1(street)
                and e.get("historical_name")
            ):
                entries.append(e)

    return entries

class StreetIndex:

    def __init__(self, names):

        self.tables = [defaultdict(dict) for _ in KEYS]

        for plz, street in names:

            if not street:
                continue

            for table, fn in zip(self.tables, KEYS):
                table[(str(plz), fn(street))][
                    literal_key(street)
                ] = street

    def find(self, plz, street, ags=None):

        if not street:
            return None, "strasse_fehlt"

        for table, fn, method in zip(
            self.tables, KEYS, METHODS
        ):
            variants = table.get((str(plz), fn(street)), {})

            if len(variants) > 1:
                return None, "strassenname_mehrdeutig"

            if len(variants) == 1:
                return next(iter(variants.values())), method

        aliases = aliases_for(ags, plz, street)

        if len(aliases) > 1:
            return None, "alias_mehrdeutig"

        if len(aliases) == 1:
            historical = aliases[0]["historical_name"]
            name, _ = self.find(plz, historical, ags=None)

            if name:
                return name, "amtliche_strassenumbenennung"

        return None, "keine_strassenregel"

@lru_cache(maxsize=32)
def export_street_index(root, plz):

    return StreetIndex(
        (e.get("PLZ"), e.get("Strasse"))
        for e in root.findall("{*}AdressezustaendigkeitListe/*")
        if e.get("PLZ") == str(plz)
    )

def match_address(index, plz, text, ags=None):

    found = set()

    parts = re.split(
        r",|(?<!\d)" + re.escape(str(plz)) + r"(?!\d)",
        text or ""
    )

    for part in parts:

        part = part.strip()

        if not part:
            continue

        m = re.fullmatch(
            r"(.+?)\s+(\d{1,4}\s*[a-zA-Z]?)",
            part
        )

        street = m[1] if m else part
        number = m[2] if m else None

        selected, method = index.find(plz, street, ags)

        if selected:
            found.add((street, number, selected, method))

    return next(iter(found)) if len(found) == 1 else None
