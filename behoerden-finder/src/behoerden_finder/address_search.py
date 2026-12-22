"""Internal exact address search (DEV). No persistent OSM address enrichment."""
import argparse
import json
from . import city_alias
from .plz_osm import normalize_source_plz, resolve_postcode

INDEXES = (
    """CREATE INDEX IF NOT EXISTS adressen_de_exact_search_idx
       ON behoerden.adressen_de (lower(btrim(ort)),lower(btrim(strasse)),lower(btrim(hausnummer)))
       WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL""",
    """CREATE INDEX IF NOT EXISTS adressen_de_he_exact_search_idx
       ON behoerden.adressen_de (ags,lpad(strassenschluessel,5,'0'),lower(btrim(hausnummer)))
       WHERE bundesland='06' AND strassenschluessel ~ '^[0-9]{1,5}$'""",
)

# The HE branch uses the official name reference only to find candidates.
# The effective view checks source/reference snapshot identity again.
SQL = """
WITH ids AS MATERIALIZED (
    SELECT bundesland,source_id FROM behoerden.adressen_de
    WHERE ort IS NOT NULL AND strasse IS NOT NULL AND hausnummer IS NOT NULL
      AND lower(btrim(ort))=lower(%(ort)s)
      AND lower(btrim(strasse))=lower(%(strasse)s)
      AND lower(btrim(hausnummer))=lower(%(hnr)s)
    UNION
    SELECT a.bundesland,a.source_id
    FROM behoerden.adressen_de_he_municipality_ref m
    JOIN behoerden.adressen_de_he_street_ref k ON k.ags=m.ags
    JOIN behoerden.adressen_de a ON a.ags=k.ags
      AND a.bundesland='06' AND a.strassenschluessel ~ '^[0-9]{1,5}$'
      AND lpad(a.strassenschluessel,5,'0')=k.key_norm
      AND lower(btrim(a.hausnummer))=lower(%(hnr)s)
    WHERE lower(btrim(m.municipality))=lower(%(ort)s)
      AND lower(btrim(k.street))=lower(%(strasse)s)
)
SELECT v.bundesland,v.source_id,v.ort_effective AS ort,
       v.strasse_effective AS strasse,v.hausnummer,v.hausnummerzusatz,
       v.plz AS source_plz,v.ags_effective AS ags,v.ars_effective AS ars,
       v.ort_method,v.strasse_method,v.ags_method,v.ars_method,
       v.he_names_reference_sha256,v.quelle,v.lizenz,v.datenstand,
       ST_X(v.geom) AS lon,ST_Y(v.geom) AS lat
FROM ids
-- Keep the expensive effective view correlated to a single candidate key.
-- OFFSET 0 prevents flattening the lateral subquery into a full inventory join.
CROSS JOIN LATERAL (
    SELECT e.*
    FROM behoerden.adressen_de_search_effective e
    WHERE e.bundesland=ids.bundesland AND e.source_id=ids.source_id
    OFFSET 0
) v
WHERE lower(btrim(v.ort_effective))=lower(%(ort)s)
  AND lower(btrim(v.strasse_effective))=lower(%(strasse)s)
  AND lower(btrim(v.hausnummer))=lower(%(hnr)s)
  AND (%(suffix)s::text IS NULL OR lower(btrim(coalesce(v.hausnummerzusatz,'')))=lower(%(suffix)s))
ORDER BY v.bundesland,v.source_id
LIMIT 1001
"""

def prepare_indexes(conn):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_de_exact_search_indexes'))")
    for sql in INDEXES:
        print("Index vorbereiten:",sql.split()[5],flush=True)
        conn.execute(sql)
    conn.execute("ANALYZE behoerden.adressen_de")

def search(conn, ort, strasse, hausnummer, suffix=None, plz=None):
    ort, strasse, hausnummer = (s.strip() for s in (ort,strasse,hausnummer))
    if not all(s and len(s)<=250 for s in (ort,strasse,hausnummer)):
        raise ValueError("Ort, Straße und Hausnummer müssen angegeben werden")
    if suffix is not None:
        suffix=suffix.strip()
    plz=normalize_source_plz(plz)
    sql=city_alias.address_sql(SQL,number=True) if city_alias.available(conn) else SQL
    rows=conn.execute(sql,dict(ort=ort,strasse=strasse,hnr=hausnummer,suffix=suffix)).fetchall()
    if len(rows)>1000:
        return dict(status="too_many_candidates", matches=[], examined_at_least=1001)
    matches=[]
    unresolved=0
    for row in rows:
        item=dict(row)
        postal=resolve_postcode(conn,item["lon"],item["lat"],item["source_plz"])
        item["postal"]=postal
        if plz is not None:
            if postal["plz"] is None:
                unresolved+=1
                continue
            if postal["plz"]!=plz:
                continue
        matches.append(item)
    if len(matches)==1 and unresolved==0:
        status="unique_match"
    elif matches:
        status="ambiguous_match"
    elif unresolved:
        status="postal_unresolved"
    else:
        status="no_match"
    return dict(status=status, matches=matches, examined=len(rows),
                unresolved_postal_candidates=unresolved)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("prepare-indexes")
    q=sub.add_parser("search")
    q.add_argument("--ort",required=True)
    q.add_argument("--strasse",required=True)
    q.add_argument("--hausnummer",required=True)
    q.add_argument("--zusatz")
    q.add_argument("--plz")
    args=parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        if args.action=="prepare-indexes":
            prepare_indexes(conn)
        else:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            result=search(conn,args.ort,args.strasse,args.hausnummer,args.zusatz,args.plz)
    if args.action=="prepare-indexes":
        print("Adresssuchindizes bereit")
    else:
        print(json.dumps(result,indent=2,ensure_ascii=False,default=str))

if __name__=="__main__":
    main()
