"""End-to-end place-query flow through REAL fetcher/analyst/visualizer nodes.

Stubs only the network edges (LLM interpret, Nominatim, Overpass HTTP, LLM
judge). Guards the exact reported bug: 'query result is not showing on map'
— features must survive to geodata + analysis + markers with lat/lon, and
the location must stay a coordinate dict through the multi-fetch branch.
"""

import asyncio

import geoagent.graph as graph_mod
from geoagent.core.state import StructuredIntent


def _install_stubs(monkeypatch):
    async def fake_interpret(raw_query, session_id="default"):
        return StructuredIntent(
            location="Boston", feature_types=["schools"],
            radius_km=5.0, filters={}, sort_by="distance",
        )

    def fake_geocode(self, location):
        # NOTE: sync fake on purpose — callers must tolerate sync services.
        return {"lat": 42.36, "lon": -71.06, "display_name": "Boston, MA"}

    async def fake_fetch(self, query):
        # NOTE: async fake — matches the real httpx-based service.
        return {"elements": [
            {"type": "node", "lat": 42.36, "lon": -71.06,
             "tags": {"amenity": "school", "name": "Boston Latin"}},
            {"type": "way", "center": {"lat": 42.37, "lon": -71.07},
             "tags": {"amenity": "school", "name": "English High"}},
            {"type": "way", "tags": {"amenity": "school", "name": "NoCenter"}},
            {"type": "node", "lat": 42.39, "lon": -71.09, "tags": {}},
        ]}

    monkeypatch.setattr(graph_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(
        "geoagent.services.geocoding.GeocodingService.geocode", fake_geocode)
    monkeypatch.setattr(
        "geoagent.services.overpass.OverpassService.fetch_features", fake_fetch)
    monkeypatch.setattr(
        "geoagent.services.eval.llm_judge", lambda *a, **k: None)


def _run(monkeypatch):
    _install_stubs(monkeypatch)
    compiled = graph_mod.create_graph().compile()
    return asyncio.run(compiled.ainvoke({
        "raw_query": "find schools near Boston",
        "structured_intent": None,
        "geodata": None,
        "analysis_result": None,
        "map_html": None,
        "summary": None,
        "errors": [],
        "provider_used": "gemini",
        "clarification_needed": False,
    }))


def test_place_query_features_reach_map(monkeypatch):
    result = _run(monkeypatch)
    assert result.get("clarification_needed") is False

    geodata = result.get("geodata") or {}
    # Location stays a coordinate dict (frontend does loc.get("lat")).
    assert isinstance(geodata.get("location"), dict)
    assert geodata["location"]["lat"] == 42.36

    # Node + way-with-center + untagged node survive; centerless way dropped.
    feats = geodata.get("features", [])
    assert len(feats) == 3
    assert all(f.get("lat") is not None and f.get("lon") is not None for f in feats)

    # Analysis + visualizer consumed them (map markers + summary + table).
    analysis = result.get("analysis_result", {}) or {}
    assert analysis.get("feature_count") == 3
    assert result.get("map_html")
    assert (result.get("summary") or "").strip()
    assert result.get("eval_result") is not None

    # Frontend map-arg shape: markers need lat/lon, center needs dict.
    loc = geodata.get("location") or {}
    assert isinstance(loc, dict) and loc.get("lat") is not None


def test_place_query_all_types_fail_asks_to_clarify(monkeypatch):
    async def fake_interpret(raw_query, session_id="default"):
        return StructuredIntent(location="Nowhere XYZ", feature_types=["schools"],
                                radius_km=5.0, filters={}, sort_by="distance")

    def bad_geocode(self, location):
        from geoagent.core.exceptions import GeocodeError
        raise GeocodeError(location)

    monkeypatch.setattr(graph_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(
        "geoagent.services.geocoding.GeocodingService.geocode", bad_geocode)
    monkeypatch.setattr(
        "geoagent.services.eval.llm_judge", lambda *a, **k: None)
    compiled = graph_mod.create_graph().compile()
    result = asyncio.run(compiled.ainvoke({
        "raw_query": "find schools near Nowhere XYZ",
        "structured_intent": None,
        "geodata": None,
        "analysis_result": None,
        "map_html": None,
        "summary": None,
        "errors": [],
        "provider_used": "gemini",
        "clarification_needed": False,
    }))
    assert result.get("clarification_needed") is True


def test_districts_in_region_uses_area_search(monkeypatch):
    """'show me districts in maharastra' -> area query on Maharashtra.

    Only the region's districts can match: the query constrains to the
    geocoded area name (typo forgiven via Nominatim display name) and the
    mapped relations land on the map with coordinates.
    """
    async def fake_interpret(raw_query, session_id="default"):
        return StructuredIntent(location="maharastra", feature_types=["districts"],
                                radius_km=5.0, filters={}, sort_by="distance")

    async def fake_geocode(self, location):
        return {"lat": 19.75, "lon": 75.71,
                "display_name": "Maharashtra, India",
                "boundingbox": ["15.6", "22.0", "72.6", "80.9"]}

    seen = {}

    async def fake_fetch(self, query):
        seen["query"] = query
        assert "area.searchArea" in query  # region-constrained, not radial
        assert "Maharashtra" in query  # canonical name, not the typo
        assert '"admin_level"~"^(5|6)$"' in query
        return {"elements": [
            {"type": "relation", "center": {"lat": 18.52, "lon": 73.85},
             "tags": {"boundary": "administrative", "admin_level": "6",
                      "name": "Pune"}},
            {"type": "relation", "center": {"lat": 19.07, "lon": 72.87},
             "tags": {"boundary": "administrative", "admin_level": "6",
                      "name": "Mumbai Suburban"}},
        ]}

    monkeypatch.setattr(graph_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(
        "geoagent.services.geocoding.GeocodingService.geocode", fake_geocode)
    monkeypatch.setattr(
        "geoagent.services.overpass.OverpassService.fetch_features", fake_fetch)
    monkeypatch.setattr(
        "geoagent.services.eval.llm_judge", lambda *a, **k: None)
    compiled = graph_mod.create_graph().compile()
    result = asyncio.run(compiled.ainvoke({
        "raw_query": "show me districts in maharastra",
        "structured_intent": None,
        "geodata": None,
        "analysis_result": None,
        "map_html": None,
        "summary": None,
        "errors": [],
        "provider_used": "gemini",
        "clarification_needed": False,
    }))
    assert result.get("clarification_needed") is False
    feats = (result.get("geodata") or {}).get("features", [])
    assert {f["name"] for f in feats} == {"Pune", "Mumbai Suburban"}
    assert all(f.get("lat") is not None for f in feats)
    assert (result.get("analysis_result") or {}).get("feature_count") == 2
    assert result.get("map_html")


def test_overpass_outage_surfaces_real_error_not_geocode_hint(monkeypatch):
    """An Overpass outage must be reported as such, not as a bad location."""

    async def fake_interpret(raw_query, session_id="default"):
        return StructuredIntent(
            location="Boston", feature_types=["schools"],
            radius_km=5.0, filters={}, sort_by="distance",
        )

    async def dead_fetch(intent, session_id="default"):
        from geoagent.core.exceptions import OverpassError

        raise OverpassError("Overpass API request timed out")

    monkeypatch.setattr(graph_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(graph_mod, "fetch_geodata", dead_fetch)
    monkeypatch.setattr(
        "geoagent.services.eval.llm_judge", lambda *a, **k: None
    )

    result = asyncio.run(graph_mod.create_graph().compile().ainvoke({
        "raw_query": "find schools near Boston",
        "structured_intent": None,
        "geodata": None,
        "analysis_result": None,
        "map_html": None,
        "summary": None,
        "errors": [],
        "provider_used": "gemini",
        "clarification_needed": False,
    }))

    errors = result.get("errors") or []
    assert result.get("clarification_needed") is False
    assert any("timed out" in error for error in errors)
    assert not any("Could not geocode" in error for error in errors)
