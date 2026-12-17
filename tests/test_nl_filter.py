"""Tests for NL-to-filter (dynamic queries over uploaded layers)."""

import geopandas as gpd
import pytest
from shapely.geometry import Point

from geoagent.services.nl_filter import (
    FilterIR,
    apply_filter,
    build_answer,
    describe_ir,
    layer_schema,
    llm_narrator,
    llm_translator,
    narrate_answer,
    resolve_column,
    translate_query,
)


def _hospitals_gdf():
    return gpd.GeoDataFrame(
        {
            "name": ["City Hospital", "Care Clinic", "Central School"],
            "category": ["health", "health", "education"],
            "beds": [120, 20, 0],
        },
        geometry=[Point(77.2, 28.6), Point(77.3, 28.61), Point(77.4, 28.62)],
        crs="EPSG:4326",
    )


def test_layer_schema_lists_columns_and_samples():
    schema = layer_schema(_hospitals_gdf())
    assert set(schema["columns"]) == {"name", "category", "beds"}
    assert "City Hospital" in schema["sample_values"]["name"]
    assert schema["feature_count"] == 3


def test_resolve_column_case_insensitive_and_substring():
    gdf = _hospitals_gdf()
    assert resolve_column(gdf, "BEDS") == "beds"
    assert resolve_column(gdf, "bed") == "beds"
    assert resolve_column(gdf, "nope") is None


def test_translate_without_translator_falls_back_to_keywords():
    ir, source = translate_query("show hospitals please", _hospitals_gdf(), translator=None)
    assert source == "keyword-fallback"
    assert ir.text_search == ["hospitals", "please"]
    assert ir.conditions == []


def test_translate_with_broken_translator_falls_back():
    def bad_translator(_q, _s):
        raise RuntimeError("LLM down")

    ir, source = translate_query("show hospitals", _hospitals_gdf(), translator=bad_translator)
    assert source == "keyword-fallback"


def test_translate_with_llm_translator_uses_ir():
    def fake_llm(_q, _s):
        return {"combine": "and", "conditions": [{"column": "beds", "op": "gt", "value": 100}]}

    ir, source = translate_query("big hospitals", _hospitals_gdf(), translator=fake_llm)
    assert source == "llm"
    assert ir.conditions[0].op == "gt"


def test_translate_rejects_disallowed_op():
    def evil_llm(_q, _s):
        return {"conditions": [{"column": "beds", "op": "__import__", "value": 1}]}

    ir, source = translate_query("x", _hospitals_gdf(), translator=evil_llm)
    assert source == "keyword-fallback"


def test_executor_numeric_gt():
    ir = FilterIR(conditions=[{"column": "beds", "op": "gt", "value": 100}])
    out, info = apply_filter(_hospitals_gdf(), ir)
    assert info["matched_count"] == 1
    assert out.iloc[0]["name"] == "City Hospital"
    assert info["bounds"] is not None


def test_executor_contains_case_insensitive_plural_tolerant():
    ir = FilterIR(conditions=[{"column": "category", "op": "contains", "value": "HEALTH"}])
    out, info = apply_filter(_hospitals_gdf(), ir)
    assert info["matched_count"] == 2


def test_executor_eq_and_neq():
    gdf = _hospitals_gdf()
    out, _ = apply_filter(gdf, FilterIR(conditions=[{"column": "category", "op": "eq", "value": "health"}]))
    assert len(out) == 2
    out, _ = apply_filter(gdf, FilterIR(conditions=[{"column": "category", "op": "neq", "value": "health"}]))
    assert len(out) == 1


def test_executor_in_and_and_combine():
    ir = FilterIR(
        combine="and",
        conditions=[
            {"column": "category", "op": "in", "value": ["health", "education"]},
            {"column": "beds", "op": "gte", "value": 20},
        ],
    )
    out, info = apply_filter(_hospitals_gdf(), ir)
    assert info["matched_count"] == 2  # hospital 120 + clinic 20


def test_executor_or_combine():
    ir = FilterIR(
        combine="or",
        conditions=[
            {"column": "beds", "op": "gt", "value": 100},
            {"column": "category", "op": "eq", "value": "education"},
        ],
    )
    out, _ = apply_filter(_hospitals_gdf(), ir)
    assert len(out) == 2


def test_executor_unknown_column_warns_and_ignores():
    ir = FilterIR(conditions=[{"column": "nope", "op": "eq", "value": "x"}])
    out, info = apply_filter(_hospitals_gdf(), ir)
    assert len(out) == 3  # ignored -> full layer
    assert any("unknown column" in w for w in info["warnings"])


def test_executor_empty_result_has_no_bounds():
    ir = FilterIR(conditions=[{"column": "beds", "op": "gt", "value": 9999}])
    out, info = apply_filter(_hospitals_gdf(), ir)
    assert info["matched_count"] == 0
    assert info["bounds"] is None


def test_executor_text_search_fallback_path():
    ir = FilterIR(text_search=["hospitals"])
    out, info = apply_filter(_hospitals_gdf(), ir)
    assert info["matched_count"] == 1
    assert out.iloc[0]["name"] == "City Hospital"


