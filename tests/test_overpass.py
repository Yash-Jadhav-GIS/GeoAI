"""Tests for the Overpass query builder + result formatter."""

import pytest

from geoagent.services.overpass import OverpassService


def _svc():
    return OverpassService(timeout=25)


# --- build_query: valid QL per tag, out center ---

def test_build_query_schools_uses_around_and_center():
    q = _svc().build_query(["schools"], 42.36, -71.06, 5.0)
    assert '["amenity"="school"]' in q  # plural tolerated
    assert "around:5000,42.36,-71.06" in q
    assert q.rstrip().endswith("out center;")
    assert "node" in q and "way" in q and "relation" in q


def test_tag_selector_singularizes():
    assert OverpassService.tag_selector("hospitals") == ("amenity", "hospital", None)
    assert OverpassService.tag_selector("parks") == ("leisure", "park", None)
    assert OverpassService.tag_selector("pharmacies") == ("amenity", "pharmacy", None)


def test_tag_selector_boundary_types():
    assert OverpassService.tag_selector("districts") == (
        "boundary", "administrative", {"admin_level": ["5", "6"]})
    assert OverpassService.tag_selector("state") == (
        "boundary", "administrative", {"admin_level": ["4"]})
    assert OverpassService.tag_selector("cities") == ("place", "city", None)


def test_is_area_query():
    from geoagent.services.overpass import is_area_query

    assert is_area_query(["districts"])
    assert is_area_query(["districts", "states"])
    assert not is_area_query(["schools"])
    assert not is_area_query(["schools", "districts"])  # mixed stays radial
    assert not is_area_query([])
    assert not is_area_query(None)


def test_area_name_from_display_forgives_typos():
    from geoagent.services.overpass import area_name_from_display

    # User typed "maharastra"; geocoder canonicalizes to Maharashtra.
    assert area_name_from_display("Maharashtra, India", "maharastra") == "Maharashtra"
    assert area_name_from_display(None, "Pune") == "Pune"
    assert area_name_from_display("A\"B\\C", "x") == "ABC"


def test_build_query_area_mode_constrains_region():
    q = _svc().build_query(["districts"], 19.0, 76.0, 5.0, area_name="Maharashtra")
    assert 'area["name"~"^Maharashtra$",i]->.searchArea' in q
    assert "(area.searchArea)" in q
    assert '"admin_level"~"^(5|6)$"' in q
    assert "around:" not in q
    assert q.rstrip().endswith("out center 500;")
    # Districts live in relations (+ways) — node scans would time out.
    assert "relation[" in q and "node[" not in q


def test_build_query_park_uses_leisure_not_amenity():
    q = _svc().build_query(["park"], 0, 0, 1.0)
    assert '["leisure"="park"]' in q
    assert '["amenity"]' not in q


def test_build_query_shop_uses_bare_key():
    q = _svc().build_query(["shop"], 0, 0, 1.0)
    assert '["shop"]' in q


def test_build_query_unknown_type_stays_valid():
    # Quotes/semicolons/slashes/spaces are stripped, so injected text can
    # never break out of the tag-value string (leftover dashes are inert
    # inside Overpass quotes — QL has no `--` comments).
    q = _svc().build_query(['school"); DROP TABLE x; --'], 0, 0, 1.0)
    assert '");' not in q and "/*" not in q and "DROP TABLE" not in q
    assert "out center;" in q


def test_build_query_empty_types_falls_back():
    q = _svc().build_query([], 0, 0, 1.0)
    assert '["amenity"]' in q


# --- format_results: nodes + ways/relations via center ---

def test_format_results_keeps_nodes_ways_relations():
    raw = {"elements": [
        {"type": "node", "lat": 42.36, "lon": -71.06,
         "tags": {"amenity": "school", "name": "Boston Latin"}},
        {"type": "way", "center": {"lat": 42.37, "lon": -71.07},
         "tags": {"amenity": "school", "name": "English High"}},
        {"type": "relation", "center": {"lat": 42.38, "lon": -71.08},
         "tags": {"leisure": "park"}},
        {"type": "way", "tags": {"amenity": "school", "name": "NoCenter"}},
        {"type": "node", "lat": 42.39, "lon": -71.09, "tags": {}},
    ]}
    feats = _svc().format_results(raw)
    assert len(feats) == 4  # center-less way skipped
    by_name = {f["name"]: f for f in feats}
    assert by_name["Boston Latin"]["lat"] == 42.36
    assert by_name["English High"] == {"name": "English High", "type": "school",
                                       "lat": 42.37, "lon": -71.07}
    assert by_name["Unnamed"]["type"] == "unknown"
    assert all(isinstance(f["lat"], float) for f in feats)


def test_format_results_empty_and_none_safe():
    assert _svc().format_results({}) == []
    assert _svc().format_results(None) == []


def test_429_retries_once_respectfully_then_succeeds(monkeypatch):
    import httpx

    calls = {"n": 0, "slept": []}

    class FakeResponse:
        status_code = 429
        headers = {"Retry-After": "1"}

        def raise_for_status(self):
            raise httpx.HTTPStatusError("429", request=None, response=self)

        def json(self):
            return {"elements": []}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                return FakeResponse()

            class OK(FakeResponse):
                status_code = 200

                def raise_for_status(self):
                    return None

            return OK()

    async def fake_sleep(delay):
        calls["slept"].append(delay)

    monkeypatch.setattr("geoagent.services.overpass.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr("geoagent.services.overpass.asyncio.sleep", fake_sleep)
    import asyncio

    out = asyncio.run(_svc().fetch_features("node;out;"))
    assert out == {"elements": []}
    assert calls["n"] == 2 and calls["slept"] == [1.0]


def test_429_persistent_becomes_friendly_error(monkeypatch):
    import httpx

    class FakeResponse:
        status_code = 429
        headers = {}

        def raise_for_status(self):
            raise httpx.HTTPStatusError("429", request=None, response=self)

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return FakeResponse()

    async def fake_sleep(delay):
        pass

    monkeypatch.setattr("geoagent.services.overpass.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr("geoagent.services.overpass.asyncio.sleep", fake_sleep)
    import asyncio

    from geoagent.core.exceptions import OverpassError

    with pytest.raises(OverpassError, match="rate limit"):
        asyncio.run(_svc().fetch_features("node;out;", max_retries=0))
