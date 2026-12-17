"""Tests for core LLM module (chain-backed summary + safe fallbacks)."""

import asyncio
import types

import geoagent.core.llm as llm_mod
from geoagent.core.exceptions import LLMError


def _fake_result(text="Nearby hospitals found.", provider="groq-2"):
    return types.SimpleNamespace(text=text, provider=provider)


def test_summary_uses_chain_and_reports_provider(monkeypatch):
    """Summary text comes from the chain; provider label is plumbed through."""
    seen = {}

    def fake_complete(messages, temperature=0.3, max_tokens=500):
        seen["messages"] = messages
        return _fake_result()

    monkeypatch.setattr(llm_mod, "llm_complete", fake_complete)
    summary, provider = asyncio.run(
        llm_mod.generate_summary_with_provider(
            {
                "feature_count": 2,
                "nearest_feature": {"name": "City Hospital", "type": "hospital", "distance_km": 0.5},
                "average_distance": 1.2,
            },
            [],
            {"location": {"lat": 28.6, "lon": 77.2}},
        )
    )
    assert summary == "Nearby hospitals found."
    assert provider == "groq-2"
    assert "City Hospital" in seen["messages"][0]["content"]


def test_summary_falls_back_when_chain_fails(monkeypatch):
    """Total chain failure -> deterministic template + 'fallback' provider."""

    def boom(*_a, **_k):
        raise LLMError("all", "down")

    monkeypatch.setattr(llm_mod, "llm_complete", boom)
    summary, provider = asyncio.run(
        llm_mod.generate_summary_with_provider(
            {"feature_count": 1}, [], {"location": {"lat": 28.6, "lon": 77.2}}
        )
    )
    assert "Found 1 features" in summary
    assert provider == "fallback"


def test_generate_summary_returns_text_only(monkeypatch):
    monkeypatch.setattr(llm_mod, "llm_complete", lambda *a, **k: _fake_result())
    out = asyncio.run(llm_mod.generate_summary({"feature_count": 1}, [], {"location": {}}))
    assert out == "Nearby hospitals found."
