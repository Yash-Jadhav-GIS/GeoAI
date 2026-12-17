"""Semantic / query-shape cache (MongoDB pipeline Step 4).

Key = normalized prompt + session + the schema hashes of the available
layers. A hit skips the LLM entirely: the cached *Pydantic plan* is
recompiled (fresh bound parameters, validated again) and executed. The
structure-only ``shape_key`` is stored for observability — it deliberately
excludes literal filter values so similar prompts can be measured, without
ever substituting values into SQL strings.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional

from geoagent.services.spatial_common import check_session_id
from geoagent.services.spatial_store import SPATIAL_DIR

META_DB = SPATIAL_DIR / "spatial_meta.sqlite3"


def meta_conn() -> sqlite3.Connection:
    META_DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(META_DB)
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS spatial_query_cache (
            cache_key  TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            shape_key  TEXT NOT NULL,
            plan_json  TEXT NOT NULL,
            sql        TEXT NOT NULL,
            created_at REAL NOT NULL
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS spatial_repair_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at  REAL NOT NULL,
            session_id  TEXT,
            error       TEXT,
            original    TEXT,
            repaired    TEXT,
            succeeded   INTEGER NOT NULL
        )
        """
    )
    return con


def normalize_prompt(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower()).strip("?!.,;: ")


def prompt_key(nl_query: str, session_id: str, layers: List[Dict[str, Any]]) -> str:
    check_session_id(session_id)
    payload = {
        "q": normalize_prompt(nl_query),
        "session": session_id,
        "layers": sorted((l["table"], l.get("schema_hash", "")) for l in layers),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def lookup(cache_key: str) -> Optional[Dict[str, Any]]:
    try:
        ttl = float(os.getenv("SPATIAL_CACHE_TTL_SECONDS", "86400"))
    except ValueError:
        ttl = 86400.0
    with meta_conn() as con:
        row = con.execute(
            "SELECT shape_key, plan_json, sql, created_at FROM spatial_query_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if not row:
            return None
        if time.time() - float(row[3]) > ttl:
            con.execute("DELETE FROM spatial_query_cache WHERE cache_key = ?", (cache_key,))
            return None
    return {"shape_key": row[0], "plan": json.loads(row[1]), "sql": row[2]}


def store(cache_key: str, session_id: str, shape_key: str, plan: Dict[str, Any], sql: str) -> None:
    with meta_conn() as con:
        con.execute(
            """
            INSERT OR REPLACE INTO spatial_query_cache
                (cache_key, session_id, shape_key, plan_json, sql, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (cache_key, session_id, shape_key, json.dumps(plan, default=str), sql, time.time()),
        )


def clear(session_id: Optional[str] = None) -> int:
    with meta_conn() as con:
        if session_id:
            cur = con.execute("DELETE FROM spatial_query_cache WHERE session_id = ?", (session_id,))
        else:
            cur = con.execute("DELETE FROM spatial_query_cache")
        return cur.rowcount
