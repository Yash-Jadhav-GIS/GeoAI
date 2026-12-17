"""GeoAgent - Geodata Fetcher Agent

Handles geocoding and feature fetching from external APIs (Nominatim, Overpass).
"""

import inspect
from typing import Dict, Any
from geoagent.core.exceptions import OverpassError


class GeodataResult(Dict[str, Any]):
    """Result container from the fetcher containing geocoded location and features."""
    pass


async def fetch_geodata(
    intent: "geoagent.core.state.StructuredIntent",
    session_id: str = "default"
) -> GeodataResult:
    """
    Fetch geocoded location and matching features for a structured intent.
    
    This runs the geocoding and Overpass fetch steps, returning combined geodata.
    
    Args:
        intent: Parsed structured intent from the interpreter
        session_id: Session identifier for caching/tracking
        
    Returns:
        GeodataResult with location and features
        
    Raises:
        GeoAgentError: If geocoding or feature fetching fails
    """
    from geoagent.services.geocoding import GeocodingService
    from geoagent.services.overpass import (
        OverpassService,
        area_name_from_display,
        is_area_query,
    )
    
    geodata: GeodataResult = {"location": None, "features": [], "geocode_errors": []}
    
    # Step 1: Geocode the location.
    geo_service = GeocodingService()
    try:
        location = geo_service.geocode(intent.location)
        if inspect.isawaitable(location):
            location = await location
        geodata["location"] = location
    except Exception as e:
        geodata["geocode_errors"].append(str(e))
        raise

    # Step 2: Fetch features from Overpass.
    # Region-scoped types (districts/states/...) use area search constrained
    # to the geocoded region name — a radius circle cannot express
    # "only Maharashtra's districts".
    overpass_service = OverpassService()
    try:
        area_name = None
        if is_area_query(intent.feature_types):
            area_name = area_name_from_display(
                geodata["location"].get("display_name"), intent.location
            )
        query = overpass_service.build_query(
            feature_types=intent.feature_types,
            lat=geodata["location"]["lat"],
            lon=geodata["location"]["lon"],
            radius_km=intent.radius_km,
            area_name=area_name,
        )
        raw_features = await overpass_service.fetch_features(query)
        geodata["features"] = overpass_service.format_results(raw_features)
    except Exception as e:
        raise OverpassError(str(e)) from e
    
    return geodata