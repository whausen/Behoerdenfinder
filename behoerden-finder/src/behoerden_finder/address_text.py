"""Conservative structured free-text address parsing for the internal DEV search."""
import argparse
import json
import re
from itertools import product
from .address_search import search
from .address_search_district import search_district, available as district_available
from .address_search_osm import (available as osm_available, search_osm,
                                 alias_available, search_osm_alias, place_available, search_osm_place)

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
    if len(parts)>=2 and all(parts):
        for left,right in ((parts[0],", ".join(parts[1:])),(parts[-1],", ".join(parts[:-1]))):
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

# Only an unambiguous street-type suffix is expanded. Internal punctuation,
# other street-name words, house number, city and postcode stay unchanged.
STREET_SUFFIX = re.compile(r"(straße|strasse|str\.|(?<=[ -])str)$", re.IGNORECASE)

def street_variants(value):
    m=STREET_SUFFIX.search(value)
    if not m or not m.start():
        return []
    prefix=value[:m.start()]
    alternatives=["straße","strasse","str."]
    if prefix.endswith((" ","-")):
        alternatives.append("str")
    return [prefix+suffix for suffix in alternatives
            if (prefix+suffix).lower()!=value.lower()]

def separator_variants(value):
    """Bounded alternatives for spaces and hyphens between street-name words."""
    words=re.split(r"[\s-]+",value)
    if len(words)<2 or len(words)>5 or not all(words):
        return []
    variants=[]
    for separators in product((" ","-"),repeat=len(words)-1):
        variant=words[0]+"".join(sep+word for sep,word in zip(separators,words[1:]))
        if variant.lower()!=value.lower():
            variants.append(variant)
    return variants

def _lookup_candidates(conn,candidates,method,lookup):
    matches={}
    unresolved=False
    examined=0
    for p in candidates:
        result=lookup(conn,**p)
        if result.get("unresolved_admin") or result.get("unresolved_identity"):
            return dict(status="ambiguous_match",matches=[],examined=examined+result["examined"],
                        has_unresolved_postal_candidates=unresolved,
                        unresolved_admin=bool(result.get("unresolved_admin")),
                        unresolved_identity=bool(result.get("unresolved_identity")))
        if result["status"]=="too_many_candidates":
            return dict(status="too_many_candidates",matches=[],examined=examined,
                        has_unresolved_postal_candidates=unresolved)
        examined+=result["examined"]
        unresolved |= bool(result["unresolved_postal_candidates"])
        for item in result["matches"]:
            matches[(item["bundesland"],item["source_id"],item.get("quellregion",""))]=dict(
                item,**({"place_match_method":method} if item.get("address_designator")=="addr:place" else {"street_match_method":method}))
    items=[matches[k] for k in sorted(matches)]
    status=("unique_match" if len(items)==1 and not unresolved else
            "ambiguous_match" if items else "postal_unresolved" if unresolved else "no_match")
    return dict(status=status,matches=items,examined=examined,
                has_unresolved_postal_candidates=unresolved)

def search_text(conn,text,lookup=None):
    lookup=lookup or search
    candidates=parse_candidates(text)
    result=_lookup_candidates(conn,candidates,"exact",lookup)
    # Prefer the exact spelling; never normalize away an ambiguity or an
    # unresolved postcode. Collect all alternative spellings before deciding.
    if result["status"]=="no_match":
        variants=[dict(p,strasse=v) for p in candidates for v in street_variants(p["strasse"])]
        variants=list({tuple(p.items()):p for p in variants}.values())
        if variants:
            alternative=_lookup_candidates(conn,variants,"street_suffix_variant",lookup)
            alternative["examined"]+=result["examined"]
            result=alternative
    if result["status"]=="no_match":
        variants=[]
        for p in candidates:
            for v in separator_variants(p["strasse"]):
                variants.extend(dict(p,strasse=w) for w in [v,*street_variants(v)])
        variants=list({tuple(p.items()):p for p in variants}.values())
        # Avoid unbounded search cost on ambiguous free-text parses.
        if len(variants)>64:
            return dict(status="too_many_candidates",matches=[],parsed_candidates=candidates,
                        examined=result["examined"],has_unresolved_postal_candidates=False)
        if variants:
            alternative=_lookup_candidates(conn,variants,"street_separator_variant",lookup)
            alternative["examined"]+=result["examined"]
            result=alternative
    result["parsed_candidates"]=candidates
    return result

def search_text_with_osm(conn,text):
    result=search_text(conn,text)
    # A rejected postcode or ambiguous existing record must not be overridden.
    if result["status"]!="no_match" or result["examined"]!=0:
        return result
    if not osm_available(conn):
        return district_fallback(conn,text,result)
    supplementary=search_text(conn,text,lookup=search_osm)
    supplementary["fallback_inventory"]="osm"
    # An inferred geographic name must not override even a rejected OSM source candidate.
    if supplementary["status"]!="no_match" or supplementary["examined"]!=0:
        return supplementary
    if alias_available(conn):
        alias=search_text(conn,text,lookup=search_osm_alias)
        alias["fallback_inventory"]="osm"
        if alias["status"]!="no_match" or alias["examined"]!=0:
            return alias
        supplementary=alias
    if not place_available(conn):
        return district_fallback(conn,text,supplementary)
    # A place designation is not a street: do not expand street-type suffixes.
    candidates=parse_candidates(text)
    result=_lookup_candidates(conn,candidates,"exact",search_osm_place)
    result.update(parsed_candidates=candidates,fallback_inventory="osm")
    return district_fallback(conn,text,result)

def district_fallback(conn,text,prior):
    if prior["status"]!="no_match" or prior["examined"]!=0 or not district_available(conn):
        return prior
    candidates=parse_candidates(text)
    # Exact designator only: addr:place must not acquire street suffix variants.
    result=_lookup_candidates(conn,candidates,"exact",search_district)
    if result["status"]=="no_match" and result["examined"]==0:
        return prior
    result.update(parsed_candidates=candidates,fallback_inventory="district")
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    parser.add_argument("adresse")
    args=parser.parse_args()
    from behoerden_resolver.db import connect
    with connect(args.dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        try:
            result=search_text_with_osm(conn,args.adresse)
        except ValueError as exc:
            parser.error(str(exc))
    print(json.dumps(result,indent=2,ensure_ascii=False,default=str))

if __name__=="__main__":
    main()

