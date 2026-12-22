"""Read-only OSM house-number fallback; never update the existing inventory."""
from .plz_osm import normalize_source_plz, resolve_postcode

SQL = """
WITH candidates AS MATERIALIZED (
 SELECT o.*, i.metadata
 FROM behoerden.adressen_osm o
 JOIN behoerden.adressen_osm_import i USING (quellregion)
 WHERE lower(btrim(o.ort))=lower(%(ort)s)
   AND lower(btrim(o.strasse))=lower(%(strasse)s)
   AND o.hausnummer=%(hnr)s
   AND (%(suffix)s::text IS NULL OR lower(btrim(coalesce(o.hausnummerzusatz,'')))=lower(%(suffix)s))
 ORDER BY o.quellregion,o.source_id LIMIT 1001
)
SELECT o.quellregion,o.source_id,o.osm_type,o.osm_id,o.ort,o.strasse,
       o.hausnummer,o.hausnummerzusatz,o.plz AS source_plz,
       o.geometriemethode AS geometry_method,o.datenstand,
       ST_X(o.geom) AS lon,ST_Y(o.geom) AS lat,
       b.ags,b.ars,left(b.ags,2) AS bundesland,
       o.metadata->>'source' AS quelle,o.metadata->>'license' AS lizenz,
       o.metadata->>'attribution' AS attribution,
       o.metadata->>'source_pbf_sha256' AS source_sha256,
       o.metadata->>'source_url' AS source_url,
       copies.extract_regions AS osm_extract_regions,copies.conflict AS identity_conflict
FROM candidates o
LEFT JOIN LATERAL (
 SELECT min(properties->>'ags') AS ags,min(properties->>'ars') AS ars
 FROM behoerden.boundaries b
 WHERE b.source_id='vg25_gem' AND ST_Covers(b.geom,o.geom)
   AND properties->>'ags' ~ '^[0-9]{8}$'
   AND properties->>'ars' ~ '^[0-9]{12}$'
 HAVING count(DISTINCT (properties->>'ags',properties->>'ars'))=1
) b ON true
LEFT JOIN LATERAL (
 SELECT array_agg(c.quellregion ORDER BY c.quellregion) AS extract_regions,
        bool_or(ROW(c.ort,c.strasse,c.addr_place,c.hausnummer_raw,c.hausnummer,
                    c.hausnummerzusatz,c.plz,c.geometriemethode,c.addr_tags)
             IS DISTINCT FROM
                ROW(o.ort,o.strasse,o.addr_place,o.hausnummer_raw,o.hausnummer,
                    o.hausnummerzusatz,o.plz,o.geometriemethode,o.addr_tags)
             OR NOT ST_Equals(c.geom,o.geom)) AS conflict
 FROM behoerden.adressen_osm c WHERE c.source_id=o.source_id
) copies ON true
ORDER BY o.quellregion,o.source_id
"""

def available(conn):
    if conn is None:
        return False
    return conn.execute("""
        SELECT to_regclass('behoerden.adressen_osm') IS NOT NULL
           AND to_regclass('behoerden.adressen_osm_import') IS NOT NULL AS ready
    """).fetchone()["ready"]

# The current view is empty if any source snapshot changed. Keep the source
# locality null; expose the municipality only as a geographic lookup name.
ALIAS_SQL = """
WITH candidates AS MATERIALIZED (
 SELECT o.*, i.metadata, a.municipality_name, a.vg25_run_id,
        a.ags AS alias_ags, a.ars AS alias_ars,
        v.manifest->'source'->>'license' AS ort_license,
        v.manifest->'source'->>'attribution' AS ort_attribution
 FROM behoerden.adressen_osm_locality_current a
 JOIN behoerden.adressen_osm o USING (source_id,quellregion)
 JOIN behoerden.adressen_osm_import i USING (quellregion)
 JOIN behoerden.import_runs v ON v.run_id::text=a.vg25_run_id AND v.source_id='vg25_gem'
 WHERE lower(btrim(a.municipality_name))=lower(%(ort)s)
   AND a.street_key=lower(%(strasse)s)
   AND a.house_number=%(hnr)s
   AND (%(suffix)s::text IS NULL OR a.suffix_key=lower(%(suffix)s))
   AND o.ort IS NULL
 ORDER BY o.quellregion,o.source_id LIMIT 1001
)
""" + SQL[SQL.index("SELECT o.quellregion,"):].replace(
    "o.osm_id,o.ort,o.strasse",
    "o.osm_id,o.municipality_name AS ort,o.ort AS source_ort,o.strasse,"
    "o.municipality_name,o.vg25_run_id AS locality_vg25_run_id,o.alias_ags,o.alias_ars,o.ort_license,o.ort_attribution"
)

def alias_available(conn):
    if conn is None:
        return False
    return conn.execute("""
        SELECT to_regclass('behoerden.adressen_osm_locality_current') IS NOT NULL AS ready
    """).fetchone()["ready"]


