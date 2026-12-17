"""Tests for LLM-as-judge eval + strict guardrails + eval persistence."""

import pytest

from geoagent.services.eval import (
    EVAL_PASS_THRESHOLD,
    evaluate_intent,
    evaluate_upload,
    guardrail_check,
    heuristic_eval,
    heuristic_upload_eval,
)
from geoagent.services import history
from geoagent.prompts import render_prompt


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "eval.db"))
    return tmp_path


# --- Guardrails: simple queries must fail fast ---

def test_empty_query_fails():
    r = guardrail_check("", None)
    assert not r.passed and r.question


def test_greeting_fails_without_llm():
    r = guardrail_check("hi", None)
    assert not r.passed
    assert "non-geospatial" in " ".join(r.failures)


def test_gibberish_fails():
    r = guardrail_check("???", None)
    assert not r.passed


def test_non_geospatial_sentence_fails():
    r = guardrail_check("what is 2+2?", None)
    assert not r.passed


def test_simple_good_query_passes_precheck():
    r = guardrail_check("find schools near Boston", None)
    assert r.passed


def test_missing_location_fails_postcheck():
    r = guardrail_check(
        "find schools near Boston",
        {"location": "", "feature_types": ["schools"], "radius_km": 5.0},
    )
    assert not r.passed and "missing location" in r.failures


def test_missing_feature_fails_postcheck():
    # This is the strictness fix: empty feature_types no longer slips through.
    r = guardrail_check(
        "find near Boston",
        {"location": "Boston", "feature_types": [], "radius_km": 5.0},
    )
    assert not r.passed and "missing feature type" in r.failures


# --- Heuristic eval ---

def test_heuristic_perfect_simple_query():
    s = heuristic_eval(
        "find schools near Boston",
        {"location": "Boston", "feature_types": ["schools"], "radius_km": 5.0},
        feature_count=3,
    )
    assert s.relevance_score >= EVAL_PASS_THRESHOLD
    assert s.passed and s.source == "heuristic"


def test_heuristic_penalizes_missing_feature():
    s = heuristic_eval(
        "find near Boston",
        {"location": "Boston", "feature_types": [], "radius_km": 5.0},
        feature_count=0,
    )
    assert s.feature_score == 0.0
    assert not s.passed


def test_heuristic_zero_results_caps_relevance():
    s = heuristic_eval(
        "find schools near Boston",
        {"location": "Boston", "feature_types": ["schools"], "radius_km": 5.0},
        feature_count=0,
        errors=["No features found"],
    )
    assert s.relevance_score <= 0.4


# --- evaluate_intent with injected judge (no network) ---

def test_evaluate_prefers_llm_judge():
    def fake_judge(q, intent, n, errs):
        return {
            "location_score": 1.0, "feature_score": 1.0, "radius_score": 1.0,
            "relevance_score": 0.95, "issues": [], "passed": True,
            "_judge_provider": "groq-2",
        }

    scores, source = evaluate_intent(
        "find schools near Boston",
        {"location": "Boston", "feature_types": ["schools"], "radius_km": 5.0},
        judge=fake_judge,
    )
    assert source == "llm"
    assert scores.relevance_score == 0.95
    assert scores.judge_provider == "groq-2"


def test_evaluate_falls_back_on_judge_failure():
    def bad_judge(q, intent, n, errs):
        raise RuntimeError("LLM down")

    scores, source = evaluate_intent(
        "find schools near Boston",
        {"location": "Boston", "feature_types": ["schools"], "radius_km": 5.0},
        judge=bad_judge,
    )
    assert source == "heuristic"
    assert scores.passed


def test_evaluate_low_llm_score_forces_not_passed():
    def harsh_judge(q, intent, n, errs):
        return {
            "location_score": 0.0, "feature_score": 0.0, "radius_score": 0.5,
            "relevance_score": 0.1, "issues": ["missing location"], "passed": True,
        }

    scores, _ = evaluate_intent("hi", {"location": "", "feature_types": []}, judge=harsh_judge)
    assert not scores.passed  # threshold enforced even if judge says passed


# --- Prompt ---

def test_eval_judge_template_renders():
    text = render_prompt(
        "eval_judge",
        raw_query="find schools near Boston",
        intent_json='{"location": "Boston"}',
        feature_count=3,
        errors_json="[]",
    )
    assert "find schools near Boston" in text
    assert "relevance_score" in text
    assert "{{" not in text


# --- DB persistence ---

