"""GeoAgent - Constants and Enums"""

from enum import Enum


class LLMProvider(str, Enum):
    """Available LLM providers."""
    GEMINI = "gemini"
    GROQ = "groq"
    OPENROUTER = "openrouter"


class QueryStatus(str, Enum):
    """Status of query processing."""
    SUCCESS = "success"
    CLARIFICATION_NEEDED = "clarification_needed"
    ERROR = "error"


class FeatureType(str, Enum):
    """Common feature types for geospatial queries."""
    SCHOOL = "school"
    HOSPITAL = "hospital"
    PARK = "park"
    SHOP = "shop"
    RESTAURANT = "restaurant"
    PHARMACY = "pharmacy"
    AMENITY = "amenity"  # Generic Overpass amenity type


class MapMarkerColor(str, Enum):
    """Colors for map markers by feature type."""
    SCHOOL = "#FF0000"    # Red
    HOSPITAL = "#0000FF"  # Blue
    PARK = "#00FF00"      # Green
    SHOP = "#FFFF00"      # Yellow
    RESTAURANT = "#FFA500" # Orange
    PHARMACY = "#800080"  # Purple
    AMENITY = "#808080"   # Gray


class SpatialOperation(str, Enum):
    """Spatial operations supported by the analyst."""
    BUFFER = "buffer"
    INTERSECT = "intersect"
    NEAREST = "nearest"
    ROUTE = "route"


# Error messages for user-friendly output
USER_FRIENDLY_ERRORS = {
    "geocode_failed": "Could not find the location you mentioned. Please check the spelling and try again.",
    "no_results_found": "No results found within the specified radius. Try widening the search area.",
    "llm_timeout": "The AI assistant took too long to respond. Please try again or rephrase your query.",
    "overpass_rate_limited": "Too many requests to the geospatial service. Please wait a moment and try again.",
}

# Radius constraints for geospatial queries
DEFAULT_RADIUS_KM = 5.0
MIN_RADIUS_KM = 0.5
MAX_RADIUS_KM = 50.0