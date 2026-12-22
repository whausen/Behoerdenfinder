"""Read-only DEV regression checks for suggestion ranking (2026-12-22 fixtures)."""
import argparse
import json
from time import perf_counter
from behoerden_finder.address_suggest import suggest

CASES = (
    ("Hannover", "Hannover", None, True),
    ("Schwaigfurt 3, Bad Schussenried", "Schwaigfurt 3, Bad Schussenried", "osm", False),
    ("Frauenchiemsee 43", "Frauenchiemsee 43, Chiemsee", None, False),
    ("Hasestraße 59, Osnabrück", "Hasestraße 59, Osnabrück", None, False),
    ("Holzweg 6, Jugenheim", "Holzweg 6, Jugenheim in Rheinhessen", "osm", False),
    ("Holzweg 7, Jugenheim", "Holzweg 7, Jugenheim in Rheinhessen", None, False),
)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    args=parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '15s'")
        for query,first,inventory,only in CASES:
            print("Prüfe:",query,flush=True)
            t=perf_counter()
            rows=suggest(conn,query)
            print(json.dumps(dict(query=query,ms=round((perf_counter()-t)*1000,1),
                 suggestions=rows),ensure_ascii=False),flush=True)
            if not rows or rows[0]["text"]!=first or rows[0].get("address_inventory")!=inventory:
                raise RuntimeError("Unerwarteter erster Vorschlag: "+query)
            if only and len(rows)!=1:
                raise RuntimeError("Sachfremde Ortsvorschläge: "+query)
            represented=[a for r in rows for a in [r,*r.get("alternative_suggestions",[])]]
            if query=="Frauenchiemsee 43" and not any(
                r["text"]=="Frauenchiemsee 43a, 83256 Fraueninsel im Chiemsee"
                and r.get("address_designator")=="addr:place" and r.get("address_inventory")=="osm"
                for r in represented):
                raise RuntimeError("Bundesweiter Place-Vorschlag fehlt")
        print("Alle Relevanzprüfungen erfolgreich",flush=True)

if __name__=="__main__":
    main()
