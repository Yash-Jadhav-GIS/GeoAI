"""GeoAgent - Visualizer Agent

Creates Folium map visualization, generates LLM summary, and formats results table.
"""

from typing import Dict, Any, List, Optional, Tuple
import folium


BASEMAP_TILES = {
    "OpenStreetMap": "OpenStreetMap",
    # Kept for v1 request compatibility. They are not offered in the new
    # selector because current Folium warns that Carto may require an API key.
    "CartoDB.Positron": "CartoDB.Positron",
    "CartoDB.DarkMatter": "CartoDB.DarkMatter",
    "Esri.WorldStreetMap": "Esri.WorldStreetMap",
    "Esri.WorldImagery": "Esri.WorldImagery",
    "Esri.WorldTopoMap": "Esri.WorldTopoMap",
    "OpenTopoMap": "OpenTopoMap",
}

# These provider aliases are maintained by Folium and render as Leaflet tile
# layers.  Keeping the catalogue here gives Streamlit and API-generated maps
# the same choices without adding a browser-only dependency.
BASEMAP_LABELS = {
    "OpenStreetMap": "OpenStreetMap",
    "Esri.WorldStreetMap": "Esri Streets",
    "Esri.WorldImagery": "Esri Satellite",
    "Esri.WorldTopoMap": "Esri Topographic",
    "OpenTopoMap": "OpenTopoMap",
}

def build_base_map(lat: float, lon: float, zoom_start: int = 10, tiles: str = "OpenStreetMap") -> "folium.Map":
    """Create a map with switchable Leaflet basemaps.

    The requested provider is visible initially; all providers are available
    through Leaflet's standard layer-control button in the upper-right corner.
    """
    tiles_key = tiles if tiles in BASEMAP_TILES else "OpenStreetMap"
    folium_map = folium.Map(
        location=[lat, lon],
        zoom_start=zoom_start,
        tiles=None,
        control_scale=True,
    )
    for provider, label in BASEMAP_LABELS.items():
        folium.TileLayer(
            tiles=BASEMAP_TILES[provider],
            name=label,
            overlay=False,
            control=True,
            show=provider == tiles_key,
        ).add_to(folium_map)
    # Existing v1 clients may still request a Carto provider. Preserve that
    # behavior without promoting it in the credential-free layer selector.
    if tiles_key not in BASEMAP_LABELS:
        folium.TileLayer(
            tiles=BASEMAP_TILES[tiles_key],
            name=tiles_key,
            overlay=False,
            control=True,
            show=True,
        ).add_to(folium_map)
    folium.LayerControl(collapsed=True).add_to(folium_map)
    return folium_map


