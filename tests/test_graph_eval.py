"""Graph-level eval regression test (stubbed network/LLM, real eval node).

Proves the reported symptom class — 'no eval in the UI' — cannot come from
the LangGraph pipeline itself: ainvoke() returns a dict carrying eval_result.
"""

import asyncio

import pytest

import geoagent.graph as graph_mod
from geoagent.core.state import StructuredIntent
from geoagent.services.eval import EvalScores


def _install_stubs(monkeypatch):
    async def fake_interpret(raw_query, session_id="default"):
        return StructuredIntent(
            location="Boston", feature_types=["schools"],
            radius_km=5.0, filters={}, sort_by="distance",
        )

    async def fake_fetch(intent, session_id="default"):
        return {
            "location": {"lat": 42.36, "lon": -71.06},
            "features": [{"name": "Boston Latin", "lat": 42.36, "lon": -71.06}],
            "features_by_type": {"schools": [{"name": "Boston Latin"}]},
            "feature_count": 1,
            "parallel_fetch": True,
            "requested_types": ["schools"],
        }

    async def fake_analyst(geodata, features, intent):
        return {"feature_count": 1, "nearest_feature": {"name": "Boston Latin"}}

    async def fake_visualize(analysis_result, geodata, features, **_kwargs):
        return ("<map>", "Found 1 school near Boston.", [{"name": "Boston Latin"}], "test-llm")

    monkeypatch.setattr(graph_mod, "interpret_query", fake_interpret)
    monkeypatch.setattr(graph_mod, "fetch_geodata", fake_fetch)
    monkeypatch.setattr(graph_mod, "spatial_analyst", fake_analyst)
    monkeypatch.setattr(graph_mod, "visualize_results", fake_visualize)


def test_graph_ainvoke_returns_dict_with_eval_result(monkeypatch):
    _install_stubs(monkeypatch)
    fake_scores = EvalScores(
        location_score=1.0, feature_score=1.0, radius_score=1.0,
        relevance_score=0.95, issues=[], passed=True,
        source="llm", judge_provider="groq-2",
    )
    monkeypatch.setattr(
        "geoagent.services.eval.evaluate_intent",
        lambda *a, **k: (fake_scores, "llm"),
    )

    compiled = graph_mod.create_graph().compile()
    result = asyncio.run(compiled.ainvoke({
        "raw_query": "find schools near Boston",
        "structured_intent": None,
        "geodata": None,
        "analysis_result": None,
        "map_html": None,
        "summary": None,
        "errors": [],
        "provider_used": "gemini",
        "clarification_needed": False,
    }))

    assert isinstance(result, dict), type(result)
    assert result.get("clarification_needed") is False
    ev = result.get("eval_result")
    assert ev is not None, "eval node must populate eval_result"
    assert ev["relevance_score"] == 0.95
    assert ev["passed"] is True
    assert result.get("summary") == "Found 1 school near Boston."


def test_graph_eval_node_never_breaks_answers(monkeypatch):
    """Even a exploding judge must not fail the graph (heuristic fallback)."""
    _install_stubs(monkeypatch)

    def bad_judge(*a, **k):
        raise RuntimeError("LLM down")

    import geoagent.services.eval as eval_mod

    monkeypatch.setattr(eval_mod, "llm_judge", bad_judge)
    compiled = graph_mod.create_graph().compile()
    result = asyncio.run(compiled.ainvoke({
        "raw_query": "find schools near Boston",
        "structured_intent": None,
        "geodata": None,
        "analysis_result": None,
        "map_html": None,
        "summary": None,
        "errors": [],
        "provider_used": "gemini",
        "clarification_needed": False,
    }))
    ev = result.get("eval_result")
    assert ev is not None and ev["source"] == "heuristic"