# Queried only after all regular street-address inventories have been exhausted.
# The separate current view is snapshot-bound and retains ambiguous text keys.
PLACE_SQL = """
WITH candidates AS MATERIALIZED (
 SELECT o.*, i.metadata, a.lookup_city, a.locality_class,
        a.municipality_name, a.vg25_run_id,
        a.ags AS alias_ags, a.ars AS alias_ars,
        v.manifest->'source'->>'license' AS ort_license,
        v.manifest->'source'->>'attribution' AS ort_attribution
 FROM behoerden.adressen_osm_place_current a
 JOIN behoerden.adressen_osm o USING (source_id,quellregion)
 JOIN behoerden.adressen_osm_import i USING (quellregion)
 JOIN behoerden.import_runs v ON v.run_id::text=a.vg25_run_id AND v.source_id='vg25_gem'
 WHERE lower(btrim(a.lookup_city))=lower(%(ort)s)
   AND a.place_key=lower(%(strasse)s)
   AND a.house_number=%(hnr)s
   AND (%(suffix)s::text IS NULL OR a.suffix_key=lower(%(suffix)s))
   AND o.strasse IS NULL AND o.addr_place IS NOT NULL
 ORDER BY o.quellregion,o.source_id LIMIT 1001
)
""" + SQL[SQL.index("SELECT o.quellregion,"):].replace(
    "o.osm_id,o.ort,o.strasse",
    "o.osm_id,o.lookup_city AS ort,o.ort AS source_ort,o.strasse,o.addr_place,"
    "o.locality_class,o.municipality_name,o.vg25_run_id AS locality_vg25_run_id,"
    "o.alias_ags,o.alias_ars,o.ort_license,o.ort_attribution"
)

def place_available(conn):
    if conn is None:
        return False
    row=conn.execute("""
        SELECT to_regclass('behoerden.adressen_osm_place_current') IS NOT NULL AS place_ready
    """).fetchone()
    return bool(row and row.get("place_ready") is True)


def search_osm_place(conn, ort, strasse, hausnummer, suffix=None, plz=None):
    # The parser's designator slot is named strasse; here it refers to addr:place.
    return _search(conn, ort, strasse, hausnummer, suffix, plz, alias=False, place=True)


def search_osm(conn, ort, strasse, hausnummer, suffix=None, plz=None):
    return _search(conn, ort, strasse, hausnummer, suffix, plz, alias=False)


def search_osm_alias(conn, ort, strasse, hausnummer, suffix=None, plz=None):
    return _search(conn, ort, strasse, hausnummer, suffix, plz, alias=True)


def _search(conn, ort, strasse, hausnummer, suffix, plz, *, alias, place=False):
    ort,strasse,hausnummer=(s.strip() for s in (ort,strasse,hausnummer))
    if not all(s and len(s)<=250 for s in (ort,strasse,hausnummer)):
        raise ValueError("Ort, Straße und Hausnummer müssen angegeben werden")
    if suffix is not None:
        suffix=suffix.strip()
    plz=normalize_source_plz(plz)
    rows=conn.execute(PLACE_SQL if place else ALIAS_SQL if alias else SQL,dict(ort=ort,strasse=strasse,hnr=hausnummer,suffix=suffix)).fetchall()
    if len(rows)>1000:
        return dict(status="too_many_candidates",matches=[],examined_at_least=1001)
    # Same OSM identity may appear in several extracts. Only collapse copies
    # proven identical in address tags and point geometry across all regions.
    if any(row.get("identity_conflict") for row in rows):
        return dict(status="ambiguous_match",matches=[],examined=len(rows),
                    unresolved_postal_candidates=0,unresolved_identity=True)
    by_identity={}
    for i,row in enumerate(rows):
        identity=(row["source_id"] if row.get("identity_conflict") is False
                  else (row.get("source_id"),i))
        prior=by_identity.get(identity)
        if prior is None or (row.get("datenstand",""),row.get("quellregion","")) > (
                prior.get("datenstand",""),prior.get("quellregion","")):
            by_identity[identity]=row
    matches=[]
    unresolved=0
    for row in by_identity.values():
        item=dict(row)
        if item["lizenz"]!="ODbL-1.0":
            raise ValueError("Unexpected OSM address license")
        if (not item["ags"] or not item["ars"] or
                ((alias or place) and (item["ags"] != item["alias_ags"] or item["ars"] != item["alias_ars"]))):
            return dict(status="ambiguous_match",matches=[],examined=len(rows),
                        unresolved_postal_candidates=0,unresolved_admin=True)
        postal=resolve_postcode(conn,item["lon"],item["lat"],item["source_plz"])
        if item["source_plz"]:
            postal.update(plz_source="OpenStreetMap via Geofabrik",plz_method="osm_address_tag",
                          plz_license="ODbL-1.0",plz_authoritative=False,
                          plz_attribution=item["attribution"])
        if plz is not None:
            if postal["plz"] is None:
                unresolved+=1
                continue
            if postal["plz"]!=plz:
                continue
        item.update(postal=postal,address_inventory="osm",authoritative=False,
                    ags_method="vg25_spatial_unique",ars_method="vg25_spatial_unique",
                    ort_method="osm_address_tag",strasse_method="osm_address_tag")
        if place:
            item.update(address_designator="addr:place",place_method="osm_addr_place_tag",
                        strasse_method=None)
            if item.get("locality_class")=="source_city":
                # VG25 establishes administrative location, not the source city name.
                item.pop("ort_license",None)
                item.pop("ort_attribution",None)
        if alias or (place and item.get("locality_class")=="geographic_municipality"):
            # Explicitly distinguish the geographic alias from a postal locality.
            item.update(ort_method="vg25_municipality_search_alias",
                        ort_source="BKG VG25", ort_postal_authoritative=False,
                        source_ort=None)
        if alias or place:
            item.pop("alias_ags")
            item.pop("alias_ars")
        matches.append(item)
    status=("unique_match" if len(matches)==1 and not unresolved else
            "ambiguous_match" if matches else "postal_unresolved" if unresolved else "no_match")
    return dict(status=status,matches=matches,examined=len(rows),
                unresolved_postal_candidates=unresolved)
