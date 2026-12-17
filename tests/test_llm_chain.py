"""Tests for the central LLM chain (Groq 1-4 rotation, Gemini last resort)."""

import sys
import types

import pytest

from geoagent.core import config
from geoagent.core import llm_chain
from geoagent.core.exceptions import LLMError


def _install_fake_groq(monkeypatch):
    """Stub the groq module.

    Returns (calls, behaviour, errors): the test fills behaviour
    {api_key: text-or-Exception} after install; calls records key order.
    """
    calls = []
    behaviour = {}
    mod = types.ModuleType("groq")

    class RateLimitError(Exception):
        pass

    class FakeMessage:
        def __init__(self, content):
            self.content = content

    class FakeChoice:
        def __init__(self, content):
            self.message = FakeMessage(content)

    class FakeCompletions:
        def __init__(self, key):
            self._key = key

        def create(self, model, messages, temperature, max_tokens):
            calls.append(self._key)
            outcome = behaviour[self._key]
            if isinstance(outcome, Exception):
                raise outcome
            return type("Resp", (), {"choices": [FakeChoice(outcome)]})()

    class FakeChat:
        def __init__(self, key):
            self.completions = FakeCompletions(key)

    class FakeGroq:
        def __init__(self, api_key=None, timeout=None):
            self._key = api_key

        @property
        def chat(self):
            return FakeChat(self._key)

    mod.Groq = FakeGroq
    mod.RateLimitError = RateLimitError
    monkeypatch.setitem(sys.modules, "groq", mod)
    return calls, behaviour, types.SimpleNamespace(RateLimitError=RateLimitError)


def _set_groq_env(monkeypatch, *keys):
    for i in range(1, 5):
        monkeypatch.delenv(f"GROQ_API_KEY_{i}", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    for i, key in enumerate(keys, start=1):
        monkeypatch.setenv(f"GROQ_API_KEY_{i}", key)


def test_config_builds_key_list_in_order(monkeypatch):
    _set_groq_env(monkeypatch, "k1", "k2")
    assert config.groq_api_keys() == ["k1", "k2"]


def test_config_dedupes_and_appends_legacy(monkeypatch):
    _set_groq_env(monkeypatch, "k1", "k1")
    monkeypatch.setenv("GROQ_API_KEY", "legacy")
    assert config.groq_api_keys() == ["k1", "legacy"]


def test_config_empty_without_keys(monkeypatch):
    _set_groq_env(monkeypatch)
    assert config.groq_api_keys() == []


def test_rotation_skips_rate_limited_key(monkeypatch):
    calls, behaviour, errors = _install_fake_groq(monkeypatch)
    behaviour.update({"k1": errors.RateLimitError("429"), "k2": "hello"})
    _set_groq_env(monkeypatch, "k1", "k2")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    result = llm_chain.complete([{"role": "user", "content": "hi"}])
    assert result.text == "hello"
    assert result.provider == "groq-2"
    assert calls == ["k1", "k2"]


def test_rotation_skips_dead_key_on_any_error(monkeypatch):
    calls, behaviour, _ = _install_fake_groq(monkeypatch)
    behaviour.update({"k1": ConnectionError("boom"), "k2": "ok"})
    _set_groq_env(monkeypatch, "k1", "k2")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    result = llm_chain.complete([{"role": "user", "content": "hi"}])
    assert result.provider == "groq-2" and result.text == "ok"
    assert calls == ["k1", "k2"]


def test_all_keys_fail_raises_without_leaking_keys(monkeypatch):
    _, behaviour, _ = _install_fake_groq(monkeypatch)
    behaviour.update({"k1": Exception("nope"), "k2": Exception("nah")})
    _set_groq_env(monkeypatch, "sekret-k1", "sekret-k2")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="All LLM providers failed"):
        llm_chain.complete([{"role": "user", "content": "hi"}])
    try:
        llm_chain.complete([{"role": "user", "content": "hi"}])
    except LLMError as exc:
        assert "sekret-k1" not in str(exc) and "sekret-k2" not in str(exc)
    else:
        pytest.fail("expected LLMError")


def test_sdk_error_echoing_key_gets_scrubbed(monkeypatch):
    # Some SDK errors echo credentials; the chain must redact them.
    _, behaviour, _ = _install_fake_groq(monkeypatch)
    behaviour.update({"k1": KeyError("sekret-k1")})
    _set_groq_env(monkeypatch, "sekret-k1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError) as exc_info:
        llm_chain.complete([{"role": "user", "content": "hi"}])
    assert "sekret-k1" not in str(exc_info.value)
    assert "[redacted-key]" in str(exc_info.value)


def test_no_keys_configured_raises_clearly(monkeypatch):
    _set_groq_env(monkeypatch)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="No LLM API keys configured"):
        llm_chain.complete([{"role": "user", "content": "hi"}])


def test_gemini_last_resort_after_groq_exhausted(monkeypatch):
    _, behaviour, _ = _install_fake_groq(monkeypatch)
    behaviour.update({"k1": Exception("down")})
    _set_groq_env(monkeypatch, "k1")
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")

    genai_mod = types.ModuleType("google.generativeai")

    class FakeModel:
        def __init__(self, *_a, **_k):
            pass

        def generate_content(self, _prompt):
            return types.SimpleNamespace(text="  gemini says hi  ")

    genai_mod.configure = lambda api_key=None: None
    genai_mod.GenerativeModel = FakeModel
    monkeypatch.setitem(sys.modules, "google.generativeai", genai_mod)

    result = llm_chain.complete([{"role": "user", "content": "hi"}])
    assert result.text == "gemini says hi"
    assert result.provider == "gemini"


def test_empty_completion_rotates(monkeypatch):
    calls, behaviour, _ = _install_fake_groq(monkeypatch)
    behaviour.update({"k1": "   ", "k2": "real"})
    _set_groq_env(monkeypatch, "k1", "k2")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    result = llm_chain.complete([{"role": "user", "content": "hi"}])
    assert result.text == "real" and result.provider == "groq-2"
