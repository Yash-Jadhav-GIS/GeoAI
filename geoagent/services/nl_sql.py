"""GeoAgent - Natural-Language to SQL over uploaded layers.

Notebook-style flow (NL -> SQL via LLM -> execute -> table), adapted to the
project: the LLM is the central chain (Groq 1-4, then Gemini), the database
is stdlib sqlite3 (no new deps, $0/offline story intact), and — unlike the
prototype, which executes raw LLM SQL — every statement passes strict
validation AND runs under a read-only SQLite authorizer. User text is never
interpolated into SQL; only LLM-produced, validated SELECT statements run.

Pipeline: gdf -> in-memory SQLite table -> SQL (LLM, temp 0.2) ->
validate_sql -> execute_sql -> DataFrame. Any failure returns (None, ...)
so the caller falls back to NL-to-filter keyword search.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple

import geopandas as gpd
import pandas as pd

TABLE = "features"
ROW_LIMIT = 100

# Semantic roles for attribute columns. Uploaded files name the same measure
# many ways (length/shape_length/size, area/Shape_Area/acres, pop/POP2020),
# so infer_roles() maps each column to likely roles by name. These are HINTS
# only — the LLM judge/translator verifies them against sample values before
# use. Longer keywords match first so specifics win over generic substrings.
_ROLE_KEYWORDS = {
    "name": ("placename", "feature_name", "district", "city", "town",
             "village", "country", "region", "name", "title", "label", "toponym"),
    "category": ("featuretype", "landuse", "category", "descript", "amenity", "class", "kind", "type"),
    "length": ("shape_length", "shapelen", "perimeter", "length", "mileage", "distance", "chainage", "len"),
    "area": ("shape_area", "shapearea", "acreage", "hectare", "sqkm", "sqmi", "sqft", "acre", "area", "sqm"),
    "population": ("population", "inhabitant", "resident", "household", "census", "demograph", "pop"),
    "identifier": ("objectid", "ogc_fid", "uuid", "fid", "gid"),
    "date": ("created", "updated", "date", "year", "time"),
}

# "size" is genuinely ambiguous (length vs area): resolved by dominant
# geometry — lines carry lengths, polygons carry areas.
_AMBIGUOUS_SIZE = "size"


def _normalize_col(name: str) -> str:
    """Lowercase alphanumeric only: 'Shape_Length' -> 'shapelength'."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def infer_roles(
    columns: List[str],
    geometry_types: Optional[Dict[str, int]] = None,
) -> Dict[str, List[str]]:
    """Guess semantic roles per column from names. Never raises.

    Returns {column: [role, ...]} for columns with at least one candidate.
    Unknown columns are omitted (LLM falls back to samples). "size" yields
    length/area candidates ordered by dominant geometry.
    """
    try:
        ranked: List[Tuple[str, str]] = []
        for role, keywords in _ROLE_KEYWORDS.items():
            for kw in keywords:
                ranked.append((kw, role))
        ranked.sort(key=lambda kv: -len(kv[0]))

        dominant = ""
        try:
            if geometry_types:
                dominant = max(geometry_types, key=lambda k: geometry_types[k])
        except Exception:
            dominant = ""
        size_first = "length" if "LineString" in dominant else "area" if "Polygon" in dominant else ""

        roles: Dict[str, List[str]] = {}
        for col in columns:
            norm = _normalize_col(col)
            if not norm:
                continue
            if norm == _AMBIGUOUS_SIZE or norm.endswith(_AMBIGUOUS_SIZE):
                cands = ["length", "area"] if not size_first else (
                    ["length", "area"] if size_first == "length" else ["area", "length"]
                )
                roles[col] = cands
                continue
            found: List[str] = []
            for kw, role in ranked:
                if kw in norm and role not in found:
                    found.append(role)
            if found:
                roles[col] = found
        return roles
    except Exception:
        return {}

