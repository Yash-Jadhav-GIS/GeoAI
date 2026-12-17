"""Tests for GeoAgent core configuration."""

import os
import pytest
from geoagent.core.config import (
    BASE_DIR, DATA_DIR, LOGS_DIR, DEFAULT_RADIUS_KM,
    MIN_RADIUS_KM, MAX_RADIUS_KM, ENVIRONMENT
)


class TestConfig:
    """Test configuration module."""

    def test_base_dir_exists(self):
        """BASE_DIR should point to project root."""
        assert BASE_DIR.is_dir()

    def test_data_dir_exists(self):
        """DATA_DIR should exist and be created if needed."""
        assert DATA_DIR.is_dir()

    def test_logs_dir_exists(self):
        """LOGS_DIR should exist and be created if needed."""
        assert LOGS_DIR.is_dir()

    def test_radius_default(self):
        """Default radius should be 5km."""
        assert DEFAULT_RADIUS_KM == 5.0

    def test_radius_bounds(self):
        """Radius should have valid bounds."""
        assert MIN_RADIUS_KM > 0
        assert MAX_RADIUS_KM > MIN_RADIUS_KM
        assert MAX_RADIUS_KM <= 50

    def test_environment_default(self):
        """Environment should default to development."""
        assert ENVIRONMENT == "development"