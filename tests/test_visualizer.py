"""Tests for generic visualizer (any geometry, any attributes)."""

import asyncio

import folium
import pytest

from geoagent.agents.visualizer import (
    add_geojson_layer,
    build_base_map,
    visualize_results,
)


@pytest.fixture(autouse=True)
def _offline_summary(monkeypatch):
    """Keep summary assertions deterministic — no LLM call in map tests."""

    async def fake_summary(analysis_result, table_data, geodata):
        return "Found 1 features near City Hospital and Boston Latin.", "test-llm"

    monkeypatch.setattr(
        "geoagent.core.llm.generate_summary_with_provider", fake_summary
    )


def _sample_overlay():
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
                "properties": {"name": "City Hospital", "beds": 120},
            },
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": [[77.0, 28.5], [77.5, 28.9]]},
                "properties": {"name": "NH-44", "type": "highway"},
            },
            {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[77.0, 28.0], [78.0, 28.0], [78.0, 29.0], [77.0, 29.0], [77.0, 28.0]]]},
                "properties": {"district": "Central"},
            },
        ],
    }


def test_build_base_map_is_folium_map():
    # Regression test: visualizer used folium.map.Map which does not exist.
    m = build_base_map(28.6, 77.2)
    assert isinstance(m, folium.Map)


def test_add_geojson_layer_handles_all_geometry_types():
    m = build_base_map(28.6, 77.2)
    m = add_geojson_layer(m, _sample_overlay(), layer_name="Uploaded data")
    html = m.get_root().render()
    assert "Uploaded data" in html
    assert "City Hospital" in html
    assert "NH-44" in html
    assert "Central" in html
    assert html.index("var geo_json_") < html.index("L.control.layers")


def test_add_geojson_layer_empty_is_noop():
    m = build_base_map(28.6, 77.2)
    n_children_before = len(m._children)
    m2 = add_geojson_layer(m, {"type": "FeatureCollection", "features": []})
    assert m2 is m
    # No GeoJson / LayerControl children should be added for empty input.
    assert len(m2._children) == n_children_before
    assert not any(isinstance(c, folium.GeoJson) for c in m2._children.values())


def test_visualize_results_returns_three_tuple_with_overlay():
    geodata = {"location": {"lat": 28.6, "lon": 77.2}}
    analysis = {
        "feature_count": 1,
        "nearest_feature": {"name": "City Hospital", "type": "hospital", "distance_km": 0.5},
        "features_by_type": {"hospital": {"count": 1}},
    }
    features = [{"name": "City Hospital", "type": "hospital", "lat": 28.6, "lon": 77.2}]
    out = asyncio.run(
        visualize_results(analysis, geodata, features, overlay_geojson=_sample_overlay())
    )
    assert isinstance(out, tuple) and len(out) == 3
    map_html, summary, table = out
    assert "City Hospital" in map_html
    assert "NH-44" in map_html  # overlay line rendered
    assert "Found 1 features" in summary
    assert isinstance(table, list)


def test_visualize_results_legacy_points_still_work():
    geodata = {"location": {"lat": 42.36, "lon": -71.06}}
    analysis = {
        "feature_count": 1,
        "nearest_feature": {"name": "Boston Latin", "type": "school", "distance_km": 0.2},
        "features_by_type": {"school": {"count": 1}},
    }
    features = [{"name": "Boston Latin", "type": "school", "lat": 42.362, "lon": -71.06}]
    map_html, summary, table = asyncio.run(visualize_results(analysis, geodata, features))
    assert "Boston Latin" in map_html
    assert "Boston Latin" in summary


def test_base_layer_single_color_transparent_no_default_pins():
    m = add_geojson_layer(build_base_map(28.6, 77.2), _sample_overlay())
    html = m.get_root().render()
    # Points are styled circles (lat, lon order), never default blue pins.
    assert "circleMarker" in html
    assert "[28.6, 77.2]" in html
    assert "marker-icon" not in html
    # Base color throughout, polygons transparent (outer line only).
    assert "#1F6F54" in html
    assert '"fill": false' in html


def test_highlight_layer_distinct_filled_red():
    m = add_geojson_layer(build_base_map(28.6, 77.2), _sample_overlay(),
                          layer_name="Matches", highlight_color="#D32F2F")
    html = m.get_root().render()
    assert "Matches" in html
    assert "#D32F2F" in html
    assert '"radius": 8' in html
    assert '"fillOpacity": 0.9' in html
    assert "City Hospital" in html  # popup values preserved


def test_multipoint_renders_all_vertices():
    overlay = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "MultiPoint",
                         "coordinates": [[77.2, 28.6], [77.3, 28.61]]},
            "properties": {"name": "Booths"},
        }],
    }
    m = add_geojson_layer(build_base_map(28.6, 77.2), overlay,
                          layer_name="Matches", highlight_color="#D32F2F")
    html = m.get_root().render()
    assert "[28.6, 77.2]" in html and "[28.61, 77.3]" in html
