"""Tests for Phase 7: assembled pipeline (fake translators + one live run)."""

import pytest

from geoagent.services.pg_pipeline import run_pg_query

GOOD_SQL = ('SELECT "stname", "pop_est" FROM gis.states '
            'ORDER BY "pop_est" DESC LIMIT 5')
BAD_SQL = ('SELECT "stname" FROM gis.states ORDER BY "pop" DESC LIMIT 5')
FIXED_SQL = ('SELECT "stname" FROM gis.states ORDER BY "pop_est" DESC LIMIT 5')


@pytest.fixture()
def pg_or_skip():
    import os

    if not any(os.getenv(f"GROQ_API_KEY_{i}") or os.getenv("GROQ_API_KEY") for i in range(1, 5)) and not os.getenv("GEMINI_API_KEY"):
        pytest.skip("LLM provider unavailable for live pipeline test")
    try:
        from geoagent.services.pg_context import pg_connect

        conn = pg_connect()
        conn.close()
    except Exception:
        pytest.skip("PostGIS unavailable for pipeline tests")


def _counter(fn):
    calls = []

    def wrap(prompt):
        calls.append(prompt)
        return fn(prompt)

    wrap.calls = calls
    return wrap


def test_happy_path_answers_and_stores(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    gen = _counter(lambda p: GOOD_SQL)
    out = run_pg_query("top 5 states by population", "states",
                       translator=gen, db_path=db)
    assert out["status"] == "answered", out
    assert len(out["rows"]) == 5
    assert out["rows"][0]["stname"] == "Maharashtra"
    assert out["cache_hit"] is False and out["repaired"] is False
    assert len(gen.calls) == 1
    # Template persisted for the next identical shape.
    from geoagent.services.pg_cache import cache_stats

    assert cache_stats(db)["templates"] >= 1


def test_second_run_hits_cache_skips_llm(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    gen = _counter(lambda p: GOOD_SQL)
    first = run_pg_query("top 5 states by population", "states",
                         translator=gen, db_path=db)
    assert first["status"] == "answered"
    second = run_pg_query("top 10 states by population", "states",
                          translator=gen, db_path=db)
    assert second["status"] == "answered"
    assert second["cache_hit"] is True
    assert len(second["rows"]) == 5  # states table holds 5 rows
    assert len(gen.calls) == 1  # second run skipped the LLM entirely


def test_validation_failure_repairs(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    gen_calls, repair_calls = [], []

    def gen(prompt):
        gen_calls.append(prompt)
        return BAD_SQL

    def fix(prompt):
        repair_calls.append(prompt)
        return FIXED_SQL

    out = run_pg_query("top states by population", "states",
                       translator=gen, repair_translator=fix, db_path=db)
    assert out["status"] == "answered", out
    assert out["repaired"] is True
    assert len(gen_calls) == 1 and len(repair_calls) == 1


def test_unrepairable_clarifies(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    out = run_pg_query("top 5 states by population", "states",
                       translator=lambda p: BAD_SQL,
                       repair_translator=lambda p: BAD_SQL,
                       db_path=db)
    assert out["status"] == "clarify"
    assert "rephrase" in out["question"].lower()


def test_ungroundable_runs_uncached_and_persists_nothing(pg_or_skip, tmp_path):
    from geoagent.services.pg_cache import cache_stats

    db = tmp_path / "cache.db"
    gen = _counter(lambda p: GOOD_SQL)
    # "ssn" resolves to nothing, but the grounded generation still answers.
    out = run_pg_query("top 5 states by ssn", "states",
                       translator=gen, db_path=db)
    assert out["status"] == "answered"
    assert out["signature"] is None  # never cached as "correct"
    assert cache_stats(db)["templates"] == 0
    assert len(gen.calls) == 1


def test_bad_table_clarifies():
    out = run_pg_query("show everything", "gis.x; DROP TABLE states")
    assert out["status"] == "clarify"


def test_live_end_to_end(pg_or_skip, tmp_path):
    """Real LLM through the whole pipeline (proves production reality)."""
    db = tmp_path / "cache.db"
    out = run_pg_query("top 3 states by population", "states", db_path=db)
    if out["status"] == "clarify" and "unavailable" in str(out.get("question", "")).lower():
        pytest.skip("Live LLM/PostGIS provider unavailable")
    assert out["status"] == "answered", out
    assert len(out["rows"]) == 3
    assert out["rows"][0]["stname"] == "Maharashtra"
