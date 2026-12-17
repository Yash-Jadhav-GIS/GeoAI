"""Step 4 guardrails: AST validation + EXPLAIN gate for DuckDB Spatial.

Replaces the doc's naive "reject any query containing DROP/DELETE" string
check with a real SQL parse: only a single SELECT may survive, every table
and column must exist in the extracted layer context, and a LIMIT is
mandatory. EXPLAIN is then used as a planner-only check (never executes the
query); RTREE usage is reported as a warning rather than assumed.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

DEFAULT_LIMIT = 500
GEOMETRY_COLUMNS = {"geom", "geom_3857"}


def cost_warning_threshold() -> float:
    try:
        return float(os.getenv("SPATIAL_COST_THRESHOLD", "10000"))
    except ValueError:
        return 10000.0


def _table_key(name: str) -> str:
    return (name or "").split(".")[-1].lower()


def validate_sql(sql: str, layer_schemas: Dict[str, List[str]]) -> Tuple[bool, List[str], str]:
    """Return (ok, reasons, final_sql). Never raises for bad SQL."""
    import sqlglot
    from sqlglot import exp

    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        return False, ["empty SQL"], sql
    try:
        statements = sqlglot.parse(text, read="duckdb")
    except Exception as exc:
        return False, [f"unparseable SQL: {exc}"], sql
    if len(statements) != 1 or statements[0] is None:
        return False, ["only a single statement is allowed"], sql
    parsed = statements[0]
    if not isinstance(parsed, exp.Select):
        return False, [f"only SELECT is allowed, got {type(parsed).__name__}"], sql

    known_tables = {_table_key(t) for t in layer_schemas}
    for table in parsed.find_all(exp.Table):
        if _table_key(table.name) not in known_tables:
            return False, [f"unknown layer {table.name!r}"], sql

    allowed = set(GEOMETRY_COLUMNS)
    for cols in layer_schemas.values():
        allowed |= {c.lower() for c in cols}
    for column in parsed.find_all(exp.Column):
        if column.name == "*":
            continue
        if column.name.lower() not in allowed:
            return False, [f"unknown column {column.name!r}"], sql

    final = text
    notes: List[str] = []
    if parsed.args.get("limit") is None:
        final = f"{text} LIMIT {DEFAULT_LIMIT}"
        notes.append(f"LIMIT {DEFAULT_LIMIT} injected")
        try:
            check = sqlglot.parse_one(final, read="duckdb")
            if not isinstance(check, exp.Select):
                return False, ["LIMIT injection produced invalid SQL"], sql
        except Exception as exc:
            return False, [f"LIMIT injection failed: {exc}"], sql
    return True, notes, final


def inline_params(sql: str, params: Tuple[Any, ...]) -> str:
    """Render bound placeholders as literals for EXPLAIN ONLY — never executed.

    DuckDB's EXPLAIN does not accept unbound ``?`` parameters. Values come
    from a validated Pydantic plan (not raw SQL), and are still escaped here.
    """
    parts = sql.split("?")
    if len(parts) - 1 != len(params):
        raise ValueError(f"{len(params)} params for {len(parts) - 1} placeholders")

    def literal(value: Any) -> str:
        if value is None:
            return "NULL"
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if isinstance(value, (int, float)):
            return str(value)
        return "'" + str(value).replace("'", "''") + "'"

    out = [parts[0]]
    for part, value in zip(parts[1:], params):
        out.append(literal(value) + part)
    return "".join(out)


def explain_gate(con: Any, sql: str, params: Tuple[Any, ...] = ()) -> Dict[str, Any]:
    """Planner-only EXPLAIN. No execution, no numeric cost in DuckDB output."""
    try:
        explain_sql = "EXPLAIN " + inline_params(sql, tuple(params))
        plan = "\n".join(str(r[0]) for r in con.execute(explain_sql).fetchall())
    except Exception as exc:
        return {"ok": False, "uses_rtree": False, "plan": "", "reasons": [f"EXPLAIN failed: {exc}"]}
    upper = plan.upper()
    uses_rtree = "RTREE" in upper
    reasons: List[str] = []
    if not uses_rtree:
        reasons.append(
            "EXPLAIN does not show an RTREE index scan; the predicate may not be index-accelerated"
        )
    return {"ok": True, "uses_rtree": uses_rtree, "plan": plan, "reasons": reasons}


def validate_and_gate(
    con: Any,
    sql: str,
    layer_schemas: Dict[str, List[str]],
    params: Tuple[Any, ...] = (),
) -> Dict[str, Any]:
    ok, reasons, final = validate_sql(sql, layer_schemas)
    if not ok:
        return {"ok": False, "sql": sql, "reasons": reasons, "uses_rtree": False}
    gate = explain_gate(con, final, params)
    return {
        "ok": bool(gate["ok"]),
        "sql": final,
        "reasons": reasons + gate["reasons"],
        "uses_rtree": gate["uses_rtree"],
        "plan": gate.get("plan", ""),
    }
