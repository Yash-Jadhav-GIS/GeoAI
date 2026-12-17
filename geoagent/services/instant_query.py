"""GeoAgent - Instant offline structured queries (no LLM round-trip).

Covers the most common analytic questions deterministically, BEFORE the
LLM paths run — so simple queries answer in milliseconds, offline:
  top 10 by population | bottom 5 by area | largest 3 rivers
  beds > 100 | shape_length >= 5 km | acres < 50

Column resolution: explicit name match first, then semantic role
(length/area/population via infer_roles), then first numeric column.
Unit words in the question (km, miles, sqkm, acres...) are converted to
the column's unit. Anything unrecognized returns None so the caller falls
through to NL-to-SQL, then NL-to-filter. Never raises.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import pandas as pd

from geoagent.services.nl_sql import infer_roles

DEFAULT_N = 5

_TOP_WORDS = ("top", "highest", "largest", "biggest", "max", "maximum")
_BOTTOM_WORDS = ("bottom", "lowest", "smallest", "least", "min", "minimum")
_SINGLE_WORDS = ("largest", "smallest", "highest", "lowest", "biggest")

_ROLE_WORDS = {
    "population": ("population", "populated", "populous", "residents", "people", "crowded"),
    "area": ("area", "acres", "acreage", "hectares", "coverage", "biggest-area"),
    "length": ("length", "longer", "longest", "long", "shorter", "shortest", "short", "perimeter", "stretch"),
}

# from-unit -> (role, factor to base unit). Base: meters for length, sqm for area.
_UNIT_FACTORS = {
    "mm": ("length", 0.001), "cm": ("length", 0.01),
    "m": ("length", 1.0), "meter": ("length", 1.0), "meters": ("length", 1.0), "metre": ("length", 1.0),
    "km": ("length", 1000.0), "kilometer": ("length", 1000.0), "kilometers": ("length", 1000.0),
    "kilometre": ("length", 1000.0), "mile": ("length", 1609.34), "miles": ("length", 1609.34),
    "mi": ("length", 1609.34), "ft": ("length", 0.3048), "feet": ("length", 0.3048),
    "sqm": ("area", 1.0), "sq m": ("area", 1.0), "sqmeter": ("area", 1.0),
    "sqkm": ("area", 1e6), "sq km": ("area", 1e6), "sqkilometer": ("area", 1e6),
    "sqmi": ("area", 2589988.0), "sq mi": ("area", 2589988.0), "sqmile": ("area", 2589988.0),
    "acre": ("area", 4046.86), "acres": ("area", 4046.86),
    "hectare": ("area", 1e4), "hectares": ("area", 1e4), "ha": ("area", 1e4),
}

# Column-name unit hints: normalized column contains token -> (role, factor to base).
_COLUMN_UNITS = (
    (("sqkm", "sq_km", "km2", "sqkilom"), ("area", 1e6)),
    (("sqmi", "sq_mi", "mi2"), ("area", 2589988.0)),
    (("acre",), ("area", 4046.86)),
    (("hect", "ha_"), ("area", 1e4)),
    (("sqm", "sq_m", "m2", "sqmeter"), ("area", 1.0)),
    (("_km", "inkm", "kilom"), ("length", 1000.0)),
    (("_mi", "mile"), ("length", 1609.34)),
    (("_m", "meter", "metre"), ("length", 1.0)),
)


def extract_number(query: str, default: int = DEFAULT_N) -> int:
    """First integer in the query, else default (GeoAI convention: 5)."""
    match = re.search(r"\b(\d+)\b", query or "")
    if match:
        try:
            return max(1, min(int(match.group(1)), 1000))
        except ValueError:
            pass
    return default


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def resolve_measure_column(
    query: str,
    gdf: gpd.GeoDataFrame,
    roles: Optional[Dict[str, List[str]]] = None,
) -> Optional[str]:
    """Best column for a ranking/comparison question. None if no candidate."""
    cols = [c for c in gdf.columns if c != "geometry"]
    if not cols:
        return None
    normalized_q = _normalize(query)
    # 1. Explicit column name mentioned (longest first for specificity).
    for col in sorted(cols, key=len, reverse=True):
        norm = _normalize(col)
        if len(norm) >= 3 and norm in normalized_q:
            return col
    # 2. Role words ("by population", "longer than") -> role column.
    if roles is None:
        try:
            roles = infer_roles(cols)
        except Exception:
            roles = {}
    words = set(re.findall(r"[a-z]+", (query or "").lower()))
    for role, triggers in _ROLE_WORDS.items():
        if words & set(triggers):
            cands = [c for c in cols if role in (roles.get(c) or [])]
            if cands:
                return cands[0]
    # 3. First numeric column (GeoAI fallback for bare "top 5").
    for col in cols:
        try:
            if pd.api.types.is_numeric_dtype(gdf[col]):
                return col
        except Exception:
            continue
    return None


def _column_unit(column: str, role: str) -> Tuple[str, float]:
    """(role, factor-to-base) guessed from the column name; base assumed."""
    norm = _normalize(column)
    for tokens, unit in _COLUMN_UNITS:
        if any(t in norm for t in tokens):
            return unit
    return (role, 1.0)


def convert_value(value: float, from_unit: Optional[str], column: str, role: str) -> float:
    """Convert a question value into the column's unit. Unknown -> unchanged."""
    if not from_unit:
        return value
    key = from_unit.lower().strip()
    if key not in _UNIT_FACTORS:
        return value
    _, to_base = _UNIT_FACTORS[key]
    _, col_to_base = _column_unit(column, role)
    try:
        return float(value) * to_base / col_to_base
    except (TypeError, ValueError, ZeroDivisionError):
        return value


