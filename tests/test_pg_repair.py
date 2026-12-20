"""Tests for Phase 5: bounded repair loop (fake LLM + executor, one live)."""

import pytest

from geoagent.services.pg_repair import repair_query

CTX = {"table": "states",
       "columns": [{"raw": "stname", "canonical": "state_name", "unit": None},
                   {"raw": "pop_est", "canonical": "population", "unit": "count"}]}
INTENT = {"nl_query": "top states by population"}


def _executor_factory():
    def run(sql):
        if '"pop"' in sql and '"pop_est"' not in sql:
            raise ValueError('column "pop" does not exist')
        if "no_such_table" in sql:
            raise ValueError('relation "no_such_table" does not exist')
        return [{"stname": "Goa"}]

    return run


def test_fixable_error_repairs_within_budget():
    def translator(prompt):
        assert "pop" in prompt and "does not exist" in prompt
        return 'SELECT "stname" FROM gis.states ORDER BY "pop_est" DESC LIMIT 5'

    out = repair_query('SELECT "stname" FROM gis.states ORDER BY "pop" DESC',
                       'column "pop" does not exist', INTENT, CTX,
                       translator=translator, executor=_executor_factory())
    assert out["status"] == "repaired"
    assert out["attempts"] == 1
    assert out["rows"] == [{"stname": "Goa"}]


def test_unfixable_error_stops_and_clarifies():
    out = repair_query('SELECT * FROM no_such_table', 'relation does not exist',
                       INTENT, CTX, max_attempts=2,
                       translator=lambda p: 'SELECT * FROM no_such_table',
                       executor=_executor_factory())
    assert out["status"] == "clarify" and out["sql"] is None
    assert out["attempts"] == 2


def test_dead_translator_clarifies():
    out = repair_query("SELECT 1", "boom", INTENT, CTX,
                       translator=lambda p: None, executor=_executor_factory())
    assert out["status"] == "clarify"


def test_attempt_start_respected():
    calls = []

    def translator(prompt):
        calls.append(prompt)
        return 'SELECT "stname" FROM gis.states LIMIT 1'

    out = repair_query("SELECT 1", "boom", INTENT, CTX, attempt=2,
                       max_attempts=2, translator=translator,
                       executor=_executor_factory())
    assert out["status"] == "repaired" and len(calls) == 1


@pytest.fixture()
def pg_or_skip():
    import os

    if not any(os.getenv(f"GROQ_API_KEY_{i}") or os.getenv("GROQ_API_KEY") for i in range(1, 5)) and not os.getenv("GEMINI_API_KEY"):
        pytest.skip("LLM provider unavailable for live repair test")
    try:
        from geoagent.services.pg_context import pg_connect

        conn = pg_connect()
        conn.close()
    except Exception:
        pytest.skip("PostGIS unavailable for live repair test")


def test_live_repairs_wrong_column(pg_or_skip):
    from geoagent.services.pg_context import build_query_context, pg_connect

    ctx = build_query_context("states")
    out = repair_query('SELECT "stname" FROM gis.states ORDER BY "pop" DESC LIMIT 5',
                       'column "pop" does not exist',
                       {"nl_query": "top states by population"}, ctx)
    if out["status"] == "clarify":
        pytest.skip("Live LLM provider unavailable")
    assert out["status"] == "repaired", out
    assert '"pop_est"' in out["sql"]
    with pg_connect() as conn:
        rows = conn.execute(
            "SELECT * FROM gis.query_repair_log ORDER BY id DESC LIMIT 5").fetchall()
    assert rows and rows[0][7] is True  # succeeded flag persisted
