"""Shared helpers for GIS infra scripts (connection + identifier safety).

DATABASE_URL is read from the environment (optionally via a local .env for
dev convenience) and NEVER hardcoded. All SQL identifiers go through
psycopg.sql.Identifier — no string interpolation of table/column names.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def fail(message: str, code: int = 2) -> "NoReturn":
    from typing import NoReturn  # local import keeps module import-light

    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def require_table_name(name: str) -> str:
    """Validate a table name before it touches SQL or ogr2ogr. Exits if bad."""
    if not name or not TABLE_RE.match(name):
        fail(
            f"Invalid table name {name!r}: use letters, digits, underscores; "
            "must start with a letter or underscore."
        )
    return name


def database_url() -> str:
    """Read DATABASE_URL from env (loads repo-root .env in dev). Fail loudly."""
    try:
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    except ImportError:
        pass
    url = os.getenv("DATABASE_URL")
    if not url:
        fail(
            "DATABASE_URL is not set. Export it (or add it to .env, which is "
            "git-ignored) — e.g. $env:DATABASE_URL='postgresql://...' — and retry."
        )
    return url


def connect():
    """psycopg3 connection with autocommit (scripts run DDL)."""
    import psycopg

    return psycopg.connect(database_url(), autocommit=True)


def pg_ogr_parts(url: str) -> tuple[dict, str | None]:
    """Split DATABASE_URL into ogr2ogr PG: parts + password (kept separate).

    Returns ({host, port, dbname, user, sslmode}, password|None). The password
    is NEVER placed on the ogr2ogr command line — the caller must pass it via
    the PGPASSWORD child-process env var instead.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("postgres", "postgresql"):
        fail(f"DATABASE_URL scheme must be postgres/postgresql, got {parsed.scheme!r}.")
    query = dict(parse_qsl(parsed.query))
    host = parsed.hostname or "localhost"
    default_ssl = "prefer" if host in ("localhost", "127.0.0.1", "::1") else "require"
    parts = {
        "host": host,
        "port": str(parsed.port or 5432),
        "dbname": (parsed.path or "/postgres").lstrip("/") or "postgres",
        "user": parsed.username or "postgres",
        "sslmode": query.get("sslmode", default_ssl),
    }
    return parts, parsed.password


def pg_conn_string(parts: dict) -> str:
    """Build the ogr2ogr 'PG:...' string WITHOUT any secret material."""
    return (
        "PG:host={host} port={port} dbname={dbname} user={user} "
        "sslmode={sslmode} schemas={schema}".format(schema="gis", **parts)
    )
