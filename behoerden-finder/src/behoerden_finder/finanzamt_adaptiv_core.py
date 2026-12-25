"""Adaptive, abstaining spatial inference; reference labels are never votes."""
from collections import Counter, defaultdict
from itertools import product
import math
from . import finanzamt_inferenz_core as c

VERSION = "1.1.8"


def house(p):
    n = c.number(p.nr)
    return (p.street_group, n[0]) if n else None


def identities(p):
    # Also exclude spelling-identical addresses with inconsistent street keys.
    n = c.number(p.nr)
    return (("coord", p.coord), ("house", house(p)),
            ("name", (p.ags, p.plz, c.literal(p.street), n[0]) if n else None))


def keys(p):
    return {k for k in identities(p) if k[1] is not None}


def keyset(points):
    return {k for p in points for k in keys(p)}


class Index(c.Index):
    """Fixed small grid, with expanding query windows; one vote per site."""
    def __init__(self, points):
        super().__init__(points, 100)
        self.identities = {xy: keyset(ps) for xy, ps in self.sites.items()}

    def within(self, q, radius):
        cx, cy = self.cell(q.x, q.y)
        steps = math.ceil(radius / self.radius)
        out = []
        forbidden = keys(q)
        for i in range(cx-steps, cx+steps+1):
            for j in range(cy-steps, cy+steps+1):
                for xy in self.grid.get((i, j), ()):
                    if forbidden & self.identities[xy]:
                        continue
                    d = math.hypot(xy[0]-q.x, xy[1]-q.y)
                    if d <= radius:
                        ps = [p for p in self.sites[xy] if p.ags == q.ags]
                        if ps:
                            out.append((d, ps))
        return sorted(out, key=lambda a: (a[0], a[1][0].id))


def policies(cfg):
    return [dict(zip(("max_radius_m", "k", "min_support", "min_score"), vals))
            for vals in product(cfg["max_radii_m"], cfg["k_values"],
                                cfg["support_values"], cfg["score_values"]) if vals[1] >= vals[2]]


def verdict(bufa=None, reason="zu_wenig_stuetzpunkte", radius=None, a=None, b=None, street=None):
    a, b, street = a or {}, b or {}, street or {}
    return {"bufa":bufa, "reason":reason, "radius_m":radius,
            "score":min(a.get("score",0), b.get("score",0)),
            "support":min(a.get("support",0), b.get("support",0)),
            "global":a, "district":b, "street":street}


class Query:
    def __init__(self, q, index, cfg, boundary_distance, site_districts=None):
        self.q,self.cfg,self.boundary = q,cfg,boundary_distance
        self.site_districts = site_districts
        self.near = index.within(q,max(cfg["max_radii_m"]))
        self.cache = {}

    def evidence(self,r,k):
        if (r,k) not in self.cache:
            near = [a for a in self.near if a[0]<=r]
            district = [(d,[p for p in ps if p.district==self.q.district])
                        for d,ps in near if self.q.district and any(p.district==self.q.district for p in ps)]
            street = c.street_neighbors(self.q,near,self.cfg["max_house_number_gap"])
            # Street bracketing must use distinct physical sites on both sides.
            n = c.number(self.q.nr)
            if street and n:
                lo = {p.coord for _,ps in street for p in ps if c.number(p.nr)[0]<n[0]}
                hi = {p.coord for _,ps in street for p in ps if c.number(p.nr)[0]>n[0]}
                if not any(x!=y for x in lo for y in hi):
                    street=[]
            self.cache[(r,k)] = (c.vote(near,k,True),c.vote(district,k,True),c.vote(street,len(street),False))
        return self.cache[(r,k)]

    def predict(self,policy):
        if not self.q.district:
            return verdict(reason="stadtteil_unbekannt"), verdict(reason="stadtteil_unbekannt")
        last=verdict()
        for r in self.cfg["radii_m"]:
            if r>policy["max_radius_m"]:
                break
            a,b,t=self.evidence(r,policy["k"])
            # Contradictory near evidence is never bypassed by a larger radius.
            disagreement = (any(v["support"] and (not v["bufa"] or v["score"]<policy["min_score"]) for v in (a,b))
                            or (a["bufa"] and b["bufa"] and a["bufa"]!=b["bufa"])
                            or (t["support"] and (t["score"]!=1 or (a["bufa"] and t["bufa"]!=a["bufa"]))))
            if disagreement:
                last=verdict(reason="nahbereich_widerspruch",radius=r,a=a,b=b,street=t)
                break
            if min(a["support"],b["support"])<policy["min_support"]:
                last=verdict(radius=r,a=a,b=b,street=t)
                continue
            last=verdict(a["bufa"],"adaptive_konsens",r,a,b,t)
            break
        guarded=dict(last)
        if last["bufa"]:
            if self.boundary is None or not math.isfinite(self.boundary) or self.boundary<0:
                guarded.update(bufa=None,reason="stadtteilgrenze_unbekannt")
            else:
                # The actual support footprint matters, not the nominal window.
                a,b=last["global"],last["district"]
                distance=max((v["distance_m"] for v in a["evidence"]),default=0)
                if distance+0.001>=self.boundary:
                    same = self.site_districts is not None and all(
                        self.site_districts.get((round(v["x"],2),round(v["y"],2)))=={self.q.district}
                        for v in a["evidence"])
                    if not (a["score"]==b["score"]==1 and same):
                        guarded.update(bufa=None,reason="grenznaehe_unsicher")
                    else:
                        guarded["reason"]="grenznah_einstimmig"
        guarded["boundary_distance_m"]=self.boundary
        return last,guarded

    def street(self,policy):
        for r in self.cfg["radii_m"]:
            if r>policy["max_radius_m"]:break
            _,_,t=self.evidence(r,policy["k"])
            if t["support"]:
                return {**t,"bufa":t["bufa"] if t["score"]==1 else None,
                        "radius_m":r,"reason":"strasse_paritaet_klammer" if t["score"]==1 else "strasse_widerspruch"}
        return {"bufa":None,"score":0,"support":0,"radius_m":None,"reason":"keine_klammer","evidence":[]}


