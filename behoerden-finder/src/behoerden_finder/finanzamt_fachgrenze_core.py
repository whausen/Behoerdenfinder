"""Conservative legal and empirical boundary guards on the frozen M7 proposal."""
from collections import defaultdict
import math

from . import finanzamt_adaptiv_core as a
from . import finanzamt_inferenz_core as c

VERSION = "1.1.9"


def supports(m7):
    """Deduplicate supporting coordinates; preserve even street-bracket evidence."""
    rows = {}
    for kind in ("global", "district", "street"):
        for e in m7.get(kind, {}).get("evidence", []):
            rows[(round(e["x"], 2), round(e["y"], 2))] = e
    return list(rows.values())


def result(m7, reason, accepted=False, **kw):
    return {"bufa": m7.get("bufa") if accepted else None,
            "reason": reason, "radius_m": m7.get("radius_m"),
            "support": m7.get("support", 0), "score": m7.get("score", 0), **kw}


def legal_guard(q, m7, offices, memberships, margin):
    """M10a: reference-informed consistency check, NOT independent prediction."""
    import shapely as s
    if not m7["bufa"]:
        return result(m7, m7["reason"])
    pt = s.Point(q.x, q.y)
    target = sorted(code for code, g in offices.items() if g.covers(pt))
    if len(target) != 1:
        return result(m7, "fachreferenz_unbekannt_oder_mehrdeutig", rechts_bufa=target)
    code = target[0]
    g = offices[code]
    # Include foreign polygons even where source districts overlap. In that
    # case the dissolved own boundary alone can overstate safe distance.
    distance = min([float(g.boundary.distance(pt))] +
                   [float(other.distance(pt)) for b,other in offices.items() if b != code])
    evidence = supports(m7)
    footprint = max((math.hypot(e["x"]-q.x,e["y"]-q.y) for e in evidence), default=0)
    meta = dict(rechts_bufa=target, grenzdistanz_m=distance, stuetzweite_m=footprint)
    if code != m7["bufa"]:
        return result(m7, "fachreferenz_widerspruch", **meta)
    if not evidence or any(e["bufa"] != code or
                           memberships.get((round(e["x"],2),round(e["y"],2))) != {code}
                           for e in evidence):
        return result(m7, "fachgrenze_stuetzpunkte_unsicher", **meta)
    if distance <= footprint + margin:
        # Same-code endpoints alone are insufficient at enclaves and bends.
        # Verify the complete segment and reject encounters with foreign regions.
        for e in evidence:
            line = s.LineString([(q.x,q.y),(e["x"],e["y"])])
            if not g.covers(line) or any(other.intersects(line) for b,other in offices.items() if b != code):
                return result(m7, "fachgrenze_stuetzpfad_unsicher", **meta)
        return result(m7, "fachgrenznah_einstimmig", True, **meta)
    return result(m7, "fachgebiet_intern", True, **meta)


def empirical_guard(q, m7, neighbors, search_radius, margin):
    """M10b: conservative distance lower bound on GemFA-site label changes.

    Only coordinates and GemFA labels of eligible training sites are read.
    The nearest winning site's Voronoi cell against *all foreign sites* is a
    subset of the union of winning sites' ordinary Voronoi cells. The minimum
    bisector distance is thus a conservative lower bound, not a mapped border.
    """
    if not m7["bufa"]:
        return result(m7, m7["reason"])
    label = m7["bufa"]
    nearest = next(((d, ps[0]) for d,ps in neighbors if ps[0].label == label), None)
    if not nearest:
        return result(m7, "empirischer_stuetzpunkt_fehlt")
    d0, seed = nearest
    footprint = max((math.hypot(round(e["x"],2)-q.x,round(e["y"],2)-q.y)
                     for e in supports(m7)), default=0)
    # Any omitted eligible site is at least search_radius from the target.
    # Triangle inequality bounds its bisector distance from below.
    unseen = max(0.0, (search_radius-d0)/2)
    observed = None
    competitors = 0
    for d,ps in neighbors:
        other = ps[0]
        if other.label == label:
            continue
        competitors += 1
        length = math.hypot(seed.coord[0]-other.coord[0],seed.coord[1]-other.coord[1])
        if length == 0:
            return result(m7, "empirischer_standortkonflikt")
        gap = (d*d-d0*d0)/(2*length)
        observed = gap if observed is None else min(observed,gap)
    lower = min(unseen, observed) if observed is not None else unseen
    meta = dict(grenzdistanz_untergrenze_m=lower, stuetzweite_m=footprint,
                fremde_stuetzorte=competitors, suchradius_m=search_radius,
                beobachtete_bisektordistanz_m=observed)
    if not supports(m7) or lower <= footprint+margin:
        return result(m7, "empirische_fachgrenze_unsicher", **meta)
    return result(m7, "empirischer_fachkonsens", True, **meta)


def fresh_cohort(points, cfg, reserved, previous, max_points):
    """New block cohort, unscored in 1.1.7/1.1.8; no identity in train."""
    allowed = [p for p in points if not a.keys(p)&reserved]
    held = [p for p in allowed if a.role(p,cfg)==2]
    embargo = a.keyset(held)|reserved|previous
    train = [p for p in allowed if a.role(p,cfg)!=2 and not a.keys(p)&embargo]
    refs = defaultdict(set)
    for p in held:
        if p.reference:
            refs[p.coord].add(p.reference)
    selected = {}; used=set()
    for p in sorted(held,key=lambda p:(c.stable((VERSION,"fresh",p.ags,p.id)),p.id)):
        if (p.label and p.reference and len(refs[p.coord])==1
                and not a.keys(p)&(previous|used)):
            selected[p.coord]=p
            used.update(a.keys(p))
            if len(selected)>=max_points:
                break
    return train,list(selected.values())
