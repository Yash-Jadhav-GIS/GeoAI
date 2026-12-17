"""GeoAgent - PostGIS golden-dataset eval (deterministic + LLM judge).

Scores the NL->SQL pipeline against data/golden_datasets v2 entries:

1. static_audit(): offline, no DB/LLM. Checks each golden entry is grounded
   in the current schema (known table, parseable single-SELECT reference SQL,
   known columns, filter values present in data). Catches dataset drift.
2. score_run(): deterministic scoring of one run_pg_query() result against
   the entry's expected_behavior (answered -> status answered + rows;
   clarify/error -> status clarify, never a hallucinated answer).
3. llm_sql_judge(): strict LLM scoring via the central chain
   (Groq keys -> Gemini), pg_sql_eval_judge template. None on any failure.
4. run_golden(): orchestrates audit -> optional live execute -> optional
   judge -> aggregate report. Never raises for query-level failures.

Golden v2 fields per entry: id, category, query, expected_intent,
expected_sql_shape (%s bind slots, null for clarify/error negatives),
expected_output_type, expected_table (null for multi-table/behavioral),
expected_behavior (answered | clarify | error | file_download),
relevance_score, notes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

EVAL_PASS_THRESHOLD = 0.7

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DEFAULT = REPO_ROOT / "data" / "golden_datasets" / "sample_golden_dataset.json"

_BEHAVIORS = {"answered", "clarify", "error", "file_download"}

# Fallback when the golden file has no schema block (matches data/raw/):
# states(STNAME/POP_EST/Shape_Area, 5 rows), cities(name/pop_est, 3 rows),
# districts(STNAME/POP/Shape_Area/ZONE_CODE, 2 rows). Lowercase = live DB.
_FALLBACK_COLUMNS = {
    "states": ["stname", "pop_est", "shape_area", "geom"],
    "cities": ["name", "pop_est", "geom"],
    "districts": ["stname", "pop", "shape_area", "zone_code", "geom"],
}
_FALLBACK_VALUES = {
    "states.stname": ["maharashtra", "goa", "gujarat", "karnataka", "madhya pradesh"],
    "cities.name": ["pune", "mumbai", "nagpur"],
    "districts.stname": ["central", "west"],
}
# SELECT aliases / computed outputs that are not physical columns.
_ALIAS_OK = {
    "area_sqkm", "density", "dist", "computed_area_sqkm",
    "computed_length_km", "count", "sum", "avg",
}


def load_golden(path: Optional[str | Path] = None) -> Dict[str, Any]:
    """Load a golden file. Raises FileNotFoundError / ValueError on bad input."""
    golden_path = Path(path) if path else GOLDEN_DEFAULT
    raw = json.loads(golden_path.read_text(encoding="utf-8"))
    queries = raw.get("queries") if isinstance(raw, dict) else raw
    if not isinstance(queries, list) or not queries:
        raise ValueError(f"Golden file {golden_path} has no 'queries' list.")
    return {
        "path": str(golden_path),
        "version": raw.get("dataset_version", "?") if isinstance(raw, dict) else "?",
        "schema": (raw.get("schema") or {}) if isinstance(raw, dict) else {},
        "queries": queries,
    }


def _known_columns(schema: Dict[str, Any]) -> Dict[str, set]:
    cols = (schema or {}).get("columns") or {}
    if cols:
        return {t: {c.lower() for c in v} | {"geom"} for t, v in cols.items()}
    return {t: set(v) for t, v in _FALLBACK_COLUMNS.items()}


def _known_values(schema: Dict[str, Any]) -> Dict[str, set]:
    vals = (schema or {}).get("known_values") or {}
    if vals:
        return {k.lower(): {v.lower() for v in vs} for k, vs in vals.items()}
    return {k: set(v) for k, v in _FALLBACK_VALUES.items()}


def _sql_for_parse(sql: str) -> str:
    """Render %s bind slots as literals so sqlglot can parse (never executed)."""
    return sql.replace("%s", "'X'")


def static_audit(
    entry: Dict[str, Any],
    schema: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Offline grounding check of one golden entry. Never raises."""
    issues: List[str] = []
    checks: Dict[str, Any] = {}
    try:
        behavior = entry.get("expected_behavior", "answered")
        checks["behavior_known"] = behavior in _BEHAVIORS
        if behavior not in _BEHAVIORS:
            issues.append(f"unknown expected_behavior {behavior!r}")

        table = entry.get("expected_table")
        columns = _known_columns(schema or {})
        if behavior == "answered":
            if not table:
                # Multi-table reference query (e.g. cities x states join):
                # static SQL-shape check only, live execution skipped.
                checks["multi_table"] = True
            elif table not in columns:
                issues.append(f"unknown expected_table {table!r}")
                checks["table_known"] = False
            else:
                checks["table_known"] = True

            sql = entry.get("expected_sql_shape")
            if not sql:
                issues.append("answered entry has no expected_sql_shape")
            else:
                checks.update(_check_reference_sql(sql, table, columns))
                issues.extend(checks.pop("_issues", []))
                _check_filter_values(entry, schema, checks, issues)
        else:
            # clarify/error/file_download negatives must not bless a query.
            checks["negative"] = True
            if entry.get("expected_sql_shape"):
                issues.append(f"{behavior} entry should have null expected_sql_shape")
    except Exception as exc:
        issues.append(f"audit failed: {exc}")
    passed = not issues
    return {"passed": passed, "issues": issues, "checks": checks}


