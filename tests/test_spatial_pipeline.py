"""Tests for the MongoDB-inspired DuckDB Spatial query pipeline."""

from __future__ import annotations

import json
import sqlite3

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, Polygon

from geoagent.services import spatial_cache, spatial_store, spatial_validate
from geoagent.services.spatial_context import (
    build_all_context,
    build_layer_context,
    format_context_block,
)
from geoagent.services.spatial_plan import (
    SpatialPlanError,
    SpatialQueryPlan,
    compile_plan,
    shape_key,
)
from geoagent.services.spatial_pipeline import run_spatial_query

SESSION = "test_spatial_pipeline"


def _wards() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"ogc_fid": [1, 2], "name": ["Ward 12", "Ward 13"], "shape_area": [1.0, 2.0]},
        geometry=[
            Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
            Polygon([(2, 0), (3, 0), (3, 1), (2, 1)]),
        ],
        crs="EPSG:4326",
    )


def _clinics() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"name": ["A", "B", "C"], "beds": [30, 5, 40]},
        geometry=[Point(0.5, 0.5), Point(0.6, 0.6), Point(2.5, 0.5)],
        crs="EPSG:4326",
    )


@pytest.fixture(scope="module")
def db_path(tmp_path_factory):
    return str(tmp_path_factory.mktemp("spatial") / "layers.duckdb")


@pytest.fixture
def con(db_path):
    connection = spatial_store.connect(SESSION, db_path=db_path)
    spatial_store.ingest_gdf(connection, _wards(), "wards", SESSION)
    spatial_store.ingest_gdf(connection, _clinics(), "clinics", SESSION)
    spatial_cache.clear(SESSION)
    yield connection
    connection.close()
    spatial_cache.clear(SESSION)


def _plan(**overrides):
    plan = {
        "target_layer": "clinics",
        "reference_layer": "wards",
        "spatial_predicate": "WITHIN",
        "target_filters": [
            {"target": "target", "field": "beds", "op": "GT", "value": 20}
        ],
        "reference_filters": [
            {"target": "reference", "field": "name", "op": "EQ", "value": "Ward 12"}
        ],
        "limit": 500,
    }
    plan.update(overrides)
    return plan


def _translator(plan):
    return lambda *_args: json.dumps(plan)


def test_ingest_builds_rtree_indexes_and_registry(con):
    layers = {l["table"]: l for l in spatial_store.list_layers(con, SESSION)}
    assert set(layers) == {"wards", "clinics"}
    assert layers["wards"]["feature_count"] == 2
    assert layers["wards"]["geometry_types"] == ["POLYGON"]
    names = [r[0] for r in con.execute(
        "SELECT index_name FROM duckdb_indexes() WHERE table_name = 'wards'"
    ).fetchall()]
    assert "idx_wards_geom" in names
    assert "idx_wards_proj" in names


def test_context_excludes_technical_fields_and_reports_geometry(con):
    ctx = build_layer_context(con, "wards")
    cols = [c["raw"] for c in ctx["columns"]]
    assert "ogc_fid" not in cols
    assert ctx["geometry_types"] == ["POLYGON"]
    assert ctx["bbox"] == [0.0, 0.0, 3.0, 1.0]
    assert ctx["approx_rows"] == 2
    assert any(i["type"] == "RTREE" for i in ctx["indexes"])
    assert "LAYER wards" in format_context_block(ctx)


def test_context_handles_mixed_geometry_types(con):
    mixed = gpd.GeoDataFrame(
        {"name": ["p", "poly"]},
        geometry=[Point(0, 0), Polygon([(0, 0), (1, 0), (1, 1)])],
        crs="EPSG:4326",
    )
    spatial_store.ingest_gdf(con, mixed, "mixed", SESSION)
    types = set(build_layer_context(con, "mixed")["geometry_types"])
    assert types == {"POINT", "POLYGON"}


def test_plan_compiles_to_parameterized_sql_with_two_filters(con):
    contexts = build_all_context(con, spatial_store.list_layers(con, SESSION))["contexts"]
    compiled = compile_plan(SpatialQueryPlan.model_validate(_plan()), contexts)
    assert "ST_Within(t.geom, r.geom)" in compiled.sql
    assert compiled.sql.count("?") == 3  # beds, ward name, limit
    assert "Ward 12" not in compiled.sql
    assert compiled.params == (20.0, "Ward 12", 500)
    other = SpatialQueryPlan.model_validate(
        _plan(target_filters=[{"target": "target", "field": "beds", "op": "GT", "value": 99}])
    )
    assert shape_key(other) == compiled.shape_key


def test_validation_rejects_ddl_unknown_columns_and_injects_limit(con):
    schemas = {"wards": ["name"], "clinics": ["beds", "name"]}
    ok, reasons, _ = spatial_validate.validate_sql("DROP TABLE wards", schemas)
    assert not ok and any("SELECT" in r for r in reasons)
    ok, reasons, _ = spatial_validate.validate_sql("SELECT hallucinated FROM clinics", schemas)
    assert not ok and any("unknown column" in r for r in reasons)
    ok, _reasons, final = spatial_validate.validate_sql("SELECT beds FROM clinics", schemas)
    assert ok and final.endswith("LIMIT 500")


def test_ungrounded_filter_is_rejected():
    contexts = {"clinics": {"columns": [{"raw": "beds"}]}}
    bad = SpatialQueryPlan.model_validate(
        {"target_layer": "clinics", "target_filters": [
            {"target": "target", "field": "not_real", "op": "GT", "value": 1}
        ]}
    )
    with pytest.raises(SpatialPlanError):
        compile_plan(bad, contexts)


