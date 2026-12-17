"""Tests for Phase 1: PostGIS context builder (DB tests live-or-skip)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from geoagent.services.pg_context import (
    EXCLUDED_TECHNICAL_FIELDS,
    PgInfraError,
    build_query_context,
    format_context_block,
)


@pytest.fixture()
def pg_or_skip():
    try:
        from geoagent.services.pg_context import pg_connect

        conn = pg_connect()
        conn.close()
    except Exception:
        pytest.skip("PostGIS unavailable for Phase 1 tests")


def test_excluded_parity_with_scripts():
    from canonical_fields import EXCLUDED_TECHNICAL_FIELDS as script_excluded

    assert EXCLUDED_TECHNICAL_FIELDS == set(script_excluded)


def test_context_states(pg_or_skip):
    ctx = build_query_context("states")
    assert ctx["table"] == "states" and ctx["schema"] == "gis"
    by_raw = {c["raw"]: c for c in ctx["columns"]}
    assert by_raw["stname"]["canonical"] == "state_name"
    assert by_raw["pop_est"]["canonical"] == "population"
    assert by_raw["shape_area"]["unit"] == "sqm"
    assert "ogc_fid" not in by_raw  # excluded from context
    assert ctx["geometry_type"] in ("MultiPolygon", "Polygon")
    assert isinstance(ctx["approx_rows"], int)
    gist = [i for i in ctx["indexes"] if i["type"] == "GIST"]
    assert gist and any("geom" in i["columns"] for i in gist)
    assert len(ctx["sample_rows"]) == 3
    assert all("ogc_fid" not in row for row in ctx["sample_rows"])


def test_context_districts_reports_real_index_state(pg_or_skip):
    ctx = build_query_context("districts")
    # Whatever the real state is, it must be reported honestly with types.
    assert all(i["type"] for i in ctx["indexes"])


def test_format_block_compact_no_leak(pg_or_skip):
    block = format_context_block(build_query_context("states"))
    assert "TABLE gis.states" in block
    assert "COLUMNS:" in block and "INDEXES:" in block and "SAMPLES:" in block
    assert "Maharashtra" in block  # real sample values ground the model
    # Excluded keys never leak into columns/samples (index metadata naming
    # ogc_fid is legitimate — it describes a BTREE index, not row data).
    assert "ogc_fid" not in block.split("SAMPLES:")[1]
    assert "ogc_fid" not in block.split("COLUMNS:")[1].split("INDEXES:")[0]
    assert len(block) < 1500  # well under ~300 tokens


def test_bad_and_unknown_tables_fail_fast(pg_or_skip):
    with pytest.raises(PgInfraError):
        build_query_context("gis.states; DROP TABLE x")
    with pytest.raises(PgInfraError):
        build_query_context("no_such_table_xyz")
