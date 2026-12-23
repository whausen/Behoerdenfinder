"""Local DEV autocomplete: name catalog and bounded exact street house-number lookup."""
import argparse
import re
from . import city_alias

def key(value):
    value=re.sub(r"[\s-]+"," ",value.strip().lower().replace(".",""))
    return value.replace("ß","ss").replace("ä","ae").replace("ö","oe").replace("ü","ue")

def prefix(value):
    return key(value).replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"

def db_key(expr):
    return ("replace(replace(replace(replace(regexp_replace("
            f"replace(lower(btrim({expr})),'.',''),'[[:space:]-]+',' ','g'),"
            "'ß','ss'),'ä','ae'),'ö','oe'),'ü','ue')")

CATALOG = "behoerden.adressen_de_suggest_streets"
BUILD = f"""
INSERT INTO {CATALOG} (ort,strasse,ort_key,strasse_key)
SELECT ort,strasse,{db_key("ort")},{db_key("strasse")}
FROM (
    SELECT DISTINCT btrim(ort) AS ort,btrim(strasse) AS strasse
    FROM behoerden.adressen_de
    WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL
      AND btrim(ort)<>'' AND btrim(strasse)<>''
    UNION
    SELECT btrim(m.municipality),btrim(k.street)
    FROM behoerden.adressen_de_he_street_ref k
    JOIN behoerden.adressen_de_he_municipality_ref m ON m.ags=k.ags
    JOIN behoerden.adressen_de_import i ON i.bundesland='06'
    JOIN behoerden.adressen_de_he_names_snapshot s ON s.bundesland='06'
        AND s.nas_sha256=i.metadata->>'sha256'
        AND s.nas_imported_at=i.metadata->>'imported_at'
    WHERE btrim(m.municipality)<>'' AND btrim(k.street)<>''
) names
WHERE true
ON CONFLICT DO NOTHING
"""
ALIASES = "behoerden.adressen_de_suggest_street_aliases"
STREETS_BASE = f"""
SELECT ort,strasse FROM {CATALOG}
WHERE strasse_key LIKE %(street)s AND ort_key LIKE %(city)s
ORDER BY strasse_key,ort_key,strasse,ort LIMIT 12
"""
STREETS = f"""
WITH hits AS (
    (SELECT ort,strasse,CASE WHEN strasse_key=%(exact)s THEN 0 ELSE 2 END AS priority
     FROM {CATALOG}
     WHERE strasse_key LIKE %(street)s AND ort_key LIKE %(city)s
     ORDER BY priority,strasse_key,ort_key,strasse,ort LIMIT 12)
    UNION ALL
    (SELECT ort,strasse,CASE WHEN alias_key=%(exact)s THEN 1 ELSE 3 END AS priority
     FROM {ALIASES}
     WHERE alias_key LIKE %(street)s AND ort_key LIKE %(city)s
     ORDER BY priority,alias_key,ort_key,strasse,ort LIMIT 12)
)
SELECT ort,strasse FROM hits
GROUP BY ort,strasse ORDER BY min(priority),strasse,ort LIMIT 12
"""
# pg_trgm narrows the indexed candidate set; Python checks actual edit distance.
# %% is the escaped PostgreSQL % operator in psycopg parameterized SQL.
FUZZY_STREETS = f"""
(SELECT ort,strasse,strasse_key AS matched_key,
        similarity(strasse_key,%(exact)s) AS score
 FROM {CATALOG}
 WHERE strasse_key %% %(exact)s AND ort_key LIKE %(city)s
 ORDER BY score DESC,strasse_key,ort,strasse LIMIT 48)
UNION ALL
(SELECT ort,strasse,alias_key AS matched_key,
        similarity(alias_key,%(exact)s) AS score
 FROM {ALIASES}
 WHERE alias_key %% %(exact)s AND ort_key LIKE %(city)s
 ORDER BY score DESC,alias_key,ort,strasse LIMIT 48)
"""
FUZZY_INDEXES = (
    "behoerden.adressen_de_suggest_street_trgm_idx",
    "behoerden.adressen_de_suggest_alias_trgm_idx",
)

def edit_distance(a,b):
    """Optimal string alignment distance, including adjacent transpositions."""
    prevprev=None
    prev=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        curr=[i]
        for j,y in enumerate(b,1):
            v=min(curr[j-1]+1,prev[j]+1,prev[j-1]+(x!=y))
            if i>=2 and j>=2 and x==b[j-2] and a[i-2]==y:
                v=min(v,prevprev[j-2]+1)
            curr.append(v)
        prevprev,prev=prev,curr
    return prev[-1]

def fuzzy_budget(value):
    return 0 if not 6<=len(value)<=80 else 1 if len(value)<10 else 2

def fuzzy_rows(conn,road,city):
    exact=key(road)
    budget=fuzzy_budget(exact)
    if not budget:
        return []
    conn.execute("SELECT set_config('pg_trgm.similarity_threshold','0.3',true)")
    rows=conn.execute(FUZZY_STREETS,dict(exact=exact,city=prefix(city))).fetchall()
    ranked=[]
    for row in rows:
        candidate=row["matched_key"]
        if abs(len(candidate)-len(exact))>budget:
            continue
        distance=edit_distance(exact,candidate)
        if distance<=budget:
            ranked.append((distance,-row["score"],row["strasse"],row["ort"]))
    unique={}
    for _,_,street,ort in sorted(ranked):
        unique.setdefault((street,ort),dict(strasse=street,ort=ort))
    return list(unique.values())[:12]

CITIES = f"""
SELECT DISTINCT properties->>'gen' AS ort
FROM behoerden.boundaries WHERE source_id='vg25_gem'
AND {db_key("properties->>'gen'")} LIKE %(city)s
ORDER BY ort LIMIT 6
"""
FUZZY_CITIES = f"""
SELECT DISTINCT properties->>'gen' AS ort,
       {db_key("properties->>'gen'")} AS matched_key,
       similarity({db_key("properties->>'gen'")},%(exact)s) AS score
FROM behoerden.boundaries WHERE source_id='vg25_gem'
AND length({db_key("properties->>'gen'")}) BETWEEN %(minlen)s AND %(maxlen)s
ORDER BY score DESC,ort
"""

