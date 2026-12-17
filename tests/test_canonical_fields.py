"""Tests for GIS infra scripts' offline logic (no DB needed)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from canonical_fields import CANONICAL_ALIASES, classify_column_name
from canonical_fields import is_excluded_technical, is_passthrough
from common import TABLE_RE, require_table_name


def test_aliases_cover_spec_examples():
    assert classify_column_name("STNAME")[0] == "state_name"
    assert classify_column_name("STATE_NAME")[0] == "state_name"
    assert classify_column_name("PROVINCE")[0] == "state_name"
    assert classify_column_name("POP")[0] == "population"
    assert classify_column_name("POP_EST")[0] == "population"
    assert classify_column_name("POPULATION")[0] == "population"
    assert classify_column_name("Shape_Area")[0] == "area"
    assert classify_column_name("shape_length")[0] == "length"
    assert classify_column_name("len")[0] == "length"


def test_rule_match_confidence_and_method():
    canonical, confidence, method = classify_column_name("POP")
    assert (canonical, confidence, method) == ("population", 0.9, "rule")


def test_unresolved_never_guessed():
    assert classify_column_name("mystery_xyz_1") == (None, 0.0, "unresolved")
    assert classify_column_name("") == (None, 0.0, "unresolved")


def test_no_false_positive_on_station():
    # Anchored pattern: "station" must not classify as state_name.
    assert classify_column_name("station")[0] is None


def test_place_name_variants():
    assert classify_column_name("name")[0] == "place_name"
    assert classify_column_name("city_name")[0] == "place_name"
    assert classify_column_name("cityname")[0] == "place_name"
    assert classify_column_name("Place_Name")[0] == "place_name"
    assert classify_column_name("townname")[0] == "place_name"


def test_place_name_anchored():
    assert classify_column_name("names")[0] is None
    assert classify_column_name("surname")[0] is None
    assert classify_column_name("nickname")[0] is None


def test_passthrough_list():
    assert is_passthrough("zone_code")
    assert is_passthrough("ZONE_CODE")
    assert not is_passthrough("name")
    assert not is_passthrough("zone")


def test_excluded_technical_list():
    for col in ("ogc_fid", "OGC_FID", "fid", "FID", "objectid", "OBJECTID"):
        assert is_excluded_technical(col), col
    assert not is_excluded_technical("name")
    assert not is_excluded_technical("fid2")


def test_table_name_validation():
    assert require_table_name("states") == "states"
    assert require_table_name("_v2") == "_v2"
    with pytest.raises(SystemExit):
        require_table_name("gis.states")
    with pytest.raises(SystemExit):
        require_table_name("states; DROP TABLE x")
    with pytest.raises(SystemExit):
        require_table_name("")


def test_table_rejects_long_names():
    assert not TABLE_RE.match("a" * 64)
