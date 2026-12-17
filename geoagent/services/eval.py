"""GeoAgent - LLM-as-judge eval + strict guardrails.

Two layers:
1. guardrail_check(): deterministic, offline, strict. Catches trivially bad
   queries BEFORE any LLM call (empty, greeting, non-geospatial, missing
   location/feature). Never needs network or keys.
2. evaluate_intent(): LLM judge (Groq 1-4 -> Gemini via central chain)
   scoring how well the parsed intent captures the raw query. Falls back
   to the heuristic when keys are missing or the judge fails.

Both layers persist via geoagent.services.history (eval_score + eval_json).
User text is never interpolated into executable code — only into the judge
prompt and validated JSON scores.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

EVAL_PASS_THRESHOLD = 0.7

# Words that signal a real geospatial ask. A query with none of these AND
# no detectable "near X / in X" pattern is treated as non-geospatial.
_GEO_HINTS = {
    "find", "show", "near", "nearby", "within", "around", "in", "at",
    "hospital", "hospitals", "school", "schools", "park", "parks",
    "shop", "shops", "store", "restaurant", "hotel", "pharmacy",
    "clinic", "lake", "lakes", "river", "road", "roads", "highway",
    "km", "meter", "meters", "map", "where", "location", "distance",
    "city", "town", "village", "district", "station", "airport",
}

_GREETINGS = {
    "hi", "hello", "hey", "yo", "thanks", "thank", "bye",
    "ok", "okay", "test", "testing", "asdf",
}


class GuardrailResult(BaseModel):
    """Outcome of the deterministic pre/post LLM checks."""

    passed: bool = Field(description="True if query may proceed")
    failures: List[str] = Field(default_factory=list)
    question: Optional[str] = Field(default=None, description="Clarification to ask when failed")


class EvalScores(BaseModel):
    """LLM (or heuristic) judgment of intent quality."""

    location_score: float = Field(default=0.0, ge=0.0, le=1.0)
    feature_score: float = Field(default=0.0, ge=0.0, le=1.0)
    radius_score: float = Field(default=0.0, ge=0.0, le=1.0)
    relevance_score: float = Field(default=0.0, ge=0.0, le=1.0)
    issues: List[str] = Field(default_factory=list)
    passed: bool = Field(default=False)
    source: str = Field(default="heuristic", description="'llm' or 'heuristic'")
    judge_provider: str = Field(default="", description="e.g. groq-2, gemini, heuristic")


def guardrail_check(raw_query: str, intent: Optional[Dict[str, Any]] = None) -> GuardrailResult:
    """Strict deterministic validation. Never raises, never needs network.

    Used twice: pre-LLM (intent=None, checks raw text only) and post-LLM
    (intent given, checks location + feature_types strictly).
    """
    text = (raw_query or "").strip()
    lowered = text.lower()

    if not text:
        return GuardrailResult(
            passed=False,
            failures=["empty query"],
            question="Please type a geospatial question, e.g. 'find schools near Boston'.",
        )
    words = set(re.findall(r"[a-z]+", lowered))
    # Pure greeting / chit-chat (checked before length so "hi" is labeled).
    if words and words <= _GREETINGS:
        return GuardrailResult(
            passed=False,
            failures=["non-geospatial query (greeting/chit-chat)"],
            question="I answer map questions. Try e.g. 'find hospitals within 5km of Pune'.",
        )
    if len(text) < 3:
        return GuardrailResult(
            passed=False,
            failures=["query too short"],
            question="Please type a full question, e.g. 'find schools near Boston'.",
        )
    if len(text) > 500:
        return GuardrailResult(
            passed=False,
            failures=["query too long (max 500 chars)"],
            question="Please shorten your query to one question, e.g. 'find hospitals within 5km of Pune'.",
        )
    # Gibberish / no letters.
    if not re.search(r"[a-zA-Z]{2,}", text):
        return GuardrailResult(
            passed=False,
            failures=["no readable words"],
            question="I couldn't understand that. Try e.g. 'find parks near Boston'.",
        )
    # Raw-text geospatial hint check (pre-LLM only).
    if intent is None and not (words & _GEO_HINTS):
        return GuardrailResult(
            passed=False,
            failures=["non-geospatial query (no place/feature hint)"],
            question="I answer map questions about places and features. Try e.g. 'find schools near Boston'.",
        )

    if intent is not None:
        failures: List[str] = []
        location = str(intent.get("location") or "").strip()
        feature_types = intent.get("feature_types") or []
        if not location:
            failures.append("missing location")
        if not feature_types:
            failures.append("missing feature type")
        if failures:
            if failures == ["missing location"]:
                question = "Which location should I search near? (e.g. '... near Boston')"
            elif failures == ["missing feature type"]:
                question = "What should I look for? (e.g. schools, hospitals, parks near Boston)"
            else:
                question = "Please include both what to find and where, e.g. 'find schools near Boston'."
            return GuardrailResult(passed=False, failures=failures, question=question)

    return GuardrailResult(passed=True)


def heuristic_eval(
    raw_query: str,
    intent: Optional[Dict[str, Any]],
    feature_count: int = 0,
    errors: Optional[List[str]] = None,
) -> EvalScores:
    """Offline fallback scoring. Deterministic so tests never need keys."""
    guard = guardrail_check(raw_query, intent)
    issues = list(guard.failures)
    if intent is None:
        return EvalScores(
            location_score=0.0, feature_score=0.0, radius_score=0.0,
            relevance_score=0.0, issues=issues or ["no intent"],
            passed=False, source="heuristic", judge_provider="heuristic",
        )
    location = str(intent.get("location") or "").strip()
    feature_types = intent.get("feature_types") or []
    radius = intent.get("radius_km", 5.0)
    lowered = (raw_query or "").lower()

    loc_score = 1.0 if location and location.lower() in lowered else (0.5 if location else 0.0)
    if feature_types:
        hits = sum(1 for f in feature_types if str(f).lower().rstrip("s") in lowered or str(f).lower() in lowered)
        feat_score = hits / max(1, len(feature_types))
    else:
        feat_score = 0.0
    try:
        r = float(radius)
        rad_score = 1.0 if 0.5 <= r <= 50 else 0.3
    except (TypeError, ValueError):
        rad_score = 0.0
    relevance = round((loc_score * 0.45 + feat_score * 0.40 + rad_score * 0.15), 3)
    if (errors or []) and feature_count == 0:
        issues.append("no features retrieved")
        relevance = min(relevance, 0.4)
    passed = guard.passed and relevance >= EVAL_PASS_THRESHOLD
    if not passed and not issues:
        issues.append(f"low relevance ({relevance})")
    return EvalScores(
        location_score=round(loc_score, 3),
        feature_score=round(feat_score, 3),
        radius_score=round(rad_score, 3),
        relevance_score=relevance,
        issues=issues,
        passed=passed,
        source="heuristic",
        judge_provider="heuristic",
    )


def llm_judge(
    raw_query: str,
    intent: Optional[Dict[str, Any]],
    feature_count: int = 0,
    errors: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Call the central LLM chain as judge. None on any failure/no keys."""
    try:
        from geoagent.core.llm_chain import complete as llm_complete
        from geoagent.prompts import render_prompt

        prompt = render_prompt(
            "eval_judge",
            raw_query=raw_query or "",
            intent_json=json.dumps(intent or {}, default=str),
            feature_count=int(feature_count or 0),
            errors_json=json.dumps(errors or [], default=str),
        )
        result = llm_complete(
            [{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=500,
        )
        text = (result.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
        data = json.loads(text)
        if not isinstance(data, dict):
            return None
        # Attach provider for transparency; validated by caller.
        data["_judge_provider"] = result.provider
        return data
    except Exception:
        return None


def evaluate_intent(
    raw_query: str,
    intent: Optional[Dict[str, Any]],
    feature_count: int = 0,
    errors: Optional[List[str]] = None,
    judge: Optional[Any] = None,
) -> Tuple[EvalScores, str]:
    """Score an intent. Returns (scores, source). Never raises.

    judge hook: callable(raw_query, intent, feature_count, errors) -> dict|None
    lets tests inject a fake LLM without network/keys. When None, the real
    llm_judge() is tried first, heuristic second.
    """
    raw_judge = None
    if judge is not None:
        try:
            raw_judge = judge(raw_query, intent, feature_count, errors or [])
        except Exception:
            raw_judge = None
    else:
        raw_judge = llm_judge(raw_query, intent, feature_count, errors)

    if raw_judge:
        try:
            provider = str(raw_judge.pop("_judge_provider", "llm"))
            scores = EvalScores(
                location_score=float(raw_judge.get("location_score", 0.0)),
                feature_score=float(raw_judge.get("feature_score", 0.0)),
                radius_score=float(raw_judge.get("radius_score", 0.0)),
                relevance_score=float(raw_judge.get("relevance_score", 0.0)),
                issues=list(raw_judge.get("issues", []) or []),
                passed=bool(raw_judge.get("passed", False)),
                source="llm",
                judge_provider=provider,
            )
            # Clamp + consistency: passed requires threshold.
            if scores.relevance_score < EVAL_PASS_THRESHOLD:
                scores.passed = False
            return scores, "llm"
        except Exception:
            pass
    return heuristic_eval(raw_query, intent, feature_count, errors), "heuristic"


class UploadEval(BaseModel):
    """LLM (or heuristic) judgment of an uploaded-layer answer."""

    relevance_score: float = Field(default=0.0, ge=0.0, le=1.0)
    coverage: float = Field(default=0.0, ge=0.0, le=1.0)
    issues: List[str] = Field(default_factory=list)
    passed: bool = Field(default=False)
    source: str = Field(default="heuristic", description="'llm' or 'heuristic'")
    judge_provider: str = Field(default="", description="e.g. groq-2, gemini, heuristic")


def upload_llm_judge(
    raw_query: str,
    interpretation: str,
    matched_count: int,
    total_count: int,
    errors: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Judge an upload answer via the chain. None on any failure/no keys."""
    try:
        from geoagent.core.llm_chain import complete as llm_complete
        from geoagent.prompts import render_prompt

        prompt = render_prompt(
            "upload_eval_judge",
            query=raw_query or "",
            interpretation=interpretation or "(no interpretation)",
            matched_count=int(matched_count or 0),
            total_count=int(total_count or 0),
            errors_json=json.dumps(errors or [], default=str),
        )
        result = llm_complete(
            [{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=400,
        )
        text = (result.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
        data = json.loads(text)
        if not isinstance(data, dict):
            return None
        data["_judge_provider"] = result.provider
        return data
    except Exception:
        return None


def heuristic_upload_eval(
    matched_count: int,
    total_count: int,
    source: str = "llm",
    errors: Optional[List[str]] = None,
) -> UploadEval:
    """Offline fallback: trust precise paths with matches, doubt the rest."""
    matched = int(matched_count or 0)
    total = int(total_count or 0)
    coverage = round(matched / total, 3) if total > 0 else 0.0
    issues = list(errors or [])
    if matched > 0 and source in ("instant", "llm", "sql"):
        score, passed = 0.85, True
    elif matched > 0:  # keyword-fallback and friends
        score, passed = 0.6, False
        issues.append("keyword fallback — precise filters need LLM translation")
    else:
        score, passed = 0.3, False
        issues.append("no rows matched the question")
    return UploadEval(
        relevance_score=score, coverage=coverage, issues=issues,
        passed=passed, source="heuristic", judge_provider="heuristic",
    )


def evaluate_upload(
    raw_query: str,
    interpretation: str,
    matched_count: int,
    total_count: int,
    source: str = "llm",
    errors: Optional[List[str]] = None,
    judge: Optional[Any] = None,
) -> Tuple[UploadEval, str]:
    """Score an uploaded-layer answer. Returns (eval, source). Never raises.

    judge hook: callable(query, interpretation, matched, total, errors)
    -> dict|None lets tests inject a fake LLM. Otherwise the real judge
    runs first, heuristic second.
    """
    total = int(total_count or 0)
    coverage = round(int(matched_count or 0) / total, 3) if total > 0 else 0.0
    raw_judge = None
    if judge is not None:
        try:
            raw_judge = judge(raw_query, interpretation, matched_count, total, errors or [])
        except Exception:
            raw_judge = None
    else:
        raw_judge = upload_llm_judge(raw_query, interpretation, matched_count, total, errors)
    if raw_judge:
        try:
            provider = str(raw_judge.pop("_judge_provider", "llm"))
            eval_ = UploadEval(
                relevance_score=float(raw_judge.get("relevance_score", 0.0)),
                coverage=coverage,
                issues=list(raw_judge.get("issues", []) or []),
                passed=bool(raw_judge.get("passed", False)),
                source="llm",
                judge_provider=provider,
            )
            if eval_.relevance_score < EVAL_PASS_THRESHOLD:
                eval_.passed = False
            return eval_, "llm"
        except Exception:
            pass
    return heuristic_upload_eval(matched_count, total, source, errors), "heuristic"
