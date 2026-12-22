"""Conservative read-only grouping of verified address suggestions.
Presentation-level evidence, not proof of physical building identity.
"""
import math
import re
import unicodedata
from dataclasses import dataclass

MAX_DISTANCE_M=5.0
NUMBER=re.compile(r"^(.+?)\s+([0-9]+)\s*([A-Za-z]?)$")

def normalized(value):
    return " ".join(unicodedata.normalize("NFC",str(value or "")).casefold().split())

def display_key(item):
    if item.get("genauigkeit")!="hausnummer":
        return None
    m=NUMBER.fullmatch(item["text"].partition(",")[0].strip())
    return (normalized(m[1]),m[2],normalized(m[3])) if m else None

@dataclass(frozen=True)
class Evidence:
    inventory: str
    identity: tuple
    address: tuple
    lat: float
    lon: float

def evidence(item,match):
    """Require exact name/number, admin and postal evidence and finite point."""
    if not isinstance(match,dict):
        return None
    osm=match.get("address_inventory")=="osm"
    if osm and match.get("identity_conflict") is not False:
        return None
    inventory="osm" if osm else "land"
    source_id=match.get("source_id")
    state=match.get("bundesland") or ""
    ags=match.get("ags") or ""
    ars=match.get("ars") or ""
    plz=(match.get("postal") or {}).get("plz") or ""
    if not (isinstance(source_id,str) and source_id and re.fullmatch(r"[0-9]{2}",state)
            and re.fullmatch(r"[0-9]{8}",ags) and re.fullmatch(r"[0-9]{12}",ars)
            and ags[:2]==state and ars[:2]==state and re.fullmatch(r"[0-9]{5}",plz)):
        return None
    name=match.get("addr_place") if match.get("address_designator")=="addr:place" else match.get("strasse")
    actual=(normalized(name),normalized(match.get("hausnummer")),normalized(match.get("hausnummerzusatz")))
    if not actual[0] or actual!=display_key(item):
        return None
    try:
        lat,lon=float(match["lat"]),float(match["lon"])
    except (KeyError,TypeError,ValueError,OverflowError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180):
        return None
    identity=(inventory,source_id) if osm else (inventory,state,source_id)
    return Evidence(inventory,identity,(*actual,ags,ars,plz),lat,lon)

def distance_m(a,b):
    lat1,lat2=math.radians(a.lat),math.radians(b.lat)
    dlat=lat2-lat1
    dlon=math.radians(b.lon-a.lon)
    h=math.sin(dlat/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
    return 6371000*2*math.asin(math.sqrt(max(0,min(1,h))))

def close(a,b):
    return a is not None and b is not None and a.address==b.address and distance_m(a,b)<=MAX_DISTANCE_M

def unique_evidence(result,item):
    if (result.get("status")!="unique_match" or len(result.get("matches",[]))!=1
            or result.get("has_unresolved_postal_candidates") or result.get("unresolved_admin")
            or result.get("unresolved_identity")):
        return None
    match=result["matches"][0]
    if (item.get("address_inventory")=="osm")!=(match.get("address_inventory")=="osm"):
        return None
    return evidence(item,match)

def group_suggestions(conn,items,verified,lookup):
    """Maintain ranking; preserve alternate selectable text and provenance in API."""
    if len(items)<2 or not verified:
        return items
    keys=[display_key(item) for item in items]
    records=[verified.get(item["text"]) if item.get("address_inventory")=="osm" else None for item in items]
    ev=[evidence(item,record) for item,record in zip(items,records)]
    eligible={k for k,e in zip(keys,ev) if k and e and keys.count(k)>1}
    if not eligible:
        return items
    for i,item in enumerate(items):
        if keys[i] not in eligible or ev[i] or item.get("address_inventory")=="osm":
            continue
        try:
            result=lookup(conn,item["text"])
        except ValueError:
            continue
        ev[i]=unique_evidence(result,item)
        if ev[i]:
            records[i]=result["matches"][0]

    # Repeated identical identities, never different IDs in one inventory.
    # Require pairwise agreement.
    groups=[]
    for i,e in enumerate(ev):
        matches=[g for g in groups if e and all(ev[j] and e.identity==ev[j].identity and close(e,ev[j]) for j in g)]
        if len(matches)==1:
            matches[0].append(i)
        else:
            groups.append([i])

    # The possible cross-inventory counterpart must be unique in both directions.
    edges={i:[] for i in range(len(groups))}
    for i,g in enumerate(groups):
        for j in range(i+1,len(groups)):
            other=groups[j]
            a,b=ev[g[0]],ev[other[0]]
            if a and b and a.inventory!=b.inventory and all(close(ev[x],ev[y]) for x in g for y in other):
                edges[i].append(j)
                edges[j].append(i)
    merged=[]
    used=set()
    for i,g in enumerate(groups):
        if i in used:
            continue
        other=edges[i]
        if len(other)==1 and len(edges[other[0]])==1:
            j=other[0]
            merged.append(sorted(g+groups[j]))
            used.add(j)
        else:
            merged.append(g)
        used.add(i)

    result=[]
    for g in sorted(merged,key=lambda g:g[0]):
        first=g[0]
        if len(g)==1:
            result.append(items[first])
            continue
        alternatives=[]
        for i in g[1:]:
            a,b=ev[first],ev[i]
            alt=dict(items[i],duplicate_match_method=(
                "same_source_identity" if a.identity==b.identity else "cross_inventory_nearby"),
                distance_m=round(distance_m(a,b),2),source_id=b.identity[-1])
            alt.setdefault("address_inventory",b.inventory)
            for field,source in (("license","lizenz"),("attribution","attribution"),("source","quelle")):
                if records[i].get(source):
                    alt.setdefault(field,records[i][source])
            alternatives.append(alt)
        result.append(dict(items[first],alternative_suggestions=alternatives))
    return result
