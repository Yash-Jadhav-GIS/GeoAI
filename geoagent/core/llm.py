"""GeoAgent - Core LLM Module

Handles LLM calls for query interpretation and summary generation with fallback support.
"""

from typing import List, Dict, Any, Tuple

from geoagent.core.llm_chain import complete as llm_complete
from geoagent.core.exceptions import LLMError


async def generate_summary(
    analysis_result: Dict[str, Any],
    table_data: List[Dict[str, Any]],
    geodata: Dict[str, Any]
) -> str:
    """
    Generate a natural language summary of query results using LLM.

    Uses the central chain: Groq keys 1-4 rotate on failure, Gemini last.

    Args:
        analysis_result: Spatial analysis results
        table_data: Formatted results table data
        geodata: Geocoded location data

    Returns:
        Natural language summary string
    """
    summary, _provider = await generate_summary_with_provider(
        analysis_result, table_data, geodata
    )
    return summary


async def generate_summary_with_provider(
    analysis_result: Dict[str, Any],
    table_data: List[Dict[str, Any]],
    geodata: Dict[str, Any]
) -> Tuple[str, str]:
    """Like generate_summary but also returns the provider label used.

    Returns (summary, provider) where provider is e.g. "groq-2", "gemini",
    or "fallback" when every LLM failed and the template was used.
    """
    import json as _json

    from geoagent.prompts import render_prompt

    location = geodata.get("location", {})
    lat = location.get("lat", 0)
    lon = location.get("lon", 0)

    # Build context from analysis
    feature_count = analysis_result.get("feature_count", 0)
    nearest = analysis_result.get("nearest_feature", {}) or {}
    avg_distance = analysis_result.get("average_distance", 0)

    prompt = render_prompt(
        "summary_gemini",
        lat=lat,
        lon=lon,
        feature_count=feature_count,
        nearest_name=nearest.get("name", "N/A"),
        nearest_type=nearest.get("type", "N/A"),
        nearest_distance_km=nearest.get("distance_km", 0),
        avg_distance_km=avg_distance,
        table_json=_json.dumps(table_data, default=str),
    )

    try:
        result = llm_complete(
            [{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=500,
        )
        return result.text.strip(), result.provider
    except LLMError as e:
        print(f"LLM chain failed: {e}")

    # Return basic fallback summary
    return _generate_fallback_summary(analysis_result, geodata), "fallback"


def _generate_fallback_summary(
    analysis_result: Dict[str, Any],
    geodata: Dict[str, Any]
) -> str:
    """Generate a basic fallback summary without LLM."""
    location = geodata.get("location", {})
    lat = location.get("lat", 0)
    lon = location.get("lon", 0)
    feature_count = analysis_result.get("feature_count", 0)
    
    if feature_count > 0:
        return f"Found {feature_count} features near location ({lat:.4f}, {lon:.4f})."
    else:
        return f"No features found near location ({lat:.4f}, {lon:.4f}). Try expanding the search radius."