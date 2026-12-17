"""Tests for slash command parsing (pure, no I/O)."""

import pytest

from geoagent.services.commands import (
    VALID_COMMANDS,
    Command,
    help_text,
    is_command,
    parse_command,
    parse_point,
    to_km,
)


def test_is_command():
    assert is_command("/help")
    assert is_command("  /show x in y  ")
    assert not is_command("find schools")
    assert not is_command("")


@pytest.mark.parametrize("text,name,args", [
    ("/show hospitals in Nagpur", "show",
     {"feature": "hospitals", "location": "Nagpur"}),
    ("/SHOW Hospitals IN Nagpur", "show",
     {"feature": "Hospitals", "location": "Nagpur"}),
    ("/buffer 5km around Mumbai Railway Station", "buffer",
     {"feature": None, "distance": 5.0, "unit": "km",
      "location": "Mumbai Railway Station"}),
    ("/buffer hospitals 500m around Pune", "buffer",
     {"feature": "hospitals", "distance": 500.0, "unit": "m", "location": "Pune"}),
    ("/intersect flood_zones with residential_areas", "intersect",
     {"layer_a": "flood_zones", "layer_b": "residential_areas"}),
    ("/union district_A and district_B", "union",
     {"layer_a": "district_A", "layer_b": "district_B"}),
    ("/difference city_boundary minus green_zones", "difference",
     {"layer_a": "city_boundary", "layer_b": "green_zones"}),
    ("/nearest hospitals to 19.07,72.87 count=3", "nearest",
     {"feature": "hospitals", "location": "19.07,72.87", "count": 3}),
    ("/nearest hospitals to Pune", "nearest",
     {"feature": "hospitals", "location": "Pune", "count": 3}),
    ("/within Andheri inside Mumbai", "within",
     {"location_a": "Andheri", "location_b": "Mumbai"}),
    ("/route from Pune Station to Airport", "route",
     {"point_a": "Pune Station", "point_b": "Airport"}),
    ("/filter-top 5 states by population desc", "filter-top",
     {"n": 5, "table": "states", "attribute": "population", "order": "desc"}),
    ("/filter-top 10 cities by pop", "filter-top",
     {"n": 10, "table": "cities", "attribute": "pop", "order": "desc"}),
    ("/filter cities where population > 1000000", "filter",
     {"table": "cities", "attribute": "population", "operator": ">",
      "value": "1000000"}),
    ("/compare Goa vs Maharashtra on population", "compare",
     {"name_a": "Goa", "name_b": "Maharashtra", "attribute": "population"}),
    ("/generate-pdf", "generate-pdf", {}),
    ("/export geojson", "export", {"format": "geojson"}),
    ("/export SHP", "export", {"format": "shp"}),
    ("/stats districts in Maharashtra", "stats",
     {"feature": "districts", "location": "Maharashtra"}),
    ("/undo", "undo", {}),
    ("/history", "history", {}),
    ("/clarify", "clarify", {}),
    ("/schema states", "schema", {"table": "states"}),
    ("/help", "help", {}),
])
def test_parse_all_commands(text, name, args):
    cmd = parse_command(text)
    assert cmd.name == name, cmd
    assert cmd.args == args, cmd.args
    assert cmd.raw == text.strip()


def test_all_valid_commands_parse():
    assert len(VALID_COMMANDS) == 19


def test_unknown_command_lists_valid():
    cmd = parse_command("/frobnicate x")
    assert cmd.name == "unknown"
    assert "frobnicate" in cmd.args["token"]


def test_bare_slash_is_unknown():
    assert parse_command("/").name == "unknown"
    assert parse_command("").name == "unknown"


def test_bad_syntax_reports_usage():
    cmd = parse_command("/show")
    assert cmd.name == "unknown"
    assert "usage" in cmd.args["reason"]
    cmd = parse_command("/export pdf")
    assert cmd.name == "unknown"
    assert "geojson|csv|shp" in cmd.args["reason"]
    cmd = parse_command("/schema")
    assert cmd.name == "unknown"


def test_help_lists_everything():
    text = help_text()
    for name in VALID_COMMANDS:
        assert f"/{name}" in text


def test_parse_point():
    assert parse_point("19.07,72.87") == {"lat": 19.07, "lon": 72.87}
    assert parse_point("  -33.8 , 151.2 ") == {"lat": -33.8, "lon": 151.2}
    assert parse_point("Pune") is None
    assert parse_point("91,0") is None
    assert parse_point("0,181") is None


def test_to_km():
    assert to_km(5, "km") == 5.0
    assert to_km(500, "m") == 0.5
    assert to_km(1, "miles") == 1.60934
    assert to_km(2, "mi") == 3.21868
    assert to_km(1, "furlongs") is None
