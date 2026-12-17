"""Tests for Phase 4: sqlglot validation + EXPLAIN gate."""

import pytest

from geoagent.services.pg_validate import (
    explain_cost,
    table_schemas,
    validate_and_gate,
    validate_sql,
)

SCHEMAS = {"states": {"columns": ["stname", "pop_est", "shape_area"]}}


def test_valid_select_passes():
    ok, reasons, final = validate_sql(
        'SELECT "stname" FROM gis.states ORDER BY "pop_est" DESC LIMIT 5', SCHEMAS)
    assert ok and reasons == []
    assert "LIMIT 5" in final


def test_hallucinated_column_rejected_with_reason():
    ok, reasons, _ = validate_sql(
        'SELECT "ssn" FROM gis.states', SCHEMAS)
    assert not ok and any("ssn" in r for r in reasons)


def test_missing_limit_injected():
    ok, reasons, final = validate_sql(
        'SELECT "stname" FROM gis.states', SCHEMAS)
    assert ok and final.rstrip().endswith("LIMIT 500")
    assert any("LIMIT 500" in r for r in reasons)


def test_drop_update_multi_rejected():
    for bad in ('DROP TABLE gis.states',
                'UPDATE gis.states SET "pop_est" = 0',
                'DELETE FROM gis.states',
                'SELECT "stname" FROM gis.states; SELECT 1',
                'INSERT INTO gis.states VALUES (1)'):
        ok, reasons, _ = validate_sql(bad, SCHEMAS)
        assert not ok, bad


def test_unknown_table_rejected():
    ok, reasons, _ = validate_sql('SELECT "x" FROM gis.nope', SCHEMAS)
    assert not ok and any("nope" in r for r in reasons)


def test_empty_and_garbage_rejected():
    assert validate_sql("", SCHEMAS)[0] is False
    assert validate_sql("SELECT FROM WHERE", SCHEMAS)[0] is False


def test_star_allowed():
    assert validate_sql("SELECT * FROM gis.states LIMIT 3", SCHEMAS)[0] is True


@pytest.fixture()
def pg_or_skip():
    try:
        from geoagent.services.pg_context import pg_connect

        conn = pg_connect()
        conn.close()
    except Exception:
        pytest.skip("PostGIS unavailable for EXPLAIN tests")


def test_explain_cost_live(pg_or_skip):
    cost = explain_cost('SELECT "stname" FROM gis.states LIMIT 5')
    assert isinstance(cost, float) and cost >= 0


def test_gate_flags_over_threshold(pg_or_skip):
    schemas = table_schemas("states")
    low = validate_and_gate('SELECT "stname" FROM gis.states', schemas,
                            threshold=-1.0)
    assert low["ok"] and low["cost_warning"] is True
    high = validate_and_gate('SELECT "stname" FROM gis.states', schemas,
                             threshold=1e12)
    assert high["ok"] and high["cost_warning"] is False
    bad = validate_and_gate('SELECT "ssn" FROM gis.states', schemas)
    assert bad["ok"] is False and bad["cost"] is None