def fuzzy_cities(conn,value):
    exact=key(value)
    budget=1 if 5<=len(exact)<10 else fuzzy_budget(exact)
    if not budget:
        return []
    # VG25 has only about 11,000 municipalities. Length filtering avoids
    # a trigram cutoff that would lose short transpositions such as Mianz.
    rows=conn.execute(FUZZY_CITIES,dict(exact=exact,minlen=len(exact)-budget,maxlen=len(exact)+budget)).fetchall()
    ranked=[]
    for row in rows:
        if not row["ort"] or abs(len(row["matched_key"])-len(exact))>budget:
            continue
        distance=edit_distance(exact,row["matched_key"])
        if distance<=budget:
            ranked.append((distance,-row["score"],row["ort"]))
    return list(dict.fromkeys(ort for _,_,ort in sorted(ranked)))[:6]

# OSM areas are only a live fallback for records lacking source PLZ.
# The subdivisions allow use of the existing address geometry index.
POSTAL_AREA = """
SELECT p.geom FROM behoerden.plz_gebiete_osm p
CROSS JOIN behoerden.plz_gebiete_osm_import i
WHERE p.plz=%(plz)s AND i.singleton
AND i.metadata->>'complete'='true' AND i.metadata->>'license'='ODbL-1.0'
"""
POSTAL_CITIES = f"""
WITH area AS MATERIALIZED ({POSTAL_AREA}),
municipalities AS MATERIALIZED (
    SELECT b.properties->>'ags' AS ags,b.properties->>'gen' AS ort,b.geom
    FROM area JOIN behoerden.boundaries b ON b.geom && area.geom
    WHERE b.source_id='vg25_gem'
      AND {db_key("b.properties->>'gen'")} LIKE %(city)s
      AND ST_Intersects(b.geom,area.geom)
      AND ST_Area(ST_CollectionExtract(ST_Intersection(b.geom,area.geom),3))>0
), parts AS MATERIALIZED (
    SELECT ST_Subdivide(geom,256) AS geom FROM area
), points AS MATERIALIZED (
    SELECT a.bundesland,a.source_id,a.ags,a.geom,a.plz
    FROM behoerden.adressen_de a WHERE a.plz=%(plz)s
    UNION ALL
    SELECT a.bundesland,a.source_id,a.ags,a.geom,a.plz
    FROM parts JOIN behoerden.adressen_de a ON a.geom && parts.geom
    WHERE a.plz IS NULL AND ST_Covers(parts.geom,a.geom)
), supported AS (
    SELECT m.ort,a.bundesland,a.source_id,a.plz
    FROM municipalities m JOIN points a ON (
        a.ags=m.ags OR (a.ags IS NULL AND a.bundesland=left(m.ags,2)
                        AND a.geom && m.geom AND ST_Covers(m.geom,a.geom))
    )
    WHERE a.plz IS NOT NULL OR NOT EXISTS (
        SELECT 1 FROM behoerden.plz_gebiete_osm p
        WHERE p.plz<>%(plz)s AND p.geom && a.geom AND ST_Covers(p.geom,a.geom)
    )
)
SELECT ort,count(DISTINCT (bundesland,source_id)) AS address_count,
       count(DISTINCT (bundesland,source_id)) FILTER (WHERE plz IS NOT NULL) AS source_plz_count
FROM supported
WHERE ort IS NOT NULL
GROUP BY ort
ORDER BY source_plz_count DESC,address_count DESC,ort LIMIT 6
"""
POSTAL_STREETS = f"""
WITH area AS MATERIALIZED ({POSTAL_AREA}),
parts AS MATERIALIZED (SELECT ST_Subdivide(geom,256) AS geom FROM area),
points AS MATERIALIZED (
    SELECT a.ort,a.strasse,a.hausnummer,a.hausnummerzusatz,a.ags,a.bundesland,
           a.strassenschluessel,a.geom,a.plz
    FROM behoerden.adressen_de a WHERE a.plz=%(plz)s
    UNION ALL
    SELECT a.ort,a.strasse,a.hausnummer,a.hausnummerzusatz,a.ags,a.bundesland,
           a.strassenschluessel,a.geom,a.plz
    FROM parts JOIN behoerden.adressen_de a ON a.geom && parts.geom
    WHERE a.plz IS NULL AND ST_Covers(parts.geom,a.geom)
), names AS (
    SELECT coalesce(a.ort,m.municipality) AS ort,
           coalesce(a.strasse,k.street) AS strasse,
           btrim(a.hausnummer) AS hnr,btrim(coalesce(a.hausnummerzusatz,'')) AS suffix,
           a.geom,a.plz
    FROM points a
    LEFT JOIN behoerden.adressen_de_import i ON a.bundesland='06' AND i.bundesland=a.bundesland
    LEFT JOIN behoerden.adressen_de_he_names_snapshot s ON s.bundesland=i.bundesland
        AND s.nas_sha256=i.metadata->>'sha256' AND s.nas_imported_at=i.metadata->>'imported_at'
    LEFT JOIN behoerden.adressen_de_he_street_ref k ON s.bundesland='06' AND a.ags=k.ags
        AND a.strassenschluessel ~ '^[0-9]{{1,5}}$' AND lpad(a.strassenschluessel,5,'0')=k.key_norm
    LEFT JOIN behoerden.adressen_de_he_municipality_ref m ON s.bundesland='06' AND a.ags=m.ags
), filtered AS MATERIALIZED (
    SELECT btrim(ort) AS ort,btrim(strasse) AS strasse,
           CASE WHEN %(number)s::text IS NULL THEN NULL ELSE hnr END AS hnr,
           CASE WHEN %(number)s::text IS NULL THEN NULL ELSE suffix END AS suffix,
           geom,plz,{db_key("strasse")} AS street_key,
           {db_key("ort")} LIKE %(city)s AS city_match
    FROM names
    WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hnr IS NOT NULL
      AND btrim(ort)<>'' AND btrim(strasse)<>''
      AND ({db_key("ort")} LIKE %(city)s OR
           (%(allow_other)s AND {db_key("strasse")}=%(exact)s
            AND lower(hnr||suffix)=%(number_exact)s::text))
      AND ({db_key("strasse")} LIKE %(street)s OR {db_key("strasse")} LIKE %(word)s)
      AND (%(number)s::text IS NULL OR
           (hnr ~ '^[0-9]+$' AND suffix ~ '^[A-Za-z]?$' AND lower(hnr||suffix) LIKE %(number)s))
)
SELECT ort,strasse,hnr,suffix, bool_or(plz IS NOT NULL) AS has_source_plz,
       bool_or(city_match) AS matches_city
FROM filtered f
WHERE f.plz IS NOT NULL OR NOT EXISTS (
    SELECT 1 FROM behoerden.plz_gebiete_osm p
    WHERE p.plz<>%(plz)s AND p.geom && f.geom AND ST_Covers(p.geom,f.geom)
)
GROUP BY ort,strasse,hnr,suffix
ORDER BY min(CASE WHEN street_key=%(exact)s AND lower(hnr||suffix)=%(number_exact)s::text
                       AND city_match THEN 0
                  WHEN street_key=%(exact)s AND lower(hnr||suffix)=%(number_exact)s::text THEN 1
                  WHEN city_match THEN 2 ELSE 3 END),
         min(CASE WHEN street_key=%(exact)s THEN 0
                  WHEN street_key LIKE %(street)s THEN 1 ELSE 2 END),
         strasse,ort,length(hnr),hnr,suffix LIMIT 6
"""

