"""GeoAgent - Safe plan executor (ported from GeoAI).

Executes a tool plan dict against a GeoDataFrame with full geometry and
CRS safety checks. Used by the upload query path as an alternative to
the instant_query / nl_filter / nl_sql pipeline when a structured plan
is already available (e.g. from a slash command or direct API call).
"""

from __future__ import annotations

import geopandas as gpd

from geoagent.services.spatial_ops import TOOLS


def execute_plan(plan: dict, gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Execute a tool plan safely on a GeoDataFrame.

    plan format: {"tool": "<name>", "args": {<kwargs>}}
    Raises ValueError with a user-friendly message on any failure.
    """
    if not plan or "tool" not in plan or "args" not in plan:
        raise ValueError("Invalid plan format — expected {tool, args}.")

    tool_name = plan["tool"]
    args = plan["args"]

    if tool_name not in TOOLS:
        raise ValueError(f"Unknown tool: {tool_name!r}. Available: {sorted(TOOLS)}")

    try:
        result = TOOLS[tool_name](gdf, **args)
    except Exception as exc:
        raise ValueError(f"Tool '{tool_name}' failed: {exc}") from exc

    if result is None:
        raise ValueError(f"Tool '{tool_name}' returned None.")

    if not isinstance(result, gpd.GeoDataFrame):
        try:
            result = gpd.GeoDataFrame(
                result,
                geometry=gdf.geometry.loc[result.index]
                if hasattr(result, "index")
                else gdf.geometry,
            )
        except Exception as exc:
            raise ValueError(f"Result cannot be converted to GeoDataFrame: {exc}") from exc

    if "geometry" not in result.columns:
        raise ValueError("No geometry column in result.")

    result = result[result.geometry.notnull()].copy()

    try:
        result["geometry"] = result["geometry"].buffer(0)
    except Exception:
        pass

    if result.empty:
        raise ValueError("No results found for this query.")

    try:
        if result.crs is None:
            result = result.set_crs(gdf.crs)
        result = result.to_crs(4326)
    except Exception as exc:
        raise ValueError(f"CRS transformation failed: {exc}") from exc

    return result