def _check_reference_sql(
    sql: str, table: Optional[str], columns: Dict[str, set]
) -> Dict[str, Any]:
    """Parse reference SQL: single SELECT, known tables/columns. Never raises."""
    out: Dict[str, Any] = {}
    problems: List[str] = []
    try:
        import sqlglot
        from sqlglot import exp
    except Exception as exc:
        return {"parse_skipped": f"sqlglot unavailable: {exc}", "_issues": []}
    try:
        parsed = sqlglot.parse_one(_sql_for_parse(sql), read="postgres")
    except Exception as exc:
        return {"parse_ok": False, "_issues": [f"unparseable expected_sql_shape: {exc}"]}
    if not isinstance(parsed, exp.Select):
        return {"parse_ok": False,
                "_issues": [f"expected_sql_shape is not a single SELECT ({type(parsed).__name__})"]}
    out["parse_ok"] = True

    known_tables = {t.lower() for t in columns}
    ref_tables = set()
    for node in parsed.find_all(exp.Table):
        ref_tables.add((node.name or "").lower())
    out["ref_tables"] = sorted(ref_tables)
    unknown_tables = {t for t in ref_tables if t and t not in known_tables}
    if unknown_tables:
        problems.append(f"unknown table(s) {sorted(unknown_tables)}")

    aliases = set()
    for node in parsed.find_all(exp.Alias):
        alias = node.args.get("alias")
        if alias is not None and getattr(alias, "name", None):
            aliases.add(alias.name.lower())
    allowed = set(_ALIAS_OK) | aliases
    for cols in columns.values():
        allowed |= {c.lower() for c in cols}
    unknown_cols = set()
    for node in parsed.find_all(exp.Column):
        if node.name == "*":
            continue
        if node.name.lower() not in allowed:
            unknown_cols.add(node.name)
    if unknown_cols:
        problems.append(f"unknown column(s) {sorted(unknown_cols)}")
    out["multi_table"] = len({t for t in ref_tables if t in known_tables}) > 1
    if table and ref_tables and table.lower() not in ref_tables and not out["multi_table"]:
        problems.append(f"expected_table {table!r} not referenced by expected_sql_shape")
    out["_issues"] = problems
    return out


