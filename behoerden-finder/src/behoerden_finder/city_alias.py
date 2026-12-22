"""Optional, version-checked administrative town-name aliases (never postal evidence)."""
VIEW = "behoerden.adressen_de_city_alias_current"

def available(conn):
    if conn is None:
        return False
    row=conn.execute("SELECT to_regclass('behoerden.adressen_de_city_alias_current') IS NOT NULL AS city_alias_ready").fetchone()
    return bool(row and row.get("city_alias_ready") is True)

def join(alias, row, ort="ort", ags="ags"):
    return (f"LEFT JOIN {VIEW} {alias} ON {alias}.bundesland={row}.bundesland "
            f"AND {alias}.ags={row}.{ags} AND {alias}.source_ort={row}.{ort}")

def address_sql(sql, number=False):
    """Retain the indexed raw and HE paths and add a scoped, indexed alias path."""
    branch=f"""
    UNION
    SELECT a.bundesland,a.source_id
    FROM {VIEW} c
    JOIN behoerden.adressen_de a ON a.bundesland=c.bundesland AND a.ags=c.ags
      AND lower(btrim(a.ort))=lower(btrim(c.source_ort)) AND a.ort=c.source_ort
    WHERE a.ort IS NOT NULL AND a.strasse IS NOT NULL AND a.hausnummer IS NOT NULL
      AND lower(btrim(c.lookup_ort))=lower(%(ort)s)
      AND """ + ("lower(btrim(a.strasse))=lower(%(strasse)s) AND lower(btrim(a.hausnummer))=lower(%(hnr)s)" if number else "lower(btrim(a.strasse))=ANY(%(streets)s::text[])")
    sql=sql.replace("\n)\nSELECT v.bundesland",branch+"\n)\nSELECT v.bundesland",1)
    sql=sql.replace("v.ort_effective AS ort,", """coalesce(c.lookup_ort,v.ort_effective) AS ort,
       CASE WHEN c.lookup_ort IS NOT NULL THEN v.ort_effective END AS ort_source_name,
       c.vg25_run_id AS ort_alias_vg25_run_id,
       CASE WHEN c.lookup_ort IS NOT NULL THEN 'CC-BY-4.0' END AS ort_alias_license,""",1)
    sql=sql.replace("v.ort_method,v.strasse_method,", """CASE WHEN c.lookup_ort IS NOT NULL THEN 'vg25_verified_administrative_suffix_alias'
            ELSE v.ort_method END AS ort_method,v.strasse_method,""",1)
    sql=sql.replace(") v\nWHERE lower(btrim(v.ort_effective))=lower(%(ort)s)",
                    ") v\n"+join("c","v")+"\nWHERE (lower(btrim(v.ort_effective))=lower(%(ort)s) OR lower(btrim(c.lookup_ort))=lower(%(ort)s))",1)
    return sql

def qualified_place(conn, query):
    """Only recognize a comma-containing place as such when present in the reference."""
    if "," not in query:
        return None
    import re
    m=re.fullmatch(r"(?:(\d{5})\s+)?([^\d]+)",query.strip())
    if not m or not available(conn):
        return None
    ort=" ".join(m[2].split())
    row=conn.execute(f"SELECT EXISTS(SELECT 1 FROM {VIEW} WHERE lower(btrim(source_ort))=lower(%s)) AS found",(ort,)).fetchone()
    return (ort,m[1]) if row and row.get("found") is True else None
