"""Shared uploaded-layer query orchestrator (Phase 1).

This reproduces the tier order and response fields of the Streamlit
_handle_query() upload path. Both UIs call this through the API so parity is
structural rather than asserted.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Optional, Tuple

from geoagent.services import instant_query, nl_filter, nl_sql, query_cache
from geoagent.services.eval import evaluate_upload


def _safe_match_layer(gdf, fallback_bounds) -> Tuple[Any, Any, str]:
    """Serialize matches for the map. Never raises."""
    if gdf is None or len(gdf) == 0:
        return None, fallback_bounds, ""
    try:
        capped = gdf.iloc[:1000].copy() if len(gdf) > 1000 else gdf
        note = (
            f"map shows first 1,000 of {len(gdf):,} matches"
            if len(gdf) > 1000 else ""
        )
        geojson = json.loads(capped.to_json())
        try:
            minx, miny, maxx, maxy = gdf.total_bounds
            bounds = [float(minx), float(miny), float(maxx), float(maxy)]
        except Exception:
            bounds = fallback_bounds
        return geojson, bounds, note
    except Exception as exc:
        return None, fallback_bounds, f"map layer skipped ({type(exc).__name__})"


def _eval(query: str, interpretation: str, matched: int, total: int,
          source: str, judge: Optional[Callable]) -> Tuple[Dict[str, Any], str]:
    result, provider = evaluate_upload(
        query, interpretation, matched, total, source=source, judge=judge
    )
    return (result.model_dump() if hasattr(result, "model_dump") else result), provider


def run_layer_query(
    query: str,
    *,
    gdf,
    filename: str,
    summary: Dict[str, Any],
    principal_id: str,
    layer_id: str,
    revision: int,
    sql_translator: Optional[Callable] = None,
    filter_translator: Optional[Callable] = None,
    narrator: Optional[Callable] = None,
    judge: Optional[Callable] = None,
) -> Dict[str, Any]:
    """Return the canonical response fields plus history intent/provider."""
    sql_translator = sql_translator or nl_sql.llm_sql_translator
    filter_translator = filter_translator or nl_filter.llm_translator
    narrator = narrator or nl_filter.llm_narrator
    fallback_bounds = summary.get("bounds") or []

    def cached(kind: str, translator: Callable, text: str, *args):
        return query_cache.cached_translation(
            principal_id=principal_id,
            layer_id=layer_id,
            revision=int(revision),
            kind=kind,
            query=text,
            translator=translator,
            translator_args=args,
        )

    # Tier 1: deterministic offline instant answers.
    instant_out, instant_info, instant_plan = instant_query.query_instant(query, gdf)
    if instant_out is not None and instant_info is not None:
        n = int(len(instant_out))
        records = instant_out.drop(columns="geometry").to_dict(orient="records")
        answer = nl_filter.narrate_answer(
            query, filename, {**instant_info, "matched_count": n}, "instant",
            sample_rows=records[:3], narrator=None,
        )
        matches, bounds, note = _safe_match_layer(
            instant_out if n > 0 else None,
            instant_info.get("bounds") or fallback_bounds,
        )
        ev, provider = _eval(
            query, instant_info.get("interpretation", ""), n,
            instant_info.get("total_count", n), "instant", judge,
        )
        return {
            "answer": answer, "source": "instant", "records": records,
            "sql": None, "matches_geojson": matches, "bounds": bounds,
            "interpretation": instant_info.get("interpretation"),
            "eval": ev, "map_note": note, "provider_used": provider or "upload/instant",
            "intent": {"instant": instant_plan}, "feature_count": n,
        }

    # Tier 2: NL-to-SQL analytics.
    def _cached_sql(text: str, schema: Dict[str, Any]):
        return cached("sql", sql_translator, text, schema)

    df, sql, sql_source, sql_info = nl_sql.query_layer_sql(
        query, gdf, translator=_cached_sql
    )
    if df is not None:
        n = int(len(df))
        display = df.drop(
            columns=[c for c in ("_row_id", "_lon", "_lat") if c in df.columns]
        )
        display_records = display.to_dict(orient="records")
        row_ids = sql_info.get("row_ids")
        if row_ids:
            highlight = gdf.iloc[row_ids]
            records = highlight.drop(columns="geometry").to_dict(orient="records")
            matches, bounds, note = _safe_match_layer(
                highlight, sql_info.get("bounds") or fallback_bounds
            )
        else:
            matches, records, bounds, note = None, display_records, fallback_bounds, ""
        answer = nl_filter.narrate_answer(
            query, filename, {**sql_info, "matched_count": n}, sql_source,
            sample_rows=display_records[:3], narrator=narrator,
        )
        ev, provider = _eval(
            query, sql_info.get("interpretation", ""), n,
            sql_info.get("total_count", n), sql_source, judge,
        )
        return {
            "answer": answer, "source": "sql", "records": records,
            "sql": sql, "matches_geojson": matches, "bounds": bounds,
            "interpretation": sql_info.get("interpretation"),
            "eval": ev, "map_note": note,
            "provider_used": provider or f"upload/sql-{sql_source}",
            "intent": {"sql": sql, "sql_source": sql_source}, "feature_count": n,
        }

    # Tier 3: keyword/filter fallback (SQL unavailable or rejected).
    def _cached_filter(text: str, schema: Dict[str, Any]):
        return cached("filter", filter_translator, text, schema)

    ir, source = nl_filter.translate_query(query, gdf, translator=_cached_filter)
    filtered, info = nl_filter.apply_filter(gdf, ir)
    n = int(info["matched_count"])
    answer = nl_filter.narrate_answer(
        query, filename, info, source,
        sample_rows=filtered.drop(columns="geometry").to_dict(orient="records")[:3],
        narrator=narrator,
    )
    matches, bounds, note = _safe_match_layer(
        filtered if n > 0 else None, info.get("bounds") or fallback_bounds
    )
    ev, provider = _eval(
        query, info.get("interpretation", ""), n,
        info.get("total_count", n), source, judge,
    )
    return {
        "answer": answer, "source": "filter",
        "records": filtered.drop(columns="geometry").to_dict(orient="records"),
        "sql": None, "matches_geojson": matches, "bounds": bounds,
        "interpretation": info.get("interpretation"),
        "eval": ev, "map_note": note,
        "provider_used": provider or f"upload/{source}",
        "intent": {"filter": ir.model_dump(), "filter_source": source},
        "feature_count": n,
    }
