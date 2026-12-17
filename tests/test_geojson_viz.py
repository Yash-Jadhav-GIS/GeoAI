"""Tests for display-only map simplification (query data untouched)."""

import geopandas as gpd
import pytest
from shapely.geometry import Point, Polygon

from geoagent.services.geojson_viz import simplify_geojson_for_map


def _dense_polygon(n=200):
    import math

    ring = [(math.cos(i / n * 6.2832), math.sin(i / n * 6.2832)) for i in range(n)]
    ring.append(ring[0])
    return Polygon(ring)


def _fc():
    gdf = gpd.GeoDataFrame(
        {"name": ["A", "B"]},
        geometry=[_dense_polygon(), Point(77.2, 28.6)],
        crs="EPSG:4326",
    )
    import json as _json

    return _json.loads(gdf.to_json())


def _count_coords(geojson):
    total = 0

    def walk(g):
        nonlocal total
        if isinstance(g, list):
            if g and isinstance(g[0], (int, float)):
                total_inner = len(g)
                return total_inner
            return sum(walk(x) for x in g)
        return 0

    for feat in geojson["features"]:
        geom = (feat or {}).get("geometry") or {}
        total += walk(geom.get("coordinates", []))
    return total


def test_simplification_reduces_vertices_keeps_props():
    fc = _fc()
    before = _count_coords(fc)
    out = simplify_geojson_for_map(fc)
    assert _count_coords(out) < before
    assert [f["properties"]["name"] for f in out["features"]] == ["A", "B"]
    assert out["features"][1]["geometry"]["type"] == "Point"


def test_empty_and_none_passthrough():
    assert simplify_geojson_for_map(None) is None
    assert simplify_geojson_for_map({"type": "FeatureCollection", "features": []}) == {
        "type": "FeatureCollection", "features": []}


def test_garbage_returns_original():
    bad = {"type": "FeatureCollection", "features": [{"nope": 1}]}
    assert simplify_geojson_for_map(bad) == bad


def test_output_is_json_serializable():
    import json as _json

    gdf = gpd.GeoDataFrame(
        {"v": [float("nan")]}, geometry=[Point(0, 0)], crs="EPSG:4326"
    )
    out = simplify_geojson_for_map(_json.loads(gdf.to_json()))
    _json.dumps(out)  # must not raise
