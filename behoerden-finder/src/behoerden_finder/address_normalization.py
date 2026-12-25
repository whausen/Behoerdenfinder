"""Conservative Cologne district-qualified street names; shared pilot."""
import re

# Candidate abbreviations: accept only with a matching current district reference.
DISTRICTS = {"Zü":"Zündorf", "Po":"Porz", "Ro":"Rodenkirchen", "Pe":"Pesch",
             "We":"Weiden", "Ju":"Junkersdorf", "Wi":"Widdersdorf",
             "Sü":"Sürth", "Rd":"Rondorf", "He":"Heumar", "Wß":"Weiß",
             "Lö":"Lövenich", "Es":"Esch", "En":"Ensen", "Wh":"Wahnheide",
             "Gr":"Grengel", "Au":"Auweiler", "Hk":"Höningen"}
# Do not assume ambiguous abbreviations. Extend only after the reference audit.
for key in ("Rd", "He", "Hk", "Wh"):
    DISTRICTS.pop(key)

def district_codes(conn):
    """Use only a unique observed suffix/name association in current A references."""
    # No nationwide spatial join in the request path.
    return {}

def split_street(street, ags, district, codes=None):
    if ags != "05315000" or not district:
        return street
    m = re.fullmatch(r"(.+) ([A-ZÄÖÜ][a-zäöüß])", street or "")
    if m and (DISTRICTS if codes is None else codes).get(m[2], "").casefold() == district.casefold():
        return m[1]
    return street

def display_street(street):
    from .municipal_streets import display
    return display(street)


def enrich_address(conn, item):
    """Normalize confirmed address identities, not search candidates."""
    from .address_search_district import available
    m = dict(item)
    if m.get("address_enriched"): return m
    m["address_enriched"]=True
    ags = m.get("ags")
    if ags:
        rows = conn.execute("""
            SELECT DISTINCT properties->>'gen' AS name
            FROM behoerden.boundaries WHERE source_id='vg25_gem'
            AND properties->>'ags'=%s AND nullif(properties->>'gen','') IS NOT NULL
        """, (ags,)).fetchall()
        if len(rows)==1:
            m.setdefault("ort_original", m.get("ort"))
            m["gemeinde"] = rows[0]["name"]
            m["ort"] = rows[0]["name"]
            m["gemeinde_method"] = "vg25_ags"
    if m.get("source_id") and ags and "A" in available(conn):
        osm = "quellregion" in m
        region = "quellregion" if osm else "bundesland"
        table = "adressen_osm_ortsteil_ref_current" if osm else "adressen_de_ortsteil_ref_current"
        rows = conn.execute(f"""
            SELECT DISTINCT o.nnid,o.name,o.reference_id,o.municipality
            FROM behoerden.{table} r
            JOIN behoerden.ortsteile_ref_current o USING(reference_id,nnid)
            WHERE r.{region}=%s AND r.source_id=%s AND r.status='unique'
            AND o.ags=%s AND o.quality_class='A'
        """, (m.get(region),m["source_id"],ags)).fetchall()
        if len(rows)==1:
            ref=rows[0]
            m.update(district_name=ref["name"],district_nnid=ref["nnid"],
                     district_reference_id=ref["reference_id"],district_class="A",
                     district_assignment_status="unique",district_ags=ags)
            if not m.get("gemeinde") and ref.get("municipality"):
                m.setdefault("ort_original",m.get("ort"))
                m["ort"]=m["gemeinde"]=ref["municipality"]
            original=m.get("strasse_original",m.get("strasse"))
            codes = district_codes(conn) if ags == "05315000" and original and re.search(r" [A-ZÄÖÜ][a-zäöüß]$", original) else {}
            normalized=split_street(original,ags,ref["name"],codes)
            if normalized!=original:
                m["strasse_original"]=original
                m["strasse"]=display_street(normalized)
                m["street_display_method"]="verified_district_suffix"
    if ags and m.get("bundesland") and m.get("source_id") and "quellregion" not in m:
        from .municipal_streets import resolve, load
        if not load(ags=ags): return m
        rows = conn.execute("SELECT strassenschluessel,strasse,plz FROM behoerden.adressen_de WHERE bundesland=%s AND source_id=%s AND ags=%s", (m["bundesland"],m["source_id"],ags)).fetchall()
        if len(rows)==1:
            r=rows[0]
            ref=resolve(r['strassenschluessel'],r['strasse'],m.get('hausnummer'),m.get('hausnummerzusatz'),r['plz'],ags=ags)
            if ref:
                m['strasse_original']=r['strasse']
                m['strasse']=ref['street']
                m['municipal_street_reference']=ref
                m['street_display_method']='municipal_street_key'
                if m.get('district_name') != ref['district_name']:
                    for field in ('district_nnid','district_reference_id','district_class','district_assignment_status'):
                        if field in m: m['previous_'+field]=m.pop(field)
                m['district_name']=ref['district_name']
                m['strassenschluessel']=ref['street_key']
                m['quarter_key'],m['quarter_name']=ref['quarter'] or (None,None)
                m['district_key']=ref['district_key']
                if m.get('postal',{}).get('plz') in (None,ref['plz']):
                    m['postal_previous']=m.get('postal',{})
                    m['postal']={'plz':ref['plz'],'plz_method':'municipal_street_range','plz_source':'kommunales Straßenverzeichnis','plz_authoritative':True,'status':'unique_match'}
                else:
                    m['municipal_postal_conflict']=True
    return m
