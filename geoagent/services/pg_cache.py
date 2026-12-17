"""GeoAgent - PostGIS NL->SQL pipeline, Phase 6: query template cache.

Skips LLM generation for repeated query SHAPES. Cache key is a normalized
signature of (target_concept, filter_concept, spatial_predicate, table) —
concepts, never literal values ("Goa" vs "Maharashtra" share a key; the
values travel as bound parameters). Different attributes are DIFFERENT
signatures (population vs area never collide).

Hits substitute fresh literals via parameterized %s binding (never string
concatenation) and go straight to Phase 4 validation — no LLM call.
Unfillable slots (e.g. number-words we can't parse) degrade to a MISS so
the full pipeline runs instead. Anything unresolvable (unknown columns,
clarification cases) is NEVER cached — per spec, those must not persist
as "correct". SQLite store (stdlib, survives restarts).
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1_000, "million": 1_000_000,
    "billion": 1_000_000_000,
}
_MAGNITUDE = {"hundred": 100, "thousand": 1_000, "million": 1_000_000,
              "billion": 1_000_000_000}
_SUFFIX_MULT = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def _db_path(override: str | Path | None = None) -> Path:
    if override:
        return Path(override)
    from geoagent.core import config

    return config.DATA_DIR / "pg_template_cache.db"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS query_templates (
  signature   TEXT PRIMARY KEY,
  table_name  TEXT NOT NULL,
  template    TEXT NOT NULL,
  hits        INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL
);
"""


def _connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = _db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.executescript(_SCHEMA)
    return conn


def words_to_number(text: str) -> Optional[float]:
    """'ten million' -> 10000000. None when no number words present."""
    words = re.findall(r"[a-z]+", (text or "").lower())
    total, current, found = 0.0, 0.0, False
    for word in words:
        if word not in _NUMBER_WORDS:
            if found and word not in ("and",):
                break
            continue
        found = True
        value = _NUMBER_WORDS[word]
        if word in _MAGNITUDE:
            current = (current or 1.0) * value
            if value >= 1000:
                total += current
                current = 0.0
        else:
            current += value
    total += current
    return total if found else None


def extract_numbers(text: str) -> List[float]:
    """Digit literals (with k/m/b suffixes) + trailing number-words value."""
    out: List[float] = []
    for match in re.finditer(r"(\d+(?:\.\d+)?)\s*([kmb])\b", (text or "").lower()):
        out.append(float(match.group(1)) * _SUFFIX_MULT[match.group(2)])
    stripped = re.sub(r"\d+(?:\.\d+)?\s*[kmb]\b", " ", (text or "").lower())
    for match in re.finditer(r"\d+(?:\.\d+)?", stripped):
        out.append(float(match.group(0)))
    words_value = words_to_number(stripped)
    if words_value is not None:
        out.append(words_value)
    return out


def extract_text_value(text: str) -> Optional[str]:
    """First 'quoted' literal in the question, else None (no guessing)."""
    match = re.search(r"'([^']{1,80})'|\"([^\"]{1,80})\"", text or "")
    if match:
        return match.group(1) or match.group(2)
    return None


def _columns_for(table: str) -> Dict[str, str]:
    """lowercased raw-or-canonical name -> raw column. {} when unresolvable."""
    try:
        from geoagent.services.pg_context import build_query_context

        mapping: Dict[str, str] = {}
        for col in build_query_context(table)["columns"]:
            mapping[col["raw"].lower()] = col["raw"]
            if col.get("canonical"):
                mapping.setdefault(col["canonical"].lower(), col["raw"])
        return mapping
    except Exception:
        return {}


def _mention(text: str, mapping: Dict[str, str]) -> Optional[str]:
    """First known column mentioned in text (longest names first).

    Falls back to distinctive query words contained in a column name
    ("pop" -> pop_est), singular-tolerant ("names" -> stname), requiring a
    single unambiguous column — else None (never cache ambiguity).
    """
    lowered = (text or "").lower()
    for name in sorted(mapping, key=len, reverse=True):
        if len(name) >= 3 and name in lowered:
            return mapping[name]
    words: set = set()
    for word in re.findall(r"[a-z]+", lowered):
        if len(word) < 3:
            continue
        words.add(word)
        if word.endswith("ies") and len(word) > 3:
            words.add(word[:-3] + "y")
        if word.endswith("es") and len(word) > 3:
            words.add(word[:-2])
        if word.endswith("s") and len(word) > 2:
            words.add(word[:-1])
    for word in sorted(words, key=len, reverse=True):
        cands = {mapping[c] for c in mapping if word in c and len(c) >= 4}
        if len(cands) == 1:
            return next(iter(cands))
    return None


