"""Tests for instant offline structured queries (GeoAI-style, no LLM)."""

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point

from geoagent.services.instant_query import (
    convert_value,
    execute_instant,
    extract_number,
    parse_instant,
    query_instant,
    resolve_measure_column,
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


def _rivers_gdf():
    return gpd.GeoDataFrame(
        {"NAME": ["Long", "Mid", "Short"], "shape_length": [9000.0, 5000.0, 1000.0]},
        geometry=[LineString([(i, 0), (i + 1, 1)]) for i in range(3)],
        crs="EPSG:4326",
    )


# --- extract_number ---

def test_extract_number_first_int_default_5():
    assert extract_number("top 10 by beds") == 10
    assert extract_number("show hospitals") == 5


# --- Column resolution ---

def test_explicit_column_match():
    assert resolve_measure_column("top 2 by beds", _hospitals_gdf()) == "beds"


def test_role_word_resolves_population():
    gdf = _hospitals_gdf().rename(columns={"beds": "POP2020"})
    assert resolve_measure_column("most populated", gdf) == "POP2020"


def test_role_word_resolves_length():
    assert resolve_measure_column("longest rivers", _rivers_gdf()) == "shape_length"


def test_bare_top_falls_back_to_first_numeric():
    assert resolve_measure_column("top 5", _hospitals_gdf()) == "beds"


# --- Top/bottom parsing ---

def test_top_n_by_column():
    plan = parse_instant("top 2 by beds", _hospitals_gdf())
    assert plan == {"op": "top", "column": "beds", "n": 2}


def test_bottom_n():
    plan = parse_instant("bottom 1 by beds", _hospitals_gdf())
    assert plan["op"] == "bottom" and plan["n"] == 1


def test_bare_largest_is_top_1():
    plan = parse_instant("largest hospital", _hospitals_gdf())
    assert plan["op"] == "top" and plan["n"] == 1


def test_top_without_number_defaults_5():
    plan = parse_instant("top hospitals by beds", _hospitals_gdf())
    assert plan["n"] == 5


# --- Comparisons ---

def test_symbol_comparison():
    plan = parse_instant("beds > 100", _hospitals_gdf())
    assert plan["op"] == ">" and plan["column"] == "beds" and plan["value"] == 100


def test_word_comparison_more_than():
    plan = parse_instant("hospitals with more than 50 beds", _hospitals_gdf())
    assert plan["op"] == ">" and plan["column"] == "beds" and plan["value"] == 50


def test_word_comparison_longer_than_km_converts():
    plan = parse_instant("rivers longer than 6 km", _rivers_gdf())
    assert plan["column"] == "shape_length"
    assert plan["value"] == pytest.approx(6000.0)


def test_non_matching_returns_none():
    assert parse_instant("show hospitals please", _hospitals_gdf()) is None
    assert parse_instant("find schools near Boston", _hospitals_gdf()) is None
    assert parse_instant("", _hospitals_gdf()) is None


# --- Units ---

def test_convert_km_to_meters():
    assert convert_value(6, "km", "shape_length", "length") == pytest.approx(6000.0)


def test_convert_acres_to_sqm():
    assert convert_value(1, "acres", "area", "area") == pytest.approx(4046.86)


def test_convert_respects_column_unit_sqkm():
    assert convert_value(2, "sqkm", "area_sqkm", "area") == pytest.approx(2.0)


def test_unknown_unit_unchanged():
    assert convert_value(5, "furlongs", "beds", "") == 5


# --- Execution ---

def test_execute_top():
    out, info = execute_instant({"op": "top", "column": "beds", "n": 2}, _hospitals_gdf())
    assert out["name"].tolist() == ["City Hospital", "Care Clinic"]
    assert info["matched_count"] == 2 and info["row_ids"] == [0, 1]
    assert "instant" in info["interpretation"]


def test_execute_bottom():
    out, _ = execute_instant({"op": "bottom", "column": "beds", "n": 1}, _hospitals_gdf())
    assert out.iloc[0]["name"] == "Central School"


def test_execute_comparison():
    out, info = execute_instant(
        {"op": ">", "column": "beds", "value": 50}, _hospitals_gdf()
    )
    assert len(out) == 1 and info["row_ids"] == [0]


def test_execute_empty_result_raises():
    with pytest.raises(ValueError, match="No rows"):
        execute_instant({"op": ">", "column": "beds", "value": 9999}, _hospitals_gdf())


def test_execute_unknown_column_raises():
    with pytest.raises(ValueError, match="Unknown column"):
        execute_instant({"op": "top", "column": "ssn", "n": 1}, _hospitals_gdf())


# --- Pipeline ---

def test_query_instant_end_to_end():
    out, info, plan = query_instant("top 1 by beds", _hospitals_gdf())
    assert out.iloc[0]["name"] == "City Hospital"
    assert plan["op"] == "top"


def test_query_instant_fallback_signal():
    assert query_instant("show hospitals", _hospitals_gdf()) == (None, None, None)
