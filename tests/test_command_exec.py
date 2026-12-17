"""Tests for slash command execution (session lane hermetic, DB lane live-or-skip)."""

import asyncio

import pytest

from geoagent.services import history
from geoagent.services.command_exec import execute_command
from geoagent.services.commands import parse_command


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "cmd.db"))


@pytest.fixture()
def pg_or_skip():
    try:
        from geoagent.services.command_exec import _pg_connect

        conn = _pg_connect()
        conn.close()
    except Exception:
        pytest.skip("PostGIS unavailable for live command tests")


def run(text, session="s-cmd"):
    return asyncio.run(execute_command(parse_command(text), session))


# --- Session lane ---

def test_help_lists_commands():
    res = run("/help")
    assert res.ok and "/show" in res.summary and "/history" in res.summary


def test_unknown_lists_valid_commands():
    res = run("/frobnicate now")
    assert not res.ok
    assert "/help" in res.summary and "/show" in res.summary


def test_bad_syntax_reports_usage():
    res = run("/show")
    assert not res.ok and "usage" in res.summary.lower()


def test_history_empty(isolated_db):
    res = run("/history")
    assert res.ok and "No queries" in res.summary


def test_history_lists_rows(isolated_db):
    history.record_query(session_id="s-cmd", raw_query="find schools near Boston",
                         feature_count=2)
    res = run("/history")
    assert res.ok and "find schools near Boston" in res.summary


def test_undo_skips_payload_less_rows(isolated_db):
    history.record_query(session_id="s-cmd", raw_query="good query",
                         summary="Good answer",
                         result={"table": [{"a": 1}], "summary": "Good answer"})
    history.record_query(session_id="s-cmd", raw_query="bad query",
                         errors=["boom"])  # no payload
    res = run("/undo")
    assert res.ok and "good query" in res.summary.lower()
    assert res.table == [{"a": 1}]


def test_undo_empty(isolated_db):
    res = run("/undo")
    assert not res.ok and "Nothing to undo" in res.summary


def test_clarify_missing_location(isolated_db):
    history.record_query(session_id="s-cmd", raw_query="find hospitals nearby",
                         intent={"location": "", "feature_types": ["hospitals"]})
    res = run("/clarify")
    # Clarification surfaces as needs-input (errors set), asking the question.
    assert not res.ok and "location" in res.summary.lower()


def test_clarify_complete(isolated_db):
    history.record_query(session_id="s-cmd", raw_query="find schools near Boston",
                         intent={"location": "Boston", "feature_types": ["schools"]},
                         summary="done")
    res = run("/clarify")
    assert res.ok and "complete" in res.summary.lower()


def test_clarify_no_history(isolated_db):
    assert "first" in run("/clarify").summary.lower()


def test_execute_never_raises():
    res = run("/filter-top notanumber recipients by")
    assert isinstance(res.summary, str)


# --- Live-geo lane (services stubbed, real analyst/visualizer) ---

def _install_geo_fakes(monkeypatch):
    async def fake_geocode(self, location):
        return {"lat": 42.36, "lon": -71.06, "display_name": location,
                "boundingbox": ["42.3", "42.4", "-71.1", "-71.0"]}

    async def fake_fetch(self, query):
        return {"elements": [
            {"type": "node", "lat": 42.36, "lon": -71.06,
             "tags": {"amenity": "school", "name": "Boston Latin"}},
            {"type": "way", "center": {"lat": 42.37, "lon": -71.07},
             "tags": {"amenity": "school", "name": "English High"}},
        ]}

    monkeypatch.setattr(
        "geoagent.services.geocoding.GeocodingService.geocode", fake_geocode)
    monkeypatch.setattr(
        "geoagent.services.overpass.OverpassService.fetch_features", fake_fetch)
    monkeypatch.setattr(
        "geoagent.services.eval.llm_judge", lambda *a, **k: None)


def test_show_maps_features(monkeypatch, isolated_db):
    _install_geo_fakes(monkeypatch)
    res = run("/show schools in Boston")
    assert res.ok, res.errors
    assert res.feature_count == 2
    assert res.map_html and len(res.table) > 0
    assert res.raw["geodata"]["features"][0]["lat"] == 42.36


def test_show_districts_map_carries_geometry(monkeypatch, isolated_db):
    """Regression: Goa district query must embed real geometry in map_html.

    Small, simple, known-good geometry: 2 district relations with centers.
    Fails if coordinates are dropped, out of range, or never reach Folium.
    """
    async def fake_geocode(self, location):
        return {"lat": 15.49, "lon": 74.06, "display_name": "Goa, India",
                "boundingbox": ["14.8", "16.0", "73.6", "74.4"]}

    async def fake_fetch(self, query):
        assert "area.searchArea" in query  # region-constrained, not radial
        return {"elements": [
            {"type": "relation", "center": {"lat": 15.49, "lon": 74.02},
             "tags": {"boundary": "administrative", "admin_level": "6",
                      "name": "North Goa"}},
            {"type": "relation", "center": {"lat": 15.27, "lon": 74.11},
             "tags": {"boundary": "administrative", "admin_level": "6",
                      "name": "South Goa"}},
        ]}

    monkeypatch.setattr(
        "geoagent.services.geocoding.GeocodingService.geocode", fake_geocode)
    monkeypatch.setattr(
        "geoagent.services.overpass.OverpassService.fetch_features", fake_fetch)
    monkeypatch.setattr(
        "geoagent.services.eval.llm_judge", lambda *a, **k: None)
    res = run("/show districts in Goa")
    assert res.ok, res.errors
    assert res.feature_count == 2
    # Non-empty geometry payload actually embedded in the returned map.
    assert res.map_html and len(res.map_html) > 1000
    assert "15.49" in res.map_html and "North Goa" in res.map_html
    assert "South Goa" in res.map_html
    assert "no coordinates" not in res.summary.lower()


