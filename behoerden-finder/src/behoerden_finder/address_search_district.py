"""Snapshot-bound A/S address lookup. District names are search aliases only."""
from . import address_search, address_search_osm, city_alias
from .plz_osm import normalize_source_plz, resolve_postcode
from .address_suggest_duplicates import normalized

# Only fixed internal identifiers, never user-supplied SQL identifiers.
TABLES = {
    "A": ("ortsteil_suchnamen_current", "ortsteile_ref_current",
          "adressen_de_ortsteil_ref_current", "adressen_osm_ortsteil_ref_current"),
    "S": ("siedlungsref_suchnamen_current", "siedlungsref_current",
          "adressen_de_siedlungsref_current", "adressen_osm_siedlungsref_current"),
}


def available(conn):
    if conn is None:
        return ()
    # Separate optional references; their current views already fail closed.
    columns = [
        " AND ".join(f"to_regclass('behoerden.{table}') IS NOT NULL" for table in tables)
        + f' AS "{kind}"' for kind, tables in TABLES.items()
    ]
    row = conn.execute("SELECT " + ", ".join(columns)).fetchone()
    return tuple(kind for kind in TABLES if row and row.get(kind) is True)


def refs_sql(classes, inventory, *, prefix=False):
    """Use existing version/NNID/designator search indexes before source joins."""
    branches = []
    region = "bundesland" if inventory == "land" else "quellregion"
    for kind in classes:
        names, refs, land, osm = TABLES[kind]
        table = land if inventory == "land" else osm
        where = ("n.alias_key LIKE %(city_pattern)s AND a.street_key LIKE %(street_pattern)s "
                 "AND a.number_key LIKE %(number_pattern)s" if prefix else
                 "n.alias_key=lower(%(ort)s) AND a.street_key=lower(%(strasse)s) "
                 "AND a.number_key=lower(%(hnr)s) AND "
                 "(%(suffix)s::text IS NULL OR a.suffix_key=lower(%(suffix)s))")
        branches.append(f"""
            SELECT a.{region},a.source_id,a.reference_id,a.nnid,r.name AS district_name,
                   r.ags AS district_ags,r.ars AS district_ars,r.municipality AS district_municipality,
                   '{kind}' AS district_class,n.alias AS district_alias,
                   a.street_key,a.number_key,a.suffix_key,a.status AS district_assignment_status
            FROM behoerden.{names} n
            JOIN behoerden.{table} a USING(reference_id,nnid)
            JOIN behoerden.{refs} r USING(reference_id,nnid)
            WHERE {where}
        """)
    return " UNION ALL ".join(branches)


FIELDS = """d.reference_id AS district_reference_id,d.nnid AS district_nnid,
 d.district_name,d.district_ags,d.district_ars,d.district_municipality,
 d.district_class,d.district_alias,d.district_assignment_status"""


def land_sql(classes, use_city_alias):
    # Reuse the effective-address projection, but replace locality lookup with
    # audited source identities. Keep the source's administrative name semantics.
    projection = address_search.SQL.split("SELECT v.bundesland", 1)[1].split("FROM ids", 1)[0]
    join = ""
    if use_city_alias:
        projection = projection.replace("v.ort_effective AS ort,", """
           coalesce(c.lookup_ort,v.ort_effective) AS ort,
           CASE WHEN c.lookup_ort IS NOT NULL THEN v.ort_effective END AS ort_source_name,
           c.vg25_run_id AS ort_alias_vg25_run_id,
           CASE WHEN c.lookup_ort IS NOT NULL THEN 'CC-BY-4.0' END AS ort_alias_license,""")
        projection = projection.replace("v.ort_method,v.strasse_method,", """
           CASE WHEN c.lookup_ort IS NOT NULL THEN 'vg25_verified_administrative_suffix_alias'
                ELSE v.ort_method END AS ort_method,v.strasse_method,""")
        join = city_alias.join("c", "v")
    return f"""
    WITH d AS MATERIALIZED ({refs_sql(classes,'land')} LIMIT 1001)
    SELECT d.bundesland{projection.replace('v.source_id','d.source_id',1).rstrip()}, {FIELDS}
    FROM d
    LEFT JOIN LATERAL (
      SELECT e.* FROM behoerden.adressen_de_search_effective e
      WHERE e.bundesland=d.bundesland AND e.source_id=d.source_id OFFSET 0
    ) v ON true
    {join}
    ORDER BY v.bundesland,v.source_id
    LIMIT 1001
    """


