"""GeoAgent - PostGIS NL->SQL pipeline, Phase 5: bounded self-repair loop.

On execution failure, the failing SQL + error + original context go back
to the LLM for correction. Hard-stop at max_attempts (default 2), then
status "clarify" routes to the existing clarification flow — never loops.
Every attempt is logged to gis.query_repair_log (diagnostic, not user
facing). Nothing here raises for bad SQL: outcomes are status strings.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

Translator = Callable[[str], Optional[str]]
Executor = Callable[[str], List[Dict[str, Any]]]

LOG_DDL = """
CREATE SCHEMA IF NOT EXISTS gis;
CREATE TABLE IF NOT EXISTS gis.query_repair_log (
  id            SERIAL PRIMARY KEY,
  nl_query      TEXT,
  table_name    TEXT,
  attempt       INT,
  original_sql  TEXT,
  error         TEXT,
  repaired_sql  TEXT,
  succeeded     BOOLEAN,
  created_at    TIMESTAMPTZ DEFAULT now()
);
"""


def log_attempt(nl_query: str, table: str, attempt: int, original_sql: str,
                error: str, repaired_sql: Optional[str], succeeded: bool) -> None:
    """Persist one repair attempt. Never raises (diagnostics can't break answers)."""
    try:
        from geoagent.services.pg_context import pg_connect

        with pg_connect() as conn:
            conn.execute(LOG_DDL)
            conn.execute(
                """INSERT INTO gis.query_repair_log
                   (nl_query, table_name, attempt, original_sql, error,
                    repaired_sql, succeeded)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (nl_query, table, int(attempt), original_sql, error,
                 repaired_sql, bool(succeeded)))
    except Exception:
        pass


def default_executor(sql: str) -> List[Dict[str, Any]]:
    """Run SELECT SQL, return rows as dicts. Raises on any DB error."""
    from geoagent.services.pg_context import pg_connect

    with pg_connect() as conn:
        cur = conn.execute(sql)
        names = [d[0] for d in (cur.description or [])]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def default_translator(prompt: str) -> Optional[str]:
    """One correction attempt via the central chain. None on any failure."""
    try:
        from geoagent.core.llm_chain import complete as llm_complete

        result = llm_complete([{"role": "user", "content": prompt}],
                              temperature=0, max_tokens=600)
        text = (result.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.lower().startswith("sql"):
                text = text[3:].strip()
        return text.rstrip(";").strip() or None
    except Exception:
        return None


def repair_query(sql: str, error_message: str, intent: Dict[str, Any],
                 context: Dict[str, Any], attempt: int = 1,
                 max_attempts: int = 2,
                 translator: Optional[Translator] = None,
                 executor: Optional[Executor] = None) -> Dict[str, Any]:
    """Try to fix failed SQL. Returns {status, sql|None, attempts}.

    status: "repaired" (sql executed OK), "clarify" (budget spent or no
    translator output — route to clarification), "failed" is never returned;
    even unexpected internal errors end as "clarify" with the reason logged.
    """
    from geoagent.prompts import render_prompt
    from geoagent.services.pg_context import format_context_block

    translate = translator or default_translator
    run = executor or default_executor
    table = (context or {}).get("table", "")
    nl_query = (intent or {}).get("nl_query", "") or (intent or {}).get("raw_query", "")
    intent_json = json.dumps(intent or {}, default=str)[:1500]
    context_block = format_context_block(context) if context.get("columns") else ""

    current_sql, current_error = sql, error_message
    for attempt_no in range(max(1, int(attempt)), int(max_attempts) + 1):
        try:
            prompt = render_prompt(
                "pg_repair", context_block=context_block,
                intent_json=intent_json, sql=current_sql, error=current_error)
            repaired = translate(prompt)
        except Exception:
            repaired = None
        if not repaired:
            log_attempt(nl_query, table, attempt_no, current_sql,
                        current_error, None, False)
            break
        try:
            rows = run(repaired)
            log_attempt(nl_query, table, attempt_no, current_sql,
                        current_error, repaired, True)
            return {"status": "repaired", "sql": repaired, "rows": rows,
                    "attempts": attempt_no}
        except Exception as exc:
            current_error = str(exc)[:500]
            log_attempt(nl_query, table, attempt_no, current_sql,
                        current_error, repaired, False)
            current_sql = repaired
    return {"status": "clarify", "sql": None, "attempts": int(max_attempts)}
