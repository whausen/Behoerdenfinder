"""Local street-only lookup using address points, not a street geometry."""
import math
import re
from .address_text import street_variants, separator_variants
from .place_local import parse_place
from . import city_alias
from .address_text import city
from .plz_osm import resolve_postcode

SQL = """
WITH ids AS MATERIALIZED (
    SELECT bundesland,source_id FROM behoerden.adressen_de
    WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL
      AND lower(btrim(ort))=lower(%(ort)s)
      AND lower(btrim(strasse))=ANY(%(streets)s::text[])
    UNION
    SELECT a.bundesland,a.source_id
    FROM behoerden.adressen_de_he_municipality_ref m
    JOIN behoerden.adressen_de_he_street_ref k ON k.ags=m.ags
    JOIN behoerden.adressen_de a ON a.ags=k.ags AND a.bundesland='06'
      AND a.strassenschluessel ~ '^[0-9]{1,5}$'
      AND lpad(a.strassenschluessel,5,'0')=k.key_norm
    WHERE lower(btrim(m.municipality))=lower(%(ort)s)
      AND lower(btrim(k.street))=ANY(%(streets)s::text[])
)
SELECT v.bundesland,v.source_id,v.ort_effective AS ort,
       v.strasse_effective AS strasse,v.strassenschluessel_effective AS strassenschluessel,
       v.plz AS source_plz,v.ags_effective AS ags,v.ars_effective AS ars,
       v.ort_method,v.strasse_method,v.ags_method,v.ars_method,
       v.he_names_reference_sha256,v.quelle,v.lizenz,v.datenstand,
       ST_X(v.geom) AS lon,ST_Y(v.geom) AS lat
FROM ids
CROSS JOIN LATERAL (
    SELECT e.* FROM behoerden.adressen_de_search_effective e
    WHERE e.bundesland=ids.bundesland AND e.source_id=ids.source_id
    OFFSET 0
) v
WHERE lower(btrim(v.ort_effective))=lower(%(ort)s)
  AND lower(btrim(v.strasse_effective))=ANY(%(streets)s::text[])
ORDER BY v.bundesland,v.source_id LIMIT 1001
"""

def parse_street_candidates(query):
    parts=[s.strip() for s in query.split(",")]
    if len(parts)<2 or not all(parts) or len(query)>200:
        return []
    found=[]
    for road, locality in ((parts[0],", ".join(parts[1:])),(parts[-1],", ".join(parts[:-1]))):
        parsed=city(locality)
        loc=(parsed[1],parsed[0]) if parsed and not re.search(r'\d',parsed[1]) else None
        # A failed complete address must not be reduced to a street.
        if loc and any(c.isalpha() for c in road) and not re.search(r"\d",road):
            found.append((loc[0],road,loc[1]))
    return found

def _spellings(road,tier):
    if tier=="exact":
        return [road]
    if tier=="street_suffix_variant":
        return street_variants(road)
    if tier=="street_separator_variant":
        return [w for v in separator_variants(road) for w in [v,*street_variants(v)]]
    return []

def search_street(conn,candidates):
    sql=city_alias.address_sql(SQL) if city_alias.available(conn) else SQL
    for tier in ("exact","street_suffix_variant","street_separator_variant"):
        matches={}
        unresolved=False
        for ort,road,plz in candidates:
            variants=sorted({v.lower() for v in _spellings(road,tier)})
            if not variants:
                continue
            if len(variants)>64:
                return dict(status="too_many_candidates",matches=[])
            rows=conn.execute(sql,dict(ort=ort,streets=variants)).fetchall()
            if len(rows)>1000:
                return dict(status="too_many_candidates",matches=[])
            for row in rows:
                m=dict(row)
                if plz:
                    postal=resolve_postcode(conn,m["lon"],m["lat"],m["source_plz"])
                    if postal.get("plz") is None:
                        unresolved=True
                        continue
                    if postal["plz"]!=plz:
                        continue
                else:
                    postal=dict(plz=None,plz_method=None)
                m["postal"]=postal
                matches[(m["bundesland"],m["source_id"])]=m
        if unresolved:
            return dict(status="postal_unresolved",matches=[])
        if not matches:
            continue
        rows=list(matches.values())
        # Keep distinct municipalities, street names and official street keys separate.
        groups={(m["ags"],m["ort"].lower(),m["strasse"].lower()) for m in rows}
        keys={str(m["strassenschluessel"]).lstrip("0") for m in rows if m.get("strassenschluessel")}
        if len(groups)!=1 or None in {m["ags"] for m in rows} or len(keys)>1:
            return dict(status="ambiguous_match",matches=[])
        lon=sum(m["lon"] for m in rows)/len(rows)
        lat=sum(m["lat"] for m in rows)/len(rows)
        scale=math.cos(math.radians(lat))
        representative=dict(min(rows,key=lambda m:(((m["lon"]-lon)*scale)**2+(m["lat"]-lat)**2,m["source_id"])))
        representative.update(hausnummer=None,hausnummerzusatz=None,source_plz=None,
            geometry_method="street_representative_address_point",street_match_method=tier,
            representative_address_count=len(rows))
        return dict(status="unique_match",matches=[representative])
    return dict(status="no_match",matches=[])