HOUSES = """
WITH h AS (
    SELECT btrim(hausnummer) AS hnr,btrim(coalesce(hausnummerzusatz,'')) AS suffix
    FROM behoerden.adressen_de
    WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL
      AND lower(btrim(ort))=lower(%(ort)s) AND lower(btrim(strasse))=lower(%(street)s)
    UNION
    SELECT btrim(a.hausnummer),btrim(coalesce(a.hausnummerzusatz,''))
    FROM behoerden.adressen_de_he_municipality_ref m
    JOIN behoerden.adressen_de_he_street_ref k ON k.ags=m.ags
    JOIN behoerden.adressen_de a ON a.ags=k.ags AND a.bundesland='06'
      AND a.strassenschluessel ~ '^[0-9]{1,5}$'
      AND lpad(a.strassenschluessel,5,'0')=k.key_norm
    WHERE lower(btrim(m.municipality))=lower(%(ort)s)
      AND lower(btrim(k.street))=lower(%(street)s) AND a.hausnummer IS NOT NULL
)
SELECT hnr,suffix FROM h
WHERE hnr ~ '^[0-9]+$' AND suffix ~ '^[A-Za-z]?$'
AND lower(hnr||suffix) LIKE %(number)s
ORDER BY length(hnr),hnr,suffix LIMIT 6
"""
NUMBER = re.compile(r"^(.+?)\s+([0-9]+)\s*([A-Za-z]?)$")

def prepare_catalog(conn):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_de_suggest_streets'))")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS {CATALOG} (
        ort text NOT NULL,strasse text NOT NULL,ort_key text NOT NULL,strasse_key text NOT NULL,
        PRIMARY KEY(ort,strasse))""")
    # MVCC: old catalogue remains visible until successful commit.
    conn.execute(f"DELETE FROM {CATALOG}")
    print("Straßen- und Ortsnamen aus Adressbestand ableiten",flush=True)
    conn.execute(BUILD)
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_de_suggest_street_prefix_idx
        ON {CATALOG} (strasse_key text_pattern_ops,ort_key text_pattern_ops)""")
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_de_suggest_city_prefix_idx
        ON {CATALOG} (ort_key text_pattern_ops,strasse_key text_pattern_ops)""")
    conn.execute(f"ANALYZE {CATALOG}")
    n=conn.execute(f"SELECT count(*) AS n FROM {CATALOG}").fetchone()["n"]
    if not n:
        raise ValueError("Leerer Suchkatalog")
    return n

def prepare_aliases(conn):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_de_suggest_streets'))")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS {ALIASES} (
        ort text NOT NULL,strasse text NOT NULL,ort_key text NOT NULL,alias_key text NOT NULL,
        PRIMARY KEY(alias_key,ort,strasse))""")
    conn.execute(f"DELETE FROM {ALIASES}")
    print("Weitere Wortanfänge aus Straßenkatalog ableiten",flush=True)
    conn.execute(f"""
        WITH split AS (
            SELECT ort,strasse,ort_key,regexp_split_to_array(strasse_key,' +') AS words
            FROM {CATALOG}
        ), suffixes AS (
            SELECT ort,strasse,ort_key,
                array_to_string(words[part.n:cardinality(words)],' ') AS alias_key
            FROM split CROSS JOIN LATERAL generate_subscripts(words,1) AS part(n)
            WHERE part.n>1
        )
        INSERT INTO {ALIASES} (ort,strasse,ort_key,alias_key)
        SELECT ort,strasse,ort_key,alias_key FROM suffixes
        WHERE length(alias_key)>=3 AND alias_key<>''
        ON CONFLICT DO NOTHING
    """)
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_de_suggest_alias_prefix_idx
        ON {ALIASES} (alias_key text_pattern_ops,ort_key text_pattern_ops)""")
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_de_suggest_alias_city_idx
        ON {ALIASES} (ort_key text_pattern_ops,alias_key text_pattern_ops)""")
    conn.execute(f"ANALYZE {ALIASES}")
    return conn.execute(f"SELECT count(*) AS n FROM {ALIASES}").fetchone()["n"]

def prepare_fuzzy(conn):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_de_suggest_streets'))")
    conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    print("Trigramm-Indizes für Straßen und Suchaliase vorbereiten",flush=True)
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_de_suggest_street_trgm_idx
        ON {CATALOG} USING gin (strasse_key gin_trgm_ops)""")
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_de_suggest_alias_trgm_idx
        ON {ALIASES} USING gin (alias_key gin_trgm_ops)""")
    for table in (CATALOG,ALIASES):
        conn.execute(f"ANALYZE {table}")