def test_dwithin_uses_projected_geometry(con):
    contexts = build_all_context(con, spatial_store.list_layers(con, SESSION))["contexts"]
    plan = SpatialQueryPlan.model_validate(
        {
            "target_layer": "clinics",
            "reference_layer": "wards",
            "spatial_predicate": "DWITHIN",
            "distance_meters": 500,
            "limit": 100,
        }
    )
    compiled = compile_plan(plan, contexts)
    assert "ST_DWithin(t.geom_3857, r.geom_3857, ?)" in compiled.sql
    assert compiled.params == (500, 100)
    gate = spatial_validate.validate_and_gate(
        con, compiled.sql,
        {t: [c["raw"] for c in c["columns"]] for t, c in contexts.items()},
        compiled.params,
    )
    assert gate["ok"]


def test_payload_renders_as_folium_html():
    from geoagent.services.spatial_viz import payload_to_folium_html

    payload = {
        "bbox_leaflet": [[28.5, 77.1], [28.7, 77.3]],
        "bbox_degenerate": False,
        "geojson": {"type": "FeatureCollection", "features": [{
            "type": "Feature", "properties": {"name": "A"},
            "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
        }]},
    }
    html = payload_to_folium_html(payload)
    assert "folium" in html and "77.2" in html


def test_pipeline_end_to_end_and_cache_hit(con, db_path):
    plan = _plan()
    first = run_spatial_query(
        "show clinics inside ward 12 with more than 20 beds",
        SESSION, translator=_translator(plan), db_path=db_path,
    )
    assert first["status"] == "answered", first
    assert first["cache_hit"] is False
    assert first["feature_count"] == 1
    feat = first["geojson"]["features"][0]
    assert feat["geometry"]["type"] == "Point"
    assert feat["properties"]["beds"] == 30
    assert first["bbox_leaflet"] == [[0.5, 0.5], [0.5, 0.5]]
    assert first["bbox_degenerate"] is True

    calls = []

    def counting_translator(*args):
        calls.append(args)
        return json.dumps(plan)

    second = run_spatial_query(
        "SHOW   CLINICS inside Ward 12 with more than 20 beds!",
        SESSION, translator=counting_translator, db_path=db_path,
    )
    assert second["status"] == "answered"
    assert second["cache_hit"] is True
    assert calls == []
    assert second["geojson"] == first["geojson"]


def test_pipeline_returns_expected_geojson_for_all_geometry_types(con, db_path):
    spatial_store.ingest_gdf(
        con,
        gpd.GeoDataFrame(
            {"name": ["Main Road", "Local Road"], "speed_limit": [80, 30]},
            geometry=[
                LineString([(4, 4), (5, 5)]),
                LineString([(6, 6), (7, 7)]),
            ],
            crs="EPSG:4326",
        ),
        "roads",
        SESSION,
    )
    spatial_store.ingest_gdf(
        con,
        gpd.GeoDataFrame(
            {"name": ["North", "South"], "population": [5000, 700]},
            geometry=[
                Polygon([(10, 10), (11, 10), (11, 11), (10, 11)]),
                Polygon([(12, 12), (13, 12), (13, 13), (12, 13)]),
            ],
            crs="EPSG:4326",
        ),
        "districts",
        SESSION,
    )
    cases = [
        (
            "clinics",
            {
                "target_layer": "clinics",
                "target_filters": [
                    {"field": "beds", "op": "GT", "value": 35}
                ],
                "limit": 10,
            },
            "Point",
            "beds",
            40,
        ),
        (
            "roads",
            {
                "target_layer": "roads",
                "target_filters": [
                    {"field": "speed_limit", "op": "GT", "value": 50}
                ],
                "limit": 10,
            },
            "LineString",
            "name",
            "Main Road",
        ),
        (
            "districts",
            {
                "target_layer": "districts",
                "target_filters": [
                    {"field": "population", "op": "GT", "value": 1000}
                ],
                "limit": 10,
            },
            "Polygon",
            "name",
            "North",
        ),
    ]

    for query, plan, geometry_type, property_name, expected_value in cases:
        result = run_spatial_query(
            query,
            SESSION,
            translator=lambda *_args, current_plan=plan: json.dumps(current_plan),
            db_path=db_path,
            use_cache=False,
        )

        assert result["status"] == "answered", result
        assert result["feature_count"] == 1
        feature = result["geojson"]["features"][0]
        assert feature["geometry"]["type"] == geometry_type
        assert feature["properties"][property_name] == expected_value
        assert result["answer_summary"] == f"Found 1 matching features in {query}."


def test_repair_loop_is_bounded_and_logged(con, db_path):
    bad = _plan(target_filters=[
        {"target": "target", "field": "ghost_column", "op": "GT", "value": 1}
    ])
    good = _plan()
    attempts = []

    def broken_translator(*args):
        attempts.append("generate")
        return json.dumps(bad)

    def fixing_translator(prompt):
        attempts.append("repair")
        return json.dumps(good)

    result = run_spatial_query(
        "fix the clinic query", SESSION,
        translator=broken_translator, repair_translator=fixing_translator,
        db_path=db_path, max_repairs=1,
    )
    assert result["status"] == "answered"
    assert result["repaired"] is True
    assert attempts == ["generate", "repair"]
    with sqlite3.connect(spatial_cache.META_DB) as meta:
        rows = meta.execute(
            "SELECT succeeded FROM spatial_repair_log WHERE session_id = ?", (SESSION,)
        ).fetchall()
    assert rows and rows[-1][0] == 1
