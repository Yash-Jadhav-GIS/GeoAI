"""GeoAgent - PostGIS NL->SQL pipeline, Phase 1: schema + index context.

`build_query_context(table)` assembles everything an LLM needs to write
grounded SQL for one table — canonical fields (column_registry), sample
rows, index inventory (GIST/GIN/btree distinguished), geometry type, and
an approximate row count — BEFORE the model ever sees a user query.

Also hosts the pipeline's shared PostGIS helpers (`pg_connect`,
`check_table_name`) used by later phases. DB errors propagate (callers
decide friendliness); only programmer errors (bad table names) fail fast.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from geoagent.core.canonical_fields import EXCLUDED_TECHNICAL_FIELDS

TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
SCHEMA = "gis"


class PgInfraError(Exception):
    """PostGIS unavailable / misconfigured (callers surface the message)."""


def check_table_name(table: str) -> str:
    """Validate a table name before it touches SQL. Raises PgInfraError."""
    if not table or not TABLE_RE.match(table):
        raise PgInfraError(
            f"Invalid table name {table!r}: letters, digits, underscores; "
            "must start with a letter or underscore.")
    return table


def _database_url() -> Optional[str]:
    if os.getenv("DATABASE_URL"):
        return os.getenv("DATABASE_URL")
    try:
        from geoagent.core import config

        dotenv_path = config.DOTENV_PATH
        if dotenv_path.is_file():
            for line in dotenv_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("DATABASE_URL="):
                    return line.split("=", 1)[1].strip().strip("\"'")
    except Exception:
        pass
    return None


def pg_connect():
    """psycopg connection (autocommit) from DATABASE_URL. Raises PgInfraError."""
    url = _database_url()
    if not url:
        raise PgInfraError(
            "DATABASE_URL is not set — Phase 1 needs PostGIS. "
            "See docs/infra_README.md.")
    import psycopg

    return psycopg.connect(url, autocommit=True)


def _registry_columns(table: str) -> List[Dict[str, Any]]:
    """Canonical columns for a table (excluded-technical omitted)."""
    from psycopg import sql as _sql

    with pg_connect() as conn:
        rows = conn.execute(
            _sql.SQL(
                """SELECT raw_column, canonical_field, unit, confidence,
                          resolution_method
                   FROM gis.column_registry WHERE table_name = %s
                   ORDER BY raw_column"""),
            (table,),
        ).fetchall()
    return [
        {"raw": r[0], "canonical": r[1], "unit": r[2],
         "confidence": r[3], "method": r[4]}
        for r in rows
        if (r[0] or "").lower() not in EXCLUDED_TECHNICAL_FIELDS
    ]


def _sample_rows(table: str, columns: List[str], n: int = 3) -> List[Dict[str, Any]]:
    """Up to n sample rows over non-geometry, non-excluded columns."""
    from psycopg import sql as _sql

    cols = [c for c in columns if c != "geom"
            and c.lower() not in EXCLUDED_TECHNICAL_FIELDS]
    if not cols:
        return []
    with pg_connect() as conn:
        cur = conn.execute(
            _sql.SQL("SELECT {} FROM gis.{} LIMIT {}").format(
                _sql.SQL(", ").join(_sql.Identifier(c) for c in cols),
                _sql.Identifier(table), _sql.SQL(str(n))))
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def _indexes(table: str) -> List[Dict[str, Any]]:
    """Index inventory: name + columns + type (GIST/GIN/btree/...)."""
    import re as _re

    with pg_connect() as conn:
        rows = conn.execute(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE schemaname = 'gis' AND tablename = %s",
            (table,),
        ).fetchall()
    out = []
    for name, indexdef in rows:
        definition = indexdef or ""
        kind_match = _re.search(r"USING\s+(\w+)", definition, re.IGNORECASE)
        cols_match = _re.search(r"\(([^)]+)\)", definition)
        out.append({
            "name": name,
            "type": (kind_match.group(1).upper() if kind_match else "UNKNOWN"),
            "columns": cols_match.group(1) if cols_match else "",
        })
    return out


def _geometry_type(table: str) -> Optional[str]:
    try:
        with pg_connect() as conn:
            row = conn.execute(
                "SELECT ST_GeometryType(geom) FROM gis.{} "
                "WHERE geom IS NOT NULL LIMIT 1".format(
                    _quote_ident(table))).fetchone()
        return row[0].replace("ST_", "") if row else None
    except Exception:
        return None


def _quote_ident(name: str) -> str:
    check_table_name(name)
    return '"' + name.replace('"', '""') + '"'


def _approx_count(table: str) -> Optional[int]:
    """Planner estimate (reltuples) — no full COUNT(*), per spec."""
    try:
        with pg_connect() as conn:
            row = conn.execute(
                "SELECT reltuples::bigint FROM pg_class "
                "WHERE relname = %s AND relnamespace = 'gis'::regnamespace",
                (table,)).fetchone()
        return int(row[0]) if row else None
    except Exception:
        return None


def build_query_context(table: str) -> Dict[str, Any]:
    """Assemble grounding context for one table. See module docstring."""
    check_table_name(table)
    columns = _registry_columns(table)
    if not columns:
        raise PgInfraError(
            f"No column registry for '{table}'. Run "
            f"`python scripts/classify_columns.py {table}` first.")
    raw_cols = [c["raw"] for c in columns]
    return {
        "table": table,
        "schema": SCHEMA,
        "columns": columns,
        "sample_rows": _sample_rows(table, raw_cols),
        "indexes": _indexes(table),
        "geometry_type": _geometry_type(table),
        "approx_rows": _approx_count(table),
    }


def format_context_block(ctx: Dict[str, Any]) -> str:
    """Compact prompt block (<~300 tokens/table): lines, not raw JSON."""
    col_bits = []
    for c in ctx.get("columns", []):
        bit = c["raw"]
        if c.get("canonical"):
            bit += f"->{c['canonical']}"
            if c.get("unit"):
                bit += f"[{c['unit']}]"
        else:
            bit += "->?"
        col_bits.append(bit)
    idx_bits = [f"{i['type']}({i['columns']})" for i in ctx.get("indexes", [])]
    sample_bits = [" | ".join(str(v) for v in row.values())
                   for row in ctx.get("sample_rows", [])]
    lines = [
        f"TABLE gis.{ctx.get('table')} (~{ctx.get('approx_rows', '?')} rows; "
        f"{ctx.get('geometry_type') or 'unknown geometry'})",
        "COLUMNS: " + ", ".join(col_bits),
        "INDEXES: " + (", ".join(idx_bits) if idx_bits else "none"),
    ]
    if sample_bits:
        lines.append("SAMPLES: " + " ; ".join(sample_bits))
    return "\n".join(lines)