# Statements / pragmas that must never run (case-insensitive whole words).
_BLOCKED_WORDS = {
    "insert", "update", "delete", "drop", "alter", "create", "attach",
    "detach", "pragma", "vacuum", "reindex", "replace", "truncate",
    "grant", "revoke", "commit", "rollback", "savepoint", "transaction",
    "copy", "call", "execute", "load_extension", "readfile", "writefile",
}

_SQL_IDENTIFIER = re.compile(r'"([^"]+)"')


class SQLValidationError(ValueError):
    """Raised when LLM-produced SQL fails the read-only safety checks."""


def _quote(name: str) -> str:
    """Quote an identifier for SQLite (escape embedded double quotes)."""
    return '"' + str(name).replace('"', '""') + '"'


def _sqlite_type(series: pd.Series) -> str:
    """Map a pandas series to a SQLite column type."""
    if pd.api.types.is_bool_dtype(series):
        return "INTEGER"
    if pd.api.types.is_integer_dtype(series):
        return "INTEGER"
    if pd.api.types.is_float_dtype(series):
        return "REAL"
    return "TEXT"


def table_schema(gdf: gpd.GeoDataFrame, table: str = TABLE, sample_rows: int = 3) -> Dict[str, Any]:
    """Describe a layer as a SQL table: columns, types, samples, rows, roles."""
    cols = [c for c in gdf.columns if c != "geometry"]
    dtypes = {c: _sqlite_type(gdf[c]) for c in cols}
    samples: Dict[str, List[Any]] = {}
    for c in cols:
        samples[c] = gdf[c].dropna().astype(str).unique().tolist()[:sample_rows]
    preview = gdf.drop(columns="geometry").head(sample_rows).to_dict(orient="records")
    try:
        geometry_types = gdf.geom_type.value_counts().to_dict()
    except Exception:
        geometry_types = {}
    return {
        "table": table,
        "columns": cols + ["_row_id", "_lon", "_lat"],
        "types": {**dtypes, "_row_id": "INTEGER", "_lon": "REAL", "_lat": "REAL"},
        "sample_values": samples,
        "sample_rows": preview,
        "roles": infer_roles(cols, geometry_types),
        "geometry_types": geometry_types,
        "feature_count": int(len(gdf)),
    }


def gdf_to_sqlite(
    gdf: gpd.GeoDataFrame,
    conn: sqlite3.Connection,
    table: str = TABLE,
) -> List[str]:
    """Load layer attributes (+ _row_id/_lon/_lat) into SQLite. Returns columns."""
    cols = [c for c in gdf.columns if c != "geometry"]
    # Points used directly; lines/polygons fall back to centroid (display
    # coords only — computed under suppressed CRS warning for the latter).
    lons: List[Any] = []
    lats: List[Any] = []
    try:
        import warnings

        geoms = list(gdf.geometry)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Geometry is in a geographic CRS.*")
            for geom in geoms:
                try:
                    p = geom if getattr(geom, "geom_type", "") == "Point" else geom.centroid
                    lons.append(float(p.x))
                    lats.append(float(p.y))
                except Exception:
                    lons.append(None)
                    lats.append(None)
    except Exception:
        lons = [None] * len(gdf)
        lats = [None] * len(gdf)
    col_types = [(c, _sqlite_type(gdf[c])) for c in cols]
    defs = [_quote("_row_id") + " INTEGER PRIMARY KEY"] + [
        f"{_quote(c)} {t}" for c, t in col_types
    ] + [_quote("_lon") + " REAL", _quote("_lat") + " REAL"]
    conn.execute(f"CREATE TABLE {_quote(table)} ({', '.join(defs)})")
    placeholders = ", ".join(["?"] * (len(cols) + 3))
    names = ", ".join([_quote("_row_id")] + [_quote(c) for c in cols] + [_quote("_lon"), _quote("_lat")])
    rows = []
    for i, (_, record) in enumerate(gdf.drop(columns="geometry").iterrows()):
        values: List[Any] = [i]
        for c, t in col_types:
            v = record[c]
            if pd.isna(v):
                values.append(None)
            elif t == "TEXT":
                values.append(str(v))
            elif t == "INTEGER" and not isinstance(v, bool):
                try:
                    values.append(int(v))
                except (TypeError, ValueError):
                    values.append(None)
            else:
                values.append(v)
        rows.append(tuple(values + [lons[i], lats[i]]))
    conn.executemany(f"INSERT INTO {_quote(table)} ({names}) VALUES ({placeholders})", rows)
    conn.commit()
    return cols


