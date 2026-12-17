"""Tests for generic file ingest (any geometry, any attributes)."""

import io
import json
import zipfile
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, Polygon

from geoagent.services.file_ingest import (
    FileIngestError,
    assert_supported,
    extract_keywords,
    gdf_to_geojson_dict,
    normalize_gdf,
    parse_upload,
    query_upload,
)


def _geojson_bytes(features):
    return json.dumps({"type": "FeatureCollection", "features": features}).encode("utf-8")


def test_points_with_hospital_attributes():
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
            "properties": {"name": "City Hospital", "beds": 120},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.3, 28.7]},
            "properties": {"name": "Care Clinic", "beds": 20},
        },
    ]
    gdf, summary = parse_upload("hospitals.geojson", _geojson_bytes(features))
    assert summary["feature_count"] == 2
    assert summary["geometry_types"] == {"Point": 2}
    assert "name" in summary["columns"] and "beds" in summary["columns"]
    assert gdf.crs.to_epsg() == 4326


def test_lines_with_road_attributes():
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[77.0, 28.5], [77.5, 28.9]]},
            "properties": {"name": "NH-44", "type": "highway"},
        }
    ]
    gdf, summary = parse_upload("roads.geojson", _geojson_bytes(features))
    assert summary["geometry_types"] == {"LineString": 1}
    assert summary["columns"] == ["name", "type"]


def test_polygons_with_boundary_attributes():
    features = [
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[77.0, 28.0], [78.0, 28.0], [78.0, 29.0], [77.0, 29.0], [77.0, 28.0]]]},
            "properties": {"district": "Central", "population": 500000},
        }
    ]
    gdf, summary = parse_upload("districts.geojson", _geojson_bytes(features))
    assert summary["geometry_types"] == {"Polygon": 1}
    assert "district" in summary["columns"]


def test_mixed_geometry_types():
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
            "properties": {"kind": "school"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[77.0, 28.5], [77.5, 28.9]]},
            "properties": {"kind": "river"},
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[77.0, 28.0], [78.0, 28.0], [78.0, 29.0], [77.0, 29.0], [77.0, 28.0]]]},
            "properties": {"kind": "city"},
        },
    ]
    gdf, summary = parse_upload("mixed.geojson", _geojson_bytes(features))
    assert summary["feature_count"] == 3
    assert set(summary["geometry_types"]) == {"Point", "LineString", "Polygon"}


def test_crs_normalized_to_4326():
    gdf = gpd.GeoDataFrame(
        {"name": ["A"]},
        geometry=[Point(8600000, 3300000)],
        crs="EPSG:3857",
    )
    out = normalize_gdf(gdf)
    assert out.crs.to_epsg() == 4326
    # lon/lat plausible for India after reprojection
    assert 60 < out.geometry.x.iloc[0] < 90


def test_kml_points_parsed_and_flattened_to_2d():
    kml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        b"<Placemark><name>City Hospital</name>"
        b"<Point><coordinates>77.2,28.6,0</coordinates></Point>"
        b"</Placemark></Document></kml>"
    )
    gdf, summary = parse_upload("hospitals.kml", kml)
    assert summary["feature_count"] == 1
    assert summary["geometry_types"] == {"Point": 1}
    assert not gdf.geometry.has_z.any()


def test_csv_points_with_any_attributes():
    csv = (
        "name,category,lon,lat\n"
        "City Hospital,health,77.2,28.6\n"
        "Central School,education,77.3,28.61\n"
    ).encode("utf-8")
    gdf, summary = parse_upload("places.csv", csv)
    assert summary["feature_count"] == 2
    assert summary["geometry_types"] == {"Point": 2}
    assert "category" in summary["columns"]
    assert gdf.crs.to_epsg() == 4326


def test_csv_case_insensitive_lon_lat_columns():
    csv = "Name,Latitude,LONGITUDE\nA,28.6,77.2\n".encode("utf-8")
    gdf, summary = parse_upload("a.csv", csv)
    assert summary["feature_count"] == 1
    assert abs(gdf.geometry.x.iloc[0] - 77.2) < 1e-9


def test_csv_missing_lat_column_rejected():
    csv = "name,lon\nA,77.2\n".encode("utf-8")
    with pytest.raises(FileIngestError, match="longitude and latitude"):
        parse_upload("bad.csv", csv)


def test_csv_out_of_range_coordinates_rejected():
    csv = "name,lon,lat\nA,7777,28.6\n".encode("utf-8")
    with pytest.raises(FileIngestError, match="out of range"):
        parse_upload("bad.csv", csv)


