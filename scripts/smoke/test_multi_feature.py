"""Test multi-feature parsing."""

from geoagent.core.state import StructuredIntent
import json

test_cases = [
    '{"location": "Boston, MA", "feature_types": ["school", "hospital"], "radius_km": 5, "filters": {}, "sort_by": "distance"}',
    '{"location": "New York City", "feature_types": ["park", "restaurant", "pharmacy"], "radius_km": 3, "filters": {}, "sort_by": "name"}',
    '{"location": "Chicago", "feature_types": [], "radius_km": 10, "filters": {}, "sort_by": None}',
]

for i, tc in enumerate(test_cases, 1):
    parsed = json.loads(tc)
    intent = StructuredIntent(
        location=parsed.get("location", ""),
        feature_types=parsed.get("feature_types", []) or [],
        radius_km=parsed.get("radius_km", 5.0),
        filters=parsed.get("filters", {}),
        sort_by=parsed.get("sort_by"),
    )
    print(f"Test {i}: location={intent.location}, features={intent.feature_types}, radius={intent.radius_km}km")