def osm_sql(classes):
    tail = address_search_osm.SQL[address_search_osm.SQL.index("SELECT o.quellregion,"):]
    tail = tail.replace("o.osm_id,o.ort,o.strasse", "o.osm_id,o.ort,o.strasse,o.addr_place")
    tail = tail.replace("copies.conflict AS identity_conflict",
                        "copies.conflict AS identity_conflict," + FIELDS.replace("d.", "o."))
    # FIELDS refer to reference_id and nnid in candidates, not raw OSM fields.
    return f"""
    WITH d AS MATERIALIZED ({refs_sql(classes,'osm')} LIMIT 1001),
    candidates AS MATERIALIZED (
      SELECT o.*,i.metadata,d.reference_id,d.nnid,d.district_name,
             d.district_ags,d.district_ars,d.district_municipality,
             d.district_class,d.district_alias,d.district_assignment_status
      FROM d JOIN behoerden.adressen_osm o USING(quellregion,source_id)
      JOIN behoerden.adressen_osm_import i USING(quellregion)
    )
    {tail}
    """


def address_key(item):
    return (normalized(item.get("strasse") or item.get("addr_place")),
            normalized(item.get("hausnummer")),normalized(item.get("hausnummerzusatz")),
            item.get("ags"),item.get("ars"),item.get("district_nnid"),item.get("district_class"))


def same_pair(conn, land, osm):
    """Exactly the audit's 1:1 criteria; use PostGIS spheroid, not planar distance."""
    if (address_key(land) != address_key(osm) or
            not land.get("district_nnid") or not land["postal"]["plz"] or
            land["postal"]["plz"] != osm["postal"]["plz"]):
        return None
    row = conn.execute("""
        SELECT ST_Distance(ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,
                           ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography) AS distance
    """, (land["lon"],land["lat"],osm["lon"],osm["lat"])).fetchone()
    distance = row["distance"]
    return float(distance) if distance is not None and 0 <= distance <= 10 else None