def city_street_names(conn,ort,street):
    # The catalog has no AGS: resolve the displayed name against actual
    # indexed source rows, never normalize solely from the text of a name.
    if "," not in ort or not city_alias.available(conn):
        return [ort]
    sql=f"""SELECT DISTINCT coalesce(c.lookup_ort,a.ort) AS ort
        FROM behoerden.adressen_de a {city_alias.join("c","a")}
        WHERE a.ort IS NOT NULL AND a.strasse IS NOT NULL AND a.hausnummer IS NOT NULL
          AND lower(btrim(a.ort))=lower(%(ort)s) AND lower(btrim(a.strasse))=lower(%(street)s)
        ORDER BY ort"""
    return [r["ort"] for r in conn.execute(sql,dict(ort=ort,street=street)).fetchall()] or [ort]


def city_house_sql():
    sql=HOUSES.replace("SELECT btrim(hausnummer) AS hnr,btrim(coalesce(hausnummerzusatz,'')) AS suffix",
        "SELECT btrim(a.hausnummer) AS hnr,btrim(coalesce(a.hausnummerzusatz,'')) AS suffix,coalesce(c.lookup_ort,a.ort) AS ort")
    sql=sql.replace("FROM behoerden.adressen_de\n", "FROM behoerden.adressen_de a "+city_alias.join("c","a")+"\n",1)
    sql=sql.replace("SELECT btrim(a.hausnummer),btrim(coalesce(a.hausnummerzusatz,''))",
                    "SELECT btrim(a.hausnummer),btrim(coalesce(a.hausnummerzusatz,'')),m.municipality")
    sql=sql.replace("SELECT hnr,suffix FROM h","SELECT hnr,suffix,ort FROM h").replace("ORDER BY length(hnr),hnr,suffix LIMIT","ORDER BY length(hnr),hnr,suffix,ort LIMIT")
    return sql


def postal_city_sql():
    return POSTAL_STREETS.replace("coalesce(a.ort,m.municipality) AS ort,",
        "coalesce(c.lookup_ort,a.ort,m.municipality) AS ort,coalesce(a.ort,m.municipality) AS source_ort,").replace(
        "FROM points a\n", "FROM points a "+city_alias.join("c","a")+"\n",1).replace(
        f'{db_key("ort")} LIKE %(city)s',f'({db_key("ort")} LIKE %(city)s OR {db_key("source_ort")} LIKE %(city)s)')


def parse(query):
    parts=[s.strip() for s in query.split(",")]
    pairs=[(parts[0],"")] if len(parts)==1 else [(parts[0],", ".join(parts[1:])),(parts[-1],", ".join(parts[:-1]))] if all(parts) else []
    result=[]
    for road,city in pairs:
        m=NUMBER.fullmatch(road)
        number=(m[2]+m[3]).lower() if m else None
        road=m[1] if m else road
        if len(key(road))>=3 and (not city or len(key(city))>=2):
            result.append((road,city,number))
    return result

POSTAL_PREFIX = re.compile(r"^([0-9]{5})(?:\s+(.+))?$")

def parse_postal(query):
    """Recognize an explicit leading PLZ or PLZ at the start of a comma part."""
    parts=[s.strip() for s in query.split(",")]
    if len(parts)==1:
        m=POSTAL_PREFIX.fullmatch(parts[0])
        return (m[1],m[2] or "","",True) if m else None
    if len(parts)>=2 and all(parts):
        for road,locality in ((parts[0],", ".join(parts[1:])),(parts[-1],", ".join(parts[:-1]))):
            m=POSTAL_PREFIX.fullmatch(locality)
            if m:
                return (m[1],road,m[2] or "",False)
    return None

def suggest_postal(conn,parsed,limit):
    plz,road,city,standalone=parsed
    result={}
    if standalone and not any(c.isdigit() for c in road):
        for row in conn.execute(POSTAL_CITIES,dict(plz=plz,city=prefix(road))).fetchall():
            if row["ort"]:
                text=f"{plz} {row['ort']}"
                source_count=row["source_plz_count"]
                address_count=row["address_count"]
                if not address_count:
                    continue
                method=("source_address_points" if source_count==address_count
                        else "source_and_osm_address_points" if source_count
                        else "osm_address_points")
                result[text]=dict(text=text,label=f"{plz} – Gemeinde {row['ort']}",
                                  genauigkeit="ort",plz_method=method,
                                  address_count=address_count,source_plz_count=source_count)
    if len(result)>=limit or not road:
        return list(result.values())[:limit]
    m=NUMBER.fullmatch(road)
    number_exact=(m[2]+m[3]).lower() if m else None
    number=prefix(number_exact) if number_exact is not None else None
    street=m[1] if m else road
    if len(key(street))<3:
        return list(result.values())[:limit]
    pat=prefix(street)
    # Only a complete street and exact house number may surface an address
    # outside the supplied locality. Keep that locality distinction visible;
    # neither infer a postal locality nor change the stored municipality.
    sql=postal_city_sql() if city_alias.available(conn) else POSTAL_STREETS
    rows=conn.execute(sql,dict(plz=plz,city=prefix(city),street=pat,
                       word="% "+pat,exact=key(street),number=number,
                       number_exact=number_exact,allow_other=bool(city and number_exact))).fetchall()
    for row in rows:
        roadname=row["strasse"]
        if number is not None:
            roadname+=f" {row['hnr']}{row['suffix']}"
        text=f"{roadname}, {plz} {row['ort']}"
        result[text]=dict(text=text,genauigkeit="hausnummer" if number is not None else "strasse",
                          plz_method="source" if row["has_source_plz"] else "osm_point_in_polygon")
        if not row["matches_city"]:
            result[text].update(label=f"{roadname}, {plz} – Adressort im Datenbestand: {row['ort']}",
                                ort_match_method="alternative_address_place")
        if len(result)>=limit:
            break
    return list(result.values())[:limit]

