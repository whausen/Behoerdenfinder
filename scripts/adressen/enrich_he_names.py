#!/usr/bin/env python3
"""Enrich HE NAS street and municipality names from the national HK reference."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from audit_he_names import load_txt

NORMALIZED_SQL = """
CREATE TEMP TABLE he_keys_norm ON COMMIT DROP AS
SELECT ags, lpad(street_key,5,'0') AS key_norm,
       min(street) AS street, count(DISTINCT street) AS variants
FROM he_txt WHERE street_key ~ '^[0-9]{1,5}$'
GROUP BY ags,lpad(street_key,5,'0')
"""
CHECK_SHARED_SQL = """
SELECT count(*) AS common,
       count(*) FILTER (WHERE a.ags=t.ags AND a.hausnummer=t.hnr
           AND a.strassenschluessel ~ '^[0-9]{1,5}$'
           AND t.street_key ~ '^[0-9]{1,5}$'
           AND lpad(a.strassenschluessel,5,'0')=lpad(t.street_key,5,'0')) AS normalized_match,
       count(*) FILTER (WHERE upper(coalesce(a.hausnummerzusatz,'')) IS DISTINCT FROM
                                     upper(coalesce(t.adz,''))) AS suffix_differences
FROM behoerden.adressen_de a JOIN he_txt t ON t.oid=a.source_id
WHERE a.bundesland='06'
"""
COVERAGE_SQL = """
SELECT count(*) AS addresses,
       count(*) FILTER (WHERE a.strasse IS NULL AND k.variants=1) AS derived_street,
       count(*) FILTER (WHERE a.strasse IS NULL AND k.variants>1) AS ambiguous_street,
       count(*) FILTER (WHERE a.strasse IS NULL AND k.ags IS NULL) AS unmatched_street,
       count(*) FILTER (WHERE a.ort IS NULL AND m.variants=1) AS derived_municipality
FROM behoerden.adressen_de a
LEFT JOIN he_keys_norm k ON a.ags=k.ags AND a.strassenschluessel ~ '^[0-9]{1,5}$'
   AND lpad(a.strassenschluessel,5,'0')=k.key_norm
