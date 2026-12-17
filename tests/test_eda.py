"""Tests for EDA helpers (ported from GeoAI)."""

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from geoagent.services.eda import (
    categorical_summary,
    column_types,
    data_preview,
    geometry_stats,
    missing_values,
    numeric_distribution,
    numeric_summary,
    summary,
)


def _gdf():
    return gpd.GeoDataFrame(
        {
            "name": ["A", "B", None],
            "value": [10, 20, 30],
            "category": ["x", "y", "x"],
        },
        geometry=[Point(0, 0), Point(1, 1), Point(2, 2)],
        crs="EPSG:4326",
    )


def test_summary_keys():
    s = summary(_gdf())
    assert s["rows"] == 3
    assert "value" in s["columns"]
    assert "Point" in s["geom_types"]


def test_column_types():
    ct = column_types(_gdf())
    assert "value" in ct["numeric"]
    assert "name" in ct["categorical"] or "category" in ct["categorical"]


def test_missing_values_detects_null():
    mv = missing_values(_gdf())
    assert isinstance(mv, pd.DataFrame)
    row = mv[mv["column"] == "name"]
    assert int(row["missing_count"].iloc[0]) == 1


def test_geometry_stats_returns_dataframe():
    gs = geometry_stats(_gdf())
    assert "geometry_type" in gs.columns
    assert gs.iloc[0]["geometry_type"] == "Point"


def test_numeric_summary_has_describe_cols():
    ns = numeric_summary(_gdf())
    assert "column" in ns.columns
    assert "mean" in ns.columns


def test_categorical_summary_top_values():
    cs = categorical_summary(_gdf(), "category")
    assert isinstance(cs, pd.DataFrame)
    assert len(cs) <= 10


def test_categorical_summary_unknown_col_empty():
    assert categorical_summary(_gdf(), "nonexistent").empty


def test_numeric_distribution_returns_series():
    nd = numeric_distribution(_gdf(), "value")
    assert isinstance(nd, pd.Series)
    assert len(nd) == 3


def test_numeric_distribution_non_numeric_empty():
    nd = numeric_distribution(_gdf(), "name")
    assert nd.empty


def test_data_preview_n_rows():
    preview = data_preview(_gdf(), n=2)
    assert len(preview) == 2
