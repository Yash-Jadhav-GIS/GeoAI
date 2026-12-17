"""Shared helpers for the DuckDB Spatial (MongoDB-inspired) query pipeline.

Keeps one definition of identifier validation/quoting and uses the canonical
field alias table from ``geoagent.core.canonical_fields``. No SQL is ever
built from an unvalidated identifier in this pipeline.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from geoagent.core.canonical_fields import (
    CANONICAL_UNITS,
    classify_column_name,
    is_excluded_technical,
    is_passthrough,
)

TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SAFE_COL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

class SpatialInfraError(Exception):
    """DuckDB spatial layer unavailable / misconfigured."""


def check_table_name(name: str) -> str:
    if not name or not TABLE_RE.match(name):
        raise SpatialInfraError(
            f"Invalid layer name {name!r}: letters, digits, underscores; "
            "must start with a letter or underscore (max 63 chars)."
        )
    return name


def check_session_id(session_id: str) -> str:
    if not session_id or not SESSION_RE.match(session_id):
        raise SpatialInfraError("session_id must be 1-64 letters/digits/-/_.")
    return session_id


def quote_ident(name: str) -> str:
    """Double-quote a validated SQL identifier."""
    check_table_name(name)
    return '"' + name.replace('"', '""') + '"'


def sanitize_column(raw: str, used: Optional[set] = None) -> str:
    """Map an arbitrary source column name to a safe DuckDB identifier."""
    used = used if used is not None else set()
    name = re.sub(r"[^A-Za-z0-9_]", "_", str(raw or "col")).strip("_")
    if not name:
        name = "col"
    if name[0].isdigit():
        name = "col_" + name
    name = name[:63]
    base, i = name, 2
    while name.lower() in {u.lower() for u in used}:
        suffix = f"_{i}"
        name = base[: 63 - len(suffix)] + suffix
        i += 1
    used.add(name)
    return name


def canonical_for(column: str) -> Dict[str, Any]:
    """Rule-based canonical field / unit for one raw column name."""
    raw = str(column or "")
    if is_excluded_technical(raw):
        return {"canonical": None, "unit": None, "method": "excluded"}
    if is_passthrough(raw):
        return {"canonical": raw.lower(), "unit": None, "method": "passthrough"}
    canonical, confidence, method = classify_column_name(raw)
    return {
        "canonical": canonical,
        "unit": CANONICAL_UNITS.get(canonical) if canonical else None,
        "method": method,
        "confidence": confidence,
    }
