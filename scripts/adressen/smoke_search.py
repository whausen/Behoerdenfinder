"""Read-only, deterministic smoke tests of local search and autocomplete in all 16 states."""
import argparse
import json
from time import perf_counter

from behoerden_finder.address_search import search
from behoerden_finder.address_suggest import suggest
from behoerden_resolver.db import connect

SAMPLE = """
WITH ids AS MATERIALIZED (
    SELECT bundesland,source_id FROM behoerden.adressen_de
    WHERE bundesland=%(state)s AND hausnummer ~ '^[0-9]+$'
      AND coalesce(hausnummerzusatz,'') ~ '^[A-Za-z]?$'
    ORDER BY source_id LIMIT 128
)
SELECT e.source_id,e.ort_effective AS ort,e.strasse_effective AS strasse,
       e.hausnummer,e.hausnummerzusatz,e.plz
FROM ids
CROSS JOIN LATERAL (
    SELECT v.* FROM behoerden.adressen_de_search_effective v
    WHERE v.bundesland=ids.bundesland AND v.source_id=ids.source_id
    OFFSET 0
) e
WHERE e.ort_effective IS NOT NULL AND e.strasse_effective IS NOT NULL
  AND btrim(e.ort_effective)<>'' AND btrim(e.strasse_effective)<>''
ORDER BY e.source_id LIMIT %(n)s
"""

def run(conn,n):
    results=[]
    for state in (f"{i:02}" for i in range(1,17)):
        samples=conn.execute(SAMPLE,dict(state=state,n=n)).fetchall()
        if not samples:
            results.append(dict(state=state,status="no_sample"))
            print(state,"no_sample",flush=True)
            continue
        for row in samples:
            ort,street,hnr=row["ort"],row["strasse"],row["hausnummer"]
            suffix=row["hausnummerzusatz"] or ""
            label=f"{street} {hnr}{suffix}, {ort}"
            start=perf_counter()
            found=search(conn,ort,street,hnr,suffix,plz=row["plz"])
            search_ms=round((perf_counter()-start)*1000,2)
            matches_source=any(m["source_id"]==row["source_id"] and m["bundesland"]==state for m in found["matches"])
            start=perf_counter()
            suggestions=suggest(conn,f"{ort}, {street} {hnr}{suffix}")
            suggest_ms=round((perf_counter()-start)*1000,2)
            suggestion_found=any(s["text"].casefold()==label.casefold() for s in suggestions)
            record=dict(state=state,source_id=row["source_id"],address=label,
                        status=found["status"],source_match=matches_source,
                        exact_suggestion=suggestion_found,search_ms=search_ms,suggest_ms=suggest_ms)
            results.append(record)
            print(json.dumps(record,ensure_ascii=False),flush=True)
    tested=sum("source_match" in r for r in results)
    print(json.dumps(dict(states_tested=len({r["state"] for r in results if "source_match" in r}),
                          samples_tested=tested,source_matches=sum(r.get("source_match",False) for r in results),
                          unique_matches=sum(r["status"]=="unique_match" for r in results),
                          exact_suggestions=sum(r.get("exact_suggestion",False) for r in results)),
                     ensure_ascii=False),flush=True)
    return 0 if all(r.get("source_match",False) for r in results) and tested==16*n else 1

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("--per-state",type=int,choices=range(1,6),default=1)
    args=parser.parse_args()
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return run(conn,args.per_state)

if __name__=="__main__":
    raise SystemExit(main())
