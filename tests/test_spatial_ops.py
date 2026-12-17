"""Tests for spatial_ops TOOLS registry and plan executor."""

import geopandas as gpd
import pytest
from shapely.geometry import Point, Polygon

from geoagent.services.spatial_ops import (
    TOOLS,
    area_filter,
    buffer,
    filter_equals,
    filter_greater,
    group_count,
    top_n,
    top_n_by_column,
    top_n_per_group,
)
from geoagent.services.executor import execute_plan


def _gdf():
    return gpd.GeoDataFrame(
        {
            "name": ["A", "B", "C", "D"],
            "category": ["x", "y", "x", "y"],
            "value": [10, 30, 20, 5],
        },
        geometry=[Point(0, 0), Point(1, 1), Point(2, 2), Point(3, 3)],
        crs="EPSG:4326",
    )


def _poly_gdf():
    """Small polygons in EPSG:4326 (degrees); area_filter uses projected m²."""
    return gpd.GeoDataFrame(
        {"name": ["big", "small"]},
        geometry=[
            Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
            Polygon([(0, 0), (0.001, 0), (0.001, 0.001), (0, 0.001)]),
        ],
        crs="EPSG:4326",
    )


# --- spatial_ops ---

def test_filter_equals():
    out = filter_equals(_gdf(), "category", "x")
    assert list(out["name"]) == ["A", "C"]


def test_filter_greater():
    out = filter_greater(_gdf(), "value", 15)
    assert set(out["name"]) == {"B", "C"}


def test_top_n_by_column_desc():
    out = top_n_by_column(_gdf(), "value", n=2)
    assert list(out["name"]) == ["B", "C"]


def test_top_n_by_column_asc():
    out = top_n_by_column(_gdf(), "value", n=2, order="asc")
    assert list(out["name"]) == ["D", "A"]


def test_top_n_alias():
    out = top_n(_gdf(), "value", n=1)
    assert out.iloc[0]["name"] == "B"


def test_group_count_adds_count_column():
    out = group_count(_gdf(), "category")
    assert "count" in out.columns
    assert set(out["count"].unique()) == {2}


def test_area_filter_keeps_large():
    out = area_filter(_poly_gdf(), min_area=1e8)  # 1e8 m² ~ 100 km²
    assert len(out) == 1 and out.iloc[0]["name"] == "big"


def test_buffer_expands_geometry():
    gdf = _gdf().iloc[:1]
    out = buffer(gdf, distance=0.1)
    assert out.geometry.iloc[0].area > 0


def test_top_n_per_group():
    out = top_n_per_group(_gdf(), group_col="category", value_col="value", n=1)
    assert len(out) == 2
    assert set(out["name"]) == {"B", "C"}


def test_tools_registry_complete():
    expected = {
        "filter_equals", "filter_greater", "top_n", "top_n_by_column",
        "group_count", "area_filter", "buffer", "top_n_per_group",
    }
    assert set(TOOLS.keys()) == expected


def test_filter_equals_unknown_column_raises():
    with pytest.raises(ValueError, match="Column not found"):
        filter_equals(_gdf(), "nonexistent", "x")


# --- executor ---

def test_execute_plan_top_n():
    plan = {"tool": "top_n_by_column", "args": {"column": "value", "n": 2}}
    out = execute_plan(plan, _gdf())
    assert isinstance(out, gpd.GeoDataFrame)
    assert len(out) == 2
    assert out.crs.to_epsg() == 4326


def test_execute_plan_filter_equals():
    plan = {"tool": "filter_equals", "args": {"column": "category", "value": "y"}}
    out = execute_plan(plan, _gdf())
    assert set(out["name"]) == {"B", "D"}


def test_execute_plan_invalid_tool_raises():
    with pytest.raises(ValueError, match="Unknown tool"):
        execute_plan({"tool": "explode", "args": {}}, _gdf())


def test_execute_plan_bad_format_raises():
    with pytest.raises(ValueError, match="Invalid plan format"):
        execute_plan({}, _gdf())


def test_execute_plan_empty_result_raises():
    plan = {"tool": "filter_greater", "args": {"column": "value", "value": 9999}}
    with pytest.raises(ValueError, match="No results found"):
        execute_plan(plan, _gdf())
