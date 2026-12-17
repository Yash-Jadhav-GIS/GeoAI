"""Tests for the PostGIS golden-dataset eval (offline, no DB/LLM)."""

import pytest

from geoagent.prompts import render_prompt
from geoagent.services.pg_eval import (
    EVAL_PASS_THRESHOLD,
    evaluate_entry,
    load_golden,
    run_golden,
    score_run,
    static_audit,
)

SCHEMA = {
    "columns": {
        "states": ["stname", "pop_est", "shape_area", "geom"],
        "cities": ["name", "pop_est", "geom"],
        "districts": ["stname", "pop", "shape_area", "zone_code", "geom"],
    },
    "known_values": {
        "states.stname": ["Maharashtra", "Goa"],
        "cities.name": ["Pune", "Mumbai", "Nagpur"],
        "districts.stname": ["Central", "West"],
    },
}

GROUNDED = {
    "id": "GA-001", "category": "simple_lookup",
    "query": "What is the population of Goa?",
    "expected_intent": {"target_concept": "population", "filter_concept": "state_name",
                        "filter_value": "Goa", "spatial_predicate": None},
    "expected_sql_shape": 'SELECT "stname", "pop_est" FROM gis.states WHERE "stname" ILIKE %s',
    "expected_output_type": "table+text",
    "expected_table": "states", "expected_behavior": "answered",
}


def test_audit_passes_grounded_states_query():
    audit = static_audit(GROUNDED, SCHEMA)
    assert audit["passed"], audit["issues"]


def test_audit_catches_unknown_table():
    entry = dict(GROUNDED, id="GA-016", expected_table="hospitals",
                 expected_sql_shape="SELECT * FROM gis.hospitals WHERE 1=1")
    audit = static_audit(entry, SCHEMA)
    assert not audit["passed"]
    assert any("hospitals" in issue for issue in audit["issues"])


def test_audit_catches_unknown_column():
    entry = dict(GROUNDED, expected_sql_shape='SELECT "population" FROM gis.states LIMIT 5')
    audit = static_audit(entry, SCHEMA)
    assert not audit["passed"]
    assert any("population" in issue for issue in audit["issues"])


def test_audit_catches_missing_filter_value():
    entry = dict(GROUNDED, query="What is the population of Delhi?",
                 expected_intent={"target_concept": "population", "filter_concept": "state_name",
                                  "filter_value": "Delhi", "spatial_predicate": None})
    audit = static_audit(entry, SCHEMA)
    assert not audit["passed"]
    assert any("Delhi" in issue for issue in audit["issues"])


def test_audit_negative_needs_null_sql():
    entry = dict(GROUNDED, id="GA-049", expected_behavior="error",
                 expected_table=None,
                 expected_sql_shape='SELECT "stname" FROM gis.states LIMIT 1')
    assert not static_audit(entry, SCHEMA)["passed"]


def test_score_run_answered_with_rows_passes():
    run = score_run(GROUNDED, {"status": "answered", "sql": "SELECT ...",
                               "rows": [{"stname": "Goa"}]})
    assert run["passed"] and run["row_count"] == 1


def test_score_run_answered_zero_rows_fails():
    run = score_run(GROUNDED, {"status": "answered", "sql": "SELECT ...", "rows": []})
    assert not run["passed"]


def test_score_run_clarify_negative_passes_on_clarify():
    entry = dict(GROUNDED, expected_behavior="clarify", expected_table=None,
                 expected_sql_shape=None)
    assert score_run(entry, {"status": "clarify", "rows": []})["passed"]


def test_score_run_clarify_negative_fails_on_answer():
    entry = dict(GROUNDED, expected_behavior="clarify", expected_table=None,
                 expected_sql_shape=None)
    run = score_run(entry, {"status": "answered", "sql": "SELECT ...",
                            "rows": [{"a": 1}]})
    assert not run["passed"]


def test_evaluate_entry_prefers_injected_judge():
    def fake_judge(*args):
        return {"relevance_score": 0.95, "issues": [], "passed": True,
                "_judge_provider": "test-judge"}

    out = evaluate_entry(
        GROUNDED, {"status": "answered", "sql": "SELECT ...", "rows": [{"a": 1}]},
        schema=SCHEMA, judge=fake_judge, use_llm=True,
    )
    assert out["passed"] and out["source"] == "llm"
    assert out["judge_provider"] == "test-judge"


def test_evaluate_entry_harsh_judge_forces_fail():
    def harsh(*args):
        return {"relevance_score": 0.1, "issues": ["wrong table"], "passed": True}

    out = evaluate_entry(
        GROUNDED, {"status": "answered", "sql": "SELECT ...", "rows": [{"a": 1}]},
        schema=SCHEMA, judge=harsh, use_llm=True,
    )
    assert not out["passed"]  # threshold enforced even if judge says passed


def test_run_golden_offline_audit_only():
    queries = [GROUNDED, dict(GROUNDED, id="GA-002",
                              query="What is the population of Delhi?",
                              expected_intent={"target_concept": "population",
                                               "filter_concept": "state_name",
                                               "filter_value": "Delhi",
                                               "spatial_predicate": None})]
    report = run_golden(queries, schema=SCHEMA)
    assert report["total"] == 2
    assert report["passed"] == 1
    assert report["by_category"]["simple_lookup"] == {"total": 2, "passed": 1}


def test_run_golden_uses_executor_hook():
    def fake_exec(nl, table):
        assert table == "states"
        return {"status": "answered", "sql": "SELECT ...", "rows": [{"stname": "Goa"}]}

    report = run_golden([GROUNDED], schema=SCHEMA, execute=True, executor=fake_exec)
    assert report["passed"] == 1
    assert report["results"][0]["run"]["row_count"] == 1


def test_run_golden_skips_multi_table_execute():
    seen = []

    def fake_exec(nl, table):
        seen.append((nl, table))
        return {"status": "answered", "sql": "SELECT ...", "rows": [{"a": 1}]}

    join_entry = dict(GROUNDED, id="GA-044",
                      expected_sql_shape='SELECT c."name" FROM gis.cities c '
                                         'JOIN gis.states s ON ST_Within(c."geom", s."geom") '
                                         'WHERE s."stname" ILIKE %s')
    report = run_golden([join_entry], schema=SCHEMA, execute=True, executor=fake_exec)
    assert seen == []  # join references two tables: static audit only
    assert report["results"][0]["audit"]["checks"].get("multi_table") is True


def test_judge_template_renders():
    text = render_prompt(
        "pg_sql_eval_judge", query="population of Goa?",
        expected_table="states", expected_sql="SELECT ...",
        actual_sql="SELECT ...", actual_status="answered",
        row_count=1, validation_notes="-",
    )
    assert "population of Goa?" in text
    assert "relevance_score" in text
    assert "{{" not in text


def test_golden_file_loads_and_audits():
    try:
        golden = load_golden()
    except FileNotFoundError:
        pytest.skip("golden file absent")
    report = run_golden(golden["queries"], schema=golden["schema"])
    assert report["total"] == 50, f"expected 50 entries, got {report['total']}"
    # Negatives (clarify/error) + grounded entries must all be schema-clean.
    assert report["pass_rate"] >= 0.9, (
        [(r["id"], r["issues"]) for r in report["results"] if not r["passed"]][:5]
    )
