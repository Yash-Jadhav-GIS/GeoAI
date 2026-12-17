"""Tests for query history (SQLite record/recent)."""

import json

import pytest

from geoagent.services import history


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "test.db"))
    return tmp_path


def test_record_and_retrieve_roundtrip(isolated_db):
    row_id = history.record_query(
        session_id="s1",
        raw_query="How many lakes in Pune?",
        source="upload",
        intent={"text_search": ["lakes"]},
        feature_count=3,
        summary="Found 3 lakes.",
        provider_used="groq-2",
        errors=[],
    )
    assert isinstance(row_id, int)
    rows = history.recent_queries("s1")
    assert len(rows) == 1
    row = rows[0]
    assert row["raw_query"] == "How many lakes in Pune?"
    assert row["source"] == "upload"
    assert row["intent_json"] == {"text_search": ["lakes"]}
    assert row["feature_count"] == 3
    assert row["provider_used"] == "groq-2"
    assert row["errors_json"] == []


def test_history_is_per_session_newest_first(isolated_db):
    history.record_query(session_id="s1", raw_query="first")
    history.record_query(session_id="s1", raw_query="second")
    history.record_query(session_id="s2", raw_query="other-session")
    rows = history.recent_queries("s1")
    assert [r["raw_query"] for r in rows] == ["second", "first"]
    assert history.recent_queries("s2")[0]["raw_query"] == "other-session"


def test_record_with_pydantic_intent_and_errors(isolated_db):
    from geoagent.core.state import StructuredIntent

    row_id = history.record_query(
        session_id="s1",
        raw_query="find schools near Boston",
        intent=StructuredIntent(location="Boston", feature_types=["school"]),
        errors=["LLM error: down"],
    )
    assert row_id is not None
    row = history.recent_queries("s1")[0]
    assert row["intent_json"]["location"] == "Boston"
    assert row["errors_json"] == ["LLM error: down"]


def test_record_never_raises_on_bad_path(monkeypatch, tmp_path):
    # A regular file where the DB directory should be -> mkdir fails.
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir")
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(blocker / "x.db"))
    # Returns None / [] instead of raising, so queries keep working.
    assert history.record_query(session_id="s", raw_query="q") is None
    assert history.recent_queries("s") == []


def test_limit_respected(isolated_db):
    for i in range(5):
        history.record_query(session_id="s1", raw_query=f"q{i}")
    assert len(history.recent_queries("s1", limit=2)) == 2
    assert history.recent_queries("s1", limit=2)[0]["raw_query"] == "q4"
