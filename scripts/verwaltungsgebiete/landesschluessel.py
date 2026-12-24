#!/usr/bin/env python3
"""Landesspezifische AGS-/ARS-Transformation.

Originalattribute bleiben unveraendert.
Keine automatische Uebernahme abweichender Referenzschluessel.
"""

import re


VERSION = "1.1.0"


def transform_rp(properties):

    raw = properties.get("ags") or ""
    vg = properties.get("vgnr") or ""
    gmdesch = properties.get("gmdesch") or ""
    kreissch = properties.get("kreissch") or ""
    gemtyp = properties.get("gemtyp") or ""
    kreistyp = properties.get("kreistyp") or ""

    if properties.get("region") == "Deutsch-Lux. Hoheitsgebiet":

        return {
            "status": "sondergebiet",
            "ags": None,
            "ars": None,
            "regel": "de.rp.sondergebiet"
        }

    if not re.fullmatch(r"07[0-9]{8}", raw):
        raise ValueError(f"Ungueltiger Landesschluessel: {raw}")

    ags = raw[:5] + raw[-3:]

    if gmdesch != ags[2:]:
        raise ValueError(
            f"Widerspruch gmdesch: {raw}, {gmdesch}"
        )

    if kreissch != ags[2:5]:
        raise ValueError(
            f"Widerspruch kreissch: {raw}, {kreissch}"
        )

    if kreistyp == "Kreisfreie Stadt":

        if vg or raw[5:7] != "00":
            raise ValueError(
                f"Unerwartete Verbandsschluessel: {raw}"
            )

        verband = "0000"
        regel = "de.rp.kreisfreie_stadt"

    elif vg:

        if not re.fullmatch(r"[0-9]{5}", vg):
            raise ValueError(
                f"Ungueltige Verbandsgemeindenummer: {vg}"
            )

        if vg[:3] != kreissch:
            raise ValueError(
                f"Widerspruch Verband/Kreis: {raw}, {vg}"
            )

        if vg[-2:] != raw[5:7] or raw[5:7] == "00":
            raise ValueError(
                f"Widerspruch Verband/Landesschluessel: {raw}, {vg}"
            )

        verband = "50" + vg[-2:]
        regel = "de.rp.verbandsgemeinde"

    elif (
        kreistyp == "Landkreis"
        and gemtyp in (
            "Verbandsfreie Gemeinde",
            "Große kreisangehörige Stadt"
        )
    ):

        if raw[5:7] != "00":
            raise ValueError(
                f"Unerwarteter Verbandsschluessel: {raw}"
            )

        verband = "0" + ags[-3:]
        regel = "de.rp.verbandsfreie_gemeinde"

    else:

        raise ValueError(
            f"Unbekannte Gemeindekonstellation: "
            f"{raw}, {gemtyp}, {kreistyp}, {vg}"
        )

    ars = ags[:5] + verband + ags[-3:]

    warnings = []

    if vg and gemtyp == "Verbandsfreie Gemeinde":
        warnings.append(
            "gemeindetyp_widerspricht_verbandsschluessel"
        )

    return {
        "warnings": warnings,
        "status": "transformiert",
        "ags": ags,
        "ars": ars,
        "regel": regel
    }


def transform_sh(properties):

    ags = properties.get("ags") or ""
    ars = properties.get("rs") or ""
    name = properties.get("name") or ""

    if not re.fullmatch(r"01[0-9]{6}", ags):
        raise ValueError(f"Ungueltiger AGS: {ags}")

    if not re.fullmatch(r"01[0-9]{10}", ars):
        raise ValueError(f"Ungueltiger ARS: {ars}")

    if ars[:5] + ars[-3:] != ags:
        raise ValueError(
            f"Widerspruch AGS/ARS: {ags}, {ars}"
        )

    special = (
        ags.endswith("998")
        and name.replace(" ", "") == "-frei-"
    )

    return {
        "status": (
            "sondergebiet_kandidat"
            if special else "originalschluessel"
        ),
        "ags": ags,
        "ars": ars,
        "regel": (
            "de.sh.frei_998"
            if special else "de.sh.original"
        )
    }