def add_geojson_layer(
    folium_map: "folium.Map",
    geojson_dict: Dict[str, Any],
    layer_name: str = "Uploaded data",
    tooltip_fields: Optional[List[str]] = None,
    highlight_color: Optional[str] = None,
) -> "folium.Map":
    """Overlay an arbitrary GeoJSON FeatureCollection on a Folium map.

    Handles Point / LineString / Polygon (and Multi* variants) generically.
    Popups/tooltips expose *all* feature properties so any attribute schema
    (hospitals, schools, rivers, roads, boundaries, ...) is visible.

    Two stable styles (base layer never changes across queries; the caller
    rebuilds the map each run from the unchanged upload + new matches):
    - base (no highlight_color): single color, TRANSPARENT polygons
      (outer line only), thin lines, hollow circle points.
    - matches (highlight_color): different color, FILLED polygons and
      solid circle points, thicker lines.

    Pass highlight_color (e.g. "#D32F2F") to render the matches layer.
    """
    if not geojson_dict or not geojson_dict.get("features"):
        return folium_map

    base = "#1F6F54"
    color = highlight_color or base
    is_highlight = highlight_color is not None

    features = geojson_dict.get("features", []) or []

    def _point_coords(geom: Dict[str, Any]):
        """Yield (lon, lat) for Point and MultiPoint geometries."""
        coords = (geom or {}).get("coordinates") or []
        if (geom or {}).get("type") == "MultiPoint":
            for pair in coords:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    yield pair[0], pair[1]
        elif (geom or {}).get("type") == "Point":
            if len(coords) >= 2:
                yield coords[0], coords[1]

    def _popup_text(props: Dict[str, Any]) -> str:
        return "<br>".join(f"<b>{k}:</b> {v}" for k, v in (props or {}).items())

    # Points render as styled circles (never default blue pins, so the
    # layer keeps its single color); lines/polygons go through GeoJson.
    point_features = []
    other_features = []
    for feat in features:
        geom_type = ((feat or {}).get("geometry") or {}).get("type", "")
        (point_features if geom_type in ("Point", "MultiPoint")
         else other_features).append(feat)

    if other_features:
        sample_props: Dict[str, Any] = {}
        for feat in other_features:
            props = (feat or {}).get("properties") or {}
            if isinstance(props, dict) and props:
                sample_props = props
                break
        fields = tooltip_fields or sorted(sample_props.keys())

        def _style(_feature: Dict[str, Any]) -> Dict[str, Any]:
            geom_type = ((_feature or {}).get("geometry") or {}).get("type", "")
            if geom_type in ("LineString", "MultiLineString"):
                return {"color": color,
                        "weight": 5 if is_highlight else 3, "opacity": 0.95}
            if geom_type in ("Polygon", "MultiPolygon"):
                if is_highlight:
                    return {"color": color, "weight": 2,
                            "fillColor": color, "fillOpacity": 0.35}
                return {"color": color, "weight": 2, "fill": False}
            return {}

    # Always register the named layer (even points-only, which render as
    # circles below) so LayerControl toggles "Uploaded data"/"Matches".
    layer = folium.GeoJson(
        {"type": "FeatureCollection", "features": other_features},
        name=layer_name,
        style_function=_style if other_features else None,
    )
    if other_features and fields:
        folium.GeoJsonTooltip(fields=fields, sticky=True).add_to(layer)
        folium.GeoJsonPopup(
            fields=fields,
            aliases=[f"{f}:" for f in fields],
            max_width=300,
        ).add_to(layer)
    layer.add_to(folium_map)

    for feat in point_features:
        props = (feat or {}).get("properties") or {}
        popup = _popup_text(props) if isinstance(props, dict) else ""
        for lon, lat in _point_coords((feat or {}).get("geometry") or {}):
            if is_highlight:
                folium.CircleMarker(
                    location=[lat, lon],
                    radius=8,
                    color=color,
                    weight=2,
                    fill=True,
                    fill_color=color,
                    fill_opacity=0.9,
                    popup=popup or layer_name,
                ).add_to(folium_map)
            else:
                folium.CircleMarker(
                    location=[lat, lon],
                    radius=6,
                    color=color,
                    weight=2,
                    fill=False,
                    popup=popup or layer_name,
                ).add_to(folium_map)

    # Folium renders the layer control where it was added. Keep it after the
    # overlay declarations so its JavaScript never references an undefined layer.
    for child in list(folium_map._children.values()):
        if isinstance(child, folium.LayerControl):
            folium_map._children.pop(child.get_name(), None)
            child.add_to(folium_map)

    return folium_map


