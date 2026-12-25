
"""Kommunale Referenzen fuer allgemeine Finanzamtszustaendigkeit."""

import hashlib
import json
import os
import re

from pathlib import Path
from collections import defaultdict
from functools import lru_cache

from .gemfa_normalisierung import (
    key3, literal_key, aliases_for
)


def parse_number(value):

    m = re.fullmatch(
        r"([0-9]+)\s*([a-z]?)",
        value.strip().casefold()
    )

    if not m:
        return None

    return int(m.group(1)), m.group(2)

def parse_range(record):

    start = record["von"].strip().casefold()
    end = record["bis"].strip().casefold()

    start = re.sub(r"\s*-\s*$", "", start)

    lo = parse_number(start)

    parity = None

    m = re.search(r"\s+([gu])\.?$", end)

    if m:

        parity = m.group(1)
        end = end[:m.start()].strip()

    hi = None if end == "ende" else parse_number(end)

    if lo is None or (hi is None and end != "ende"):
        return None

    if hi is not None and hi < lo:
        return None

    return lo, hi, parity

def matches(number, rule):

    lo, hi, parity = rule

    if parity == "g" and number[0] % 2:
        return False

    if parity == "u" and number[0] % 2 == 0:
        return False

    if number < lo:
        return False

    if hi is not None and number > hi:

        # Bei Buchstabenzusaetzen an einer rein
        # numerischen Obergrenze bleibt die
        # Zuordnung zunaechst offen.
        if number[0] == hi[0] and number[1] and not hi[1]:
            return None

        return False

    return True



class MunicipalReference:

    def __init__(self, data, config):

        self.ags = str(config["ags"])
        self.config = config
        self.office_codes = config["office_codes"]
        self.index = defaultdict(list)

        for record in data["records"]:

            self.index[key3(record["strasse"])].append(
                (record, parse_range(record))
            )

    def resolve(self, plz, street, number):

        result = {
            "source_id": self.config["source_id"],
            "source_url": self.config["source_url"],
            "data_date": self.config["data_date"],
            "ags": self.ags,
            "street_original": street,
            "street_reference": None,
            "postal_code": None,
            "bufa_nr": None,
            "street_codes": [],
            "normalization": None,
            "status": "unresolved"
        }

        nr = parse_number(number)

        if nr is None:
            result["status"] = "invalid_house_number"
            return result

        rows = self.index.get(key3(street), [])

        if rows:
            result["normalization"] = "normalized"

        else:

            aliases = aliases_for(self.ags, plz, street)

            if len(aliases) > 1:
                result["status"] = "ambiguous_alias"
                return result

            if len(aliases) == 1:

                historical = aliases[0]["historical_name"]

                rows = self.index.get(key3(historical), [])

                result["normalization"] = (
                    "official_street_renaming"
                )

        if not rows:

            result["status"] = "street_not_found"
            return result

        definite = []
        possible = []

        for record, rule in rows:

            if rule is None:
                possible.append(record)
                continue

            status = matches(nr, rule)

            if status is True:
                definite.append(record)

            elif status is None:
                possible.append(record)

        if not definite:

            result["status"] = (
                "uncertain_interval"
                if possible else "no_matching_interval"
            )

            return result

        viable = definite + possible

        codes = {
            self.office_codes.get(r["finanzamt"].upper())
            for r in viable
        }

        if len(codes) != 1 or None in codes:

            result["status"] = "ambiguous_office"
            return result

        streets = {
            literal_key(r["strasse"]): r["strasse"]
            for r in viable
        }

        street_codes = {
            r["strnr"] for r in viable
        }

        postal_codes = {
            r["plz"] for r in viable
        }

        all_street_codes = {
            r["strnr"] for r, _ in rows
        }

        all_names = {
            literal_key(r["strasse"]) for r, _ in rows
        }

        result["bufa_nr"] = next(iter(codes))

        result["street_codes"] = sorted(street_codes)

        if len(streets) == 1:
            result["street_reference"] = next(
                iter(streets.values())
            )

        if (
            len(postal_codes) == 1
            and all(
                re.fullmatch(r"[0-9]{5}", p)
                for p in postal_codes
            )
        ):

            result["postal_code"] = next(iter(postal_codes))

        if (
            possible
            or len(all_street_codes) != 1
            or len(all_names) != 1
        ):

            result["status"] = "consistent_candidate"

        else:

            result["status"] = "matched"

        return result


@lru_cache(maxsize=32)
def load_verified_reference(
    config_path, config_mtime,
    data_path, data_mtime
):

    config = json.loads(Path(config_path).read_text())

    content = Path(data_path).read_bytes()

    checksum = hashlib.sha256(content).hexdigest()

    if checksum != config["sha256"]:
        raise ValueError("Referenz-Pruefsumme ungueltig")

    data = json.loads(content)

    if data.get("ags") != config.get("ags"):
        raise ValueError("Gemeindeschluessel stimmt nicht ueberein")

    if len(data["records"]) != config["record_count"]:
        raise ValueError("Unerwartete Anzahl Strassenabschnitte")

    return MunicipalReference(data, config)


def load_reference(ags):

    if not re.fullmatch(r"[0-9]{8}", str(ags or "")):
        return None

    dev = Path(os.environ.get(
        "GEMFA_DEV_ROOT",
        str(Path(__file__).resolve().parents[4])
    ))

    folder = Path(os.environ.get(
        "GEMFA_REFERENCE_DIR",
        str(dev / "source/config/gemfa/references")
    ))

    configs = sorted(folder.glob(f"*/{ags}.json"))

    if not configs:
        return None

    if len(configs) != 1:
        raise ValueError("Mehrdeutige Referenzkonfiguration")

    p = configs[0]

    config = json.loads(p.read_text())

    data_path = dev / config["data_path"]

    return load_verified_reference(
        str(p),
        p.stat().st_mtime_ns,
        str(data_path),
        data_path.stat().st_mtime_ns
    )


def compare_sources(gemfa_bufa, municipal):

    city_bufa = municipal.get("bufa_nr") if municipal else None

    if gemfa_bufa and city_bufa:

        if gemfa_bufa != city_bufa:

            return {
                "status": "quellenkonflikt",
                "gemfa": gemfa_bufa,
                "kommunal": city_bufa,
                "bufa_nr": None
            }

        return {
            "status": "beide_quellen_stimmen_ueberein",
            "gemfa": gemfa_bufa,
            "kommunal": city_bufa,
            "bufa_nr": gemfa_bufa
        }

    if gemfa_bufa:

        return {
            "status": "nur_gemfa",
            "bufa_nr": gemfa_bufa
        }

    if city_bufa:

        status = (
            "nur_kommunale_referenz"
            if municipal["status"] == "matched"
            else "kommunaler_zuordnungskandidat"
        )

        return {
            "status": status,
            "bufa_nr": city_bufa
        }

    return {
        "status": "beide_quellen_offen",
        "bufa_nr": None
    }