LEFT JOIN he_municipality m ON a.ags=m.ags
WHERE a.bundesland='06'
"""
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_de_he_street_ref (
        ags text NOT NULL, key_norm text NOT NULL, street text NOT NULL,
        PRIMARY KEY(ags,key_norm))""",
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_de_he_municipality_ref (
        ags text PRIMARY KEY, municipality text NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS behoerden.adressen_de_he_names_snapshot (
        bundesland text PRIMARY KEY, nas_sha256 text NOT NULL, nas_imported_at text NOT NULL,
        txt_sha256 text NOT NULL, txt_file text NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""",
)
VIEW_SQL = """
CREATE OR REPLACE VIEW behoerden.adressen_de_search_effective AS
SELECT a.*,
       COALESCE(a.ort,m.municipality) AS ort_effective,
       COALESCE(a.strasse,k.street) AS strasse_effective,
       CASE WHEN k.key_norm IS NOT NULL THEN k.key_norm
            ELSE a.strassenschluessel END AS strassenschluessel_effective,
       CASE WHEN a.ort IS NOT NULL THEN 'source'
            WHEN m.municipality IS NOT NULL THEN 'hvbg_hk_municipality_from_source_ags' END AS ort_method,
       CASE WHEN a.strasse IS NOT NULL THEN 'source'
            WHEN k.street IS NOT NULL THEN 'hvbg_hk_street_from_source_ags_and_padded_key' END AS strasse_method,
       CASE WHEN k.key_norm IS NOT NULL OR m.municipality IS NOT NULL THEN s.txt_sha256 END AS he_names_reference_sha256
FROM behoerden.adressen_de_admin_effective a
LEFT JOIN behoerden.adressen_de_import i ON i.bundesland=a.bundesland AND a.bundesland='06'
LEFT JOIN behoerden.adressen_de_he_names_snapshot s ON s.bundesland=i.bundesland
     AND s.nas_sha256=i.metadata->>'sha256'
     AND s.nas_imported_at=i.metadata->>'imported_at'
LEFT JOIN behoerden.adressen_de_he_street_ref k ON s.bundesland='06' AND a.ags=k.ags
     AND a.strassenschluessel ~ '^[0-9]{1,5}$' AND lpad(a.strassenschluessel,5,'0')=k.key_norm
LEFT JOIN behoerden.adressen_de_he_municipality_ref m ON s.bundesland='06' AND a.ags=m.ags
"""
CHECK_SQL = """
SELECT count(*) AS addresses,
       count(*) FILTER (WHERE ort_effective IS NULL) AS missing_ort,
       count(*) FILTER (WHERE strasse_effective IS NULL) AS missing_street,
       count(*) FILTER (WHERE ort IS NULL AND ort_effective IS NOT NULL) AS derived_ort,
       count(*) FILTER (WHERE strasse IS NULL AND strasse_effective IS NOT NULL) AS derived_street,
       count(*) FILTER (WHERE ort_effective IS NOT NULL AND strasse_effective IS NOT NULL AND hausnummer IS NOT NULL) AS searchable_without_plz
FROM behoerden.adressen_de_search_effective
"""
def apply(audit,dsn=None):
    from behoerden_resolver.db import connect
    path=Path(audit["txt_file"])
    with path.open("rb") as f:
        sha=hashlib.file_digest(f,"sha256").hexdigest()
    if sha!=audit["txt_sha256"]:
        raise ValueError("TXT changed since audit")
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('adressen_de_he_names'))")
        snap=conn.execute("""SELECT metadata->>'sha256' AS sha256,metadata->>'imported_at' AS imported_at
            FROM behoerden.adressen_de_import WHERE bundesland='06'""").fetchone()
        if not snap or dict(snap)!=audit["nas_snapshot"]:
            raise ValueError("NAS snapshot changed since audit")
        print("Amtliche TXT-Referenz und normalisierte Schlüssel laden",flush=True)
        load_txt(conn,path,audit["counts"]["txt_addresses"])
        conn.execute(NORMALIZED_SQL)
        conn.execute("CREATE UNIQUE INDEX ON he_keys_norm(ags,key_norm)")
        conn.execute("ANALYZE he_keys_norm")
        checked=dict(conn.execute(CHECK_SHARED_SQL).fetchone())
        if checked["common"]!=audit["counts"]["identical_ids"] or checked["normalized_match"]!=checked["common"]:
            raise ValueError(f"Shared IDs do not agree after normalization: {checked}")
        coverage=dict(conn.execute(COVERAGE_SQL).fetchone())
        if coverage["addresses"]!=audit["counts"]["nas_addresses"]:
            raise ValueError("NAS address count changed")
        print("Normalisierte Zuordnung:",json.dumps(coverage),flush=True)
        print("Separate amtliche Namensreferenz speichern",flush=True)
        for sql in SCHEMA: conn.execute(sql)
        for table in ("adressen_de_he_street_ref","adressen_de_he_municipality_ref","adressen_de_he_names_snapshot"):
            conn.execute("DELETE FROM behoerden."+table)
        street_n=conn.execute("""INSERT INTO behoerden.adressen_de_he_street_ref
             SELECT ags,key_norm,street FROM he_keys_norm WHERE variants=1""").rowcount
        municipality_n=conn.execute("""INSERT INTO behoerden.adressen_de_he_municipality_ref
             SELECT ags,municipality FROM he_municipality WHERE variants=1""").rowcount
        conn.execute("""INSERT INTO behoerden.adressen_de_he_names_snapshot
            (bundesland,nas_sha256,nas_imported_at,txt_sha256,txt_file) VALUES ('06',%s,%s,%s,%s)""",
            (snap["sha256"],snap["imported_at"],sha,str(path)))
        conn.execute("ANALYZE behoerden.adressen_de_he_street_ref")
        conn.execute("ANALYZE behoerden.adressen_de_he_municipality_ref")
        conn.execute(VIEW_SQL)
        print("Effektive Suchsicht prüfen",flush=True)
        he=dict(conn.execute(CHECK_SQL+" WHERE bundesland='06'").fetchone())
        total=dict(conn.execute(CHECK_SQL).fetchone())
        if (he["addresses"]!=coverage["addresses"] or he["derived_street"]!=coverage["derived_street"]
            or he["derived_ort"]!=coverage["derived_municipality"]
            or total["addresses"]!=conn.execute("SELECT count(*) AS n FROM behoerden.adressen_de").fetchone()["n"]):
            raise ValueError(f"Effective search view does not match candidates: {he}")
        result=dict(generated_at=datetime.now(timezone.utc).isoformat(),txt_sha256=sha,
                    nas_snapshot=dict(snap),shared_ids=checked,coverage=coverage,
                    unique_street_reference_keys=street_n,unique_municipality_reference_keys=municipality_n,
                    hessen_effective=he,national_effective=total,
                    source_table_unchanged=True,txt_only_not_added=audit["counts"]["txt_only"],
                    view="behoerden.adressen_de_search_effective")
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--audit",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--apply",action="store_true",required=True)
    p.add_argument("--dsn")
    a=p.parse_args()
    result=apply(json.loads(a.audit.read_text(encoding="utf-8")),a.dsn)
    tmp=a.output.with_suffix(a.output.suffix+".part")
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(a.output)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
