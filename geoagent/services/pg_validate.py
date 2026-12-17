"""GeoAgent - PostGIS NL->SQL pipeline, Phase 4: pre-execution validation.

`validate_sql` parses with sqlglot (postgres dialect) and enforces:
single SELECT only (no DDL/DML/multi-statement), every referenced column
exists in the resolved schema, every table is known, and a LIMIT is
present (injected at 500 when missing). `explain_gate` then runs EXPLAIN
(planner only — never executes) and flags estimated cost over threshold.
Neither function raises for bad SQL: results are (ok, reasons) tuples.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_LIMIT = 500


def cost_threshold() -> float:
    """Configurable EXPLAIN cost gate (env PG_COST_THRESHOLD)."""
    try:
        return float(os.getenv("PG_COST_THRESHOLD", "10000"))
    except ValueError:
        return 10000.0


def table_schemas(*tables: str) -> Dict[str, Dict[str, List[str]]]:
    """{table: {"columns": [...]}} from the column registry (excl. technical)."""
    from geoagent.services.pg_context import (
        EXCLUDED_TECHNICAL_FIELDS,
        build_query_context,
    )

    out = {}
    for table in tables:
        ctx = build_query_context(table)
        out[table] = {
            "columns": [c["raw"] for c in ctx["columns"]
                        if c["raw"].lower() not in EXCLUDED_TECHNICAL_FIELDS]
        }
    return out


def _table_key(name: str) -> str:
    return (name or "").split(".")[-1].lower()


def validate_sql(sql: str, table_schemas: Dict[str, Dict[str, List[str]]]
                 ) -> Tuple[bool, List[str], str]:
    """Validate SQL. Returns (ok, reasons, final_sql).

    final_sql is the input plus an injected LIMIT when valid-but-unlimited.
    Reasons explain every rejection or adjustment in plain language.
    """
    import sqlglot
    from sqlglot import exp

    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        return False, ["empty SQL"], sql
    try:
        statements = sqlglot.parse(text, read="postgres")
    except Exception as exc:
        return False, [f"unparseable SQL: {exc}"], sql
    if len(statements) != 1 or statements[0] is None:
        return False, ["only a single statement is allowed"], sql
    parsed = statements[0]
    if not isinstance(parsed, exp.Select):
        return False, [f"only SELECT is allowed, got {type(parsed).__name__}"], sql

    known_tables = {_table_key(t) for t in table_schemas}
    for table in parsed.find_all(exp.Table):
        if _table_key(table.name) not in known_tables:
            return False, [f"unknown table {table.name!r}"], sql

    for column in parsed.find_all(exp.Column):
        if column.name == "*":
            continue
        allowed: set = set()
        scope = column.table.lower() if column.table else ""
        if scope:
            schema = table_schemas.get(scope) or table_schemas.get(
                next((t for t in table_schemas if t.lower() == scope), ""), {})
            allowed = {c.lower() for c in (schema or {}).get("columns", [])}
        else:
            for schema in table_schemas.values():
                allowed |= {c.lower() for c in schema.get("columns", [])}
        if column.name.lower() not in allowed:
            return False, [f"unknown column {column.name!r}"], sql

    final = text
    notes: List[str] = []
    if parsed.args.get("limit") is None:
        final = f"{text} LIMIT {DEFAULT_LIMIT}"
        notes.append(f"LIMIT {DEFAULT_LIMIT} injected")
        try:
            check = sqlglot.parse_one(final, read="postgres")
            if not isinstance(check, exp.Select):
                return False, ["LIMIT injection produced invalid SQL"], sql
        except Exception as exc:
            return False, [f"LIMIT injection failed: {exc}"], sql
    return True, notes, final


def explain_cost(sql: str) -> Optional[float]:
    """Planner estimated total cost via EXPLAIN (never executes). None on failure."""
    import json as _json

    from geoagent.services.pg_context import pg_connect

    try:
        with pg_connect() as conn:
            row = conn.execute("EXPLAIN (FORMAT JSON) " + sql).fetchone()
        plan = (_json.loads(row[0]) if isinstance(row[0], str) else row[0])[0]["Plan"]
        return float(plan["Total Cost"])
    except Exception:
        return None


def validate_and_gate(sql: str, schemas: Dict[str, Dict[str, List[str]]],
                      threshold: Optional[float] = None) -> Dict[str, Any]:
    """Validate, inject LIMIT, then EXPLAIN-gate. Never raises.

    Returns {ok, reasons, sql, cost, cost_warning}. cost_warning is True
    only when cost exceeds threshold — execution still proceeds (spec).
    """
    ok, reasons, final = validate_sql(sql, schemas)
    if not ok:
        return {"ok": False, "reasons": reasons, "sql": sql,
                "cost": None, "cost_warning": False}
    cost = explain_cost(final)
    limit = threshold if threshold is not None else cost_threshold()
    warning = cost is not None and cost > limit
    notes = list(reasons)
    if cost is None:
        notes.append("EXPLAIN unavailable; proceeding without cost check")
    elif warning:
        notes.append(f"estimated cost {cost:.1f} exceeds threshold {limit:g}")
    return {"ok": True, "reasons": notes, "sql": final,
            "cost": cost, "cost_warning": warning}
