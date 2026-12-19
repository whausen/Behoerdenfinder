"""Conservative structured free-text address parsing for the internal DEV search."""
import argparse
import json
import re
from .address_search import search

STREET = re.compile(r"^(.+?)\s+([0-9]+)\s*([A-Za-z]?)$")
CITY = re.compile(r"^(?:(\d{5})\s+)?(.+)$")
NUMBER = re.compile(r"(?<!\S)([0-9]+)([A-Za-z]?)(?=\s)")

def city(value):
    m=CITY.fullmatch(value.strip())
    if not m or not any(c.isalpha() for c in m[2]):
        return None
    return m[1],m[2]

def pair(street, locality):
    m=STREET.fullmatch(street.strip())
    loc=city(locality)
    if not m or not loc or not any(c.isalpha() for c in m[1]):
        return None
    return dict(ort=loc[1],strasse=m[1],hausnummer=m[2],suffix=m[3],plz=loc[0])

def parse_candidates(text):
    text=" ".join(text.split())
    if not text or len(text)>300:
        raise ValueError("Adresse fehlt oder ist zu lang")
    parts=[s.strip() for s in text.split(",")]
    candidates=[]
    if len(parts)==2 and all(parts):
        for left,right in (parts,parts[::-1]):
            p=pair(left,right)
            if p is not None:
                candidates.append(p)
    elif len(parts)==1:
        # Without a comma, try conservative street-first splits; never guess
        # which numeric token is the house number when several are plausible.
        for m in NUMBER.finditer(text):
            left=text[:m.end()].strip()
            right=text[m.end():].strip()
            p=pair(left,right)
            if p:
                candidates.append(p)
            if not m[2] and re.match(r"^[A-Za-z]\s+",right):
                p=pair(left+" "+right[0],right[1:].strip())
                if p:
                    candidates.append(p)
    unique=list({tuple(p.items()):p for p in candidates}.values())
    if not unique or len(unique)>8:
        raise ValueError("Bitte Straße Hausnummer, [PLZ] Ort eingeben")
    return unique

def search_text(conn,text):
    candidates=parse_candidates(text)
    matches={}
    unresolved=False
    examined=0
    for p in candidates:
        result=search(conn,**p)
        if result["status"]=="too_many_candidates":
            return dict(status="too_many_candidates",matches=[],parsed_candidates=candidates)
        examined+=result["examined"]
        unresolved |= bool(result["unresolved_postal_candidates"])
        for item in result["matches"]:
            matches[(item["bundesland"],item["source_id"])]=item
    items=[matches[k] for k in sorted(matches)]
    status=("unique_match" if len(items)==1 and not unresolved else
            "ambiguous_match" if items else "postal_unresolved" if unresolved else "no_match")
    return dict(status=status,matches=items,parsed_candidates=candidates,examined=examined,
                has_unresolved_postal_candidates=unresolved)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("adresse")
    args=parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        try:
            result=search_text(conn,args.adresse)
        except ValueError as exc:
            parser.error(str(exc))
    print(json.dumps(result,indent=2,ensure_ascii=False,default=str))

if __name__=="__main__":
    main()