def add_street_rows(conn,result,rows,number,limit):
    for row in rows:
        ort,street=row["ort"],row["strasse"]
        if number is None:
            for display in city_street_names(conn,ort,street):
                text=f"{street}, {display}"
                result[text]=dict(text=text,genauigkeit="strasse")
        elif len(result)<limit:
            sql=city_house_sql() if "," in ort and city_alias.available(conn) else HOUSES
            for h in conn.execute(sql,dict(ort=ort,street=street,number=prefix(number))).fetchall():
                text=f"{street} {h['hnr']}{h['suffix']}, {h.get('ort',ort)}"
                result[text]=dict(text=text,genauigkeit="hausnummer")
        if len(result)>=limit:
            break

def suggest_existing(conn,query,limit=6):
    query=" ".join(query.split())
    if not 3<=len(query)<=200:
        return []
    limit=max(1,min(6,limit))
    ready=conn.execute("""SELECT to_regclass(%s) IS NOT NULL AS ready,
        to_regclass(%s) IS NOT NULL AS aliases_ready""",(CATALOG,ALIASES)).fetchone()
    if not ready["ready"]:
        return []
    postal=parse_postal(query)
    if postal is not None:
        return suggest_postal(conn,postal,limit)
    qualified=city_alias.qualified_place(conn,query)
    if qualified:
        names=conn.execute(f"""SELECT DISTINCT lookup_ort AS ort FROM {city_alias.VIEW}
            WHERE lower(btrim(source_ort))=lower(%s) ORDER BY ort LIMIT 6""",(qualified[0],)).fetchall()
        return [dict(text=r["ort"],genauigkeit="ort") for r in names][:limit]
    street_sql=STREETS if ready["aliases_ready"] else STREETS_BASE
    result={}
    if "," not in query and not any(c.isdigit() for c in query):
        for row in conn.execute(CITIES,dict(city=prefix(query))).fetchall():
            if row["ort"]:
                result[row["ort"]]=dict(text=row["ort"],genauigkeit="ort")
    # Exact bare municipality queries must not be mixed with unrelated streets.
    exact_cities=[item for item in result.values() if key(item["text"])==key(query)]
    if exact_cities:
        return exact_cities[:limit]
    candidates=parse(query)
    found_street=False
    for road,city,number in candidates:
        rows=conn.execute(street_sql,dict(street=prefix(road),city=prefix(city),exact=key(road))).fetchall()
        found_street=found_street or bool(rows)
        add_street_rows(conn,result,rows,number,limit)
        if len(result)>=limit:
            break
    # Never substitute another street to make a missing house number fit.
    city_fuzzy_possible=any(city and 5<=len(key(city))<=80 for _,city,_ in candidates)
    bare_city="," not in query and not any(c.isdigit() for c in query) and 5<=len(key(query))<=80
    if not result and not found_street and ready["aliases_ready"] and (
            bare_city or city_fuzzy_possible or any(fuzzy_budget(key(road)) for road,_,_ in candidates)):
        enabled=conn.execute("""SELECT count(*)=2 AS ready FROM pg_index
            WHERE indexrelid IN (to_regclass(%s),to_regclass(%s))
              AND indisvalid AND indisready""",FUZZY_INDEXES).fetchone()["ready"]
        if enabled:
            # First allow a misspelled municipality with a valid street prefix.
            for road,city,number in candidates:
                if not city:
                    continue
                for canonical in fuzzy_cities(conn,city):
                    rows=conn.execute(street_sql,dict(street=prefix(road),city=prefix(canonical),exact=key(road))).fetchall()
                    rows=[row for row in rows if key(row["ort"])==key(canonical)]
                    found_street=found_street or bool(rows)
                    add_street_rows(conn,result,rows,number,limit)
                    if len(result)>=limit:
                        break
                if len(result)>=limit:
                    break
            if not result and not found_street:
                for road,city,number in candidates:
                    add_street_rows(conn,result,fuzzy_rows(conn,road,city),number,limit)
                    if len(result)>=limit:
                        break
            if bare_city and not result:
                for ort in fuzzy_cities(conn,query):
                    result[ort]=dict(text=ort,genauigkeit="ort")
    return list(result.values())[:limit]


# OSM address suggestions are derived only from the separate OSM inventory.
# Do not create a joined or enriched official catalogue.
OSM_SUGGEST_INDEXES = ("behoerden.adressen_osm_suggest_street_idx",
                       "behoerden.adressen_osm_suggest_city_idx")
OSM_SUGGEST_FILTER = "ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL"
OSM_HOUSES = f"""
SELECT DISTINCT ort,strasse,hausnummer AS hnr,
       coalesce(hausnummerzusatz,'') AS suffix,
       CASE WHEN lower(hausnummer||coalesce(hausnummerzusatz,''))=%(number_exact)s
            THEN 0 ELSE 1 END AS number_rank,
       CASE WHEN {db_key("strasse")}=%(street_exact)s THEN 0 ELSE 1 END AS street_rank
FROM behoerden.adressen_osm
WHERE {OSM_SUGGEST_FILTER}
  AND {db_key("strasse")} LIKE %(street)s
  AND {db_key("ort")} LIKE %(city)s
  AND lower(hausnummer||coalesce(hausnummerzusatz,'')) LIKE %(number)s
  AND (%(plz)s::text IS NULL OR plz=%(plz)s OR plz IS NULL)
ORDER BY street_rank,number_rank,strasse,ort,hnr,suffix LIMIT 12
"""


OSM_ALIAS_HOUSES = f"""
SELECT DISTINCT a.municipality_name AS ort,o.strasse,o.hausnummer AS hnr,
       coalesce(o.hausnummerzusatz,'') AS suffix,
       CASE WHEN lower(o.hausnummer||coalesce(o.hausnummerzusatz,''))=%(number_exact)s
            THEN 0 ELSE 1 END AS number_rank,
       CASE WHEN {db_key("a.street_key")}=%(street_exact)s THEN 0 ELSE 1 END AS street_rank
FROM behoerden.adressen_osm_locality_current a
JOIN behoerden.adressen_osm o USING (source_id,quellregion)
WHERE {db_key("a.street_key")} LIKE %(street)s
  AND {db_key("a.municipality_name")} LIKE %(city)s
  AND lower(o.hausnummer||coalesce(o.hausnummerzusatz,'')) LIKE %(number)s
  AND o.ort IS NULL
  AND (%(plz)s::text IS NULL OR o.plz=%(plz)s OR o.plz IS NULL)
ORDER BY street_rank,number_rank,strasse,ort,hnr,suffix LIMIT 12
"""

