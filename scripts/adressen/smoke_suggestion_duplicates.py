"""Read-only report of actual suggestion groups and competing identities.
Fixtures may change with source snapshots; no expected number of duplicates.
"""
import argparse
import json
from itertools import combinations
from time import perf_counter
from behoerden_finder.address_suggest import suggest
from behoerden_finder.address_suggest_duplicates import display_key, unique_evidence, close, distance_m, MAX_DISTANCE_M
from behoerden_finder.address_text import search_text_with_osm

QUERIES=("Frauenchiemsee 43","Schwaigfurt 3, Bad Schussenried",
         "Hasestraße 59, Osnabrück","Holzweg 6, Jugenheim","Holzweg 7, Jugenheim")

def show(obj):
    print(json.dumps(obj,ensure_ascii=False,default=str),flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    args=parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '15s'")
        for query in QUERIES:
            print("Prüfe:",query,flush=True)
            t=perf_counter()
            rows=suggest(conn,query)
            if not rows:
                raise RuntimeError("Kein Vorschlag: "+query)
            flattened=[a for r in rows for a in [r,*r.get("alternative_suggestions",[])]]
            show(dict(query=query,ms=round((perf_counter()-t)*1000,1),visible=len(rows),
                      represented=len(flattened),grouped=len(flattened)-len(rows)))
            evidence={}
            for item in flattened:
                hit=search_text_with_osm(conn,item["text"])
                ev=unique_evidence(hit,item)
                evidence[item["text"]]=ev
                show(dict(text=item["text"],status=hit["status"],
                     inventory=ev.inventory if ev else None,
                     source_id=ev.identity[-1] if ev else None,
                     ags=ev.address[3] if ev else None,ars=ev.address[4] if ev else None,
                     plz=ev.address[5] if ev else None,
                     lat=ev.lat if ev else None,lon=ev.lon if ev else None))
            for a,b in combinations(flattened,2):
                if not display_key(a) or display_key(a)!=display_key(b):
                    continue
                x,y=evidence[a["text"]],evidence[b["text"]]
                if x and y:
                    show(dict(pair=[a["text"],b["text"]],distance_m=round(distance_m(x,y),2),
                              same_identity=x.identity==y.identity,same_inventory=x.inventory==y.inventory,
                              same_admin=x.address[3:5]==y.address[3:5],same_plz=x.address[5]==y.address[5],
                              eligible_distance_and_fields=close(x,y)))
            for row in rows:
                members=[row,*row.get("alternative_suggestions",[])]
                for a,b in combinations(members,2):
                    x,y=evidence[a["text"]],evidence[b["text"]]
                    if not close(x,y) or (x.inventory==y.inventory and x.identity!=y.identity):
                        raise RuntimeError("Unzulässige Gruppierung: "+str([a["text"],b["text"]]))
                for alt in row.get("alternative_suggestions",[]):
                    x,y=evidence[row["text"]],evidence[alt["text"]]
                    expected="same_source_identity" if x.identity==y.identity else "cross_inventory_nearby"
                    if alt.get("duplicate_match_method")!=expected or alt.get("distance_m",MAX_DISTANCE_M+1)>MAX_DISTANCE_M:
                        raise RuntimeError("Fehlerhafte Gruppenmetadaten")
        print("Alle Dubletten-Prüfungen erfolgreich (keine Mindestzahl an Gruppen).",flush=True)

if __name__=="__main__":
    main()