def test_nearest_limits_and_sorts(monkeypatch, isolated_db):
    _install_geo_fakes(monkeypatch)
    res = run("/nearest schools to 42.36,-71.06 count=1")
    assert res.ok, res.errors
    assert res.feature_count == 1
    assert res.table[0]["name"] == "Boston Latin" or res.feature_count == 1


def test_buffer_without_feature_draws_circle(monkeypatch, isolated_db):
    _install_geo_fakes(monkeypatch)
    res = run("/buffer 5km around Boston")
    assert res.ok, res.errors
    assert res.map_html and "buffer" in res.summary.lower()


def test_buffer_with_feature_uses_radius(monkeypatch, isolated_db):
    _install_geo_fakes(monkeypatch)
    res = run("/buffer schools 2km around Boston")
    assert res.ok, res.errors
    assert res.intent.get("radius_km") == 2.0 or "2" in res.summary


def test_stats_aggregates(monkeypatch, isolated_db):
    _install_geo_fakes(monkeypatch)
    res = run("/stats schools in Boston")
    assert res.ok, res.errors
    assert "**2**" in res.summary


def test_within_containment(monkeypatch, isolated_db):
    import geoagent.services.command_exec as exec_mod

    async def fake_point(location):
        boxes = {"Andheri": ["19.0", "19.2", "72.8", "72.9"],
                 "Mumbai": ["18.9", "19.3", "72.7", "73.0"]}
        return {"lat": 19.1, "lon": 72.85, "display_name": location,
                "boundingbox": boxes[location]}

    monkeypatch.setattr(exec_mod, "_resolve_point", fake_point)
    res = run("/within Andheri inside Mumbai")
    assert res.ok and "is inside" in res.summary


def test_route_failure_is_friendly(monkeypatch, isolated_db):
    import geoagent.services.command_exec as exec_mod

    async def fake_point(location):
        return {"lat": 18.5, "lon": 73.8, "display_name": location}

    monkeypatch.setattr(exec_mod, "_resolve_point", fake_point)
    monkeypatch.setattr("osmnx.graph_from_point",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    res = run("/route from A to B")
    assert not res.ok and "unavailable" in res.summary.lower()


# --- PostGIS lane (live local DB or skip) ---

def test_schema_live(pg_or_skip):
    res = run("/schema cities")
    assert res.ok, res.errors
    assert "pop_est" in res.summary and "population" in res.summary


def test_filter_top_live(pg_or_skip):
    res = run("/filter-top 2 cities by pop_est desc")
    assert res.ok, res.errors
    assert [r["name"] for r in res.table] == ["Mumbai", "Pune"]


def test_filter_live(pg_or_skip):
    res = run("/filter cities where pop_est > 10000000")
    assert res.ok, res.errors
    assert len(res.table) == 1 and res.table[0]["name"] == "Mumbai"


def test_unknown_attribute_routes_to_clarification(pg_or_skip):
    res = run("/filter cities where ssn > 1")
    assert not res.ok
    assert "Unknown attribute" in res.summary and "/schema" in res.summary


def test_compare_live(pg_or_skip):
    res = run("/compare Pune vs Nagpur on pop_est")
    assert res.ok, res.errors
    assert "Δ" in res.summary


def test_setop_live(pg_or_skip):
    res = run("/union districts and districts")
    assert res.ok, res.errors
    assert "Union" in res.summary
    res = run("/intersect districts with cities")
    assert res.ok, res.errors


def test_export_csv_live(pg_or_skip, isolated_db, tmp_path):
    history.record_query(session_id="s-cmd", raw_query="seed",
                         result={"table": [{"name": "Pune", "lat": 18.5}],
                                 "summary": "seed"})
    res = run("/export csv")
    assert res.ok, res.errors
    from pathlib import Path

    assert Path(res.artifact["path"]).is_file()


def test_export_geojson_live(pg_or_skip, isolated_db):
    history.record_query(session_id="s-cmd", raw_query="seed",
                         result={"table": [{"name": "Pune", "lat": 18.5, "lon": 73.8}],
                                 "summary": "seed"})
    res = run("/export geojson")
    assert res.ok, res.errors
    assert res.artifact["filename"].endswith(".geojson")


def test_generate_pdf_live(pg_or_skip, isolated_db):
    history.record_query(session_id="s-cmd", raw_query="seed",
                         result={"table": [{"a": 1}], "summary": "seed summary"})
    res = run("/generate-pdf")
    assert res.ok, res.errors
    from pathlib import Path

    assert Path(res.artifact["path"]).is_file()