OSM_PLACE_HOUSES = f"""
SELECT DISTINCT a.lookup_city AS ort,o.addr_place AS strasse,o.hausnummer AS hnr,
       coalesce(o.hausnummerzusatz,'') AS suffix,
       CASE WHEN lower(o.hausnummer||coalesce(o.hausnummerzusatz,''))=%(number_exact)s
            THEN 0 ELSE 1 END AS number_rank,
       CASE WHEN {db_key("a.place_key")}=%(street_exact)s THEN 0 ELSE 1 END AS street_rank
FROM behoerden.adressen_osm_place_current a
JOIN behoerden.adressen_osm o USING (source_id,quellregion)
WHERE {db_key("a.place_key")} LIKE %(street)s
  AND {db_key("a.lookup_city")} LIKE %(city)s
  AND lower(o.hausnummer||coalesce(o.hausnummerzusatz,'')) LIKE %(number)s
  AND o.strasse IS NULL AND o.addr_place IS NOT NULL
  AND (%(plz)s::text IS NULL OR o.plz=%(plz)s OR o.plz IS NULL)
ORDER BY street_rank,number_rank,strasse,ort,hnr,suffix LIMIT 12
"""

# Bound snapshot-reference candidates before accessing the raw OSM inventory.
OSM_PLACE_NATIONAL_HOUSES = f"""
WITH refs AS MATERIALIZED (
    SELECT source_id,quellregion,lookup_city,place_key,house_number,suffix_key,
           CASE WHEN {db_key("place_key")}=%(street_exact)s THEN 0 ELSE 1 END AS place_rank,
           CASE WHEN lower(house_number||suffix_key)=%(number_exact)s THEN 0 ELSE 1 END AS number_rank
    FROM behoerden.adressen_osm_place_current
    WHERE {db_key("place_key")} LIKE %(street)s
      AND lower(house_number||suffix_key) LIKE %(number)s
    ORDER BY place_rank,number_rank,lookup_city,place_key,house_number,suffix_key,source_id
    LIMIT 48
)
SELECT DISTINCT a.lookup_city AS ort,o.addr_place AS strasse,o.hausnummer AS hnr,
       coalesce(o.hausnummerzusatz,'') AS suffix,o.plz AS source_plz,a.place_rank,a.number_rank
FROM refs a
CROSS JOIN LATERAL (
    SELECT addr_place,hausnummer,hausnummerzusatz,plz
    FROM behoerden.adressen_osm o
    WHERE o.source_id=a.source_id AND o.quellregion=a.quellregion
      AND o.strasse IS NULL AND o.addr_place IS NOT NULL
    OFFSET 0
) o
ORDER BY place_rank,number_rank,strasse,ort,hnr,suffix,source_plz LIMIT 12
"""

def prepare_osm_place(conn):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_osm_place_enrichment'))")
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_osm_place_suggest_city_idx
        ON behoerden.adressen_osm_place_ref (({db_key("lookup_city")}) text_pattern_ops,
                       ({db_key("place_key")}) text_pattern_ops)""")
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_osm_place_suggest_name_idx
        ON behoerden.adressen_osm_place_ref (({db_key("place_key")}) text_pattern_ops,
                       (lower(house_number||suffix_key)) text_pattern_ops)""")
    conn.execute("ANALYZE behoerden.adressen_osm_place_ref")

def place_suggestions_ready(conn):
    row=conn.execute("""SELECT to_regclass('behoerden.adressen_osm_place_current') IS NOT NULL
        AND EXISTS(SELECT 1 FROM pg_index WHERE indexrelid=
          to_regclass('behoerden.adressen_osm_place_suggest_city_idx')
          AND indisvalid AND indisready) AS place_ready""").fetchone()
    return bool(row and row.get("place_ready") is True)

def national_place_suggestions_ready(conn):
    row=conn.execute("""SELECT EXISTS(SELECT 1 FROM pg_index WHERE indexrelid=
          to_regclass('behoerden.adressen_osm_place_suggest_name_idx')
          AND indisvalid AND indisready) AS national_place_ready""").fetchone()
    return bool(row and row.get("national_place_ready") is True)

def prepare_osm_locality(conn):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_osm_locality_enrichment'))")
    conn.execute(f"""CREATE INDEX IF NOT EXISTS adressen_osm_locality_suggest_city_idx
        ON behoerden.adressen_osm_locality_alias (({db_key("municipality_name")}) text_pattern_ops,
                       ({db_key("street_key")}) text_pattern_ops)""")
    conn.execute("ANALYZE behoerden.adressen_osm_locality_alias")

def alias_suggestions_ready(conn):
    row=conn.execute("""SELECT to_regclass('behoerden.adressen_osm_locality_current') IS NOT NULL
        AND EXISTS(SELECT 1 FROM pg_index WHERE indexrelid=
          to_regclass('behoerden.adressen_osm_locality_suggest_city_idx')
          AND indisvalid AND indisready) AS alias_ready""").fetchone()
    return bool(row and row.get("alias_ready"))

def prepare_osm(conn):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('behoerden.adressen_osm'))")
    for name, first, second in (
        ("adressen_osm_suggest_street_idx","strasse","ort"),
        ("adressen_osm_suggest_city_idx","ort","strasse")):
        print("OSM-Index vorbereiten:",name,flush=True)
        conn.execute(f"""CREATE INDEX IF NOT EXISTS {name}
            ON behoerden.adressen_osm (({db_key(first)}) text_pattern_ops,
                ({db_key(second)}) text_pattern_ops)
            WHERE {OSM_SUGGEST_FILTER}""")
    conn.execute("ANALYZE behoerden.adressen_osm")