def _detect_unit(query: str) -> Optional[str]:
    lowered = (query or "").lower()
    for unit in sorted(_UNIT_FACTORS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(unit)}s?\b", lowered):
            return unit
    return None


_TOP_RE = re.compile(
    r"\b(top|highest|largest|biggest|maximum|bottom|lowest|smallest|least|minimum)\b\s*(\d+)?",
)
_CMP_RE = re.compile(r"(.+?)\s*(>=|<=|==|>|<|=)\s*([\d.,]+)\s*([a-z ]*)", re.IGNORECASE)
_WORD_CMP = (
    (("longer", "greater", "more", "over", "above", "bigger", "larger", "older"), ">"),
    (("shorter", "less", "fewer", "under", "below", "smaller", "younger"), "<"),
)


def parse_instant(query: str, gdf: gpd.GeoDataFrame) -> Optional[Dict[str, Any]]:
    """Parse top/bottom/comparison questions. None when not matched."""
    text = (query or "").strip()
    if not text:
        return None
    try:
        schema_cols = [c for c in gdf.columns if c != "geometry"]
        roles = infer_roles(schema_cols)
    except Exception:
        roles = {}

    top_match = _TOP_RE.search(text.lower())
    if top_match:
        word, num = top_match.group(1), top_match.group(2)
        column = resolve_measure_column(text, gdf, roles)
        if not column:
            return None
        n = int(num) if num else (1 if word in _SINGLE_WORDS else DEFAULT_N)
        return {
            "op": "bottom" if word in _BOTTOM_WORDS else "top",
            "column": column, "n": max(1, min(n, 1000)),
        }

    cmp_match = _CMP_RE.search(text)
    if cmp_match:
        left, op, raw_val, unit_tail = (
            cmp_match.group(1), cmp_match.group(2),
            cmp_match.group(3).replace(",", ""), (cmp_match.group(4) or "").strip(),
        )
        try:
            value = float(raw_val)
        except ValueError:
            return None
        column = resolve_measure_column(left + " " + text, gdf, roles)
        if column is None:
            return None
        role = (roles.get(column) or [None])[0] or ""
        unit = _detect_unit(unit_tail or text)
        return {
            "op": {"=": "eq", "==": "eq"}.get(op, op),
            "column": column,
            "value": convert_value(value, unit, column, role),
            "unit": unit,
        }

    # Word-form comparisons: "longer than 100 km", "more than 50 beds".
    lowered = text.lower()
    for words, op in _WORD_CMP:
        match = re.search(
            rf"\b({'|'.join(words)})\b\s+(?:than\s+)?([\d.,]+)\s*([a-z ]*)", lowered
        )
        if not match:
            continue
        try:
            value = float(match.group(2).replace(",", ""))
        except ValueError:
            continue
        column = resolve_measure_column(text, gdf, roles)
        if column is None:
            return None
        role = (roles.get(column) or [None])[0] or ""
        unit = _detect_unit(match.group(3) or text)
        return {
            "op": ">" if op == ">" else "<",
            "column": column,
            "value": convert_value(value, unit, column, role),
            "unit": unit,
        }
    return None


def execute_instant(
    plan: Dict[str, Any], gdf: gpd.GeoDataFrame
) -> Tuple[gpd.GeoDataFrame, Dict[str, Any]]:
    """Run an instant plan with GeoPandas. Raises ValueError on failure."""
    column, op = plan["column"], plan["op"]
    if column not in gdf.columns:
        raise ValueError(f"Unknown column {column!r}.")
    if op in ("top", "bottom"):
        n = int(plan.get("n", DEFAULT_N))
        try:
            nums = pd.to_numeric(gdf[column], errors="coerce")
        except Exception as exc:
            raise ValueError(f"Cannot rank by {column!r}: {exc}") from exc
        if nums.notna().sum() == 0:
            raise ValueError(f"Column {column!r} has no numbers to rank.")
        ranked = gdf.assign(__rank__=nums)
        out = ranked.nsmallest(n, "__rank__") if op == "bottom" else ranked.nlargest(n, "__rank__")
        out = out.drop(columns="__rank__")
        label = f"{'Bottom' if op == 'bottom' else 'Top'} {min(n, len(out))} by \"{column}\""
    else:
        value = float(plan["value"])
        try:
            nums = pd.to_numeric(gdf[column], errors="coerce")
        except Exception as exc:
            raise ValueError(f"Cannot compare {column!r}: {exc}") from exc
        mask = {
            ">": nums > value, ">=": nums >= value, "<": nums < value,
            "<=": nums <= value, "eq": nums == value,
        }[op]
        out = gdf[mask.fillna(False)].copy()
        label = f"\"{column}\" {op} {plan['value']:g}"
    if out.empty:
        raise ValueError(f"No rows match ({label}).")
    positions = gdf.index.get_indexer(out.index).tolist()
    row_ids = [p for p in positions if p >= 0]
    bounds = None
    try:
        minx, miny, maxx, maxy = out.total_bounds
        bounds = [float(minx), float(miny), float(maxx), float(maxy)]
    except Exception:
        pass
    return out, {
        "matched_count": int(len(out)),
        "total_count": int(len(gdf)),
        "applied": [label],
        "warnings": [],
        "bounds": bounds,
        "row_ids": row_ids,
        "interpretation": f"{label} (instant, offline).",
    }


def query_instant(
    user_query: str, gdf: gpd.GeoDataFrame
) -> Tuple[Optional[gpd.GeoDataFrame], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Instant path: (filtered|None, info|None, plan|None). Never raises."""
    try:
        plan = parse_instant(user_query, gdf)
        if not plan:
            return None, None, None
        out, info = execute_instant(plan, gdf)
        return out, info, plan
    except Exception:
        return None, None, None
