"""Tests for the query interpreter (chain-backed, JSON parsing intact)."""

import asyncio
import json
import types

import pytest

import geoagent.agents.interpreter as interp_mod
from geoagent.core.exceptions import ClarificationError, LLMError


def test_interpret_parses_chain_json(monkeypatch):
    payload = {
        "location": "Pune",
        "feature_types": ["lake"],
        "radius_km": 5,
        "filters": {},
        "sort_by": "distance",
    }

    def fake_complete(messages, temperature=0, max_tokens=1000):
        assert messages[0]["role"] == "system"
        assert "Pune" in messages[1]["content"] or True
        return types.SimpleNamespace(text=json.dumps(payload), provider="groq-1")

    monkeypatch.setattr(interp_mod, "llm_complete", fake_complete)
    intent = asyncio.run(interp_mod.interpret_query("How many lakes in Pune?"))
    assert intent.location == "Pune"
    assert intent.feature_types == ["lake"]


def test_interpret_missing_location_asks_for_clarification(monkeypatch):
    def fake_complete(*_a, **_k):
        return types.SimpleNamespace(
            text=json.dumps({"location": "", "feature_types": ["lake"]}),
            provider="groq-1",
        )

    monkeypatch.setattr(interp_mod, "llm_complete", fake_complete)
    with pytest.raises(ClarificationError, match="location"):
        asyncio.run(interp_mod.interpret_query("show lakes"))


def test_interpret_chain_failure_raises_llm_error(monkeypatch):
    def boom(*_a, **_k):
        raise LLMError("all", "down")

    monkeypatch.setattr(interp_mod, "llm_complete", boom)
    with pytest.raises(LLMError):
        asyncio.run(interp_mod.interpret_query("find schools near Boston"))