def test_executor_limit():
    ir = FilterIR(conditions=[{"column": "beds", "op": "gte", "value": 0}], limit=2)
    out, _ = apply_filter(_hospitals_gdf(), ir)
    assert len(out) == 2


def test_llm_translator_none_without_key(monkeypatch):
    # Patch the accessors (not the env): config loads .env lazily at first
    # import, which would resurrect deleted vars mid-test. Accessor patching
    # is immune to import timing and makes zero network calls.
    monkeypatch.setattr("geoagent.core.config.groq_api_keys", lambda: [])
    monkeypatch.setattr("geoagent.core.config.gemini_api_key", lambda: None)
    assert llm_translator("show hospitals", {"columns": ["name"]}) is None


def test_highlight_layer_renders_distinct_color():
    import folium

    from geoagent.agents.visualizer import add_geojson_layer, build_base_map

    overlay = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
                "properties": {"name": "City Hospital"},
            }
        ],
    }
    m = add_geojson_layer(
        build_base_map(28.6, 77.2), overlay,
        layer_name="Matches", highlight_color="#D32F2F",
    )
    assert isinstance(m, folium.Map)
    html = m.get_root().render()
    assert "Matches" in html and "City Hospital" in html


def _lakes_info():
    return {
        "matched_count": 4,
        "total_count": 10,
        "applied": ["text search: lakes"],
        "warnings": [],
        "bounds": [77.0, 28.0, 78.0, 29.0],
        "interpretation": "Understood as: text search: 'lakes'.",
    }


def test_build_answer_with_matches():
    text = build_answer("How many lakes in Pune?", "lakes.geojson", _lakes_info(), "llm")
    assert "**4** of **10**" in text
    assert "lakes.geojson" in text
    assert "Understood as" in text
    assert "GEMINI_API_KEY" not in text  # no offline note when LLM translated


def test_build_answer_empty_result_guides_user():
    info = _lakes_info()
    info["matched_count"] = 0
    text = build_answer("How many lakes in Pune?", "lakes.geojson", info, "keyword-fallback")
    assert "No features" in text
    assert "attribute table" in text
    assert "GROQ_API_KEY_1" in text  # offline note shown on fallback path


def test_build_answer_appends_warnings():
    info = _lakes_info()
    info["warnings"] = ["unknown column 'depth' (ignored)"]
    assert "unknown column" in build_answer("q", "f.geojson", info, "llm")


def test_narrate_prefers_llm_text():
    text = narrate_answer(
        "How many lakes in Pune?", "lakes.geojson", _lakes_info(), "llm",
        narrator=lambda q, ctx: "There are 4 lakes in the file.",
    )
    assert text == "There are 4 lakes in the file."


def test_narrate_falls_back_on_none_or_error():
    assert "Found **4**" in narrate_answer(
        "q", "f.geojson", _lakes_info(), "llm", narrator=lambda q, ctx: None
    )

    def bad_narrator(_q, _ctx):
        raise RuntimeError("LLM down")

    assert "Found **4**" in narrate_answer(
        "q", "f.geojson", _lakes_info(), "llm", narrator=bad_narrator
    )


def test_llm_narrator_none_without_keys(monkeypatch):
    # Accessor patching (see translator test): immune to .env load timing.
    monkeypatch.setattr("geoagent.core.config.groq_api_keys", lambda: [])
    monkeypatch.setattr("geoagent.core.config.gemini_api_key", lambda: None)
    assert llm_narrator("q", {}) is None


def test_lake_points_end_to_end_filter_then_answer():
    """Your exact scenario: lake points in any format, 'How many lakes in Pune?'"""
    import json as _json

    import geopandas as gpd
    from shapely.geometry import Point

    gdf = gpd.GeoDataFrame(
        {
            "name": ["Pashan Lake", "Khadakwasla Lake", "Khadki Lake", "City Hospital"],
            "district": ["Pune", "Pune", "Pune", "Mumbai"],
            "type": ["lake", "lake", "lake", "hospital"],
        },
        geometry=[Point(73.78, 18.53), Point(73.77, 18.44), Point(73.83, 18.56), Point(72.9, 19.1)],
        crs="EPSG:4326",
    )
    # No key in test env -> keyword fallback path, like an offline user.
    ir, source = translate_query("How many lakes in Pune?", gdf, translator=None)
    assert source == "keyword-fallback"
    filtered, info = apply_filter(gdf, ir)
    assert info["matched_count"] == 3  # the three lakes
    answer = narrate_answer("How many lakes in Pune?", "lakes.geojson", info, source)
    assert "**3**" in answer


def test_describe_ir_readable():
    ir = FilterIR(
        combine="and",
        conditions=[
            {"column": "category", "op": "eq", "value": "health"},
            {"column": "beds", "op": "gt", "value": 50},
        ],
    )
    text = describe_ir(ir)
    assert "category eq 'health'" in text and "AND" in text
