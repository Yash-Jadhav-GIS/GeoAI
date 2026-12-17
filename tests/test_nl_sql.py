"""Tests for NL-to-SQL over uploaded layers (SQL-first, filter fallback)."""

import sqlite3

import geopandas as gpd
import pytest
from shapely.geometry import Point

from geoagent.prompts import render_prompt
from geoagent.services.nl_sql import (
    SQLValidationError,
    execute_sql,
    fixup_columns,
    gdf_to_sqlite,
    infer_roles,
    llm_sql_translator,
    query_layer_sql,
    table_schema,
    validate_sql,
)


def _hospitals_gdf():
    return gpd.GeoDataFrame(
        {
            "name": ["City Hospital", "Care Clinic", "Central School"],
            "category": ["health", "health", "education"],
            "beds": [120, 20, 0],
        },
        geometry=[Point(77.2, 28.6), Point(77.3, 28.61), Point(77.4, 28.62)],
        crs="EPSG:4326",
    )


def _memdb(gdf):
    conn = sqlite3.connect(":memory:")
    cols = gdf_to_sqlite(gdf, conn)
    return conn, cols


# --- Schema / load ---

def test_table_schema_lists_types_and_samples():
    schema = table_schema(_hospitals_gdf())
    assert schema["table"] == "features"
    assert schema["types"]["beds"] == "INTEGER"
    assert schema["types"]["name"] == "TEXT"
    assert "_row_id" in schema["columns"] and "_lon" in schema["columns"]
    assert "City Hospital" in schema["sample_values"]["name"]


def test_sqlite_load_roundtrip_with_coords():
    conn, cols = _memdb(_hospitals_gdf())
    try:
        df = execute_sql(conn, 'SELECT "name", "beds", "_lon" FROM "features" ORDER BY "_row_id"')
        assert df["name"].tolist() == ["City Hospital", "Care Clinic", "Central School"]
        assert df["beds"].tolist() == [120, 20, 0]
        assert abs(df["_lon"].iloc[0] - 77.2) < 1e-9
    finally:
        conn.close()


# --- Validation: the prototype executes raw LLM SQL; we must not ---

def test_valid_select_passes_and_gains_limit():
    out = validate_sql('SELECT "name" FROM "features"', "features", ["name"])
    assert "LIMIT 100" in out


def test_explicit_limit_kept():
    out = validate_sql('SELECT * FROM features LIMIT 5', "features", [])
    assert "LIMIT 5" in out.upper() and "100" not in out


def test_fences_stripped():
    out = validate_sql('```sql\nSELECT * FROM features\n```', "features", [])
    assert out.upper().startswith("SELECT")


@pytest.mark.parametrize("evil", [
    'DROP TABLE features',
    'DELETE FROM features',
    'INSERT INTO features VALUES (1)',
    'UPDATE features SET beds = 0',
    'ALTER TABLE features ADD COLUMN x TEXT',
    'SELECT * FROM features; DROP TABLE features',
    'SELECT load_extension(\'evil\')',
    'SELECT * FROM features -- comment',
    'SELECT * FROM other_table',
])
def test_dangerous_sql_rejected(evil):
    with pytest.raises(SQLValidationError):
        validate_sql(evil, "features", ["name", "beds"])


def test_unknown_quoted_column_rejected():
    with pytest.raises(SQLValidationError, match="Unknown column"):
        validate_sql('SELECT "ssn" FROM "features"', "features", ["name"])


# --- Column fix-up: repair near-misses instead of rejecting ---

def test_fixup_case_only_difference():
    sql, fixes = fixup_columns('SELECT "BEDS" FROM "features"', ["beds", "name"])
    assert '"beds"' in sql and fixes == ["BEDS -> beds"]


def test_fixup_partial_name():
    sql, fixes = fixup_columns('SELECT "bed" FROM "features"', ["beds"])
    assert '"beds"' in sql and fixes


def test_fixup_ambiguous_left_alone():
    sql, fixes = fixup_columns('SELECT "a" FROM "features"', ["area", "name"])
    assert fixes == [] and '"a"' in sql


def test_fixup_pipeline_repairs_translator_typo():
    def typo_sql(_q, _s):
        return 'SELECT "NAME", "BEDS" FROM "features" WHERE "BEDS" > 50'

    df, sql, source, info = query_layer_sql("x", _hospitals_gdf(), translator=typo_sql)
    assert source == "llm" and df is not None and len(df) == 1
    assert any("column fixed" in w for w in info["warnings"])


def test_authorizer_blocks_writes_even_if_validation_bypassed():
    """Defense in depth: execution layer itself is read-only."""
    conn, _ = _memdb(_hospitals_gdf())
    try:
        with pytest.raises(SQLValidationError):
            execute_sql(conn, 'UPDATE "features" SET "beds" = 0')
        # Data untouched.
        df = execute_sql(conn, 'SELECT SUM("beds") AS s FROM "features"')
        assert df["s"].iloc[0] == 140
    finally:
        conn.close()


# --- Pipeline with injected translator (no network/keys) ---

