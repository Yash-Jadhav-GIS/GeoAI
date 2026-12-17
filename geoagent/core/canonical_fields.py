"""Canonical field aliases for GIS column classification.

Maps inconsistent raw column names across source files (STNAME / STATE /
PROVINCE, POP / POP_EST / POPULATION, ...) into a small set of canonical
fields the NL->SQL agent can rely on. Extend CANONICAL_ALIASES here; keep
names stable once data is classified.
"""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

# canonical_field -> regex matched against the lowercased raw column name.
# Anchored patterns avoid false positives ("station" must not match state).
CANONICAL_ALIASES: Dict[str, str] = {
    "state_name": r"^(st|state)_?name$|^province$|^admin.*name$",
    "place_name": r"^name$|^city_?name$|^place_?name$|^town_?name$",
    "population": r"^pop(_est)?$|^population$|^density$",
    "area": r"^area.*$|^shape_?area$",
    "length": r"^(shape_)?len(gth)?$|^dist(ance)?$",
}

# Columns exposed as-is: stored with canonical_field = raw name,
# resolution_method = 'passthrough'. No mapping, always trusted.
PASSTHROUGH_FIELDS = {
    "zone_code",
}

# Technical keys (GDAL/DB-generated row ids): permanently excluded from
# classification — never inserted as 'unresolved', and stale rows for them
# are deleted on re-classify.
EXCLUDED_TECHNICAL_FIELDS = {
    "ogc_fid",
    "fid",
    "objectid",
}

# Canonical units per measurable field (used by the NL layer for conversion).
CANONICAL_UNITS: Dict[str, str] = {
    "population": "count",
    "area": "sqm",
    "length": "m",
}

_COMPILED = {field: re.compile(pattern) for field, pattern in CANONICAL_ALIASES.items()}


def classify_column_name(raw_column: str) -> Tuple[Optional[str], float, str]:
    """Rule-based match of one column name.

    Returns (canonical_field|None, confidence, resolution_method).
    Confidence is 0.9 for rule hits (deterministic, not a model judgment);
    non-hits return (None, 0.0, 'unresolved') — never guessed.
    """
    name = (raw_column or "").strip().lower()
    if not name:
        return None, 0.0, "unresolved"
    for field, pattern in _COMPILED.items():
        if pattern.search(name):
            return field, 0.9, "rule"
    return None, 0.0, "unresolved"


def is_passthrough(raw_column: str) -> bool:
    """True when the column is exposed as-is (no canonical mapping)."""
    return (raw_column or "").strip().lower() in PASSTHROUGH_FIELDS


def is_excluded_technical(raw_column: str) -> bool:
    """True for DB/GDAL-generated keys that must never be classified."""
    return (raw_column or "").strip().lower() in EXCLUDED_TECHNICAL_FIELDS
