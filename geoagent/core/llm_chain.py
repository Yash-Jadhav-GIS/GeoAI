"""GeoAgent - Central LLM chain with key rotation.

Primary: Groq keys GROQ_API_KEY_1..4 (then legacy GROQ_API_KEY), tried in
order — a 429/connection failure on one key rotates to the next instead of
failing the query. Last resort: Gemini, if GEMINI_API_KEY is configured.

Key material NEVER appears in errors, logs, or provider labels — labels are
"groq-1".."groq-4"/"legacy-groq"/"gemini".
"""

import os
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional

from geoagent.core import config
from geoagent.core.exceptions import LLMError


@dataclass(frozen=True)
class LLMResult:
    """Outcome of one logical completion."""

    text: str
    provider: str  # e.g. "groq-1", "legacy-groq", "gemini"


def _is_rate_limit(exc: BaseException) -> bool:
    """True for 429-style errors (checked first so they rotate fast)."""
    try:
        from groq import RateLimitError

        if isinstance(exc, RateLimitError):
            return True
    except Exception:
        pass
    msg = str(exc).lower()
    return "429" in msg or "rate limit" in msg or "rate_limit" in msg


def _groq_attempt(
    api_key: str,
    messages: List[Dict[str, str]],
    model: str,
    temperature: float,
    max_tokens: int,
) -> str:
    """One Groq chat completion. Raises on any failure (caller rotates)."""
    from groq import Groq

    client = Groq(api_key=api_key, timeout=60)
    response = client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    text = (response.choices[0].message.content or "").strip()
    if not text:
        raise LLMError("groq", "empty completion")
    return text


def _gemini_attempt(prompt: str) -> str:
    """Last-resort Gemini completion. Raises on any failure."""
    # sys.modules lookup keeps tests able to inject a fake even when the real
    # google.generativeai module was imported earlier in the session.
    genai = sys.modules.get("google.generativeai")
    if genai is None:
        import google.generativeai as genai

    genai.configure(api_key=config.gemini_api_key())
    model = genai.GenerativeModel(config.GEMINI_MODEL)
    response = model.generate_content(prompt)
    text = (getattr(response, "text", "") or "").strip()
    if not text:
        raise LLMError("gemini", "empty completion")
    return text


def _label_for_index(index: int, total_numbered: int) -> str:
    """groq-1..4 for numbered keys; legacy-groq for the unnumbered one."""
    return f"groq-{index}" if index <= total_numbered else "legacy-groq"


def _scrub_key_material(text: str, keys: List[str]) -> str:
    """Strip any configured key material from an error string.

    Some SDK errors echo credentials; the chain must never leak them.
    """
    for key in keys:
        if key and key in text:
            text = text.replace(key, "[redacted-key]")
    return text


def complete(
    messages: List[Dict[str, str]],
    *,
    temperature: float = 0.3,
    max_tokens: int = 1000,
    model: Optional[str] = None,
) -> LLMResult:
    """Run a chat completion across the provider chain.

    Tries each Groq key in order, then Gemini. Raises LLMError only when
    every configured provider fails (or none is configured).
    """
    chosen_model = model or config.GROQ_PRIMARY_MODEL
    keys = config.groq_api_keys()
    numbered = sum(1 for i in range(1, 5) if os.getenv(f"GROQ_API_KEY_{i}"))
    last_error: Optional[BaseException] = None

    for position, key in enumerate(keys, start=1):
        try:
            text = _groq_attempt(key, messages, chosen_model, temperature, max_tokens)
            return LLMResult(text=text, provider=_label_for_index(position, numbered))
        except Exception as exc:  # rotate on ANY failure; never leak the key
            last_error = exc
            continue

    gemini_key = config.gemini_api_key()
    if gemini_key:
        try:
            prompt = "\n\n".join(m.get("content", "") for m in messages)
            return LLMResult(text=_gemini_attempt(prompt), provider="gemini")
        except Exception as exc:
            last_error = exc

    if not keys and not gemini_key:
        raise LLMError("none", "No LLM API keys configured (GROQ_API_KEY_1..4, GEMINI_API_KEY)")
    detail = f"{type(last_error).__name__}: {last_error}" if last_error else "unknown error"
    detail = _scrub_key_material(detail, keys)
    raise LLMError("all", f"All LLM providers failed ({len(keys)} groq keys tried): {detail}")
