"""Tests for API route history recording (mocked agents, isolated DB)."""

import asyncio
import types

import pytest
from fastapi.testclient import TestClient

from geoagent.api import routes
from geoagent.core.state import StructuredIntent
from geoagent.services import history


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "api.db"))


def _install_fakes(monkeypatch):
    import geoagent.agents.interpreter as interp_mod
    import geoagent.agents.fetcher as fetch_mod
    import geoagent.agents.analyst as analyst_mod
    import geoagent.agents.visualizer as viz_mod
    import geoagent.core.llm as llm_mod
    import geoagent.services.geocoding as geo_mod
    import geoagent.services.overpass as over_mod

    async def fake_interpret(raw_query, session_id="default"):
        return StructuredIntent(location="Boston", feature_types=["school"], radius_km=5.0)

    class FakeGeo:
        async def geocode(self, location):
            return {"lat": 42.36, "lon": -71.06, "display_name": location}

    class FakeOverpass:
        def build_query(self, **_kw):
            return "QUERY"

        async def fetch_features(self, _q):
            return {"elements": []}

        def format_results(self, _raw):
            return [
                {"name": "S1", "type": "school", "lat": 42.36, "lon": -71.06},
                {"name": "S2", "type": "school", "lat": 42.37, "lon": -71.07},
            ]

    async def fake_analyst(geodata, features, intent):
        return {"feature_count": 2, "nearest_feature": None, "features_by_type": {}}

    async def fake_viz(analysis_result, geodata, features, **_kwargs):
        return ("<map>", "Two schools found.", [{"type": "school", "count": 2}], "groq-1")

    async def fake_summary(analysis_result, table_data, geodata):
        return "Two schools found.", "groq-1"

    import geoagent.graph as graph_mod

    # graph.py binds these names at import time, so patch both the defining
    # modules and the graph module regardless of import order.
    monkeypatch.setattr(interp_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(geo_mod, "GeocodingService", FakeGeo)
    monkeypatch.setattr(over_mod, "OverpassService", FakeOverpass)
    monkeypatch.setattr(analyst_mod, "spatial_analyst", fake_analyst)
    monkeypatch.setattr(viz_mod, "visualize_results", fake_viz)
    monkeypatch.setattr(llm_mod, "generate_summary_with_provider", fake_summary)
    monkeypatch.setattr(graph_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(graph_mod, "spatial_analyst", fake_analyst)
    monkeypatch.setattr(graph_mod, "visualize_results", fake_viz)
    monkeypatch.setattr(graph_mod, "check_rate_limit", lambda *_a, **_k: True)


def test_query_records_result_with_provider(monkeypatch, isolated_db):
    _install_fakes(monkeypatch)
    req = routes.QueryRequest(query="find schools near Boston", session_id="sess-1")
    resp = asyncio.run(routes.handle_query(req))
    assert resp.summary == "Two schools found."
    assert resp.provider_used == "groq-1"
    rows = history.recent_queries("sess-1")
    assert len(rows) == 1
    row = rows[0]
    assert row["raw_query"] == "find schools near Boston"
    assert row["feature_count"] == 2
    assert row["provider_used"] == "groq-1"
    assert row["intent_json"]["location"] == "Boston"


def test_query_error_path_still_records(monkeypatch, isolated_db):
    import geoagent.agents.interpreter as interp_mod
    from geoagent.core.exceptions import ClarificationError

    async def need_clarification(raw_query, session_id="default"):
        raise ClarificationError("Which location?")

    monkeypatch.setattr(interp_mod, "interpret_query", need_clarification)
    req = routes.QueryRequest(query="find schools", session_id="sess-9")
    resp = asyncio.run(routes.handle_query(req))
    assert resp.errors  # surfaced, not a traceback
    rows = history.recent_queries("sess-9")
    assert len(rows) == 1
    assert rows[0]["errors_json"] != []


def test_history_route_uses_context_and_eval_row_id(isolated_db, monkeypatch):
    from geoagent.main import app

    row_id = history.record_query(
        session_id="sess-route",
        raw_query="/help",
        source="command",
        summary="Help",
        eval={"relevance_score": 0.9},
        result={"summary": "Help"},
    )
    client = TestClient(app)
    headers = {"X-Session-Id": "sess-route", "X-UI": "react"}

    detail = client.get(
        f"/geoagent/v1/history/{row_id}/eval",
        headers=headers,
    )
    assert detail.status_code == 200
    assert detail.json()["row"]["id"] == row_id

    listing = client.get("/geoagent/v1/history?session_id=attacker", headers=headers)
    assert listing.status_code == 200
    actions = listing.json()["actions"]
    assert actions
    assert {"view_eval", "view_history"} <= {action["action"] for action in actions}
