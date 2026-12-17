"""GeoAgent - EDA (Exploratory Data Analysis) helpers (ported from GeoAI).

Stateless functions that summarize an uploaded GeoDataFrame for display
in the UI stats panel. Never raises — callers degrade gracefully.
"""

from __future__ import annotations

from typing import Any, Dict, List

import geopandas as gpd
import pandas as pd


def summary(gdf: gpd.GeoDataFrame) -> Dict[str, Any]:
    return {
        "rows": len(gdf),
        "columns": list(gdf.columns),
        "num_columns": len(gdf.columns),
        "geom_types": gdf.geometry.geom_type.value_counts().to_dict(),
    }


def column_types(gdf: gpd.GeoDataFrame) -> Dict[str, List[str]]:
    return {
        "numeric": list(gdf.select_dtypes(include=["int64", "float64"]).columns),
        "categorical": list(gdf.select_dtypes(include=["object", "str"]).columns),
        "datetime": list(gdf.select_dtypes(include=["datetime"]).columns),
    }


def missing_values(gdf: gpd.GeoDataFrame) -> pd.DataFrame:
    df = gdf.isnull().sum().reset_index()
    df.columns = ["column", "missing_count"]
    df["missing_pct"] = (df["missing_count"] / len(gdf)) * 100
    return df.sort_values("missing_count", ascending=False)


def geometry_stats(gdf: gpd.GeoDataFrame) -> pd.DataFrame:
    counts = gdf.geometry.geom_type.value_counts().reset_index()
    counts.columns = ["geometry_type", "count"]
    return counts


def numeric_summary(gdf: gpd.GeoDataFrame) -> pd.DataFrame:
    numeric_df = gdf.select_dtypes(include=["int64", "float64"])
    if numeric_df.empty:
        return pd.DataFrame()
    return numeric_df.describe().T.reset_index().rename(columns={"index": "column"})


def categorical_summary(gdf: gpd.GeoDataFrame, col: str) -> pd.DataFrame:
    if col not in gdf.columns or gdf[col].dtype != "object":
        return pd.DataFrame()
    return (
        gdf[col]
        .value_counts()
        .reset_index()
        .rename(columns={"index": col, col: "count"})
        .head(10)
    )


def numeric_distribution(gdf: gpd.GeoDataFrame, col: str) -> pd.Series:
    if col not in gdf.columns or gdf[col].dtype not in ["int64", "float64"]:
        return pd.Series(dtype=float)
    return gdf[col]


def data_preview(gdf: gpd.GeoDataFrame, n: int = 10) -> pd.DataFrame:
    return gdf.head(n)
