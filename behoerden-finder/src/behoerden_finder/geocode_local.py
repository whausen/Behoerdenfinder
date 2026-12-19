"""Opt-in local address geocoder for the internal Finder pipeline."""
from dataclasses import dataclass

from .address_text import search_text, parse_candidates
from .street_local import parse_street_candidates, search_street
from .place_local import parse_place, search_place
from .geocode import GeocodeResult, GeocodingError, GeoHit

@dataclass(frozen=True)
class LocalGeoHit(GeoHit):
    address_metadata: dict | None = None

class LocalAddressGeocoder:
    name = "local"

    def __init__(self, dsn=None):
        self.dsn=dsn

    def locate(self, query):
        from behoerden_resolver.db import connect
        with connect(self.dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            # Try full addresses first whenever the input has an address form.
            # Only syntactically place-only queries may use the municipality point.
            coarse=parse_place(query)
            precision="ort" if coarse else "hausnummer"
            try:
                if coarse:
                    result=search_place(conn,*coarse)
                else:
                    try:
                        parse_candidates(query)
                    except ValueError:
                        streets=parse_street_candidates(query)
                        if not streets:
                            raise
                        precision="strasse"
                        result=search_street(conn,streets)
                    else:
                        result=search_text(conn,query)
            except ValueError as exc:
                raise GeocodingError(str(exc)) from exc

        # The existing generic Finder selects the first ambiguous hit.
        # This provider must not do that: insist on one confirmed address match.
        if result["status"]!="unique_match" or len(result["matches"])!=1:
            raise GeocodingError("Lokale Adresssuche: "+result["status"]+
                                 ". Bitte eine eindeutige vollständige Adresse angeben.")
        m=result["matches"][0]
        street=" ".join(str(x) for x in (m["strasse"],m["hausnummer"],m.get("hausnummerzusatz")) if x)
        place=" ".join(str(x) for x in (m["postal"]["plz"],m["ort"]) if x)
        hit=LocalGeoHit(lat=m["lat"],lon=m["lon"],
                        display_name=", ".join(x for x in (street,place,"Deutschland") if x),
                        precision=precision,address_metadata=m)
        return GeocodeResult(query=query,best=hit)
