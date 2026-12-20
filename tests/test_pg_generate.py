"""Tests for Phase 3: grounded generation (hermetic fake translator + live)."""

import pytest

from geoagent.services.pg_generate import (
    build_generation_prompt,
    fewshot_enabled,
    generate_sql,
)


@pytest.fixture()
def pg_or_skip():
    import os

    if not any(os.getenv(f"GROQ_API_KEY_{i}") or os.getenv("GROQ_API_KEY") for i in range(1, 5)) and not os.getenv("GEMINI_API_KEY"):
        pytest.skip("LLM provider unavailable for live generation test")
    try:
        from geoagent.services.pg_context import pg_connect

        conn = pg_connect()
        conn.close()
    except Exception:
        pytest.skip("PostGIS unavailable for Phase 3 tests")


def _fake_translator(prompt):
    assert "TABLE gis.states" in prompt
    return 'SELECT "stname" FROM gis.states LIMIT 5'


def test_flag_defaults_on_and_param_wins(monkeypatch):
    monkeypatch.delenv("PG_FEW_SHOT", raising=False)
    assert fewshot_enabled() is True
    assert fewshot_enabled(False) is False
    monkeypatch.setenv("PG_FEW_SHOT", "off")
    assert fewshot_enabled() is False
    assert fewshot_enabled(True) is True


def test_prompt_includes_context_and_examples(pg_or_skip):
    built = build_generation_prompt("top states by population", "states")
    assert "gis.states" in built["prompt"]
    assert "pop_est" in built["prompt"]
    assert built["examples"], "seeded few-shots must inject"
    assert "top 5 states by population" in built["prompt"]


def test_prompt_without_fewshot_has_no_examples(pg_or_skip):
    built = build_generation_prompt("top states by population", "states",
                                    use_fewshot=False)
    assert built["examples"] == []
    assert "Proven question" not in built["prompt"]


def test_generate_returns_metadata(pg_or_skip):
    out = generate_sql("which states?", "states", translator=_fake_translator)
    assert out["sql"].startswith("SELECT")
    assert out["source"] == "llm" and out["prompt_chars"] > 0
    assert out["examples_used"] >= 1 and out["elapsed_ms"] >= 0


def test_generate_translator_failure_is_unavailable(pg_or_skip):
    out = generate_sql("which states?", "states", translator=lambda p: None)
    assert out["sql"] is None and out["source"] == "unavailable"


def test_generate_bad_table_never_raises():
    out = generate_sql("x", "nope; DROP", translator=_fake_translator)
    assert out["sql"] is None


def test_live_generation_references_real_columns(pg_or_skip):
    """Real LLM: output must use registry columns on the right table."""
    import re

    from geoagent.services.pg_context import build_query_context

    for nl, table in (("top 5 states by population", "states"),
                      ("largest state by area", "states"),
                      ("cities with more than a million people", "cities")):
        out = generate_sql(nl, table)
        if out["sql"] is None:
            pytest.skip("Live LLM provider unavailable")
        assert out["sql"], f"no SQL for {nl!r}"
        cols = {c["raw"].lower() for c in build_query_context(table)["columns"]}
        quoted = {q.lower() for q in re.findall(r'"([^"]+)"', out["sql"])}
        assert quoted <= cols | {"geom"}, f"unknown columns in {out['sql']!r}"
        assert out["sql"].strip().upper().startswith("SELECT")
