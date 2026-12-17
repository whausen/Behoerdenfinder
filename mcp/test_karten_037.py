"""Regressionstests für die Kartenübergabe in MCP 0.3.7."""
import inspect
import karten
import lebezi


def test_geometrien_standard():
    assert inspect.signature(lebezi.finde_verwaltungsleistung).parameters["geometrien"].default is True


def test_nur_belegte_flaechen():
    polygon = [[[8, 50], [9, 50], [9, 51], [8, 50]]]
    matches = [
        {"authority_name": "A", "geometry": {"type": "Polygon", "coordinates": polygon}, "territorial_match_verified": True},
        {"authority_name": "B", "geometry": {"type": "MultiPolygon", "coordinates": [polygon]}, "territorial_match_verified": True, "source_id": "bzb_amtsgericht", "license": "dl-de/by-2-0"},
        {"authority_name": "C", "geometry": {"type": "Polygon", "coordinates": polygon}, "territorial_match_verified": False},
    ]
    result = karten.ergaenze_karte({"raeumliche_zustaendigkeit": {"matches": matches}})
    features = result["karten_geojson"]["features"]
    assert [f["geometry"]["type"] for f in features] == ["Polygon", "MultiPolygon"]
    assert result["karten_metadaten"]["anzahl_zustaendigkeitsflaechen"] == 2
    assert features[1]["properties"]["quelle"] == "bzb_amtsgericht"
    assert features[1]["properties"]["einzelfallzustaendigkeit_bestaetigt"] is False
