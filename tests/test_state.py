"""Tests for GeoAgent state schema."""

import pytest
from geoagent.core.state import GraphState, StructuredIntent


class TestGraphState:
    """Test LangGraph state initialization."""

    def test_graph_state_defaults(self):
        """GraphState should have all required fields with defaults."""
        state = GraphState(raw_query="test query")
        assert state.raw_query == "test query"
        assert state.structured_intent is None
        assert state.geodata is None
        assert state.analysis_result is None
        assert state.map_html is None
        assert state.summary is None
        assert state.errors == []
        assert state.table == []
        assert state.provider_used == ""
        assert state.clarification_needed is False

    def test_graph_state_full(self):
        """GraphState should accept all fields."""
        state = GraphState(
            raw_query="find schools near Boston",
            structured_intent={"location": "Boston", "feature_types": ["school"]},
            geodata={"lat": 42.3601, "lon": -71.0589},
            analysis_result={"count": 5},
            map_html="<map>...</map>",
            summary="Found 5 schools",
            errors=[],
            provider_used="gemini",
            clarification_needed=False,
        )
        assert state.raw_query == "find schools near Boston"
        assert state.summary == "Found 5 schools"


class TestStructuredIntent:
    """Test StructuredIntent Pydantic model."""

    def test_intent_defaults(self):
        """StructuredIntent should have valid defaults with location."""
        intent = StructuredIntent(location="default location")
        assert intent.location == "default location"
        assert intent.feature_types == []
        assert intent.radius_km == 5.0
        assert intent.filters == {}
        assert intent.sort_by is None

    def test_intent_with_values(self):
        """StructuredIntent should accept provided values."""
        intent = StructuredIntent(
            location="Cambridge, MA",
            feature_types=["school", "hospital"],
            radius_km=2.5,
            filters={"amenity": "park"},
            sort_by="distance",
        )
        assert intent.location == "Cambridge, MA"
        assert intent.feature_types == ["school", "hospital"]
        assert intent.radius_km == 2.5
        assert intent.filters == {"amenity": "park"}
        assert intent.sort_by == "distance"

    def test_intent_radius_validation(self):
        """Radius should be validated within bounds."""
        # Valid radius with location
        intent = StructuredIntent(location="Boston, MA", radius_km=5.0)
        assert intent.radius_km == 5.0

        # Invalid - too small with location
        with pytest.raises(ValueError):
            StructuredIntent(location="Boston, MA", radius_km=0.1)

        # Invalid - too large with location
        with pytest.raises(ValueError):
            StructuredIntent(location="Boston, MA", radius_km=60.0)


class TestStructuredIntentRequiredLocation:
    """Location should be required for valid intent."""

    def test_intent_missing_location(self):
        """Intent without location should still create (validated later)."""
        intent = StructuredIntent(location="")
        assert intent.location == ""

    def test_intent_with_location(self):
        """Intent with location should store it."""
        intent = StructuredIntent(location="Boston, MA")
        assert intent.location == "Boston, MA"