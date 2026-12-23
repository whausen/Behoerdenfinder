#!/usr/bin/env python3
"""Read-only inventory of a GemFA XML export (plain, gzip or ZIP).

No assignment, no DB writes, no inference of service-specific competence.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

NS = "{http://www.itzbund.de/GEMFA/Export/01}"
LIMIT = 100_000_000


def load(path):
    if path.stat().st_size > LIMIT:
        raise ValueError("Archive exceeds limit")
    raw = path.read_bytes()
    member = None
    if raw.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            files = [m for m in z.infolist() if m.filename.lower().endswith(".xml")]
            if len(files) != 1 or files[0].file_size > LIMIT:
                raise ValueError("Expected one bounded XML member")
            member = files[0].filename
            data = z.read(files[0])
    elif raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as z:
            data = z.read(LIMIT + 1)
    else:
        data = raw
    if len(data) > LIMIT:
        raise ValueError("XML exceeds limit")
    root = ET.fromstring(data)
    if root.tag != NS + "GemfaExport":
        raise ValueError("Unexpected GemFA namespace")
    return root, {"archive_sha256": hashlib.sha256(raw).hexdigest(),
                  "xml_sha256": hashlib.sha256(data).hexdigest(), "xml_member": member}


def children(root, *names):
    return root.findall("/".join(NS + n for n in names))


def number(value):
    m = re.fullmatch(r"([0-9]+)\s*([a-z]?)", (value or "").strip().casefold())
    return (int(m[1]), m[2]) if m else None


def rule_kind(a):
    street, art = a.get("Strasse"), a.get("HausNrArt")
    lo, hi = a.get("HausNrVon"), a.get("HausNrBis")
    if not street:
        return "plz_only" if not any((art, lo, hi)) else "review_no_street"
    if art not in ("B", "G", "U"):
        return "review_unknown_number_type"
    if not lo and not hi:
        return "street_all" if art == "B" else "street_parity_only"
    if lo and not number(lo):
        return "review_invalid_start"
    if hi and hi.casefold() == "ende":
        return "range_end_literal" if lo else "review_missing_start"
    if hi and not number(hi):
        return "review_invalid_end"
    if not hi or not lo:
        return "review_one_sided_range"
    if number(lo) > number(hi):
        return "review_reversed_range"
    return "closed_range"


def audit(root):
    offices = children(root, "FinanzamtListe", "Finanzamt")
    municipalities = children(root, "BundeslandListe", "Bundesland", "GemeindeListe", "Gemeinde")
    rules = children(root, "AdressezustaendigkeitListe", "Adressezustaendigkeit")
    tasks = children(root, "AufgabenListe", "Aufgabe")
    if not offices or not municipalities or not rules:
        raise ValueError("Expected non-empty office, municipality and address-rule lists")
    ids = Counter(e.get("FinanzbehoerdeId") for e in offices)
    bufa = Counter(e.get("BuFaNr") for e in offices)
    g_ids = Counter(e.get("GemeindeId") for e in municipalities)
    ags = Counter(e.get("AGS") for e in municipalities)
    g_refs = defaultdict(set)
    orphan_g = 0
    links = 0
    for office in offices:
        for ref in children(office, "GemeindeListe", "Gemeinde"):
            links += 1
            g = ref.get("GemeindeRef")
            orphan_g += g not in g_ids or not g
            g_refs[g].add(office.get("FinanzbehoerdeId"))
    kinds, arts, patterns, exact = Counter(), Counter(), Counter(), Counter()
    scopes = defaultdict(set)
    by_plz = defaultdict(set)
    orphan_a = invalid_plz = 0
    suffix = 0
    samples = defaultdict(list)
    for e in rules:
        a = dict(e.attrib)
        kind = rule_kind(a)
        kinds[kind] += 1
        arts[a.get("HausNrArt") or "(missing)"] += 1
        patterns[" ".join(sorted(a))] += 1
        exact[tuple(sorted(a.items()))] += 1
        ref, plz = a.get("FinanzamtRef"), a.get("PLZ")
        orphan_a += ref not in ids or not ref
        invalid_plz += not bool(re.fullmatch(r"[0-9]{5}", plz or ""))
        by_plz[plz].add(ref)
        key = tuple(a.get(k, "") for k in ("PLZ", "Ort", "Strasse", "HausNrVon", "HausNrBis", "HausNrArt"))
        scopes[key].add(ref)
        suffix += any(n and n[1] for n in (number(a.get("HausNrVon")), number(a.get("HausNrBis"))))
        if len(samples[kind]) < 3:
            samples[kind].append(a)
    report = {
        "office_records": len(offices), "unique_office_ids": len(ids),
        "invalid_office_ids": sum(n for k,n in ids.items() if not k or n != 1),
        "unique_bufa_values": len(bufa),
        "invalid_bufa_records": sum(n for k,n in bufa.items() if not re.fullmatch(r"[0-9]{4}", k or "") or n != 1),
        "municipality_records": len(municipalities), "unique_ags": len(ags),
        "invalid_ags_records": sum(n for k,n in ags.items() if not re.fullmatch(r"[0-9]{8}", k or "") or n != 1),
        "municipality_links": links, "municipalities_with_office_links": sum(g in g_ids for g in g_refs),
        "municipalities_without_office_links": sum(g not in g_refs for g in g_ids),
        "municipalities_linked_to_multiple_offices": sum(g in g_ids and len(v)>1 for g,v in g_refs.items()),
        "orphan_municipality_links": orphan_g,
        "task_records": len(tasks), "task_types": dict(Counter(e.get("Art") or "(missing)" for e in tasks)),
        "address_rules": len(rules), "rule_kinds": dict(kinds), "number_types": dict(arts),
        "attribute_patterns": dict(patterns), "rules_with_place": sum(bool(e.get("Ort")) for e in rules),
        "rules_with_suffix_boundary": suffix,
        "distinct_rule_postcodes": len(by_plz), "postcodes_with_multiple_offices": sum(len(v)>1 for v in by_plz.values()),
        "distinct_address_rule_offices": len({e.get("FinanzamtRef") for e in rules}),
        "orphan_address_rules": orphan_a, "invalid_rule_postcodes": invalid_plz,
        "exact_duplicate_rule_rows": sum(n-1 for n in exact.values()),
        "identical_literal_scope_multiple_offices": sum(len(v)>1 for v in scopes.values()),
        "examples_by_kind": dict(samples),
        "notes": ["Rule shapes only: no precedence, interval overlap or factual competence inferred.",
                  "Ende and absent boundaries remain separate; no semantics assumed.",
                  "Literal scope conflicts are not a complete overlap analysis.",
                  "No address inventory, PostGIS, or OSM accessed."],
    }
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--export", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    root, source = load(a.export)
    result = {"source": source, "generated_at": datetime.now(timezone.utc).isoformat(),
              "status": "audited", "applied": False, "quality": audit(root)}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive publication: never overwrite a previous audit.
    with a.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("Bericht:", a.output)


if __name__ == "__main__":
    main()