def test_row_query_maps_ids_for_highlight():
    def fake_sql(_q, _s):
        return 'SELECT "_row_id", "name" FROM "features" WHERE "beds" > 100'

    df, sql, source, info = query_layer_sql("big hospitals", _hospitals_gdf(), translator=fake_sql)
    assert source == "llm" and df is not None
    assert info["matched_count"] == 1 and info["row_ids"] == [0]
    assert "SELECT" in info["interpretation"]
    # Map-fit bounds come with row matches (frontend zooms to matches).
    assert info["bounds"] == [
        pytest.approx(77.2), pytest.approx(28.6),
        pytest.approx(77.2), pytest.approx(28.6),
    ]


def test_aggregate_query_returns_table_without_highlight():
    def fake_sql(_q, _s):
        return 'SELECT "category", AVG("beds") AS avg_beds FROM "features" GROUP BY "category"'

    df, sql, source, info = query_layer_sql(
        "average beds by category", _hospitals_gdf(), translator=fake_sql
    )
    assert df is not None and len(df) == 2
    assert info["row_ids"] is None  # no _row_id -> table answer, full layer stays
    health = df.set_index("category").loc["health", "avg_beds"]
    assert health == pytest.approx(70.0)


def test_translator_failure_signals_filter_fallback():
    df, sql, source, info = query_layer_sql("show hospitals", _hospitals_gdf(), translator=None)
    assert df is None and sql is None and source == "unavailable"


def test_malicious_translator_output_rejected():
    def evil_sql(_q, _s):
        return 'DROP TABLE features'

    df, sql, source, info = query_layer_sql("x", _hospitals_gdf(), translator=evil_sql)
    assert df is None and source == "rejected"
    assert any("Blocked" in w or "SELECT" in w for w in info["warnings"])


def test_broken_translator_falls_back():
    def bad(_q, _s):
        raise RuntimeError("LLM down")

    df, sql, source, _ = query_layer_sql("x", _hospitals_gdf(), translator=bad)
    assert df is None and source == "unavailable"


def test_empty_layer_never_raises():
    gdf = _hospitals_gdf().iloc[0:0]
    df, sql, source, info = query_layer_sql("x", gdf, translator=lambda q, s: "SELECT 1")
    assert df is None


# --- Prompt + translator wiring ---

def test_nl_sql_template_embeds_schema():
    text = render_prompt(
        "nl_sql",
        table="features",
        columns=["name", "beds"],
        types_json='{"beds": "INTEGER"}',
        samples_json='{"beds": ["120"]}',
        sample_rows='[{"name": "City Hospital"}]',
        roles_json='{"beds": ["population"]}',
        geometry_json='{"Point": 3}',
        query="average beds",
    )
    assert "features" in text and "beds" in text and "SELECT" in text
    assert "STEP 1" in text and "UNIT RULES" in text
    assert "{{" not in text


# --- Role inference: any attribute name -> semantic role ---

def test_roles_length_variants():
    roles = infer_roles(["shape_length", "LENGTH_M", "size"], {"LineString": 5})
    assert roles["shape_length"] == ["length"]
    assert roles["LENGTH_M"] == ["length"]
    assert roles["size"][0] == "length"  # lines -> length first


def test_roles_size_on_polygons_prefers_area():
    roles = infer_roles(["size"], {"Polygon": 4})
    assert roles["size"][0] == "area"


def test_roles_area_variants():
    roles = infer_roles(["Shape_Area", "acres", "SQKM"], {"Polygon": 2})
    assert roles["Shape_Area"] == ["area"]
    assert roles["acres"] == ["area"]
    assert roles["SQKM"] == ["area"]


def test_roles_population_variants():
    roles = infer_roles(["POP2020", "TotalPop", "residents"], {"Point": 3})
    assert roles["POP2020"] == ["population"]
    assert roles["TotalPop"] == ["population"]
    assert roles["residents"] == ["population"]


def test_roles_name_category_and_unknown():
    roles = infer_roles(["WardName", "landuse", "mystery_xyz_1"], {"Point": 1})
    assert roles["WardName"] == ["name"]
    assert roles["landuse"] == ["category"]
    assert "mystery_xyz_1" not in roles  # unknown omitted, LLM uses samples


def test_roles_admin_names():
    roles = infer_roles(["DISTRICT", "City", "STATE"], {"Polygon": 2})
    assert roles["DISTRICT"] == ["name"]
    assert roles["City"] == ["name"]
    # "state" intentionally unmapped (estate/statement false positives).


def test_roles_never_raises():
    assert infer_roles([], None) == {}
    assert isinstance(infer_roles(["a"], None), dict)


def test_table_schema_carries_roles_and_geometry():
    import geopandas as gpd
    from shapely.geometry import LineString

    gdf = gpd.GeoDataFrame(
        {"shape_length": [1200.0, 800.0]},
        geometry=[LineString([(0, 0), (1, 1)]), LineString([(2, 2), (3, 3)])],
        crs="EPSG:4326",
    )
    schema = table_schema(gdf)
    assert schema["roles"]["shape_length"] == ["length"]
    assert schema["geometry_types"] == {"LineString": 2}


def test_llm_sql_translator_none_without_keys(monkeypatch):
    # Accessor patching (see test_nl_filter): immune to .env load timing.
    monkeypatch.setattr("geoagent.core.config.groq_api_keys", lambda: [])
    monkeypatch.setattr("geoagent.core.config.gemini_api_key", lambda: None)
    schema = table_schema(_hospitals_gdf())
    assert llm_sql_translator("average beds", schema) is None
