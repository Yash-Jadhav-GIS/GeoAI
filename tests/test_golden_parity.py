"""Golden characterization of /query business fields.

The frozen cases in tests/golden/query_cases.json are the contract that the
Streamlit thin-client cutover must keep matching. Runtime UI-vs-API comparison
is handled by ui/api_client.py shadow mode; these cases keep the API stable.
"""

import asyncio
import json
from pathlib import Path

import pytest

from geoagent.api import routes
from geoagent.core.state import StructuredIntent

CASES_PATH = Path(__file__).parent / "golden" / "query_cases.json"


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "parity.db"))


def _install_fakes(monkeypatch):
    """Deterministic stand-ins for the LLM/network nodes of the graph."""
    import geoagent.agents.interpreter as interp_mod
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
            return [{"name": "S1"}, {"name": "S2"}]

    async def fake_analyst(geodata, features, intent):
        return {"feature_count": 2, "nearest_feature": None, "features_by_type": {}}

    async def fake_viz(analysis_result, geodata, features, **_kwargs):
        return ("<map>", "Two schools found.", [{"type": "school", "count": 2}], "groq-1")

    async def fake_summary(analysis_result, table_data, geodata):
        return "Two schools found.", "groq-1"

    import geoagent.graph as graph_mod

    # Patch both the defining modules and graph.py's module-level bound names.
    # Import order decides which one a test sees, so patch all of them.
    monkeypatch.setattr(interp_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(geo_mod, "GeocodingService", FakeGeo)
    monkeypatch.setattr(over_mod, "OverpassService", FakeOverpass)
    monkeypatch.setattr(analyst_mod, "spatial_analyst", fake_analyst)
    monkeypatch.setattr(viz_mod, "visualize_results", fake_viz)
    monkeypatch.setattr(llm_mod, "generate_summary_with_provider", fake_summary)
    monkeypatch.setattr(graph_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(graph_mod, "spatial_analyst", fake_analyst)
    monkeypatch.setattr(graph_mod, "visualize_results", fake_viz)
    monkeypatch.setattr(graph_mod, "check_rate_limit", lambda *_args, **_kw: True)


@pytest.mark.parametrize(
    "case",
    json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"],
    ids=lambda c: c["id"],
)
def test_golden_query_response(case, monkeypatch, isolated_db):
    _install_fakes(monkeypatch)
    response = asyncio.run(routes.handle_query(routes.QueryRequest(query=case["query"])))
    expected = case["expect"]
    if "summary" in expected:
        assert response.summary == expected["summary"]
    if "summary_prefix" in expected:
        assert (response.summary or "").startswith(expected["summary_prefix"])
    if "table_rows" in expected:
        assert len(response.table) == expected["table_rows"]
    assert response.errors == expected["errors"]
    # Metadata is additive and present on every response.
    assert response.request_id is not None
    assert response.cache in ("hit", "miss")