def fixup_columns(sql: str, allowed_columns: Optional[List[str]]) -> Tuple[str, List[str]]:
    """Repair near-miss column names (wrong case, typo, partial) in LLM SQL.

    Only unambiguous fixes apply: exact case-insensitive match, else a single
    substring candidate. Anything ambiguous is left for validate_sql to reject.
    Returns (fixed_sql, ["old -> new", ...]). Never raises.
    """
    try:
        if not sql or not allowed_columns:
            return sql, []
        known = {c.lower(): c for c in allowed_columns}

        def _closest(ident: str) -> Optional[str]:
            low = ident.lower()
            if low in known:
                return known[low] if known[low] != ident else None
            cands = [c for c in allowed_columns if low in c.lower() or c.lower() in low]
            if len(cands) == 1:
                return cands[0]
            return None

        fixes: List[str] = []

        def _repl(match: re.Match) -> str:
            ident = match.group(1)
            if ident in allowed_columns or ident in ("_row_id", "_lon", "_lat"):
                return match.group(0)
            fix = _closest(ident)
            if fix and fix != ident:
                fixes.append(f"{ident} -> {fix}")
                return f'"{fix}"'
            return match.group(0)

        return _SQL_IDENTIFIER.sub(_repl, sql), fixes
    except Exception:
        return sql, []


def _strip_fences(text: str) -> str:
    """Remove markdown code fences the LLM may wrap around the SQL."""
    sql = (text or "").strip()
    if sql.startswith("```"):
        sql = sql.strip("`").strip()
        if sql.lower().startswith("sql"):
            sql = sql[3:].strip()
    return sql.strip().rstrip(";").strip()


def validate_sql(sql: str, table: str = TABLE, allowed_columns: Optional[List[str]] = None) -> str:
    """Strict read-only checks. Returns cleaned SQL with LIMIT. Raises on failure."""
    clean = _strip_fences(sql)
    if not clean:
        raise SQLValidationError("Empty SQL — could not translate the question.")
    if ";" in clean:
        raise SQLValidationError("Only a single SELECT statement is allowed.")
    lowered = clean.lower()
    if not (lowered.startswith("select") or lowered.startswith("with")):
        raise SQLValidationError("Only SELECT queries are allowed.")
    words = set(re.findall(r"[a-z_]+", lowered))
    blocked = words & _BLOCKED_WORDS
    if blocked:
        raise SQLValidationError(f"Blocked keyword in SQL: {sorted(blocked)[0]}.")
    if "--" in clean or "/*" in clean or "*/" in clean:
        raise SQLValidationError("SQL comments are not allowed.")
    if table.lower() not in words:
        raise SQLValidationError(f"Query must read from the {table!r} table.")
    if allowed_columns is not None:
        known = {c.lower() for c in allowed_columns} | {table.lower(), "_row_id", "_lon", "_lat"}
        for ident in _SQL_IDENTIFIER.findall(clean):
            if ident.lower() not in known:
                raise SQLValidationError(f"Unknown column {ident!r} — use the listed columns.")
    if not re.search(r"\blimit\b", lowered):
        clean = f"{clean} LIMIT {ROW_LIMIT}"
    return clean


def _read_only_authorizer(action: int, *_args: Any) -> int:
    """SQLite authorizer: allow reads + function calls, deny all writes/DDL."""
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def execute_sql(conn: sqlite3.Connection, sql: str) -> pd.DataFrame:
    """Run validated SQL under a read-only authorizer. Returns a DataFrame."""
    conn.set_authorizer(_read_only_authorizer)
    try:
        return pd.read_sql_query(sql, conn)
    except Exception as exc:
        raise SQLValidationError(f"Could not run SQL: {exc}") from exc
    finally:
        conn.set_authorizer(None)


