"""Conservative municipality search for the local geocoder, using VG25."""
import re
from . import city_alias
from .plz_osm import resolve_postcode

# Only complete municipality names (optionally preceded by a five-digit PLZ).
# Never treat a failed house-number search as a successful municipality match.
PLACE = re.compile(r"^(?:(?P<plz>[0-9]{5})\s+)?(?P<ort>[^\W\d_][^\d,]*)$",re.UNICODE)

SQL = """
WITH municipalities AS (
    SELECT b.properties->>'ags' AS ags,b.properties->>'ars' AS ars,
           b.properties->>'gen' AS ort,b.source_key,b.geom,
           i.manifest->'source'->>'license' AS lizenz
    FROM behoerden.boundaries b JOIN behoerden.import_runs i ON i.run_id=b.run_id
    WHERE b.source_id='vg25_gem' AND lower(btrim(b.properties->>'gen'))=lower(%(ort)s)
), areas AS (
    SELECT m.*, CASE WHEN %(plz)s::text IS NULL THEN m.geom
        ELSE ST_CollectionExtract(ST_Intersection(m.geom,p.geom),3) END AS area
    FROM municipalities m
    LEFT JOIN behoerden.plz_gebiete_osm p ON p.plz=%(plz)s
    WHERE %(plz)s::text IS NULL OR (p.geom IS NOT NULL AND m.geom && p.geom)
), points AS (
    SELECT *, ST_PointOnSurface(area) AS point
    FROM areas WHERE NOT ST_IsEmpty(area) AND ST_Area(area)>0
)
SELECT ags,ars,ort,source_key,lizenz,ST_X(point) AS lon,ST_Y(point) AS lat
FROM points ORDER BY ags LIMIT 3
"""

def parse_place(text):
    text=" ".join(text.split())
    if not text or len(text)>200:
        return None
    m=PLACE.fullmatch(text)
    return (m["ort"],m["plz"]) if m else None

def search_place(conn,ort,plz=None):
    sql=SQL
    if "," in ort and city_alias.available(conn):
        sql=sql.replace("lower(btrim(b.properties->>'gen'))=lower(%(ort)s)",
            "(lower(btrim(b.properties->>'gen'))=lower(%(ort)s) OR EXISTS(SELECT 1 FROM "+city_alias.VIEW+
            " c WHERE c.ags=b.properties->>'ags' AND lower(btrim(c.source_ort))=lower(%(ort)s)))")
    rows=conn.execute(sql,dict(ort=ort,plz=plz)).fetchall()
    if not rows:
        return dict(status="no_match",matches=[])
    if len(rows)!=1:
        return dict(status="ambiguous_match",matches=[])
    m=dict(rows[0])
    if plz is not None:
        postal=resolve_postcode(conn,m["lon"],m["lat"])
        if postal.get("plz")!=plz:
            return dict(status="postal_unresolved",matches=[])
    else:
        postal=dict(plz=None,plz_method=None)
    m.update(bundesland=m["ags"][:2],source_id=m.pop("source_key"),strasse=None,
             hausnummer=None,hausnummerzusatz=None,source_plz=None,
             quelle="BKG VG25 – Gemeindegebiet (repräsentativer Punkt)",
             ort_method="vg25_municipality_name",ags_method="vg25",ars_method="vg25",
             geometry_method="vg25_plz_intersection_point" if plz else "vg25_point_on_surface",
             postal=postal)
    return dict(status="unique_match",matches=[m])
