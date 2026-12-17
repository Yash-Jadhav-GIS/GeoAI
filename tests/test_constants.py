"""Tests for GeoAgent constants and enums."""

import pytest
from geoagent.core.constants import (
    LLMProvider, QueryStatus, FeatureType, MapMarkerColor,
    SpatialOperation, USER_FRIENDLY_ERRORS
)


class TestEnums:
    """Test that enums have expected values."""

    def test_llm_provider_enum(self):
        assert LLMProvider.GEMINI.value == "gemini"
        assert LLMProvider.GROQ.value == "groq"

    def test_query_status_enum(self):
        assert QueryStatus.SUCCESS.value == "success"
        assert QueryStatus.CLARIFICATION_NEEDED.value == "clarification_needed"
        assert QueryStatus.ERROR.value == "error"

    def test_feature_type_enum(self):
        assert FeatureType.SCHOOL.value == "school"
        assert FeatureType.HOSPITAL.value == "hospital"
        assert FeatureType.PARK.value == "park"

    def test_map_marker_color_enum(self):
        assert MapMarkerColor.SCHOOL.value == "#FF0000"
        assert MapMarkerColor.HOSPITAL.value == "#0000FF"

    def test_spatial_operation_enum(self):
        assert SpatialOperation.BUFFER.value == "buffer"
        assert SpatialOperation.INTERSECT.value == "intersect"


class TestUserFriendlyErrors:
    """Test user-friendly error messages exist."""

    def test_geocode_failed(self):
        assert "Could not find" in USER_FRIENDLY_ERRORS["geocode_failed"]

    def test_no_results_found(self):
        assert "No results found" in USER_FRIENDLY_ERRORS["no_results_found"]

    def test_llm_timeout(self):
        assert "AI assistant" in USER_FRIENDLY_ERRORS["llm_timeout"]

    def test_overpass_rate_limited(self):
        assert "Too many requests" in USER_FRIENDLY_ERRORS["overpass_rate_limited"]