def osm_house_candidates(query):
    postal=parse_postal(query)
    if postal is not None:
        plz,road,city,_=postal
        m=NUMBER.fullmatch(road)
        if m and len(key(m[1]))>=3:
            return [(m[1],city,(m[2]+m[3]).lower(),plz)]
        return []
    return [(road,city,number,None) for road,city,number in parse(query)
            if number is not None]

def exact_number(text, numbers):
    m=NUMBER.fullmatch(text.split(",",1)[0].strip())
    return bool(m and (m[2]+m[3]).lower() in numbers)

def name_rank(value, requested):
    """Exact, prefix, internal word prefix, other (including fuzzy)."""
    value,requested=key(value),key(requested)
    if not requested or value==requested:
        return 0
    if value.startswith(requested):
        return 1
    if any(value.startswith(requested,i+1) for i,c in enumerate(value) if c==" "):
        return 2
    return 3

def house_rank(item,candidates):
    road,_,city=item["text"].partition(",")
    m=NUMBER.fullmatch(road.strip())
    if not m:
        return (4,4,4,4)
    street,number=m[1],(m[2]+m[3]).lower()
    city=city.strip()
    postal=POSTAL_PREFIX.fullmatch(city)
    postcode=postal[1] if postal else None
    city=(postal[2] or "") if postal else city
    return min((int(bool(plz and postcode!=plz)),name_rank(city,locality),
                name_rank(street,requested),0 if number==hnr else 1 if number.startswith(hnr) else 2)
               for requested,locality,hnr,plz in candidates)

def rank_houses(items,candidates,limit):
    # Stable ties preserve source priority, then original query order.
    return sorted(items,key=lambda item:(house_rank(item,candidates),
                 item.get("address_inventory")=="osm"))[:limit]

def suggest_osm_houses(conn,candidates,existing,limit,*,alias=False,place=False,verified=None):
    from .address_text import search_text_with_osm
    # Skip enrichment only when every slot is already an exact text match.
    if len(existing)>=limit and all(house_rank(item,candidates)==(0,0,0,0) for item in existing):
        return existing
    seen={key(item["text"]) for item in existing}
    extra=[]
    checked=0
    for road,city,number,plz in candidates:
        national=place and not city and not plz
        sql=OSM_PLACE_NATIONAL_HOUSES if national else OSM_PLACE_HOUSES if place else OSM_ALIAS_HOUSES if alias else OSM_HOUSES
        params=dict(street=prefix(road),city=prefix(city),number=prefix(number),number_exact=number,plz=plz,street_exact=key(road))
        rows=conn.execute(sql,params).fetchall()
        for row in rows:
            source_plz=row.get("source_plz") if national else None
            display_plz=plz or (source_plz if source_plz and re.fullmatch(r"[0-9]{5}",source_plz) else None)
            text=f"{row['strasse']} {row['hnr']}{row['suffix']}, " + (
                 f"{display_plz} {row['ort']}" if display_plz else row["ort"])
            k=key(text)
            if k in seen:
                continue
            seen.add(k)
            checked+=1
            # Verify against the same resolver used after selecting a suggestion.
            # This suppresses duplicates, conflicting postcode and ambiguous OSM objects.
            hit=search_text_with_osm(conn,text)
            if hit["status"]=="unique_match" and len(hit["matches"])==1:
                match=hit["matches"][0]
                is_alias=match.get("ort_method")=="vg25_municipality_search_alias"
                is_place=match.get("address_designator")=="addr:place"
                if match.get("address_inventory")=="osm" and is_place==place and (place or is_alias==alias):
                    item=dict(text=text,label=text+" · OSM"+(" · Ortsbezeichnung" if place else "")+(" · Gemeinde (VG25)" if is_alias else ""),
                              genauigkeit="hausnummer",address_inventory="osm",
                              attribution=match["attribution"],license=match["lizenz"])
                    if place:
                        item.update(address_designator="addr:place")
                    if is_alias:
                        item.update(ort_method=match["ort_method"],ort_source="BKG VG25",
                                    ort_postal_authoritative=False,
                                    ort_license=match.get("ort_license"),
                                    ort_attribution=match.get("ort_attribution"))
                    if verified is not None:
                        verified[text]=match
                    extra.append(item)
            if checked>=12 or len(extra)>=limit:
                break
        if checked>=12 or len(extra)>=limit:
            break
    return rank_houses(existing+extra,candidates,limit)

def suggest_standard(conn,query,limit=6):
    existing=suggest_existing(conn,query,limit)
    query=" ".join(query.split())
    if not 3<=len(query)<=200:
        return existing
    candidates=osm_house_candidates(query)
    if not candidates:
        return existing
    limit=max(1,min(6,limit))
    existing=rank_houses(existing,candidates,limit)
    ready=conn.execute("""SELECT count(*)=2 AS osm_suggest_ready FROM pg_index
        WHERE indexrelid IN (to_regclass(%s),to_regclass(%s))
          AND indisvalid AND indisready""",OSM_SUGGEST_INDEXES).fetchone()
    if not ready or not ready.get("osm_suggest_ready"):
        return existing
    # Roll back only the supplemental read if the optional query times out.
    # Do not lose existing suggestions in that case.
    try:
        from psycopg.errors import QueryCanceled
    except ImportError:
        QueryCanceled=TimeoutError
    verified={}
    def finish(items):
        # A timed-out comparison must never discard the existing list.
        from .address_suggest_duplicates import group_suggestions
        from .address_text import search_text_with_osm
        if not verified or len(items)<2:
            return items
        try:
            with conn.transaction():
                return group_suggestions(conn,items,verified,search_text_with_osm)
        except QueryCanceled:
            return items

    try:
        with conn.transaction():
            direct=suggest_osm_houses(conn,candidates,existing,limit,verified=verified)
    except QueryCanceled:
        return existing
    # Missing-city aliases still require a municipality prefix. The smaller
    # addr:place reference supports an independent, indexed national lookup.
    alias_candidates=[c for c in candidates if len(key(c[1]))>=3]
    if alias_candidates and alias_suggestions_ready(conn):
        try:
            with conn.transaction():
                direct=suggest_osm_houses(conn,alias_candidates,direct,limit,alias=True,verified=verified)
        except QueryCanceled:
            return finish(direct)
    if not place_suggestions_ready(conn):
        return finish(direct)
    place_candidates=list(alias_candidates)
    if any(not c[1] and not c[3] for c in candidates) and national_place_suggestions_ready(conn):
        place_candidates.extend(c for c in candidates if not c[1] and not c[3])
    if not place_candidates:
        return finish(direct)
    try:
        with conn.transaction():
            final=suggest_osm_houses(conn,place_candidates,direct,limit,place=True,verified=verified)
    except QueryCanceled:
        return finish(direct)
    return finish(final)