def test_record_query_stores_eval(isolated_db):
    row_id = history.record_query(
        session_id="s1",
        raw_query="find schools near Boston",
        intent={"location": "Boston", "feature_types": ["schools"]},
        feature_count=3,
        eval_score=0.92,
        eval={"relevance_score": 0.92, "passed": True, "source": "llm"},
    )
    assert row_id is not None
    row = history.recent_queries("s1")[0]
    assert row["eval_score"] == pytest.approx(0.92)
    assert row["eval_json"]["passed"] is True


def test_record_query_accepts_pydantic_eval(isolated_db):
    from geoagent.services.eval import EvalScores

    row_id = history.record_query(
        session_id="s1", raw_query="q",
        eval=EvalScores(relevance_score=0.8, passed=True),
    )
    assert row_id is not None
    assert history.recent_queries("s1")[0]["eval_score"] == pytest.approx(0.8)


def test_record_eval_updates_row(isolated_db):
    row_id = history.record_query(session_id="s1", raw_query="find x near Boston")
    assert history.record_eval(row_id, {"relevance_score": 0.55, "passed": False})
    row = history.recent_queries("s1")[0]
    assert row["eval_score"] == pytest.approx(0.55)


def test_eval_stats_aggregates(isolated_db):
    history.record_query(session_id="s1", raw_query="a", eval_score=0.9, eval={"passed": True})
    history.record_query(session_id="s1", raw_query="b", eval_score=0.5, eval={"passed": False})
    history.record_query(session_id="s1", raw_query="c")  # unscored, ignored
    stats = history.eval_stats("s1")
    assert stats["count"] == 2
    assert stats["avg_relevance"] == pytest.approx(0.7)
    assert stats["pass_rate"] == pytest.approx(0.5)


def test_eval_migration_on_legacy_db(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE queries (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,"
        " raw_query TEXT, source TEXT DEFAULT 'overpass', intent_json TEXT,"
        " feature_count INTEGER DEFAULT 0, summary TEXT, provider_used TEXT DEFAULT '',"
        " errors_json TEXT DEFAULT '[]', created_at TEXT)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(db))
    # Must migrate, not crash, and store eval.
    row_id = history.record_query(session_id="s", raw_query="find schools near Boston", eval_score=0.9)
    assert row_id is not None
    assert history.recent_queries("s")[0]["eval_score"] == pytest.approx(0.9)


# --- Upload eval (overlay path: instant / SQL / filter) ---

def test_upload_heuristic_trusts_precise_matches():
    ev = heuristic_upload_eval(2, 3, source="instant")
    assert ev.passed and ev.relevance_score >= 0.7
    assert ev.coverage == pytest.approx(0.667)


def test_upload_heuristic_doubts_keyword_fallback():
    ev = heuristic_upload_eval(2, 3, source="keyword-fallback")
    assert not ev.passed
    assert any("keyword" in i for i in ev.issues)


def test_upload_heuristic_zero_matches_fails():
    ev = heuristic_upload_eval(0, 3, source="llm")
    assert not ev.passed and ev.coverage == 0.0


def test_evaluate_upload_prefers_llm_judge():
    def fake_judge(q, interp, matched, total, errs):
        return {"relevance_score": 0.9, "issues": [], "passed": True,
                "_judge_provider": "groq-1"}

    ev, source = evaluate_upload("show hospitals", "SQL: ...", 2, 3, judge=fake_judge)
    assert source == "llm" and ev.relevance_score == 0.9
    assert ev.coverage == pytest.approx(0.667)
    assert ev.judge_provider == "groq-1"


def test_evaluate_upload_falls_back_offline():
    def bad_judge(*a):
        raise RuntimeError("LLM down")

    ev, source = evaluate_upload("show hospitals", "SQL: ...", 2, 3,
                                 source="instant", judge=bad_judge)
    assert source == "heuristic" and ev.passed


def test_evaluate_upload_low_llm_score_forces_fail():
    def harsh(*a):
        return {"relevance_score": 0.2, "issues": ["unrelated"], "passed": True}

    ev, _ = evaluate_upload("q", "interp", 1, 3, judge=harsh)
    assert not ev.passed


def test_upload_eval_judge_template_renders():
    text = render_prompt(
        "upload_eval_judge", query="show hospitals",
        interpretation="SQL: SELECT ...", matched_count=2,
        total_count=3, errors_json="[]",
    )
    assert "show hospitals" in text and "relevance_score" in text
    assert "{{" not in text


def test_record_query_accepts_upload_eval(isolated_db):
    from geoagent.services.eval import UploadEval

    row_id = history.record_query(
        session_id="s1", raw_query="top 2 by beds",
        eval=UploadEval(relevance_score=0.9, coverage=0.667, passed=True),
    )
    row = history.recent_queries("s1")[0]
    assert row["eval_score"] == pytest.approx(0.9)
    assert row["eval_json"]["coverage"] == pytest.approx(0.667)
