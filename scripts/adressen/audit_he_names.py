#!/usr/bin/env python3
"""Compare Hessian national text reference to current NAS rows, without persistent writes."""
import argparse
import csv
import hashlib
import json
import re
from pathlib import Path
from datetime import datetime, timezone

HEADERS=("oid","landschl","regbezschl","kreissch","gmdschl","gmd","strschl","str","hnr","adz")
KEYS_SQL="""
CREATE TEMP TABLE he_keys ON COMMIT DROP AS
SELECT ags,street_key, min(street) AS street, count(DISTINCT street) AS variants
FROM he_txt GROUP BY ags,street_key
"""
MUNICIPAL_SQL="""
CREATE TEMP TABLE he_municipality ON COMMIT DROP AS
SELECT ags,min(municipality) AS municipality,count(DISTINCT municipality) AS variants
FROM he_txt GROUP BY ags
"""
AUDIT_SQL="""
SELECT count(*) AS nas_addresses,
       count(*) FILTER (WHERE t.oid IS NOT NULL) AS identical_ids,
       count(*) FILTER (WHERE t.oid IS NULL) AS nas_only,
       count(*) FILTER (WHERE t.oid IS NOT NULL AND
             a.ags=t.ags AND a.strassenschluessel=t.street_key
             AND a.hausnummer=t.hnr AND upper(coalesce(a.hausnummerzusatz,''))=upper(coalesce(t.adz,'')))
             AS identical_id_and_address_key,
       count(*) FILTER (WHERE t.oid IS NOT NULL AND
             (a.ags IS DISTINCT FROM t.ags OR a.strassenschluessel IS DISTINCT FROM t.street_key
             OR a.hausnummer IS DISTINCT FROM t.hnr OR upper(coalesce(a.hausnummerzusatz,''))<>upper(coalesce(t.adz,''))))
             AS shared_id_key_conflicts,
       count(*) FILTER (WHERE a.strasse IS NULL AND k.variants=1) AS missing_street_unique_key_match,
       count(*) FILTER (WHERE a.strasse IS NULL AND k.variants>1) AS missing_street_ambiguous_key,
       count(*) FILTER (WHERE a.strasse IS NULL AND k.ags IS NULL) AS missing_street_no_key_match,
       count(*) FILTER (WHERE a.ort IS NULL AND m.variants=1) AS missing_municipality_unique_key_match,
       count(*) FILTER (WHERE t.oid IS NULL AND k.variants=1) AS nas_only_unique_street_match
FROM behoerden.adressen_de a
LEFT JOIN he_txt t ON t.oid=a.source_id
LEFT JOIN he_keys k ON k.ags=a.ags AND k.street_key=a.strassenschluessel
LEFT JOIN he_municipality m ON m.ags=a.ags
WHERE a.bundesland='06'
"""
def load_txt(conn,path,expected):
    conn.execute("""CREATE TEMP TABLE he_txt(
        oid text PRIMARY KEY, ags text NOT NULL, municipality text NOT NULL,
        street_key text NOT NULL, street text NOT NULL, hnr text NOT NULL, adz text
    ) ON COMMIT DROP""")
    n=0
    with path.open(encoding="utf-8-sig",newline="") as src:
        reader=csv.DictReader(src,delimiter=",")
        if not set(HEADERS).issubset(reader.fieldnames or []):
            raise ValueError("Unexpected Hessen TXT schema")
        with conn.cursor().copy("COPY he_txt (oid,ags,municipality,street_key,street,hnr,adz) FROM STDIN") as cp:
            for row in reader:
                ags="".join(row[k].strip() for k in ("landschl","regbezschl","kreissch","gmdschl"))
                vals=[row[k].strip() for k in ("oid","gmd","strschl","str","hnr","adz")]
                if not re.fullmatch(r"06[0-9]{6}",ags) or not all(vals[:5]):
                    raise ValueError(f"Invalid source at CSV row {reader.line_num}")
                cp.write_row((vals[0],ags,*vals[1:5],vals[5] or None))
                n+=1
    if n!=expected:
        raise ValueError(f"TXT count mismatch: {n} != {expected}")
    conn.execute("ANALYZE he_txt")
    conn.execute(KEYS_SQL)
    conn.execute("CREATE UNIQUE INDEX ON he_keys(ags,street_key)")
    conn.execute(MUNICIPAL_SQL)
    conn.execute("CREATE UNIQUE INDEX ON he_municipality(ags)")
    conn.execute("ANALYZE he_keys")
    conn.execute("ANALYZE he_municipality")
    return n

def audit(path,expected,dsn=None):
    from behoerden_resolver.db import connect
    with path.open("rb") as f:
        sha=hashlib.file_digest(f,"sha256").hexdigest()
    conn=connect(dsn)
    try:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        snapshot=conn.execute("""SELECT metadata->>'sha256' AS sha256,metadata->>'imported_at' AS imported_at
            FROM behoerden.adressen_de_import WHERE bundesland='06'""").fetchone()
        if not snapshot or not snapshot["sha256"] or not snapshot["imported_at"]:
            raise ValueError("Missing HE source snapshot")
        print("Amtliche TXT-Referenz temporär laden",flush=True)
        n=load_txt(conn,path,expected)
        print("IDs und Schlüssel abgleichen",flush=True)
        counts=dict(conn.execute(AUDIT_SQL).fetchone())
        if counts["nas_addresses"]!=counts["identical_ids"]+counts["nas_only"]:
            raise ValueError("NAS ID accounting mismatch")
        if counts["identical_ids"]!=counts["identical_id_and_address_key"]+counts["shared_id_key_conflicts"]:
            raise ValueError("Shared ID accounting mismatch")
        counts["txt_addresses"]=n
        counts["txt_only"]=n-counts["identical_ids"]
        return dict(generated_at=datetime.now(timezone.utc).isoformat(),
                    txt_file=str(path),txt_sha256=sha,nas_snapshot=dict(snapshot),
                    counts=counts,reference="HVBG national house coordinates without postal data",
                    notes=["Street names are accepted as candidates only for unique (AGS, street key).",
                           "Municipality name is not necessarily a postal or locality name.",
                           "TXT-only records are not automatically added; chronology and coverage are not proven."])
    finally:
        conn.rollback()
        conn.close()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file",type=Path,required=True)
    p.add_argument("--expected",type=int,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--dsn")
    a=p.parse_args()
    result=audit(a.file,a.expected,a.dsn)
    tmp=a.output.with_suffix(a.output.suffix+".part")
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(a.output)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