def suggest_districts(conn, candidates, existing, limit, classes):
    from .address_search_district import suggestion_keys
    from .address_text import search_text_with_osm
    extra=[]
    seen={key(item["text"]) for item in existing}
    checked=set()
    for road, locality, number, plz in candidates:
        if len(locality.strip())<3:
            continue
        for row in suggestion_keys(conn,road,locality,number,classes):
            alias=row["district_alias"]
            number_text=row["number_key"]+row["suffix_key"]
            query=f"{row['street_key']} {number_text}, "+(f"{plz} " if plz else "")+alias
            k=key(query)
            if k in checked or k in seen:
                continue
            checked.add(k)
            hit=search_text_with_osm(conn,query)
            if hit["status"]!="unique_match" or len(hit["matches"])!=1:
                continue
            match=hit["matches"][0]
            if not match.get("ortsteil_quality_class"):
                continue
            name=match.get("strasse") or match.get("addr_place")
            number_display=match["hausnummer"]+(match.get("hausnummerzusatz") or "")
            text=f"{name} {number_display}, "+(f"{plz} " if plz else "")+alias
            # Keep the verified alias selectable. Canonical place is display-only:
            # another address may share the same street/number in that municipality.
            canonical=f"{name} {number_display}, "+(f"{plz} " if plz else "")+(match.get("ort") or match["district_municipality"])
            quality=match["ortsteil_quality_class"]
            label=canonical+" · "+match["ortsteil"]+(" (Siedlungsreferenz)" if quality=="S" else " (Ortsteil)")
            item=dict(text=text,label=label,genauigkeit="hausnummer",
                      ortsteil=match["ortsteil"],ortsteil_quality_class=quality,
                      ortsteil_method=match["ortsteil_method"],ortsteil_postal_authoritative=False,
                      ortsteil_sources=match["ortsteil_sources"],ortsteil_licenses=match["ortsteil_licenses"],
                      address_inventory=match["address_inventory"])
            if match["address_inventory"]=="osm":
                item.update(license=match["lizenz"],attribution=match["attribution"])
            if match.get("address_designator"):
                item["address_designator"]=match["address_designator"]
            # Alternative spelling of the same confirmed address: retain one
            # visible result, but never suppress an unverified canonical match.
            def identity(m):
                return (m.get("address_inventory","land"),m.get("bundesland") if m.get("address_inventory")!="osm" else None,m.get("source_id"))
            represented={identity(match),*(identity(m) for m in match.get("duplicate_sources",[]))}
            for old in list(existing)+extra:
                if key(old["text"]) not in (key(canonical),key(text)):
                    continue
                verified=search_text_with_osm(conn,old["text"])
                if verified["status"]=="unique_match" and len(verified["matches"])==1 and identity(verified["matches"][0]) in represented:
                    if old in existing:
                        existing=[x for x in existing if x is not old]
                    else:
                        extra.remove(old)
                    item.setdefault("alternative_suggestions",[]).append(old)
            extra.append(item)
            seen.add(k)
            if len(extra)>=limit:
                break
        if len(extra)>=limit:
            break
    return rank_houses(existing+extra,candidates,limit)


def suggest(conn,query,limit=6):
    existing=suggest_standard(conn,query,limit)
    query=" ".join(query.split())
    if not 3<=len(query)<=200:
        return existing
    candidates=[c for c in osm_house_candidates(query) if len(c[1].strip())>=3]
    if not candidates or conn is None:
        return existing
    limit=max(1,min(6,limit))
    # Exact existing suggestions already satisfy the user's search.
    if existing and any(house_rank(item,candidates)==(0,0,0,0) for item in existing):
        return existing
    try:
        from psycopg.errors import QueryCanceled
    except ImportError:
        QueryCanceled=TimeoutError
    from .address_search_district import available
    classes=available(conn)
    if not classes:
        return existing
    try:
        with conn.transaction():
            return suggest_districts(conn,candidates,existing,limit,classes)
    except QueryCanceled:
        return existing


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare",action="store_true")
    mode.add_argument("--prepare-aliases",action="store_true")
    mode.add_argument("--prepare-fuzzy",action="store_true")
    mode.add_argument("--prepare-osm",action="store_true")
    mode.add_argument("--prepare-osm-locality",action="store_true")
    mode.add_argument("--prepare-osm-place",action="store_true")
    args=parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        if args.prepare_osm_place:
            prepare_osm_place(conn)
            print("Separater OSM-Place-Suchindex bereit",flush=True)
            return
        if args.prepare_osm_locality:
            prepare_osm_locality(conn)
            print("Separater OSM-Ortsreferenzindex bereit",flush=True)
            return
        if args.prepare_osm:
            prepare_osm(conn)
            print("Separate OSM-Vorschlagsindizes bereit",flush=True)
            return
        if args.prepare_fuzzy:
            prepare_fuzzy(conn)
            print("Tippfehlertoleranz-Indizes bereit",flush=True)
            return
        n=prepare_catalog(conn) if args.prepare else None
        aliases=prepare_aliases(conn)
    if n is not None:
        print(f"Lokaler Vorschlagskatalog bereit: {n} Straßen-Ort-Kombinationen",flush=True)
    print(f"Suchalias-Katalog bereit: {aliases} weitere Wortanfänge",flush=True)

if __name__=="__main__":
    main()
