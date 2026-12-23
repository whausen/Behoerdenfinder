#!/usr/bin/env python3
"""Read-only live release gate for the A/S house-number fallback."""
import argparse
import json
import time
from behoerden_finder.address_search_district import available
from behoerden_finder.address_text import search_text_with_osm
from behoerden_finder.address_suggest import suggest
from behoerden_resolver.db import connect


def check(conn, query, expected_class=None, expected_id=None):
    start=time.monotonic()
    hit=search_text_with_osm(conn,query)
    matches=hit["matches"]
    summary=[{k:m.get(k) for k in ("source_id","ort","ortsteil","ortsteil_quality_class","ags","ars",
                                   "address_inventory","district_nnid","postal","duplicate_sources")} for m in matches]
    print(json.dumps(dict(query=query,status=hit["status"],ms=round(1000*(time.monotonic()-start),1),
                          matches=summary),ensure_ascii=False,default=str),flush=True)
    if hit["status"]!="unique_match" or len(matches)!=1:
        return False
    m=matches[0]
    return (expected_class is None or m.get("ortsteil_quality_class")==expected_class) and (
            expected_id is None or m.get("source_id")==expected_id)


def sample_s(conn,inventory,sample):
    table="adressen_de_siedlungsref_current" if inventory=="land" else "adressen_osm_siedlungsref_current"
    # Small, deterministic district-name sample; point lookup via reference/NNID.
    return conn.execute(f"""
        WITH names AS MATERIALIZED (
          SELECT n.reference_id,n.nnid,n.alias FROM behoerden.siedlungsref_suchnamen_current n
          JOIN behoerden.siedlungsref_current r USING(reference_id,nnid)
          WHERE lower(n.alias)<>lower(r.municipality)
          ORDER BY n.nnid,n.alias_key LIMIT %s
        )
        SELECT n.alias,a.street_key,a.number_key,a.suffix_key,a.source_id
        FROM names n CROSS JOIN LATERAL (
          SELECT street_key,number_key,suffix_key,source_id FROM behoerden.{table} a
          WHERE a.reference_id=n.reference_id AND a.nnid=n.nnid
            AND a.street_key IS NOT NULL AND a.street_key<>''
            AND a.number_key ~ '^[0-9]+$' AND a.suffix_key ~ '^[a-zA-Z]?$'
          LIMIT 2
        ) a
    """,(sample,)).fetchall()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--sample",type=int,default=40)
    args=parser.parse_args()
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '20s'")
        if set(available(conn))!={"A","S"}:
            raise SystemExit("A/S views missing")
        for table in ("ortsteil_adressref_current_run","siedlungsref_current_run"):
            rows=conn.execute(f"SELECT reference_id FROM behoerden.{table}").fetchall()
            if len(rows)!=1:
                raise SystemExit(f"{table}: no unique current materialization")
            print(table,rows[0]["reference_id"],flush=True)
        for locality in ("Mainz","Ebersheim","Mainz-Ebersheim","55129 Ebersheim","55129 Mainz-Ebersheim"):
            query=f"Lorenz-Schneider-Straße 24, {locality}"
            if not check(conn,query,None if locality=="Mainz" else "A","DERPLP150000j8cR"):
                raise SystemExit("Ebersheim fixture failed; inspect evidence before restart")
        for query in ("Lorenz-Schneider-Straße 24, Eber","Lorenz-Schneider-Straße 24, Mainz-Ebersheim",
                      "Lorenz-Schneider-Straße 24, 55129 Ebersheim"):
            result=suggest(conn,query)
            print(json.dumps(dict(query=query,suggestions=result),ensure_ascii=False,default=str),flush=True)
            if not any(item.get("ortsteil")=="Ebersheim" for item in result):
                raise SystemExit("Class A suggestion missing")
        # S samples need not all be fallback hits: higher-priority source matches
        # and ambiguous keys are intentionally preserved. Require a real S match.
        found=False
        for inventory in ("land","osm"):
            for row in sample_s(conn,inventory,args.sample):
                query=f"{row['street_key']} {row['number_key']}{row['suffix_key']}, {row['alias']}"
                result=search_text_with_osm(conn,query)
                if (result["status"]=="unique_match" and result["matches"][0].get("ortsteil_quality_class")=="S"):
                    if not check(conn,query,"S"):
                        raise SystemExit("Class S search changed")
                    options=suggest(conn,query)
                    print(json.dumps(dict(query=query,suggestions=options),ensure_ascii=False,default=str),flush=True)
                    if any(item.get("ortsteil_quality_class")=="S" for item in options):
                        found=True
                        break
            if found:
                break
        if not found:
            raise SystemExit("No unique class S search + suggestion in sample; inspect before restart")
        for query in ("Holzweg 6, 55270 Jugenheim in Rheinhessen","Holzweg 7, Jugenheim in Rheinhessen",
                      "Hasestraße 59, Osnabrück"):
            if not check(conn,query):
                raise SystemExit("Existing search regression")
        print("A/S Live-Prüfung erfolgreich",flush=True)


if __name__=="__main__":
    main()
