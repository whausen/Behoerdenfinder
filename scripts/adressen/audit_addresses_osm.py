#!/usr/bin/env python3
"""Compare OSM and existing address records without persistent database changes."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

STATES = {"rp": "07", "by": "09"}
SQL = """
WITH classified AS (
    SELECT o.source_id, lower(btrim(o.ort)) AS city_key,
           lower(btrim(o.strasse)) AS street_key, o.hausnummer,
           lower(btrim(coalesce(o.hausnummerzusatz, ''))) AS suffix_key,
           CASE
             WHEN o.ort IS NULL OR o.strasse IS NULL OR o.hausnummer IS NULL
               THEN 'incomplete'
             WHEN e.n > 0 AND e.nearby THEN 'exact_key_within_100m'
             WHEN e.n > 0 THEN 'exact_key_only_beyond_100m'
             WHEN EXISTS (
               SELECT 1 FROM behoerden.adressen_de a
               WHERE a.bundesland = %(state)s
                 AND ST_DWithin(a.geom, o.geom, 0.002)
                 AND ST_DWithin(a.geom::geography, o.geom::geography, 100)
                 AND lower(btrim(a.hausnummer)) = lower(btrim(o.hausnummer))
                 AND lower(btrim(coalesce(a.hausnummerzusatz,''))) =
                     lower(btrim(coalesce(o.hausnummerzusatz,'')))
                 AND regexp_replace(replace(lower(btrim(a.strasse)), 'ß', 'ss'),
                                    '[^[:alnum:]]', '', 'g') =
                     regexp_replace(replace(lower(btrim(o.strasse)), 'ß', 'ss'),
                                    '[^[:alnum:]]', '', 'g')
             ) THEN 'nearby_street_number_variant'
             ELSE 'potential_addition'
           END AS classification,
           e.n AS exact_candidates
    FROM behoerden.adressen_osm o
    LEFT JOIN LATERAL (
        SELECT count(*) AS n,
               bool_or(ST_DWithin(a.geom::geography, o.geom::geography, 100)) AS nearby
        FROM behoerden.adressen_de a
        WHERE a.bundesland = %(state)s
          AND a.ort IS NOT NULL AND a.strasse IS NOT NULL AND a.hausnummer IS NOT NULL
          AND lower(btrim(a.ort)) = lower(btrim(o.ort))
          AND lower(btrim(a.strasse)) = lower(btrim(o.strasse))
          AND lower(btrim(a.hausnummer)) = lower(btrim(o.hausnummer))
          AND lower(btrim(coalesce(a.hausnummerzusatz,''))) =
              lower(btrim(coalesce(o.hausnummerzusatz,'')))
    ) e ON o.ort IS NOT NULL AND o.strasse IS NOT NULL AND o.hausnummer IS NOT NULL
    WHERE o.quellregion = %(region)s
)
SELECT classification, count(*) AS osm_objects,
       count(*) FILTER (WHERE exact_candidates > 1) AS multiple_exact_candidates,
       count(DISTINCT (city_key,street_key,hausnummer,suffix_key))
          FILTER (WHERE classification <> 'incomplete') AS distinct_text_keys
FROM classified
GROUP BY classification ORDER BY classification
"""

def audit(regions, dsn=None):
    from behoerden_resolver.db import connect
    result = {"generated_at": datetime.now(timezone.utc).isoformat(),
              "distance_threshold_m": 100, "regions": [],
              "notes": [
                  "Counts are OSM objects, not unique real-world addresses.",
                  "Comparison is against the raw existing inventory in the corresponding state only.",
                  "Exact text key ignores case and outer whitespace; postcode is not used.",
                  "Nearby variants require equal house number/suffix and street with punctuation removed and ß mapped to ss, but may have a different city.",
                  "100 m is a diagnostic threshold, not proof of identity. Potential additions may include naming variants, duplicate objects, border overlaps or errors.",
                  "Distinct text keys exclude postcode; they are not verified unique addresses. No persistent joined data is written."
              ]}
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for region in regions:
            state = STATES[region]
            osm = conn.execute("SELECT metadata FROM behoerden.adressen_osm_import WHERE quellregion=%s", (region,)).fetchone()
            official = conn.execute("SELECT metadata FROM behoerden.adressen_de_import WHERE bundesland=%s", (state,)).fetchone()
            if not osm or not official:
                raise ValueError(f"Missing import metadata: {region}")
            print(f"Vergleiche {region} / {state} ...", flush=True)
            rows = [dict(row) for row in conn.execute(SQL, dict(region=region,state=state))]
            total = sum(row["osm_objects"] for row in rows)
            if total != osm["metadata"]["db_rows"]:
                raise ValueError(f"OSM object count mismatch for {region}: {total}")
            item = {"region":region,"state":state,"osm_objects":total,
                    "osm_snapshot":osm["metadata"]["snapshot"],
                    "osm_sha256":osm["metadata"]["source_pbf_sha256"],
                    "existing_sha256":official["metadata"]["sha256"],
                    "existing_imported_at":official["metadata"]["imported_at"],
                    "classes":rows}
            result["regions"].append(item)
            print(json.dumps(item,ensure_ascii=False,indent=2),flush=True)
        conn.rollback()
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--land", choices=STATES, action="append")
    parser.add_argument("--dsn")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(list(dict.fromkeys(args.land or STATES)), args.dsn)
    part = args.output.with_suffix(args.output.suffix + ".part")
    part.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    part.replace(args.output)
    print("Bericht:",args.output,flush=True)

if __name__ == "__main__":
    main()
