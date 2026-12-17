"""GeoAgent - Spatial operations tool registry (ported from GeoAI).

Deterministic GeoPandas operations used by the plan executor.
All functions accept a GeoDataFrame as first arg and return a GeoDataFrame.
"""

from __future__ import annotations

import geopandas as gpd


def _validate_column(gdf: gpd.GeoDataFrame, column: str) -> None:
    if column not in gdf.columns:
        raise ValueError(f"Column not found: {column!r}")


def filter_equals(gdf: gpd.GeoDataFrame, column: str, value) -> gpd.GeoDataFrame:
    _validate_column(gdf, column)
    return gdf[gdf[column] == value].copy()


def filter_greater(gdf: gpd.GeoDataFrame, column: str, value) -> gpd.GeoDataFrame:
    _validate_column(gdf, column)
    return gdf[gdf[column] > float(value)].copy()


def top_n_by_column(
    gdf: gpd.GeoDataFrame, column: str, n: int = 5, order: str = "desc"
) -> gpd.GeoDataFrame:
    _validate_column(gdf, column)
    n = int(n)
    if order == "asc":
        return gdf.nsmallest(n, column).copy()
    return gdf.nlargest(n, column).copy()


def top_n(gdf: gpd.GeoDataFrame, column: str, n: int = 5) -> gpd.GeoDataFrame:
    return top_n_by_column(gdf, column, n, order="desc")


def group_count(gdf: gpd.GeoDataFrame, column: str) -> gpd.GeoDataFrame:
    _validate_column(gdf, column)
    df = gdf.groupby(column).size().reset_index(name="count")
    return gdf.merge(df, on=column, how="left")


def area_filter(gdf: gpd.GeoDataFrame, min_area: float) -> gpd.GeoDataFrame:
    projected = gdf.to_crs(3857)
    mask = projected.geometry.area > float(min_area)
    return gdf[mask].copy()


def buffer(gdf: gpd.GeoDataFrame, distance: float) -> gpd.GeoDataFrame:
    gdf_copy = gdf.copy()
    projected = gdf_copy.to_crs(3857)
    projected["geometry"] = projected.geometry.buffer(float(distance))
    return projected.to_crs(4326)


def top_n_per_group(
    gdf: gpd.GeoDataFrame, group_col: str, value_col: str, n: int = 5
) -> gpd.GeoDataFrame:
    _validate_column(gdf, group_col)
    _validate_column(gdf, value_col)
    return (
        gdf.sort_values(value_col, ascending=False)
        .groupby(group_col)
        .head(int(n))
        .copy()
    )


TOOLS = {
    "filter_equals": filter_equals,
    "filter_greater": filter_greater,
    "top_n": top_n,
    "top_n_by_column": top_n_by_column,
    "group_count": group_count,
    "area_filter": area_filter,
    "buffer": buffer,
    "top_n_per_group": top_n_per_group,
}
