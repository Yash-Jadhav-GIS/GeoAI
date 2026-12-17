"""GeoAgent - PostGIS NL->SQL pipeline, Phase 7: assembled runner.

One entry point chaining Phases 1-6 in order:
  signature -> cache lookup -> (validate -> execute)
  -> miss: generate -> validate -> execute -> repair-if-needed
  -> store template on success, clarify otherwise.
Answers are {status, sql, rows, ...}; "clarify" means ask the user.
Never raises for query-level failures (only programmer errors like bad
table names propagate as PgInfraError).
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional

_RANK_LIKE = re.compile(
    r"\b(top|bottom|highest|lowest|largest|smallest|first|last)\b|"
    r"(>=|<=|>|<|=|==|more than|less than|over|under|where)\b")


def _inline_params(sql: str, params: List[Any]) -> str:
    """Render %s placeholders as literals for VALIDATION ONLY.

    Execution always uses bound parameters; this string never runs.
    """

    def _lit(value: Any) -> str:
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if isinstance(value, (int, float)):
            return str(value)
        return "'" + str(value).replace("'", "''") + "'"

    parts = sql.split("%s")
    out = [parts[0]]
    for part, value in zip(parts[1:], list(params) + [""] * len(parts)):
        out.append(_lit(value) + part)
    return "".join(out)


def _execute(sql: str, params: Optional[List[Any]] = None) -> List[Dict[str, Any]]:
    from geoagent.services.pg_context import pg_connect

    with pg_connect() as conn:
        cur = conn.execute(sql, tuple(params or ()))
        names = [d[0] for d in (cur.description or [])]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def _clarify(reason: str, elapsed_ms: float, **extra: Any) -> Dict[str, Any]:
    out = {"status": "clarify", "question": reason, "sql": None, "rows": [],
           "cache_hit": False, "repaired": False, "cost_warning": False,
           "elapsed_ms": elapsed_ms}
    out.update(extra)
    return out


def run_pg_query(nl_query: str, table: str,
                 use_fewshot: Optional[bool] = None,
                 translator: Optional[Callable[[str], Optional[str]]] = None,
                 repair_translator: Optional[Callable[[str], Optional[str]]] = None,
                 cost_threshold: Optional[float] = None,
                 db_path=None) -> Dict[str, Any]:
    """Run one NL question end-to-end over a PostGIS table. Never raises
    for query failures (returns status "clarify" instead)."""
    from geoagent.services import pg_cache, pg_generate, pg_validate
    from geoagent.services.pg_context import PgInfraError
    from geoagent.services.pg_validate import table_schemas
    from geoagent.services.pg_repair import repair_query

    started = time.perf_counter()
    elapsed = lambda: round((time.perf_counter() - started) * 1000, 1)

    try:
        sig = pg_cache.signature(nl_query, table)
        # Ungrounded shapes skip the cache entirely (never persist as
        # "correct") but still run generate -> validate -> repair.
        sig_key = sig["key"] if sig else None
        try:
            schemas = table_schemas(table)
        except PgInfraError as exc:
            return _clarify(str(exc), elapsed(), signature=sig_key)

        cached = pg_cache.lookup(nl_query, table, db_path)
        if cached:
            gate = pg_validate.validate_and_gate(
                _inline_params(cached["sql"], cached["params"]),
                schemas, cost_threshold)
            if gate["ok"]:
                try:
                    rows = _execute(cached["sql"], cached["params"])
                    pg_cache.store_template(nl_query, table,
                                            gate["sql"], db_path)
                    return {"status": "answered", "sql": gate["sql"], "rows": rows,
                            "cache_hit": True, "repaired": False,
                            "cost_warning": gate["cost_warning"],
                            "elapsed_ms": elapsed(), "signature": sig_key}
                except Exception:
                    pass  # cached SQL went stale: fall through to generate

        gen = pg_generate.generate_sql(nl_query, table, use_fewshot, translator)
        if not gen["sql"]:
            return _clarify("Translation unavailable (offline?) — please rephrase.",
                            elapsed(), signature=sig_key)
        gate = pg_validate.validate_and_gate(gen["sql"], schemas, cost_threshold)
        if not gate["ok"]:
            return _finish_with_repair(
                nl_query, table, gen["sql"], "; ".join(gate["reasons"]),
                {"nl_query": nl_query}, sig_key, elapsed, db_path, repair_translator)
        try:
            rows = _execute(gate["sql"])
        except Exception as exc:
            return _finish_with_repair(
                nl_query, table, gate["sql"], str(exc)[:300],
                {"nl_query": nl_query}, sig_key, elapsed, db_path, repair_translator)
        if not rows and _RANK_LIKE.search(nl_query or ""):
            return _finish_with_repair(
                nl_query, table, gate["sql"],
                "query ran but returned 0 rows while matches were expected",
                {"nl_query": nl_query}, sig_key, elapsed, db_path, repair_translator)
        pg_cache.store_template(nl_query, table, gate["sql"], db_path)
        return {"status": "answered", "sql": gate["sql"], "rows": rows,
                "cache_hit": False, "repaired": False,
                "cost_warning": gate["cost_warning"],
                "elapsed_ms": elapsed(), "signature": sig_key}
    except PgInfraError as exc:
        return _clarify(str(exc), elapsed(), signature=None)
    except Exception as exc:
        return _clarify(f"Pipeline failed: {exc}", elapsed(), signature=None)


def _finish_with_repair(nl_query: str, table: str, sql: str, error: str,
                        intent: Dict[str, Any], sig_key: Optional[str],
                        elapsed, db_path, repair_translator=None) -> Dict[str, Any]:
    """Repair-or-clarify tail shared by validate/execute/empty failures."""
    from geoagent.services import pg_cache
    from geoagent.services.pg_context import build_query_context
    from geoagent.services.pg_repair import repair_query
    from geoagent.services.pg_validate import table_schemas, validate_and_gate

    try:
        ctx = build_query_context(table)
    except Exception:
        ctx = {"table": table}
    out = repair_query(sql, error, intent, ctx, translator=repair_translator)
    if out["status"] != "repaired":
        return _clarify(
            "I couldn't build a working query for that — please rephrase "
            f"(e.g. check /schema {table} for available columns).",
            elapsed(), signature=sig_key)
    try:
        gate = validate_and_gate(out["sql"], table_schemas(table))
        if not gate["ok"]:
            return _clarify("Repaired query failed validation — please rephrase.",
                            elapsed(), signature=sig_key)
        rows = _execute(gate["sql"])
    except Exception as exc:
        return _clarify(f"Repaired query still fails ({exc}) — please rephrase.",
                        elapsed(), signature=sig_key)
    pg_cache.store_template(nl_query, table, gate["sql"], db_path)
    return {"status": "answered", "sql": gate["sql"], "rows": rows,
            "cache_hit": False, "repaired": True,
            "cost_warning": gate["cost_warning"],
            "elapsed_ms": elapsed(), "signature": sig_key}

