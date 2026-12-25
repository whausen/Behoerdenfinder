"""Versioned municipal street reference, conservative range matching."""
import json, hashlib, re, os
from pathlib import Path
from functools import lru_cache
DEFAULT = '/opt/behoerdenfinder-dev/geodaten/adressen/referenzen/de.nw/05315000/derived/20261223T215430Z/street-catalog.json'
@lru_cache(maxsize=4)
def load(path=None, ags='05315000'):
    if not re.fullmatch(r'[0-9]{8}',ags): return {}
    config=json.loads(os.environ.get('MUNICIPAL_STREET_CATALOGS','{}'))
    selected=path or config.get(ags) or (os.environ.get('KOELN_STREET_CATALOG',DEFAULT) if ags=='05315000' else None)
    if not selected: return {}
    p=Path(selected)
    raw=p.read_bytes()
    expected=next(line.split()[0] for line in (p.parent/'SHA256SUMS').read_text().splitlines() if line.split()[-1]==p.name)
    if hashlib.sha256(raw).hexdigest()!=expected: raise ValueError('Katalog-Pruefsumme falsch')
    data=json.loads(raw)
    if data['ags']!=ags or data.get('schema_version')!=1: raise ValueError('Unerwarteter Referenzstand')
    return data['streets']
def number(value):
    m=re.fullmatch(r'([0-9]+)\s*([a-z]?)',str(value or '').strip(),re.I)
    return (int(m[1]),m[2].lower()) if m else None
def ranges(rows,n):
    prefix='odd' if n[0]%2 else 'even'
    result=[]
    for r in rows:
        a,b=number(r.get(prefix+'_from')),number(r.get(prefix+'_to'))
        if a is None or b is None: continue
        if a<=n<=b and not (n[0]==b[0] and n[1] and not b[1]): result.append(r)
    return result
def base_name(s):
    return re.sub(r' \([^()]+\)$','',s)
def display(s):
    return re.sub(r'str\.$',lambda m: 'Straße' if m.start()==0 or s[m.start()-1] in ' -' else 'straße',s,flags=re.I)
def resolve(key, original, hnr, suffix='', source_plz=None, ags='05315000'):
    s=load(ags=ags).get(key); n=number(str(hnr or '')+str(suffix or ''))
    if not s or not n or original not in s['source_names'] or len(s['official_names'])!=1: return None
    rows=ranges(s['standard_ranges'],n)
    identities={(r['district_key'],r['district_name'],r['plz']) for r in rows}
    if len(identities)!=1: return None
    dk,dn,plz=next(iter(identities))
    if not re.fullmatch(r'[0-9]{5}',plz or '') or (source_plz and source_plz!=plz): return None
    q={(r['quarter_key'],r['quarter_name']) for r in ranges(s['quarter_ranges'],n) if (r['district_key'],r['plz'])==(dk,plz)}
    official=s['official_names'][0]
    return dict(ags=ags,street_key=key,official_street=official,street=display(base_name(official)),plz=plz,district_key=dk,district_name=dn,quarter=next(iter(q)) if len(q)==1 else None)