Translator = Callable[[str, Dict[str, Any]], Optional[str]]
"""LLM hook: (query, schema) -> raw SQL string, or None on failure."""


def llm_sql_translator(query: str, schema: Dict[str, Any]) -> Optional[str]:
    """Translate a question to SQL via the chain (Groq 1-4, then Gemini).

    Temperature 0.2 like the prototype for deterministic SQL. None on any
    failure/no keys — the caller then falls back to NL-to-filter.
    """
    try:
        import json as _json

        from geoagent.core.llm_chain import complete as llm_complete
        from geoagent.prompts import render_prompt

        prompt = render_prompt(
            "nl_sql",
            table=schema.get("table", TABLE),
            columns=list(schema.get("columns", [])),
            types_json=_json.dumps(schema.get("types", {}), default=str),
            samples_json=_json.dumps(schema.get("sample_values", {}), default=str),
            sample_rows=_json.dumps(schema.get("sample_rows", []), default=str)[:1500],
            roles_json=_json.dumps(schema.get("roles", {}), default=str),
            geometry_json=_json.dumps(schema.get("geometry_types", {}), default=str),
            query=query,
        )
        result = llm_complete(
            [{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=600,
        )
        sql = _strip_fences(result.text)
        return sql or None
    except Exception:
        return None


def query_layer_sql(
    user_query: str,
    gdf: gpd.GeoDataFrame,
    translator: Optional[Translator] = None,
    table: str = TABLE,
) -> Tuple[Optional[pd.DataFrame], Optional[str], str, Dict[str, Any]]:
    """Full NL-to-SQL pipeline over an uploaded layer. Never raises.

    Returns (df|None, sql|None, source, info). df None means the caller
    should fall back to NL-to-filter. info carries matched ids (when the
    SQL returns _row_id), interpretation (shows the SQL), and warnings.
    """
    info: Dict[str, Any] = {
        "matched_count": 0, "total_count": int(len(gdf)),
        "interpretation": "", "warnings": [], "row_ids": None,
        "bounds": None,
    }
    if gdf is None or gdf.empty:
        info["warnings"].append("empty layer")
        return None, None, "unavailable", info
    schema = table_schema(gdf, table)
    raw_sql: Optional[str] = None
    if translator is not None:
        try:
            raw_sql = translator(user_query, schema)
        except Exception:
            raw_sql = None
    if not raw_sql:
        info["warnings"].append("SQL translation unavailable (offline?) — use keyword search")
        return None, None, "unavailable", info
    # Repair near-miss columns (wrong case/typo) before strict validation.
    raw_sql, fixes = fixup_columns(raw_sql, schema["columns"])
    for fix in fixes:
        info["warnings"].append(f"column fixed: {fix}")
    try:
        sql = validate_sql(raw_sql, table, schema["columns"])
    except SQLValidationError as exc:
        info["warnings"].append(str(exc))
        return None, _strip_fences(raw_sql), "rejected", info
    try:
        conn = sqlite3.connect(":memory:")
        try:
            gdf_to_sqlite(gdf, conn, table)
            df = execute_sql(conn, sql)
        finally:
            conn.close()
    except SQLValidationError as exc:
        info["warnings"].append(str(exc))
        return None, sql, "failed", info
    info["matched_count"] = int(len(df))
    info["interpretation"] = f"SQL: {sql}"
    if "_row_id" in df.columns:
        try:
            ids = pd.to_numeric(df["_row_id"], errors="coerce").dropna().astype(int).tolist()
            info["row_ids"] = [i for i in ids if 0 <= i < len(gdf)]
            if info["row_ids"]:
                minx, miny, maxx, maxy = gdf.iloc[info["row_ids"]].total_bounds
                info["bounds"] = [float(minx), float(miny), float(maxx), float(maxy)]
        except Exception:
            info["row_ids"] = None
    return df, sql, "llm", info
