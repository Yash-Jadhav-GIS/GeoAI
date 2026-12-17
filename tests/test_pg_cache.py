"""Tests for Phase 6: template cache (tmp SQLite store)."""

import pytest

from geoagent.services.pg_cache import (
    cache_stats,
    extract_numbers,
    extract_text_value,
    lookup,
    signature,
    store_template,
    words_to_number,
)


@pytest.fixture()
def pg_or_skip():
    try:
        from geoagent.services.pg_context import pg_connect

        conn = pg_connect()
        conn.close()
    except Exception:
        pytest.skip("PostGIS unavailable for signature tests")


def test_number_parsing():
    assert words_to_number("ten million") == 10000000
    assert words_to_number("five") == 5
    assert words_to_number("no numbers here") is None
    assert extract_numbers("over 2M people") == [2000000.0]
    assert extract_text_value("state 'Goa' now") == "Goa"
    assert extract_text_value("no quotes here") is None


def test_signatures_separate_attributes(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    a = signature("top 5 states by population", "states")
    b = signature("top 5 states by area", "states")
    assert a and b and a["key"] != b["key"]  # spec check: no over-generalizing
    assert a["target"] == "pop_est" and b["target"] == "shape_area"


def test_values_share_signature(pg_or_skip, tmp_path):
    a = signature("cities with pop over 1000000", "cities")
    b = signature("cities with pop over 2000000", "cities")
    assert a and b and a["key"] == b["key"]


def test_unresolvable_never_caches(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    assert signature("top 5 states by ssn", "states") is None
    assert store_template("top 5 states by ssn", "states",
                          'SELECT "ssn" FROM gis.states', db) is False


def test_store_lookup_roundtrip(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    assert store_template(
        "top 5 states by population", "states",
        'SELECT "stname", "pop_est" FROM gis.states ORDER BY "pop_est" DESC LIMIT 5',
        db) is True
    hit = lookup("top 10 states by population", "states", db)
    assert hit and hit["params"] == [10]
    assert "ORDER BY" in hit["sql"] and "%s" in hit["sql"]


def test_lookup_where_value_substitution(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    assert store_template(
        "cities with pop over 1000000", "cities",
        'SELECT "name" FROM gis.cities WHERE "pop_est" > 1000000 LIMIT 500', db)
    hit = lookup("cities with pop over 2000000", "cities", db)
    assert hit and hit["params"] == [2000000, 500]


def test_lookup_unfillable_is_miss(pg_or_skip, tmp_path):
    db = tmp_path / "cache.db"
    assert store_template(
        "cities with pop over 1000000", "cities",
        'SELECT "name" FROM gis.cities WHERE "pop_est" > 1000000 LIMIT 500', db)
    # No number present -> cannot fill -> miss (pipeline runs instead).
    assert lookup("cities with big pop", "cities", db) is None


def test_complex_sql_not_templated(tmp_path):
    assert store_template(
        "x", "states",
        'SELECT "stname", COUNT(*) FROM gis.states GROUP BY "stname"', tmp_path) is False


def test_stats(tmp_path):
    assert cache_stats(tmp_path / "missing.db") == {"templates": 0, "hits": 0}