_RANK_RE = re.compile(r"\b(top|bottom|highest|lowest|largest|smallest|first|last)\b\s*(\d+)?")
_AGG_WORDS = ("average", "avg", "total", "sum", "how many", "count", "minimum",
              "maximum", "min ", "max ", "mean")
_SPATIAL_RADIUS_RE = re.compile(r"\bwithin\s+[\d.]+\s*(km|m|miles?|mi)\b|\bnear\b|\baround\b")


def signature(nl_query: str, table: str) -> Optional[Dict[str, str]]:
    """Normalized (target, filter, spatial, table) signature. None when the
    query can't be grounded (unknown columns) — those must never cache."""
    from geoagent.services.pg_context import check_table_name

    try:
        check_table_name(table)
    except Exception:
        return None
    mapping = _columns_for(table)
    if not mapping:
        return None
    text = (nl_query or "").lower()

    rank = _RANK_RE.search(text)
    by_match = re.search(r"\bby\s+([a-z_ ]+?)(?:\s+(asc|desc))?\s*$", text.strip())
    target: Optional[str] = None
    if by_match:
        # Explicit sort key: must resolve, else the shape is ungroundable.
        target = _mention(by_match.group(1), mapping)
        if target is None:
            return None
    elif rank:
        # Rank without a by-column: sort key unknown — never cache.
        return None
    elif any(w in text for w in _AGG_WORDS):
        target = _mention(text, mapping) or "*"
    else:
        target = _mention(text, mapping)
    if target is None:
        return None  # ungroundable target: do not cache

    filter_col: Optional[str] = None
    if re.search(r"(where|>|<|=|>=|<=|more than|less than|over|under|than)", text):
        remainder = re.sub(r"\bby\s+[a-z_ ]+?(?:\s+(asc|desc))?\s*$", "", text.strip())
        filter_col = _mention(remainder, mapping)
    spatial = "radius" if _SPATIAL_RADIUS_RE.search(text) else (
        "region" if re.search(r"\bin\s+[a-z]", text) else "none")
    return {"target": target, "filter": filter_col or "none",
            "spatial": spatial, "table": table,
            "key": f"{table}|{target}|{filter_col or 'none'}|{spatial}".lower()}


def _template_from_sql(table: str, sql: str) -> Optional[Dict[str, Any]]:
    """Reduce validated SQL to a slot template. None when too complex."""
    import sqlglot
    from sqlglot import exp

    try:
        parsed = sqlglot.parse_one(sql, read="postgres")
    except Exception:
        return None
    if not isinstance(parsed, exp.Select):
        return None
    if parsed.args.get("group") or parsed.args.get("having") or parsed.args.get("joins"):
        return None  # aggregates/joins: replay via LLM, don't template
    select_cols = []
    for col in parsed.find_all(exp.Column):
        if col.table and col.table.lower() != table.lower():
            return None
        if col.name == "*":
            return None
        select_cols.append(col.name)
    if not select_cols:
        return None
    where = parsed.args.get("where")
    where_spec = None
    if where is not None:
        cond = where.this
        if not isinstance(cond, exp.Predicate) or isinstance(cond, (exp.And, exp.Or)):
            return None
        left = cond.left if isinstance(cond, exp.Binary) else None
        right = cond.right if isinstance(cond, exp.Binary) else None
        if not isinstance(left, exp.Column) or not isinstance(right, exp.Literal):
            return None
        op_symbols = {exp.EQ: "=", exp.NEQ: "<>", exp.GT: ">", exp.LT: "<",
                      exp.GTE: ">=", exp.LTE: "<="}
        op = op_symbols.get(type(cond))
        if op is None:
            return None
        where_spec = {"column": left.name,
                      "op": op,
                      "kind": "number" if right.is_number else "text"}
    order_spec = None
    order = parsed.args.get("order")
    if order is not None:
        exprs = order.expressions
        if len(exprs) != 1 or not isinstance(exprs[0].this, exp.Column):
            return None
        order_spec = {"column": exprs[0].this.name,
                      "dir": "DESC" if exprs[0].args.get("desc") else "ASC"}
    limit = parsed.args.get("limit")
    limit_value = None
    if limit is not None:
        try:
            lit = limit.args.get("expression")
            limit_value = int(str(lit)) if lit is not None else None
        except (TypeError, ValueError, AttributeError):
            return None  # non-literal limit: don't template
        if limit_value is None:
            return None
    return {"table": table, "select": select_cols, "where": where_spec,
            "order": order_spec, "has_limit": limit is not None,
            "limit_value": limit_value}