def test_gpx_waypoints_and_tracks():
    gpx = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
        b"<wpt lat='28.6' lon='77.2'><name>Poll Booth 1</name></wpt>"
        b"<wpt lat='28.61' lon='77.21'><name>Poll Booth 2</name></wpt>"
        b"<trk><name>Survey Route</name><trkseg>"
        b"<trkpt lat='28.5' lon='77.0'></trkpt>"
        b"<trkpt lat='28.9' lon='77.5'></trkpt>"
        b"</trkseg></trk></gpx>"
    )
    gdf, summary = parse_upload("survey.gpx", gpx)
    assert summary["feature_count"] == 3
    assert summary["geometry_types"].get("Point") == 2
    # GDAL exposes a track as MultiLineString — handled generically.
    assert summary["geometry_types"].get("MultiLineString") == 1
    assert "name" in summary["columns"]


def test_lone_shapefile_part_guides_to_zip():
    with pytest.raises(FileIngestError, match="Zip the"):
        parse_upload("polls.shp", b"not a shapefile")


def test_qgis_project_file_explains_export():
    with pytest.raises(FileIngestError, match="QGIS project file"):
        parse_upload("project.qgz", b"PK fake")
    with pytest.raises(FileIngestError, match="QGIS project file"):
        parse_upload("project.qgs", b"<qgis></qgis>")


def test_unsupported_extension_rejected():
    with pytest.raises(FileIngestError, match="Unsupported"):
        assert_supported("data.pdf")
    with pytest.raises(FileIngestError):
        parse_upload("data.xlsx", b"not a spreadsheet")


def test_empty_geojson_rejected():
    with pytest.raises(FileIngestError, match="no features"):
        parse_upload("empty.geojson", _geojson_bytes([]))


def test_zip_shapefile_roundtrip(tmp_path):
    gdf = gpd.GeoDataFrame(
        {"name": ["Poll 1", "Poll 2"], "ward": [1, 2]},
        geometry=[Point(77.2, 28.6), Point(77.3, 28.61)],
        crs="EPSG:4326",
    )
    shp_dir = tmp_path / "shp"
    shp_dir.mkdir()
    gdf.to_file(shp_dir / "polls.shp")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in shp_dir.iterdir():
            zf.writestr(p.name, p.read_bytes())
    out_gdf, summary = parse_upload("polls.zip", buf.getvalue())
    assert summary["feature_count"] == 2
    assert summary["geometry_types"] == {"Point": 2}
    assert "ward" in summary["columns"]


def test_extract_keywords_drops_stopwords():
    # Keywords keep their original form; singular/plural tolerance
    # is applied at match time inside query_upload.
    assert extract_keywords("Find hospitals near me?") == ["hospitals"]
    assert "find" not in extract_keywords("Find hospitals near me?")
    assert extract_keywords("???") == []


def test_query_upload_matches_any_text_column():
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
            "properties": {"name": "City Hospital", "category": "health"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.3, 28.61]},
            "properties": {"name": "Central School", "category": "education"},
        },
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[77.0, 28.5], [77.5, 28.9]]},
            "properties": {"name": "Yamuna River", "category": "water"},
        },
    ]
    gdf, _ = parse_upload("mixed.geojson", _geojson_bytes(features))
    filtered, info = query_upload(gdf, "show hospitals please")
    assert info["filtered"] is True
    assert info["matched_keywords"] == ["hospitals"]
    assert info["per_keyword_counts"]["hospitals"] == 1
    assert len(filtered) == 1
    assert filtered.iloc[0]["name"] == "City Hospital"


def test_query_upload_no_keywords_returns_full_layer():
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
            "properties": {"name": "City Hospital"},
        }
    ]
    gdf, _ = parse_upload("h.geojson", _geojson_bytes(features))
    filtered, info = query_upload(gdf, "???")
    assert len(filtered) == 1
    assert info["filtered"] is False


def test_gdf_to_geojson_dict_preserves_attributes():
    gdf = gpd.GeoDataFrame(
        {"name": ["NH-44"], "type": ["highway"]},
        geometry=[LineString([(77.0, 28.5), (77.5, 28.9)])],
        crs="EPSG:4326",
    )
    d = gdf_to_geojson_dict(gdf)
    assert d["type"] == "FeatureCollection"
    assert d["features"][0]["properties"] == {"name": "NH-44", "type": "highway"}
    assert d["features"][0]["geometry"]["type"] == "LineString"


def test_invalid_polygon_repaired_not_dropped():
    # Self-intersecting "bowtie" rings are routine in real shapefiles.
    # GeoAI repairs these (buffer(0)); we repair with make_valid so the
    # feature still reaches the map instead of breaking it silently.
    from shapely.geometry import Polygon

    bowtie = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
    assert not bowtie.is_valid
    gdf = gpd.GeoDataFrame(
        {"name": ["Bad"]}, geometry=[bowtie], crs="EPSG:4326",
    )
    out = normalize_gdf(gdf)
    assert len(out) == 1
    assert bool(out.geometry.iloc[0].is_valid)
    assert out.crs.to_epsg() == 4326
