"""Deterministic, abstaining spatial classification. No law label is a model input."""
from collections import defaultdict, Counter
from dataclasses import dataclass
import hashlib
import math
import re
import unicodedata

METHODS = ("M1", "M2", "M3", "M4", "M5", "M6")


def literal(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def number(value):
    m = re.fullmatch(r"([0-9]+)\s*([a-z]?)", literal(value))
    return (int(m[1]), m[2]) if m else None


@dataclass(frozen=True)
class Point:
    id: str
    x: float
    y: float
    ags: str
    street: str
    nr: str
    plz: str
    key: str
    district: str
    label: str | None
    reference: str | None

    @property
    def coord(self):
        # Exclude an entire coincident support site, not just its record ID.
        return (round(self.x, 2), round(self.y, 2))

    @property
    def street_group(self):
        # Official keys are valuable; keep locality-qualified keys and names apart.
        return (self.ags, self.key or "name:" + literal(self.street),
                "" if self.key else self.plz)

    @property
    def address(self):
        return (self.ags, self.plz, literal(self.street), number(self.nr))


def stable(value):
    return int.from_bytes(hashlib.sha256(repr(value).encode()).digest()[:8], "big")


class Index:
    def __init__(self, points, radius):
        self.radius = radius
        self.grid = defaultdict(list)
        self.sites = {}
        # Multiple address records at one location must not multiply its vote.
        grouped = defaultdict(list)
        for p in points:
            if p.label:
                grouped[p.coord].append(p)
        for xy, ps in sorted(grouped.items()):
            # Contradictory support coordinates are not usable votes.
            if len({p.label for p in ps}) != 1:
                continue
            ps = sorted(ps, key=lambda p:p.id)
            self.sites[xy] = ps
            self.grid[self.cell(*xy)].append(xy)

    def cell(self, x, y):
        return math.floor(x/self.radius), math.floor(y/self.radius)

    def nearby(self, q):
        cx, cy = self.cell(q.x, q.y)
        out = []
        for i in range(cx-1, cx+2):
            for j in range(cy-1, cy+2):
                for xy in self.grid.get((i,j), ()):
                    if xy == q.coord:
                        continue
                    if any(p.address == q.address for p in self.sites[xy]):
                        continue
                    ps = [p for p in self.sites[xy] if p.ags == q.ags]
                    if not ps:
                        continue
                    distance = math.hypot(xy[0]-q.x, xy[1]-q.y)
                    if distance <= self.radius:
                        out.append((distance, ps))
        return sorted(out, key=lambda a:(a[0], a[1][0].id))


def vote(neighbors, k, weighted):
    # All ties at the kth distance included (ordering by source ID is not a vote).
    chosen = neighbors[:k]
    if chosen:
        chosen = [a for a in neighbors if a[0] <= chosen[-1][0]+1e-8]
    weights = defaultdict(float)
    evidence = []
    for distance, ps in chosen:
        p = ps[0]
        weight = 1/max(1.0, distance) if weighted else 1.0
        weights[p.label] += weight
        evidence.append({"id":p.id,"bufa":p.label,"distance_m":round(distance,3),
                         "weight":weight,"x":p.x,"y":p.y})
    ordered = sorted(weights.items(),key=lambda x:(-x[1],x[0]))
    unique = bool(ordered) and (len(ordered)==1 or not math.isclose(ordered[0][1],ordered[1][1],rel_tol=1e-12))
    return {"bufa":ordered[0][0] if unique else None,
            "score":ordered[0][1]/sum(weights.values()) if ordered else 0.0,
            "support":len(chosen),"evidence":evidence}


def street_neighbors(q, neighbors, max_gap):
    n = number(q.nr)
    if n is None or not q.key or not q.district:
        return []
    lo, hi = [], []
    for distance, ps in neighbors:
        matching = [p for p in ps if p.key and p.street_group==q.street_group
                    and p.district==q.district and p.plz==q.plz
                    and number(p.nr) is not None and number(p.nr)[0]%2==n[0]%2
                    and abs(number(p.nr)[0]-n[0])<=max_gap]
        # Same base house number (e.g. 17a/17b) is not independent bracketing.
        for p in matching:
            if number(p.nr)[0]<n[0]: lo.append((n[0]-number(p.nr)[0],distance,[p]))
            elif number(p.nr)[0]>n[0]: hi.append((number(p.nr)[0]-n[0],distance,[p]))
    if not lo or not hi:
        return []
    result=[]
    for side in (lo,hi):
        best=min(x[0] for x in side)
        result.extend((dist,ps) for gap,dist,ps in side if gap==best)
    unique={p[0].coord:(dist,p) for dist,p in result}
    return sorted(unique.values(),key=lambda a:(a[0],a[1][0].id)) if len(unique)>=2 else []


def predict(q, index, cfg):
    nearest=index.nearby(q)
    district=[(dist,[p for p in ps if p.district==q.district])
              for dist,ps in nearest if q.district and any(p.district==q.district for p in ps)]
    street=street_neighbors(q,nearest,cfg["max_house_number_gap"])
    result={
        "M1":vote(nearest,1,False),
        "M2":vote(nearest,cfg["k"],False),
        "M3":vote(nearest,cfg["k"],True),
        "M4":vote(street,len(street),False),
        "M5":vote(district,cfg["k"],True),
    }
    a,c,t=result["M3"],result["M5"],result["M4"]
    accept=(a["bufa"] and a["bufa"]==c["bufa"] and
            min(a["score"],c["score"])>=cfg["min_score"] and
            min(a["support"],c["support"])>=cfg["min_support"] and
            (not t["support"] or (t["bufa"]==a["bufa"] and t["score"]==1.0)))
    result["M6"]={"bufa":a["bufa"] if accept else None,
                  "score":min(a["score"],c["score"]),
                  "support":min(a["support"],c["support"]),
                  "evidence":c["evidence"],"reason":"kNN_und_stadtteil_konsistent" if accept else "enthaltung"}
    return result


def group(p, scenario, size):
    if scenario=="koord": return p.coord
    if scenario=="strasse": return p.street_group
    if scenario=="block": return (math.floor(p.x/size),math.floor(p.y/size))
    raise ValueError(scenario)


def validate(points, config, excluded):
    # No test label (GemFA or legal) enters training. Known conflict coordinates
    # are reserved in every split; legal labels are only used in scoring.
    reports={}
    for scenario in ("koord","strasse","block"):
        groups={p.coord for p in points if stable(group(p,scenario,config["block_m"]))%5==0}
        train=[p for p in points if p.coord not in groups|excluded
               and stable(group(p,scenario,config["block_m"]))%5!=0]
        test=[p for p in points if p.coord in groups and p.coord not in excluded
              and p.reference and p.label and stable(group(p,scenario,config["block_m"]))%5==0]
        # one test per coordinate, deterministic capped sample
        refs=defaultdict(set)
        for p in test: refs[p.coord].add(p.reference)
        unique={}
        for p in sorted(test,key=lambda p:(stable(p.id),p.id)):
            if len(refs[p.coord])==1:
                unique.setdefault(p.coord,p)
        test=list(unique.values())[:config["max_validation_points"]]
        index=Index(train,config["radius_m"])
        counts={m:Counter() for m in METHODS}
        examples=[]
        for p in test:
            preds=predict(p,index,config)
            for m,r in preds.items():
                target=counts[m]
                target["n"]+=1
                if r["bufa"] is None: target["abstain"]+=1
                elif r["bufa"]==p.reference: target["correct"]+=1
                else: target["wrong"]+=1
                if r["bufa"]:
                    bin_="score_ge_095" if r["score"]>=.95 else "score_lt_095"
                    target[bin_+"_n"]+=1
                    target[bin_+"_correct"]+=int(r["bufa"]==p.reference)
            examples.append({"id":p.id,"reference":p.reference,"gemfa":p.label,
                             "predictions":{m:{k:r[k] for k in ("bufa","score","support")} for m,r in preds.items()}})
        summary={}
        for m,c in counts.items():
            n=len(test); answered=c["correct"]+c["wrong"]
            summary[m]={**{k:c[k] for k in ("correct","wrong","abstain","score_ge_095_n","score_ge_095_correct","score_lt_095_n","score_lt_095_correct")},
                       "n":n,"coverage":answered/n if n else None,
                       "accuracy_answered":c["correct"]/answered if answered else None}
        reports[scenario]={"training_records":len(train),"test_coordinates":len(test),
                           "methods":summary,"tests":examples}
    return reports
