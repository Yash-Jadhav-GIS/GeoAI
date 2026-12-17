"""Classify a table's columns into canonical fields (rule-based only).

Usage:
    python scripts/classify_columns.py states [--schema gis]

For every non-geometry column: rule-based regex match first (see
scripts/canonical_fields.py — extend CANONICAL_ALIASES there); anything
else is sampled (5 non-null values) and flagged resolution_method=
'unresolved' with canonical_field NULL. No LLM calls here by design —
unresolved columns are reported for a human (or later resolver) to decide.
Results upsert into gis.column_registry; a summary table is printed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from canonical_fields import classify_column_name, is_excluded_technical, is_passthrough
from common import connect, require_table_name

SCHEMA = "gis"

REGISTRY_DDL = """
CREATE SCHEMA IF NOT EXISTS gis;
CREATE TABLE IF NOT EXISTS gis.column_registry (
  table_name        text,
  raw_column        text,
  canonical_field   text,
  unit              text,
  confidence        float,
  resolution_method text,
  PRIMARY KEY (table_name, raw_column)
);
"""

CANONICAL_UNIT = {"population": "count", "area": "sqm", "length": "m"}


def table_columns(table: str, schema: str) -> list[str]:
    """Non-geometry column names, ordered. Raises if table is missing."""
    from psycopg import sql

    with connect() as conn:
        rows = conn.execute(
            sql.SQL(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema = %s AND table_name = %s
                     AND column_name <> 'geom'
                   ORDER BY ordinal_position"""
            ),
            (schema, table),
        ).fetchall()
    if not rows:
        from common import fail

        fail(f"No readable table {schema}.{table} (or it has only a geom column).")
    return [r[0] for r in rows]


def sample_values(table: str, schema: str, column: str, n: int = 5) -> list[str]:
    """Up to n non-null sample values for display. Identifiers stay quoted."""
    from psycopg import sql

    with connect() as conn:
        rows = conn.execute(
            sql.SQL("SELECT {} FROM {}.{} WHERE {} IS NOT NULL LIMIT {}").format(
                sql.Identifier(column),
                sql.Identifier(schema), sql.Identifier(table),
                sql.Identifier(column),
                sql.Literal(n),
            )
        ).fetchall()
    return [str(r[0])[:60] for r in rows]


def upsert_classification(table: str, column: str, canonical: str | None,
                           unit: str | None, confidence: float, method: str) -> None:
    from psycopg import sql

    with connect() as conn:
        conn.execute(sql.SQL(REGISTRY_DDL))
        conn.execute(
            sql.SQL(
                """INSERT INTO gis.column_registry
                   (table_name, raw_column, canonical_field, unit,
                    confidence, resolution_method)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (table_name, raw_column) DO UPDATE SET
                     canonical_field = EXCLUDED.canonical_field,
                     unit = EXCLUDED.unit,
                     confidence = EXCLUDED.confidence,
                     resolution_method = EXCLUDED.resolution_method"""
            ),
            (table, column, canonical, unit, confidence, method),
        )


def delete_excluded_rows(table: str, excluded: list[str]) -> int:
    """Remove stale registry rows for technical columns. Returns count."""
    if not excluded:
        return 0
    from psycopg import sql

    with connect() as conn:
        conn.execute(sql.SQL(REGISTRY_DDL))
        cur = conn.execute(
            sql.SQL("DELETE FROM gis.column_registry WHERE table_name = %s AND raw_column = ANY(%s)"),
            (table, excluded),
        )
        return cur.rowcount or 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Classify table columns into canonical fields.")
    parser.add_argument("table", help="Table in the gis schema, e.g. states")
    parser.add_argument("--schema", default=SCHEMA, help="Schema (default: gis)")
    args = parser.parse_args()
    table = require_table_name(args.table)
    schema = require_table_name(args.schema)

    columns = table_columns(table, schema)
    excluded = [c for c in columns if is_excluded_technical(c)]
    dropped = delete_excluded_rows(table, excluded)
    columns = [c for c in columns if c not in excluded]
    print(f"\n{table}: {len(columns)} classifiable columns"
          + (f" ({len(excluded)} technical excluded: {', '.join(excluded)})" if excluded else "")
          + "\n")
    print(f"{'raw_column':<22}{'canonical_field':<18}{'conf':<7}{'method':<12}samples")
    print("-" * 100)
    counts = {"rule": 0, "passthrough": 0, "unresolved": 0}
    for column in columns:
        if is_passthrough(column):
            canonical, confidence, method, unit = column, 1.0, "passthrough", None
        else:
            canonical, confidence, method = classify_column_name(column)
            unit = CANONICAL_UNIT.get(canonical) if canonical else None
        samples = sample_values(table, schema, column)
        counts[method] = counts.get(method, 0) + 1
        upsert_classification(table, column, canonical, unit, confidence, method)
        print(f"{column:<22}{canonical or 'UNRESOLVED':<18}{confidence:<7.1f}{method:<12}{', '.join(samples)}")
    print(f"\nDone: {counts['rule']} rule, {counts['passthrough']} passthrough, "
          f"{counts['unresolved']} unresolved, {len(excluded)} excluded "
          f"({dropped} stale rows dropped) -> gis.column_registry")


if __name__ == "__main__":
    main()
