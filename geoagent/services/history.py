"""GeoAgent - Query history service (SQLite).

Every query + its result summary is recorded here: API route and Streamlit
paths both call record_query(). SQLite (stdlib, zero deps) keeps the $0 /
offline story intact; MongoDB Atlas stays an optional later step per
docs/5_BACKEND_SCHEMA.md.

The recorder NEVER raises: persistence must not break answering.
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from geoagent.core import config


def db_path() -> Path:
    """Database file. Overridable via GEOAGENT_DB_PATH (used by tests)."""
    import os

    override = os.getenv("GEOAGENT_DB_PATH")
    return Path(override) if override else config.DATA_DIR / "geoagent.db"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    raw_query TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'overpass',
    intent_json TEXT,
    feature_count INTEGER NOT NULL DEFAULT 0,
    summary TEXT,
    provider_used TEXT NOT NULL DEFAULT '',
    errors_json TEXT NOT NULL DEFAULT '[]',
    eval_score REAL,
    eval_json TEXT,
    result_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_queries_session ON queries (session_id, id DESC);
"""

_EVAL_COLUMNS = (("eval_score", "REAL"), ("eval_json", "TEXT"))
_RESULT_COLUMNS = (("result_json", "TEXT"),)


def _ensure_eval_columns(conn: sqlite3.Connection) -> None:
    """Idempotent migration for DBs created before eval/result support."""
    try:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(queries)").fetchall()}
    except Exception:
        return
    for name, ddl in list(_EVAL_COLUMNS) + list(_RESULT_COLUMNS):
        if name not in existing:
            try:
                conn.execute(f"ALTER TABLE queries ADD COLUMN {name} {ddl}")
            except Exception:
                pass


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.executescript(_SCHEMA)
    _ensure_eval_columns(conn)
    return conn


def _to_json(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        return json.dumps(value, default=str)
    except Exception:
        return json.dumps(str(value))


def record_query(
    *,
    session_id: str,
    raw_query: str,
    source: str = "overpass",
    intent: Any = None,
    feature_count: int = 0,
    summary: Optional[str] = None,
    provider_used: str = "",
    errors: Optional[List[str]] = None,
    eval_score: Optional[float] = None,
    eval: Any = None,
    result: Any = None,
) -> Optional[int]:
    """Persist one query + result. Returns the row id, or None on failure.

    result: compact payload for /undo + /export + /generate-pdf
    (e.g. {"table": [...], "summary": ...}). Callers should truncate large
    payloads (<=200 rows); tables are JSON-serialized losslessly otherwise.
    """
    try:
        if hasattr(intent, "model_dump"):
            intent = intent.model_dump()
        if hasattr(eval, "model_dump"):
            eval_score = float(eval.relevance_score)
            eval = eval.model_dump()
        if hasattr(result, "model_dump"):
            result = result.model_dump()
        if isinstance(result, dict):
            table = result.get("table")
            if isinstance(table, list) and len(table) > 200:
                result = {**result, "table": table[:200], "truncated": True}
        created = datetime.now(timezone.utc).isoformat()
        with _connect() as conn:
            cur = conn.execute(
                "INSERT INTO queries (session_id, raw_query, source, intent_json,"
                " feature_count, summary, provider_used, errors_json,"
                " eval_score, eval_json, result_json, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id or "default",
                    raw_query,
                    source,
                    _to_json(intent),
                    int(feature_count or 0),
                    summary,
                    provider_used or "",
                    _to_json(errors or []),
                    float(eval_score) if eval_score is not None else None,
                    _to_json(eval),
                    _to_json(result),
                    created,
                ),
            )
            return cur.lastrowid
    except Exception:
        return None


def recent_queries(session_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Newest-first query history for a session. Empty list on any failure."""
    try:
        with _connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, session_id, raw_query, source, intent_json,"
                " feature_count, summary, provider_used, errors_json,"
                " eval_score, eval_json, result_json, created_at"
                " FROM queries WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id or "default", max(1, int(limit))),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for col in ("intent_json", "errors_json", "eval_json", "result_json"):
                try:
                    d[col] = json.loads(d[col]) if d[col] else ([] if col == "errors_json" else None)
                except Exception:
                    d[col] = [] if col == "errors_json" else None
            out.append(d)
        return out
    except Exception:
        return []


def record_eval(query_id: int, eval: Any) -> bool:
    """Attach/overwrite eval scores for an existing query row. Never raises."""
    try:
        score: Optional[float] = None
        payload: Any = eval
        if hasattr(eval, "model_dump"):
            score = float(eval.relevance_score)
            payload = eval.model_dump()
        elif isinstance(eval, dict):
            score = eval.get("relevance_score")
        with _connect() as conn:
            conn.execute(
                "UPDATE queries SET eval_score = ?, eval_json = ? WHERE id = ?",
                (float(score) if score is not None else None, _to_json(payload), int(query_id)),
            )
        return True
    except Exception:
        return False


def eval_stats(session_id: Optional[str] = None) -> Dict[str, Any]:
    """Aggregate eval quality: count, avg relevance, pass rate. Never raises."""
    try:
        with _connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT eval_score FROM queries WHERE session_id = ? AND eval_score IS NOT NULL",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT eval_score FROM queries WHERE eval_score IS NOT NULL"
                ).fetchall()
        scores = [float(r[0]) for r in rows if r[0] is not None]
        if not scores:
            return {"count": 0, "avg_relevance": None, "pass_rate": None}
        passed = sum(1 for s in scores if s >= 0.7)
        return {
            "count": len(scores),
            "avg_relevance": round(sum(scores) / len(scores), 3),
            "pass_rate": round(passed / len(scores), 3),
        }
    except Exception:
        return {"count": 0, "avg_relevance": None, "pass_rate": None}
