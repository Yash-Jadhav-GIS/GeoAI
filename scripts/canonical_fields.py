"""Backward-compatible re-export.

The canonical field table now lives in ``geoagent.core.canonical_fields`` so
production services no longer depend on the top-level ``scripts`` directory.
"""

from geoagent.core.canonical_fields import (
    CANONICAL_ALIASES,
    CANONICAL_UNITS,
    EXCLUDED_TECHNICAL_FIELDS,
    PASSTHROUGH_FIELDS,
    classify_column_name,
    is_excluded_technical,
    is_passthrough,
)

__all__ = [
    "CANONICAL_ALIASES",
    "CANONICAL_UNITS",
    "EXCLUDED_TECHNICAL_FIELDS",
    "PASSTHROUGH_FIELDS",
    "classify_column_name",
    "is_excluded_technical",
    "is_passthrough",
]