def _check_filter_values(
    entry: Dict[str, Any], schema: Optional[Dict[str, Any]],
    checks: Dict[str, Any], issues: List[str],
) -> None:
    """Flag filter values absent from data (would return 0 rows live)."""
    known = _known_values(schema or {})
    if not known:
        return
    intent = entry.get("expected_intent") or {}
    value = intent.get("filter_value")
    if value is None:
        return
    values = value if isinstance(value, list) else [value]
    all_known = set()
    for vs in known.values():
        all_known |= set(vs)
    # Case-insensitive exact match against known data values.
    missing = [v for v in values if isinstance(v, str) and v.lower() not in all_known]
    if missing:
        checks["values_in_data"] = False
        issues.append(f"filter_value(s) {missing} not in known data values")
    else:
        checks["values_in_data"] = True


def score_run(entry: Dict[str, Any], result: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Deterministic score of a pipeline result vs expected_behavior. Never raises."""
    try:
        behavior = entry.get("expected_behavior", "answered")
        result = result or {}
        status = result.get("status")
        rows = result.get("rows") or []
        sql = result.get("sql")
        if behavior == "answered":
            if status != "answered":
                return {"passed": False, "relevance": 0.3,
                        "issues": [f"expected answered, got {status or 'no-result'}"],
                        "row_count": len(rows)}
            if not rows:
                return {"passed": False, "relevance": 0.4,
                        "issues": ["answered but 0 rows returned"],
                        "row_count": 0, "sql": sql}
            return {"passed": True, "relevance": 0.85,
                    "issues": [], "row_count": len(rows), "sql": sql}
        if behavior in ("clarify", "error"):
            # Pipeline surfaces ungrouded/failing queries as clarify.
            if status in ("clarify", "error"):
                return {"passed": True, "relevance": 0.9,
                        "issues": [], "row_count": len(rows)}
            return {"passed": False, "relevance": 0.2,
                    "issues": [f"expected {behavior}, system answered ({len(rows)} rows) - "
                               "hallucination risk on ungrounded query"],
                    "row_count": len(rows), "sql": sql}
        # file_download operates on session state, not the SQL runner.
        return {"passed": True, "relevance": 1.0, "issues": [],
                "row_count": 0, "skipped": "behavioral (no SQL run)"}
    except Exception as exc:
        return {"passed": False, "relevance": 0.0,
                "issues": [f"score_run failed: {exc}"], "row_count": 0}


def llm_sql_judge(
    query: str,
    expected_table: Optional[str],
    expected_sql: Optional[str],
    actual_sql: Optional[str],
    actual_status: Optional[str],
    row_count: int = 0,
    validation_notes: str = "",
) -> Optional[Dict[str, Any]]:
    """Strict LLM scoring of one run. None on any failure / no keys."""
    try:
        from geoagent.core.llm_chain import complete as llm_complete
        from geoagent.prompts import render_prompt

        prompt = render_prompt(
            "pg_sql_eval_judge",
            query=query or "",
            expected_table=expected_table or "(none - behavioral)",
            expected_sql=expected_sql or "(none - clarify/error expected)",
            actual_sql=actual_sql or "(none)",
            actual_status=actual_status or "(none)",
            row_count=int(row_count or 0),
            validation_notes=validation_notes or "-",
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


def evaluate_entry(
    entry: Dict[str, Any],
    result: Optional[Dict[str, Any]] = None,
    schema: Optional[Dict[str, Any]] = None,
    judge: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
    use_llm: bool = False,
) -> Dict[str, Any]:
    """Full score for one entry: audit + deterministic run + optional judge."""
    audit = static_audit(entry, schema)
    run = score_run(entry, result) if result is not None else None

    base_relevance = (run or {}).get("relevance", 0.5 if audit["passed"] else 0.2)
    source, provider = "heuristic", "heuristic"
    llm_out: Optional[Dict[str, Any]] = None
    if use_llm and entry.get("expected_behavior") == "answered" and result is not None:
        raw = None
        try:
            if judge is not None:
                raw = judge(
                    entry.get("query", ""), entry.get("expected_table"),
                    entry.get("expected_sql_shape"),
                    (result or {}).get("sql"), (result or {}).get("status"),
                    len((result or {}).get("rows") or []), "",
                )
            else:
                raw = llm_sql_judge(
                    entry.get("query", ""), entry.get("expected_table"),
                    entry.get("expected_sql_shape"),
                    (result or {}).get("sql"), (result or {}).get("status"),
                    len((result or {}).get("rows") or []), "",
                )
        except Exception:
            raw = None
        if isinstance(raw, dict):
            try:
                provider = str(raw.pop("_judge_provider", "llm"))
                relevance = float(raw.get("relevance_score", 0.0))
                judge_passed = bool(raw.get("passed", False))
                if relevance < EVAL_PASS_THRESHOLD:
                    judge_passed = False
                llm_out = {"relevance": relevance, "passed": judge_passed,
                           "issues": list(raw.get("issues", []) or [])}
                source = "llm"
                base_relevance = relevance
            except Exception:
                llm_out = None

    deterministic_pass = audit["passed"] and (run["passed"] if run else True)
    passed = deterministic_pass and base_relevance >= EVAL_PASS_THRESHOLD \
        if (run is not None or use_llm) else audit["passed"]
    issues = list(audit["issues"]) + ((run or {}).get("issues", []) or [])
    if llm_out:
        issues = list(dict.fromkeys(issues + llm_out["issues"]))
    return {
        "id": entry.get("id"), "category": entry.get("category"),
        "behavior": entry.get("expected_behavior"), "table": entry.get("expected_table"),
        "audit": audit, "run": run, "judge": llm_out,
        "relevance": round(float(base_relevance), 3),
        "passed": bool(passed), "source": source, "judge_provider": provider,
        "issues": issues,
    }


def _default_executor(nl_query: str, table: str) -> Dict[str, Any]:
    """Live single-table run. Multi-table/ungrounded never reach here (skipped)."""
    from geoagent.services.pg_pipeline import run_pg_query

    return run_pg_query(nl_query, table)


def run_golden(
    queries: List[Dict[str, Any]],
    schema: Optional[Dict[str, Any]] = None,
    execute: bool = False,
    use_llm: bool = False,
    executor: Optional[Callable[[str, str], Dict[str, Any]]] = None,
    judge: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
    limit: Optional[int] = None,
    categories: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run the golden set. Never raises for query-level failures."""
    picked = [q for q in queries
              if not categories or q.get("category") in categories][:limit or None]
    results = []
    for entry in picked:
        result: Optional[Dict[str, Any]] = None
        exec_error: Optional[str] = None
        if execute and entry.get("expected_behavior") == "answered" \
                and entry.get("expected_table"):
            audit_hint = static_audit(entry, schema)
            if audit_hint["checks"].get("multi_table"):
                exec_error = "multi-table reference - live single-table run skipped"
            else:
                try:
                    fn = executor or _default_executor
                    result = fn(entry["query"], entry["expected_table"])
                except Exception as exc:
                    exec_error = f"{type(exc).__name__}: {exc}"[:200]
                    result = {"status": "clarify", "sql": None, "rows": [],
                              "error": exec_error}
        scored = evaluate_entry(entry, result, schema, judge=judge, use_llm=use_llm)
        if exec_error:
            scored["issues"].append(exec_error)
        results.append(scored)

    passed = sum(1 for r in results if r["passed"])
    by_cat: Dict[str, Dict[str, int]] = {}
    for r in results:
        bucket = by_cat.setdefault(r["category"] or "?", {"total": 0, "passed": 0})
        bucket["total"] += 1
        bucket["passed"] += 1 if r["passed"] else 0
    return {
        "total": len(results),
        "passed": passed,
        "pass_rate": round(passed / len(results), 3) if results else 0.0,
        "by_category": by_cat,
        "results": results,
    }