def store_template(nl_query: str, table: str, sql: str,
                   db_path: str | Path | None = None) -> bool:
    """Store a template from successful SQL. False when untemplatable."""
    sig = signature(nl_query, table)
    if sig is None:
        return False
    template = _template_from_sql(table, sql)
    if template is None:
        return False
    import json as _json
    from datetime import datetime as _dt

    try:
        with _connect(db_path) as conn:
            conn.execute(
                "INSERT INTO query_templates (signature, table_name, template,"
                " hits, created_at) VALUES (?, ?, ?, 0, ?)"
                " ON CONFLICT (signature) DO UPDATE SET template = excluded.template",
                (sig["key"], table, _json.dumps(template),
                 _dt.now(timezone.utc).isoformat()))
        return True
    except Exception:
        return False


def lookup(nl_query: str, table: str,
           db_path: str | Path | None = None) -> Optional[Dict[str, Any]]:
    """Fill a cached template with fresh literals. None on miss/unfillable.

    Returns {sql, params} with %s placeholders — still goes through Phase 4.
    """
    import json as _json

    sig = signature(nl_query, table)
    if sig is None:
        return None
    try:
        with _connect(db_path) as conn:
            row = conn.execute(
                "SELECT template FROM query_templates WHERE signature = ?",
                (sig["key"],)).fetchone()
    except Exception:
        return None
    if not row:
        return None
    try:
        template = _json.loads(row[0])
    except Exception:
        return None

    text = nl_query or ""
    numbers = extract_numbers(text)
    top_match = re.search(r"\b(top|bottom|first|last)\b\s*(\d+)", text.lower())
    limit_value: Optional[int] = None
    pool = list(numbers)
    if top_match:
        limit_value = int(top_match.group(2))
        try:
            pool.remove(float(limit_value))
        except ValueError:
            pass
    params: List[Any] = []
    where_clause = ""
    where = template.get("where")
    if where:
        value: Any = None
        if where["kind"] == "number":
            if not pool:
                return None  # unfillable -> miss (run pipeline)
            value = pool.pop(0)
            value = int(value) if float(value).is_integer() else value
        else:
            value = extract_text_value(text)
            if value is None:
                return None  # unfillable -> miss
        where_clause = f'WHERE "{where["column"]}" {where["op"]} %s'
        params.append(value)
    select = ", ".join(f'"{c}"' for c in template["select"])
    stmt = f'SELECT {select} FROM gis."{template["table"]}"'
    if where_clause:
        stmt += f" {where_clause}"
    order = template.get("order")
    if order:
        stmt += f' ORDER BY "{order["column"]}" {order["dir"]}'
    if template.get("has_limit"):
        if limit_value is None:
            if pool:
                limit_value = int(pool.pop(0))
            elif template.get("limit_value") is not None:
                # Validate-injected bound (e.g. 500) has no query counterpart:
                # reuse the proven bound rather than missing.
                limit_value = template["limit_value"]
            else:
                return None
        stmt += " LIMIT %s"
        params.append(limit_value)
    try:
        with _connect(db_path) as conn:
            conn.execute("UPDATE query_templates SET hits = hits + 1 WHERE signature = ?",
                         (sig["key"],))
    except Exception:
        pass
    return {"sql": stmt, "params": params, "signature": sig["key"]}


def cache_stats(db_path: str | Path | None = None) -> Dict[str, Any]:
    """Row/hit counts for reporting. Never raises."""
    try:
        with _connect(db_path) as conn:
            rows = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(hits), 0) FROM query_templates").fetchone()
        return {"templates": rows[0], "hits": rows[1]}
    except Exception:
        return {"templates": 0, "hits": 0}
