"""GeoAgent - Display helpers for map rendering (never touch query data).

Large uploads (e.g. 755 district polygons at survey resolution) serialize to
multi-MB Folium HTML that freezes the browser tab. These helpers produce a
lightweight DISPLAY-ONLY copy: simplified geometries, identical attributes.
Query results, tables, and exports always use the full-resolution data.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# ~500m at the equator: district/state shapes stay recognizable while
# vertex counts collapse by 90%+.
MAP_SIMPLIFY_TOLERANCE = 0.005


def simplify_geojson_for_map(
    geojson: Optional[Dict[str, Any]],
    tolerance: float = MAP_SIMPLIFY_TOLERANCE,
) -> Optional[Dict[str, Any]]:
    """Return a simplified display copy of a FeatureCollection.

    Points pass through untouched; lines/polygons are simplified with
    topology preserved. Never raises — any failure returns the original.
    """
    if not geojson or not geojson.get("features"):
        return geojson
    try:
        import json as _json
        import warnings

        import geopandas as gpd

        gdf = gpd.GeoDataFrame.from_features(geojson["features"])
        if gdf.empty or "geometry" not in gdf.columns:
            return geojson
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            simple = gdf.geometry.simplify(tolerance, preserve_topology=True)
        # Guard against degenerate collapse (empty geometries).
        if simple.is_empty.all():
            return geojson
        out = gdf.copy()
        out["geometry"] = simple.values
        # via to_json so NaN -> null stays valid JSON.
        return _json.loads(out.to_json())
    except Exception:
        return geojson
