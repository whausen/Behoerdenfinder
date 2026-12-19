#!/usr/bin/env python3
"""Read-only, repeatable quality report for the current address database."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from behoerden_finder.adressen_de import STATES

FIELDS = ("ags", "ars", "plz", "ort", "strasse", "strassenschluessel",
          "hausnummer", "hausnummerzusatz", "datenstand")

# Only fixed, trusted column names are interpolated.
def quality_sql():
    missing = [f"COUNT(*) FILTER (WHERE NULLIF(btrim({f}), '') IS NULL) AS missing_{f}"
               for f in FIELDS]
    expressions = [
        "COUNT(*) AS addresses",
        *missing,
        """COUNT(*) FILTER (WHERE NULLIF(btrim(ags), '') IS NOT NULL AND
                (ags !~ '^[0-9]{8}$' OR left(ags, 2) <> bundesland)) AS invalid_ags""",
        """COUNT(*) FILTER (WHERE NULLIF(btrim(ars), '') IS NOT NULL AND
                (ars !~ '^[0-9]{12}$' OR left(ars, 2) <> bundesland)) AS invalid_ars""",
        """COUNT(*) FILTER (WHERE NULLIF(btrim(plz), '') IS NOT NULL AND
                plz !~ '^[0-9]{5}$') AS invalid_plz""",
        """COUNT(*) FILTER (WHERE geom IS NULL OR ST_IsEmpty(geom)
                OR ST_SRID(geom) <> 4326 OR ST_GeometryType(geom) <> 'ST_Point'
                OR NOT (ST_X(geom) BETWEEN 5 AND 16 AND ST_Y(geom) BETWEEN 47 AND 56))
                AS invalid_geometry""",
        """COUNT(*) FILTER (WHERE NULLIF(btrim(ort), '') IS NOT NULL
                AND NULLIF(btrim(strasse), '') IS NOT NULL
                AND NULLIF(btrim(hausnummer), '') IS NOT NULL)
                AS searchable_without_plz""",
        """COUNT(*) FILTER (WHERE NULLIF(btrim(ort), '') IS NOT NULL
                AND NULLIF(btrim(strasse), '') IS NOT NULL
                AND NULLIF(btrim(hausnummer), '') IS NOT NULL
                AND plz ~ '^[0-9]{5}$') AS searchable_with_plz""",
    ]
    return ("SELECT bundesland, " + ", ".join(expressions) +
            " FROM behoerden.adressen_de GROUP BY bundesland ORDER BY bundesland")

def assemble(actual, manifests):
    by_state = {row["bundesland"]: row for row in actual}
    metadata = {row["bundesland"]: row["metadata"] for row in manifests}
    states = []
    numeric = ("addresses", *("missing_" + f for f in FIELDS),
               "invalid_ags", "invalid_ars", "invalid_plz", "invalid_geometry",
               "searchable_without_plz", "searchable_with_plz")
    for state, code in STATES.items():
        row = by_state.get(state, {})
        meta = metadata.get(state, {})
        counts = {k: int(row.get(k, 0)) for k in numeric}
        imported = meta.get("counts", {}).get("accepted")
        source = meta.get("source", {})
        states.append({
            "state": state, "code": "de." + code, "counts": counts,
            "import_accepted": imported,
            "count_matches_import": imported is not None and counts["addresses"] == imported,
            "source_name": source.get("source"), "source_url": source.get("url"),
            "source_license": source.get("license"), "attribution": source.get("attribution"),
            "source_profile": source, "file": meta.get("file"), "sha256": meta.get("sha256"),
            "imported_at": meta.get("imported_at"),
            "expected_source_count": meta.get("expected_source_count"),
            "outside_vg25_at_import": meta.get("counts", {}).get("outside_vg25"),
        })
    totals = {k: sum(s["counts"][k] for s in states) for k in numeric}
    unexpected = sorted((set(by_state) | set(metadata)) - set(STATES))
    present = sum(s["counts"]["addresses"] > 0 for s in states)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "states_present": present,
        "all_states_present": present == len(STATES),
        "inventory_consistent": not unexpected and all(s["count_matches_import"] for s in states),
        "unexpected_state_codes": unexpected,
        "national_coverage_proven": False,
        "totals": totals, "states": states,
        "notes": [
            "Counts are from live PostGIS rows; source details and outside_vg25 are from the import metadata.",
            "Validity checks are syntactic and geometric plausibility checks, not authoritative verification.",
            "Missing house-number suffix is normally valid; not a defect by itself.",
            "Searchability is attribute presence, not a measured search success rate.",
            "Bavaria uses derived LoD2 address points, not official house coordinates.",
        ],
    }

def report(dsn=None):
    from behoerden_resolver.db import connect
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actual = conn.execute(quality_sql()).fetchall()
        manifests = conn.execute(
            "SELECT bundesland, metadata FROM behoerden.adressen_de_import ORDER BY bundesland"
        ).fetchall()
    return assemble(actual, manifests)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = report(args.dsn)
    if args.output:
        tmp = args.output.with_suffix(args.output.suffix + ".part")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(args.output)
    print(f"{'Land':8} {'Adressen':>12} {'Ohne PLZ':>12} {'Ohne AGS':>12} {'Ohne ARS':>12} {'Ohne Ort':>12} {'Ohne Str.':>10} {'Ohne Hnr.':>10}")
    for state in result["states"]:
        c = state["counts"]
        print(" ".join([f"{state['code']:8}", *[f"{c[key]:12,}".replace(",", ".") for key in
              ("addresses", "missing_plz", "missing_ags", "missing_ars", "missing_ort")],
              *[f"{c[key]:10,}".replace(",", ".") for key in ("missing_strasse", "missing_hausnummer")]]))
    print("Gesamt:", json.dumps(result["totals"], ensure_ascii=False))
    print("Landesbestände:", result["states_present"], "/", len(STATES))
    print("Importzahlen konsistent:", result["inventory_consistent"])
    if args.output:
        print("Bericht:", args.output)
    return 0 if result["inventory_consistent"] and result["all_states_present"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
