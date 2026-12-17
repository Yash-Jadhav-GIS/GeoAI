"""GeoAgent - PostGIS NL->SQL pipeline, Phase 3: grounded SQL generation.

NEW module (per project decision): the Overpass Interpreter is untouched.
This generates SELECT-only SQL for a PostGIS table from Phase 1 context +
Phase 2 few-shot examples. Output is a SQL string (validated downstream in
Phase 4) — the "unchanged output format" constraint is satisfied by not
altering any existing agent's contract.

A/B flag: PG_FEW_SHOT env (default on) or the use_fewshot parameter.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, List, Optional

Translator = Callable[[str], Optional[str]]
"""LLM hook: rendered prompt -> raw SQL string, or None on failure."""


def fewshot_enabled(use_fewshot: Optional[bool] = None) -> bool:
    """A/B flag: explicit param wins, else PG_FEW_SHOT env (default on)."""
    if use_fewshot is not None:
        return use_fewshot
    return os.getenv("PG_FEW_SHOT", "1").strip().lower() not in ("0", "false", "no", "off")


def default_translator(prompt: str) -> Optional[str]:
    """Real LLM call via the central chain (Groq keys, then Gemini)."""
    try:
        from geoagent.core.llm_chain import complete as llm_complete

        result = llm_complete([{"role": "user", "content": prompt}],
                              temperature=0.2, max_tokens=600)
        text = (result.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.lower().startswith("sql"):
                text = text[3:].strip()
        return text.rstrip(";").strip() or None
    except Exception:
        return None


def build_generation_prompt(nl_query: str, table: str,
                            use_fewshot: Optional[bool] = None) -> Dict[str, Any]:
    """Render the grounded prompt. Returns {prompt, context, examples}."""
    from geoagent.prompts import render_prompt
    from geoagent.services.pg_context import format_context_block, build_query_context
    from geoagent.services.pg_examples import retrieve_similar

    context = build_query_context(table)
    examples: List[Dict[str, Any]] = []
    if fewshot_enabled(use_fewshot):
        examples = retrieve_similar(nl_query, n=3, table=table)
        if len(examples) < 3:
            seen = {e.get("id") for e in examples}
            for extra in retrieve_similar(nl_query, n=3):
                if extra.get("id") not in seen:
                    examples.append(extra)
                if len(examples) >= 3:
                    break
    prompt = render_prompt(
        "pg_nl_sql",
        context_block=format_context_block(context),
        examples=[{"nl_query": e["nl_query"], "sql": e["sql"]} for e in examples],
        table=table,
        query=nl_query,
    )
    return {"prompt": prompt, "context": context, "examples": examples}


def generate_sql(nl_query: str, table: str,
                 use_fewshot: Optional[bool] = None,
                 translator: Optional[Translator] = None) -> Dict[str, Any]:
    """Generate SQL for a question over a table. Never raises.

    Returns {sql|None, source, prompt_chars, examples_used, elapsed_ms}.
    source is 'llm' or 'unavailable' (caller falls back / clarifies).
    """
    from geoagent.services.pg_context import check_table_name

    started = time.perf_counter()
    try:
        check_table_name(table)
        built = build_generation_prompt(nl_query, table, use_fewshot)
        translate = translator or default_translator
        sql = translate(built["prompt"])
        if not sql:
            raise ValueError("empty translation")
        return {"sql": sql, "source": "llm",
                "prompt_chars": len(built["prompt"]),
                "examples_used": len(built["examples"]),
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
    except Exception as exc:
        return {"sql": None, "source": "unavailable", "error": str(exc)[:200],
                "prompt_chars": 0, "examples_used": 0,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