def resolve_rows(conn, rows, plz):
    examined = len(rows)
    def result(status, matches=(), unresolved=0, **flags):
        return dict(status=status,matches=list(matches),examined=examined,
                    unresolved_postal_candidates=unresolved,**flags)
    if examined > 1000:
        return result("too_many_candidates")
    identities = {}
    for raw in rows:
        item = dict(raw)
        osm = "quellregion" in item
        if osm and item.get("identity_conflict") is not False:
            return result("ambiguous_match",unresolved_identity=True)
        if (not osm and item.get("district_assignment_status")=="unique_spatial_no_source_ags"
                and item.get("lon") is not None and item.get("lat") is not None):
            for field in ("ags","ars"):
                if not item.get(field):
                    item[field]=item["district_"+field]
                    item[field+"_method"]="verified_district_vg25_spatial_unique"
        if (not item.get("ags") or not item.get("ars") or
                item["ags"] != item["district_ags"] or item["ars"] != item["district_ars"]):
            return result("ambiguous_match",unresolved_admin=True)
        identity = ("osm",item["source_id"]) if osm else ("land",item["bundesland"],item["source_id"])
        prior = identities.get(identity)
        if prior is not None:
            if address_key(prior) != address_key(item) or prior["district_reference_id"] != item["district_reference_id"]:
                return result("ambiguous_match",unresolved_identity=True)
            continue
        postal = resolve_postcode(conn,item["lon"],item["lat"],item["source_plz"])
        item.update(postal=postal, address_inventory="osm" if osm else "land",
                    ortsteil=item["district_name"],ortsteil_quality_class=item["district_class"],
                    ortsteil_method=("verified_class_A_district_search_alias" if item["district_class"]=="A"
                                     else "verified_class_S_settlement_search_alias"),
                    ortsteil_postal_authoritative=False,
                    ortsteil_sources=(["BKG GN250","OpenStreetMap","BKG VG25"] if item["district_class"]=="A"
                                      else ["BKG GN250","BKG DLM250","BKG VG25"]),
                    ortsteil_licenses=(["dl-de/by-2-0","ODbL-1.0","CC-BY-4.0"] if item["district_class"]=="A"
                                       else ["dl-de/by-2-0","CC-BY-4.0"]))
        if osm:
            if item["lizenz"] != "ODbL-1.0":
                raise ValueError("Unexpected OSM address license")
            item.update(authoritative=False,ags_method="vg25_spatial_unique",ars_method="vg25_spatial_unique",
                        ort_method="osm_address_tag",strasse_method="osm_address_tag")
            if item["source_plz"]:
                postal.update(plz_source="OpenStreetMap via Geofabrik",plz_method="osm_address_tag",
                              plz_license="ODbL-1.0",plz_authoritative=False,plz_attribution=item["attribution"])
            if not item["strasse"] and item.get("addr_place"):
                item.update(address_designator="addr:place",place_method="osm_addr_place_tag",strasse_method=None)
        if not item.get("ort") and item.get("district_municipality"):
            item.update(source_ort=item.get("ort"),ort=item["district_municipality"],
                        ort_method="vg25_municipality_search_alias",ort_source="BKG VG25",
                        ort_postal_authoritative=False,ort_license="CC-BY-4.0")
        identities[identity] = item
    items = list(identities.values())
    # No pairing after postcode filtering: first require one identity per source.
    if len(items)==2 and {m["address_inventory"] for m in items}=={"land","osm"}:
        land,osm = sorted(items,key=lambda m:m["address_inventory"])
        distance = same_pair(conn,land,osm)
        if distance is not None:
            land["duplicate_sources"] = [dict(osm,duplicate_match_method="district_cross_inventory_nearby",
                                               distance_m=round(distance,2),duplicate_match_threshold_m=10)]
            items = [land]
    unresolved = sum(1 for m in items if plz and m["postal"]["plz"] is None)
    matches = [m for m in items if not plz or m["postal"]["plz"]==plz]
    status = ("unique_match" if len(matches)==1 and not unresolved else
              "ambiguous_match" if matches else "postal_unresolved" if unresolved else "no_match")
    return result(status,matches,unresolved)


def search_district(conn, ort, strasse, hausnummer, suffix=None, plz=None):
    classes = available(conn)
    if not classes:
        return dict(status="no_match",matches=[],examined=0,unresolved_postal_candidates=0)
    params = dict(ort=ort.strip(),strasse=strasse.strip(),hnr=hausnummer.strip(),
                  suffix=suffix.strip() if suffix is not None else None)
    rows = list(conn.execute(land_sql(classes,city_alias.available(conn)),params).fetchall())
    if len(rows)<=1000:
        rows.extend(conn.execute(osm_sql(classes),params).fetchall())
    return resolve_rows(conn,rows,normalize_source_plz(plz))


def like_prefix(value):
    return value.strip().lower().replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"


def suggestion_keys(conn, road, locality, number, classes):
    """Bounded prefix lookup. Return only complete alias texts for verification."""
    params = dict(city_pattern=like_prefix(locality),street_pattern=like_prefix(road),
                  number_pattern=like_prefix(number.rstrip("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")))
    sql = " UNION ALL ".join(refs_sql(classes,i,prefix=True) for i in ("land","osm"))
    # Different region-column names in the UNION are positional only.
    return conn.execute(f"""
        SELECT * FROM (
          SELECT DISTINCT street_key,number_key,suffix_key,district_alias
          FROM ({sql}) refs
          WHERE lower(number_key||suffix_key) LIKE %(full_number)s
        ) keys
        ORDER BY (lower(district_alias)=lower(%(city_exact)s)) DESC,
                 (street_key=lower(%(street_exact)s)) DESC,
                 (lower(number_key||suffix_key)=lower(%(number_exact)s)) DESC,
                 district_alias,street_key,number_key,suffix_key LIMIT 12
    """,dict(params,full_number=like_prefix(number),city_exact=locality,
             street_exact=road,number_exact=number)).fetchall()