async def visualize_results(
    analysis_result: Dict[str, Any],
    geodata: Dict[str, Any],
    features: List[Dict[str, Any]],
    overlay_geojson: Optional[Dict[str, Any]] = None,
    with_provider: bool = False,
) -> tuple:
    """
    Create Folium map visualization and results table data.

    Args:
        analysis_result: Results from the spatial analyst
        geodata: Geocoded location data
        features: Feature list from Overpass (legacy point-dict format)
        overlay_geojson: Optional arbitrary GeoJSON (uploaded file) to overlay.
            May contain points, lines and/or polygons with any attributes.

    Returns:
        (map_html, summary, table_data), or a 4-tuple with the LLM provider
        label appended when ``with_provider`` is True.
    """
    lat = geodata.get("location", {}).get("lat", 0)
    lon = geodata.get("location", {}).get("lon", 0)

    m = build_base_map(lat, lon, zoom_start=10)

    if overlay_geojson:
        m = add_geojson_layer(m, overlay_geojson, layer_name="Uploaded data")
    
    # Add location marker
    folium.Marker(
        [lat, lon],
        popup="Query Location",
        icon=folium.Icon(color="red", icon="map-marker", prefix="fa")
    ).add_to(m)
    
    # Add buffer polygon
    if "buffer_geometry" in analysis_result:
        buffer_coords = analysis_result["buffer_geometry"].get("coordinates", [[[]]])[0]
        if buffer_coords:
            folium.Polygon(
                locations=[[c[1], c[0]] for c in buffer_coords if len(c) >= 2],
                color="#1F6F54",
                fill=True,
                fill_color="#1F6F54",
                fill_opacity=0.1,
                popup=f"Search radius ({analysis_result.get('feature_count', 0)} features)"
            ).add_to(m)
    
    # Add feature markers color-coded by type
    _FOLIUM_COLORS = {
        "school": "red",
        "hospital": "blue",
        "park": "green",
        "shop": "orange",
        "restaurant": "orange",
        "pharmacy": "purple",
    }

    for feature in features:
        feat_type = feature.get("type", "amenity")
        color = _FOLIUM_COLORS.get(feat_type, "gray")

        folium.Marker(
            [feature.get("lat", lat), feature.get("lon", lon)],
            popup=feature.get("name", "Unnamed"),
            icon=folium.Icon(color=color, icon="info-sign")
        ).add_to(m)
    
    # Convert map to HTML
    map_html = m._repr_html_()
    
    # Format table data
    table_data = []
    feature_count = analysis_result.get("feature_count", 0)
    
    # Group features by type for table. Accepts both shapes:
    # analyst form {type: {count, ...}} and merged multi-fetch form {type: [rows]}.
    features_by_type = analysis_result.get("features_by_type", {})

    for feat_type, info in features_by_type.items():
        if isinstance(info, dict):
            table_data.append({
                "type": feat_type,
                "count": info.get("count", 0),
                "avg_distance_km": info.get("average_distance_km", 0),
                "min_distance_km": info.get("min_distance_km", 0),
                "max_distance_km": info.get("max_distance_km", 0),
            })
        else:
            rows = info if isinstance(info, list) else []
            table_data.append({
                "type": feat_type,
                "count": len(rows),
                "avg_distance_km": 0,
                "min_distance_km": 0,
                "max_distance_km": 0,
            })
    
    # Add nearest feature if available
    if analysis_result.get("nearest_feature"):
        nearest = analysis_result["nearest_feature"]
        table_data.insert(0, {
            "name": nearest.get("name", ""),
            "type": nearest.get("type", ""),
            "distance_km": nearest.get("distance_km", 0),
        })
    
    # Generate LLM summary
    summary, provider = await _generate_summary(analysis_result, geodata, features)

    if with_provider:
        return map_html, summary, table_data, provider
    return map_html, summary, table_data


async def _generate_summary(
    analysis_result: Dict[str, Any],
    geodata: Dict[str, Any],
    features: List[Dict[str, Any]]
) -> Tuple[str, str]:
    """Generate a natural language summary and return it with its provider."""
    from geoagent.core.llm import generate_summary_with_provider
    try:
        table_data = [
            {"name": f.get("name", ""), "type": f.get("type", ""),
             "lat": f.get("lat"), "lon": f.get("lon")}
            for f in features[:20]
        ]
        return await generate_summary_with_provider(analysis_result, table_data, geodata)
    except Exception:
        location = geodata.get("location", {})
        feature_count = analysis_result.get("feature_count", 0)
        nearest = analysis_result.get("nearest_feature") or {}
        if feature_count > 0:
            parts = [f"Found {feature_count} features near the location."]
            if nearest:
                parts.append(
                    f"Nearest: {nearest.get('name', 'a feature')} "
                    f"({nearest.get('type', '')}), "
                    f"{nearest.get('distance_km', 0):.2f} km away."
                )
            return " ".join(parts), "fallback"
        return "No features found within the search radius. Try expanding the search area.", "fallback"


def feat_type_display(feat_type: str) -> str:
    """Format feature type for display in human-readable text."""
    mapping = {
        "school": "schools",
        "hospital": "hospitals",
        "park": "parks",
        "shop": "shops",
        "restaurant": "restaurants",
        "pharmacy": "pharmacies",
    }
    return mapping.get(feat_type, feat_type)
