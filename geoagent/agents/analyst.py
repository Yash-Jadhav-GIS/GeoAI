"""GeoAgent - Spatial Analyst Agent

Performs spatial operations (buffers, joins, distance calculations) using
GeoPandas and Shapely.
"""

from pyproj import Geod
from shapely.geometry import Point
from typing import Dict, Any, List

_GEOD = Geod(ellps="WGS84")


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Geodesic distance in km between two WGS84 points."""
    _, _, dist_m = _GEOD.inv(lon1, lat1, lon2, lat2)
    return abs(dist_m) / 1000.0


async def spatial_analyst(
    geodata: Dict[str, Any],
    features: List[Dict[str, Any]],
    intent: "geoagent.core.state.StructuredIntent"
) -> Dict[str, Any]:
    """
    Perform spatial analysis on fetched features.
    
    Supports operations:
    - Buffer around the query location
    - Distance calculations to features
    - Feature counting and ranking
    
    Args:
        geodata: Geocoded location and features from the fetcher
        features: Raw feature list from Overpass
        intent: Structured intent from interpreter
        
    Returns:
        Dict with analysis results including buffers, distances, counts
    """
    location = geodata.get("location", {})
    lat = location.get("lat", 0)
    lon = location.get("lon", 0)
    
    radius_km = intent.radius_km
    
    # Create a point geometry
    point = Point(lon, lat)

    # Create a buffer around the point
    # Convert km to degrees approximately (1 degree ≈ 111 km at equator)
    buffer_degrees = radius_km / 111.0
    buffer_geom = point.buffer(buffer_degrees)

    # Analyze features
    analyzed = {
        "location": {"lat": lat, "lon": lon},
        "buffer_geometry": {
            "type": "Polygon",
            "coordinates": [list(buffer_geom.exterior.coords)]
        },
        "feature_count": len(features),
        "features_by_type": {},
        "average_distance": None,
        "nearest_feature": None,
    }

    # Group features by type and calculate distances
    type_distances: Dict[str, List[float]] = {}

    for feature in features:
        feat_name = feature.get("name", "Unnamed")
        feat_type = feature.get("type", "unknown")
        feat_lat = feature.get("lat", 0)
        feat_lon = feature.get("lon", 0)

        distance_km = _distance_km(lat, lon, feat_lat, feat_lon)

        # Group by type
        if feat_type not in type_distances:
            type_distances[feat_type] = []
        type_distances[feat_type].append(distance_km)

        # Track nearest feature
        current_best = analyzed["nearest_feature"]
        if current_best is None or distance_km < current_best.get("distance_km", float("inf")):
            analyzed["nearest_feature"] = {
                "name": feat_name,
                "type": feat_type,
                "distance_km": round(distance_km, 2),
                "lat": feat_lat,
                "lon": feat_lon,
            }
    
    # Calculate average distances per type
    for feat_type, distances in type_distances.items():
        analyzed["features_by_type"][feat_type] = {
            "count": len(distances),
            "average_distance_km": round(sum(distances) / len(distances), 2),
            "min_distance_km": round(min(distances), 2),
            "max_distance_km": round(max(distances), 2),
        }
    
    # Calculate overall average distance
    if type_distances:
        all_distances = [d for distances in type_distances.values() for d in distances]
        analyzed["average_distance"] = round(sum(all_distances) / len(all_distances), 2)
    else:
        analyzed["average_distance"] = 0.0
    
    return analyzed