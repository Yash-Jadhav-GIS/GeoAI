"""Query deadline enforcement: the awaited work must actually stop."""

import asyncio
import time

import pytest

from geoagent.api import routes
from geoagent.core.context import RequestContext, reset_context, set_context


@pytest.mark.asyncio
async def test_timeout_cancels_underlying_work(monkeypatch, tmp_path):
    import geoagent.graph as graph_mod

    monkeypatch.setenv("GEOAGENT_QUERY_TIMEOUT_S", "0.05")
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "timeout.db"))
    state = {"cancelled": False}

    class SlowCompiled:
        async def ainvoke(self, _graph_state):
            try:
                await asyncio.sleep(2)
            except asyncio.CancelledError:
                state["cancelled"] = True
                raise

    class FakeGraph:
        def compile(self):
            return SlowCompiled()

    monkeypatch.setattr(graph_mod, "create_graph", lambda: FakeGraph())
    token = set_context(RequestContext(request_id="timeout-1"))
    try:
        started = time.perf_counter()
        response = await routes.handle_query(routes.QueryRequest(query="find schools"))
        elapsed = time.perf_counter() - started
    finally:
        reset_context(token)

    assert elapsed < 1.0
    assert response.error_code == "QUERY_TIMEOUT"
    assert response.errors == ["QUERY_TIMEOUT"]
    assert state["cancelled"] is True
    assert response.request_id == "timeout-1"


@pytest.mark.asyncio
async def test_fast_query_is_not_timed_out(monkeypatch, tmp_path):
    import geoagent.graph as graph_mod

    monkeypatch.setenv("GEOAGENT_QUERY_TIMEOUT_S", "5")
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "fast.db"))

    class FastCompiled:
        async def ainvoke(self, _graph_state):
            return {
                "summary": "ok",
                "table": [],
                "errors": [],
                "analysis_result": {"feature_count": 0},
            }

    class FakeGraph:
        def compile(self):
            return FastCompiled()

    monkeypatch.setattr(graph_mod, "create_graph", lambda: FakeGraph())
    response = await routes.handle_query(routes.QueryRequest(query="find schools"))
    assert response.summary == "ok"
    assert response.error_code is None