def role(p,cfg):
    return c.stable((VERSION,p.ags,c.group(p,"block",cfg["block_m"])))%5


def cohort(points,cfg,reserved,previous,scenario="block"):
    """Calibration / test are separate whole blocks with coordinate/house embargo."""
    allowed=[p for p in points if not keys(p)&reserved]
    cal=[p for p in allowed if role(p,cfg)==1]
    test=[p for p in allowed if role(p,cfg)==0]
    ck,tk=keyset(cal),keyset(test)
    shared=ck&tk
    # Hold every candidate calibration/test identity out, not only sampled IDs.
    removed=ck|tk|reserved
    if scenario!="block":
        groups={c.group(p,scenario,cfg["block_m"]) for p in test
                if c.stable((VERSION,scenario,c.group(p,scenario,cfg["block_m"])))%5==0}
        extra=[p for p in allowed if c.group(p,scenario,cfg["block_m"]) in groups]
        removed |= keyset(extra)
        test=[p for p in test if c.group(p,scenario,cfg["block_m"]) in groups]
    train=[p for p in allowed if role(p,cfg)>=2 and not keys(p)&removed]
    def sample(ps,stage):
        refs=defaultdict(set)
        for p in ps:
            if p.reference:refs[p.coord].add(p.reference)
        chosen={}
        for p in sorted(ps,key=lambda p:(c.stable((VERSION,stage,p.ags,p.id)),p.id)):
            if (p.label and p.reference and len(refs[p.coord])==1
                    and not keys(p)&(shared|previous)):
                chosen.setdefault(p.coord,p)
        return list(chosen.values())[:cfg["max_validation_points"]]
    return train,sample(cal,"cal"),sample(test,"test:"+scenario)


def count(counter,guess,reference):
    counter["n"]+=1
    counter["abstain" if not guess else "correct" if guess==reference else "wrong"]+=1


def metrics(counts):
    n=counts["n"];a=counts["correct"]+counts["wrong"]
    return {**{k:counts[k] for k in ("n","correct","wrong","abstain")},
            "coverage":a/n if n else None,"accuracy_answered":counts["correct"]/a if a else None}


def choose(all_counts,cfg,ps):
    candidates=[]
    for i,policy in enumerate(ps):
        cities={ags:metrics(rows[i]) for ags,rows in all_counts.items()}
        pooled=metrics(sum((rows[i] for rows in all_counts.values()),Counter()))
        ok=(pooled["correct"]+pooled["wrong"]>=cfg["min_calibration_answered"] and
            (pooled["accuracy_answered"] or 0)>=cfg["min_calibration_accuracy"] and
            all(x["correct"]+x["wrong"]>=cfg["min_city_answered"] and
                (x["accuracy_answered"] or 0)>=cfg["min_city_accuracy"] for x in cities.values()))
        candidates.append({"policy":policy,"cities":cities,"pooled":pooled,"passes":ok,"index":i})
    eligible=[x for x in candidates if x["passes"]]
    selected=min(eligible,key=lambda x:(-x["pooled"]["correct"]-x["pooled"]["wrong"],x["pooled"]["wrong"],
                x["policy"]["max_radius_m"],-x["policy"]["min_score"],
                -x["policy"]["min_support"],x["policy"]["k"])) if eligible else None
    return selected,candidates
