"""Adapter from the pipeline's GeoJSON+bbox payload to a Folium map.

The existing frontend renders Folium HTML, while the MongoDB-inspired
pipeline returns raw GeoJSON + bbox. This bridges the two without changing
either contract: ``map.fitBounds(bbox_leaflet)`` equivalent via ``fit_bounds``.
"""

from __future__ import annotations

from typing import Any, Dict

from geoagent.agents.visualizer import BASEMAP_TILES, build_base_map


def payload_to_folium_html(
    payload: Dict[str, Any], tiles: str = "OpenStreetMap", default_zoom: int = 12
) -> str:
    import folium

    # Use the shared basemap resolver so UI and backend stay in sync.
    tiles_key = BASEMAP_TILES.get(tiles, "OpenStreetMap")

    box = payload.get("bbox_leaflet")
    if box and not payload.get("bbox_degenerate"):
        center = [(box[0][0] + box[1][0]) / 2, (box[0][1] + box[1][1]) / 2]
        fmap = folium.Map(location=center, zoom_start=default_zoom, tiles=tiles_key)
        fmap.fit_bounds(box)
    elif box:
        fmap = folium.Map(location=box[0], zoom_start=default_zoom, tiles=tiles_key)
    else:
        fmap = folium.Map(location=[20.0, 0.0], zoom_start=2, tiles=tiles_key)

    folium.GeoJson(
        payload.get("geojson") or {"type": "FeatureCollection", "features": []},
        name="results",
    ).add_to(fmap)
    folium.LayerControl().add_to(fmap)
    return fmap.get_root().render()