NATIONAL_INDEX = """
CREATE INDEX CONCURRENTLY IF NOT EXISTS adressen_de_street_national_idx
ON behoerden.adressen_de (lower(btrim(strasse)),lower(btrim(ort)))
WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL
"""
NATIONAL_SQL = """
WITH places AS (
    SELECT btrim(ort) AS ort FROM behoerden.adressen_de
    WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL
      AND lower(btrim(strasse))=ANY(%(streets)s::text[])
    UNION ALL
    SELECT btrim(m.municipality) AS ort
    FROM behoerden.adressen_de_he_street_ref k
    JOIN behoerden.adressen_de_he_municipality_ref m ON m.ags=k.ags
    WHERE lower(btrim(k.street))=ANY(%(streets)s::text[])
)
SELECT min(ort) AS ort FROM places GROUP BY lower(ort)
ORDER BY lower(ort) LIMIT 21
"""

def national_index_ready(conn):
    row=conn.execute("""
        SELECT indisvalid FROM pg_index
        WHERE indexrelid=to_regclass('behoerden.adressen_de_street_national_idx')
    """).fetchone()
    return bool(row and row["indisvalid"])

def search_national_street(conn,road):
    """Discover municipalities first; never select a nationwide first hit."""
    if not national_index_ready(conn):
        return dict(status="national_index_missing",matches=[])
    sql=NATIONAL_SQL
    if city_alias.available(conn):
        sql=sql.replace("SELECT btrim(ort) AS ort FROM behoerden.adressen_de",
            "SELECT btrim(coalesce(c.lookup_ort,a.ort)) AS ort FROM behoerden.adressen_de a "+city_alias.join("c","a"))
        sql=sql.replace("WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL",
                        "WHERE a.ort IS NOT NULL AND a.strasse IS NOT NULL AND a.hausnummer IS NOT NULL",1)
        sql=sql.replace("lower(btrim(strasse))=ANY","lower(btrim(a.strasse))=ANY",1)
    for tier in ("exact","street_suffix_variant","street_separator_variant"):
        variants=sorted({v.lower() for v in _spellings(road,tier)})
        if not variants:
            continue
        if len(variants)>64:
            return dict(status="too_many_candidates",matches=[])
        places=[r["ort"] for r in conn.execute(sql,dict(streets=variants)).fetchall()]
        if not places:
            continue
        if len(places)>1:
            return dict(status="ambiguous_match",matches=[],places=places[:10],
                        more_places=len(places)>10)
        # Reuse the effective, municipality-scoped lookup and its safeguards.
        return search_street(conn,[(places[0],road,None)])
    return dict(status="no_match",matches=[])

def main():
    import argparse
    from behoerden_resolver.db import connect
    parser=argparse.ArgumentParser(description="Bereitet den Index für die bundesweite Straßennamensuche vor.")
    parser.add_argument("--dsn")
    parser.add_argument("--prepare-national-index",action="store_true",required=True)
    args=parser.parse_args()
    with connect(args.dsn) as conn:
        conn.autocommit=True
        print("Index für bundesweite Straßennamensuche vorbereiten",flush=True)
        conn.execute(NATIONAL_INDEX)
        if not national_index_ready(conn):
            raise RuntimeError("Nationaler Straßenindex ungültig. Bitte Indexstatus prüfen.")
        print("Nationaler Straßenindex bereit",flush=True)

if __name__=="__main__":
    main()
