"""GeoAgent - File Ingest Service.

Parses user-uploaded geospatial files of *any* geometry type
(Point / LineString / Polygon and Multi* variants) with *any*
attribute schema (hospitals, schools, rivers, roads, boundaries...).

Supported inputs: GeoJSON (.geojson/.json), KML (.kml), GPX (.gpx),
CSV with lon/lat columns (.csv), GeoPackage (.gpkg),
zipped Shapefile (.zip containing .shp).

QGIS project files (.qgz/.qgs/.qlr) are NOT data files — they only
reference layers. Users are told to export those layers instead.
"""

import io
import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import geopandas as gpd

SUPPORTED_EXTENSIONS = {".geojson", ".json", ".kml", ".gpx", ".csv", ".zip", ".gpkg"}
MAX_FEATURES = 5000

# Extensions that are never data: give a targeted explanation instead of
# the generic "unsupported" message.
QGIS_PROJECT_EXTENSIONS = {".qgz", ".qgs", ".qlr"}
SHAPEFILE_PART_EXTENSIONS = {".shp", ".shx", ".dbf", ".prj", ".cpg", ".qpj"}

LON_CANDIDATES = ("longitude", "long", "lon", "lng", "x", "easting")
LAT_CANDIDATES = ("latitude", "lat", "y", "northing")

# GPX layers that duplicate vertices of routes/tracks — skip them so
# features are not double-counted.
GPX_SKIP_LAYERS = {"route_points", "track_points"}


class FileIngestError(ValueError):
    """Raised when an uploaded geospatial file cannot be parsed."""


def detect_extension(filename: str) -> str:
    """Return the lowercase file extension, e.g. '.geojson'."""
    return Path(filename or "").suffix.lower()


def assert_supported(filename: str) -> str:
    """Validate the upload extension. Returns the extension."""
    ext = detect_extension(filename)
    if ext in QGIS_PROJECT_EXTENSIONS:
        raise FileIngestError(
            f"'{filename}' is a QGIS project file, not map data — it only "
            "references layers stored elsewhere. In QGIS, right-click each "
            "layer → Export → Save Features As GeoJSON / KML / GeoPackage / "
            "ESRI Shapefile (zip the .shp + .shx + .dbf + .prj together), "
            "then upload the exported file."
        )
    if ext in SHAPEFILE_PART_EXTENSIONS:
        raise FileIngestError(
            f"A lone '{ext}' file is not a complete shapefile — it needs its "
            "sidecar files (.shp + .shx + .dbf + .prj at minimum). Zip the "
            "whole set together and upload the .zip instead."
        )
    if ext not in SUPPORTED_EXTENSIONS:
        raise FileIngestError(
            f"Unsupported file type '{ext}'. Upload .geojson, .kml, .gpx, "
            ".csv (with lon/lat columns), .gpkg or zipped shapefile (.zip)."
        )
    return ext


def _read_bytes_via_tempfile(data: bytes, suffix: str) -> gpd.GeoDataFrame:
    """Write bytes to a temp file and read with GeoPandas.

    Needed because KML/GPKG drivers require a real file path.
    """
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        return gpd.read_file(tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def _read_geojson_bytes(data: bytes) -> gpd.GeoDataFrame:
    """Parse GeoJSON bytes directly (no temp file needed).

    Features are parsed ONE BY ONE with shapely so a single malformed
    entry (null geometry, mixed 2D/3D rings, bad coordinates) is skipped
    instead of aborting the whole file.
    """
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FileIngestError(f"Invalid GeoJSON file: {exc}") from exc
    try:
        from shapely.geometry import shape

        rows: list = []
        geoms: list = []
        for feat in payload.get("features", []) or []:
            try:
                geom = shape((feat or {}).get("geometry"))
                props = (feat or {}).get("properties") or {}
                rows.append(props if isinstance(props, dict) else {})
                geoms.append(geom)
            except Exception:
                continue  # skip the bad entry, keep the file
        if not geoms:
            raise FileIngestError(
                "Could not parse GeoJSON features: no features with readable geometry.")
        return gpd.GeoDataFrame(rows, geometry=geoms)
    except FileIngestError:
        raise
    except Exception as exc:
        raise FileIngestError(f"Could not parse GeoJSON features: {exc}") from exc


def _find_lon_lat_columns(columns: List[str]) -> Tuple[str, str]:
    """Find longitude/latitude columns by name (case-insensitive)."""
    lowered = {c.lower(): c for c in columns}
    lon_col = next((lowered[c] for c in LON_CANDIDATES if c in lowered), None)
    lat_col = next((lowered[c] for c in LAT_CANDIDATES if c in lowered), None)
    if lon_col is None or lat_col is None:
        raise FileIngestError(
            "CSV needs longitude and latitude columns (e.g. 'lon'/'lat' or "
            f"'longitude'/'latitude'). Found columns: {', '.join(columns) or '(none)'}."
        )
    if lon_col == lat_col:
        raise FileIngestError(
            f"Ambiguous coordinate columns: '{lon_col}' matches both lon and lat. "
            "Rename them to 'lon' and 'lat'."
        )
    return lon_col, lat_col


def _read_csv_bytes(data: bytes) -> gpd.GeoDataFrame:
    """Build points from a CSV with lon/lat columns (any other attrs kept)."""
    import pandas as pd
    from shapely.geometry import Point

    try:
        df = pd.read_csv(io.BytesIO(data))
    except Exception as exc:
        raise FileIngestError(f"Could not parse CSV: {exc}") from exc
    if df.empty:
        raise FileIngestError("CSV contains no rows.")
    lon_col, lat_col = _find_lon_lat_columns([str(c) for c in df.columns])
    try:
        lons = pd.to_numeric(df[lon_col], errors="raise")
        lats = pd.to_numeric(df[lat_col], errors="raise")
    except Exception as exc:
        raise FileIngestError(
            f"Columns '{lon_col}'/'{lat_col}' must contain numbers: {exc}"
        ) from exc
    if ((lons.abs() > 180) | (lats.abs() > 90)).any():
        raise FileIngestError(
            f"Columns '{lon_col}'/'{lat_col}' look out of range for "
            "lon/lat degrees. CSVS are assumed to be EPSG:4326."
        )
    return gpd.GeoDataFrame(
        df, geometry=[Point(x, y) for x, y in zip(lons, lats)], crs="EPSG:4326"
    )


def _read_gpx_bytes(data: bytes) -> gpd.GeoDataFrame:
    """Read waypoints + routes + tracks from a GPX file (any of them)."""
    import pandas as pd

    with tempfile.NamedTemporaryFile(suffix=".gpx", delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        try:
            from pyogrio import list_layers

            layer_names = [name for name, _geom in list_layers(tmp_path)]
        except Exception:
            layer_names = []
        if not layer_names:
            layer_names = ["waypoints"]
        frames = []
        for layer in layer_names:
            if layer in GPX_SKIP_LAYERS:
                continue  # vertices already covered by routes/tracks
            try:
                frames.append(gpd.read_file(tmp_path, layer=layer))
            except Exception:
                continue
        frames = [f for f in frames if f is not None and not f.empty]
        if not frames:
            raise FileIngestError("GPX file contains no waypoints, routes or tracks.")
        return pd.concat(frames, ignore_index=True)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def _read_zip_shapefile(data: bytes) -> gpd.GeoDataFrame:
    """Extract a zipped shapefile to temp dir and read the .shp layer."""
    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = Path(tmpdir) / "upload.zip"
        zip_path.write_bytes(data)
        try:
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(tmpdir)
        except zipfile.BadZipFile as exc:
            raise FileIngestError(f"Invalid zip file: {exc}") from exc
        shp_files = list(Path(tmpdir).rglob("*.shp"))
        if not shp_files:
            raise FileIngestError("Zip contains no .shp file.")
        try:
            return gpd.read_file(str(shp_files[0]))
        except Exception as exc:
            raise FileIngestError(f"Could not read shapefile: {exc}") from exc


def normalize_gdf(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Clean + normalize an arbitrary GeoDataFrame to EPSG:4326."""
    if gdf is None or gdf.empty:
        raise FileIngestError("File contains no features.")
    if "geometry" not in gdf.columns:
        raise FileIngestError("File has no geometry column.")
    gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()].copy()
    if gdf.empty:
        raise FileIngestError("All geometries are empty.")
    if len(gdf) > MAX_FEATURES:
        gdf = gdf.iloc[:MAX_FEATURES].copy()
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)
    else:
        gdf = gdf.to_crs(epsg=4326)
    # Drop Z/M dimensions (e.g. KML POINT Z): Leaflet only needs 2D.
    try:
        from shapely import force_2d

        gdf["geometry"] = force_2d(gdf.geometry.values)
    except Exception:
        pass
    # Repair invalid geometries (self-intersecting rings are routine in
    # real shapefiles): invalid polygons silently break map rendering
    # while attribute tables still work. make_valid may split a geometry
    # (e.g. bowtie -> MultiPolygon) — still renderable. Unrepairable
    # leftovers are dropped so they can't blank the map downstream.
    try:
        from shapely.validation import make_valid

        repaired = [
            make_valid(g) if g is not None and not getattr(g, "is_valid", True) else g
            for g in gdf.geometry
        ]
        gdf = gdf.set_geometry(repaired)
        gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()].copy()
        if gdf.empty:
            raise FileIngestError("No valid geometries after repair.")
    except FileIngestError:
        raise
    except Exception:
        pass
    return gdf


def geometry_type_counts(gdf: gpd.GeoDataFrame) -> Dict[str, int]:
    """Count features by geometry type (Point, LineString, Polygon, ...)."""
    return gdf.geom_type.value_counts().to_dict()


def summarize_gdf(gdf: gpd.GeoDataFrame, filename: str) -> Dict[str, Any]:
    """Build a JSON-serializable summary of an uploaded layer."""
    bounds = gdf.total_bounds  # minx, miny, maxx, maxy
    center: List[float] = [
        float((bounds[1] + bounds[3]) / 2),
        float((bounds[0] + bounds[2]) / 2),
    ]
    attr_columns = [c for c in gdf.columns if c != "geometry"]
    return {
        "filename": filename,
        "feature_count": int(len(gdf)),
        "geometry_types": geometry_type_counts(gdf),
        "columns": attr_columns,
        "bounds": [float(v) for v in bounds],
        "center": center,
        "crs": str(gdf.crs),
    }


def parse_upload(filename: str, data: bytes) -> Tuple[gpd.GeoDataFrame, Dict[str, Any]]:
    """Parse an uploaded file into (GeoDataFrame, summary).

    Raises FileIngestError with a user-friendly message on failure.
    """
    ext = assert_supported(filename)
    if ext in (".geojson", ".json"):
        gdf = _read_geojson_bytes(data)
    elif ext == ".csv":
        gdf = _read_csv_bytes(data)
    elif ext == ".gpx":
        gdf = _read_gpx_bytes(data)
    elif ext == ".zip":
        gdf = _read_zip_shapefile(data)
    else:  # .kml / .gpkg need a temp file for GDAL drivers
        try:
            gdf = _read_bytes_via_tempfile(data, suffix=ext)
        except FileIngestError:
            raise
        except Exception as exc:
            raise FileIngestError(f"Could not read {ext} file: {exc}") from exc
    gdf = normalize_gdf(gdf)
    return gdf, summarize_gdf(gdf, filename)


def gdf_to_geojson_dict(gdf: gpd.GeoDataFrame) -> Dict[str, Any]:
    """Convert a GeoDataFrame to a GeoJSON dict for Folium overlay."""
    return json.loads(gdf.to_json())


def extract_keywords(query: str) -> List[str]:
    """Extract lowercase search keywords from a natural-language query."""
    stopwords = {
        "find", "show", "where", "what", "how", "many", "are", "there",
        "the", "a", "an", "in", "near", "within", "of", "and", "or",
        "me", "display", "list", "all", "any",
    }
    words = [
        w.strip("?,.!;:()\"'").lower()
        for w in (query or "").split()
    ]
    return [w for w in words if w and w not in stopwords and len(w) > 1]


def query_upload(gdf: gpd.GeoDataFrame, query: str) -> Tuple[gpd.GeoDataFrame, Dict[str, Any]]:
    """Filter an uploaded layer by keywords matched against *any* text attribute.

    Returns (filtered_gdf, info) where info has matched_keywords and
    per-keyword hit counts. Empty keywords (or no text columns) returns
    the full layer so the map still shows something useful.
    """
    keywords = extract_keywords(query)
    # pandas 3.x infers `str` dtype for text (not `object`), so accept
    # any string-like column, not just object dtype.
    import pandas as pd

    text_cols = [
        c for c in gdf.columns
        if c != "geometry" and pd.api.types.is_string_dtype(gdf[c])
    ]
    if not keywords or not text_cols:
        return gdf, {"matched_keywords": [], "per_keyword_counts": {}, "filtered": False}
    mask = None
    per_keyword_counts: Dict[str, int] = {}
    lowered = {c: gdf[c].fillna("").astype(str).str.lower() for c in text_cols}
    for kw in keywords:
        # Naive singular/plural tolerance: "hospitals" also matches "hospital".
        candidates = {kw}
        if kw.endswith("ies") and len(kw) > 3:
            candidates.add(kw[:-3] + "y")
        if kw.endswith("es") and len(kw) > 3:
            candidates.add(kw[:-2])
        if kw.endswith("s") and len(kw) > 2:
            candidates.add(kw[:-1])
        col_hits = None
        for c in text_cols:
            series = lowered[c]
            hit = None
            for cand in candidates:
                h = series.str.contains(cand, regex=False)
                hit = h if hit is None else (hit | h)
            col_hits = hit if col_hits is None else (col_hits | hit)
        per_keyword_counts[kw] = int(col_hits.sum())
        mask = col_hits if mask is None else (mask | col_hits)
    filtered = gdf[mask].copy()
    return filtered, {
        "matched_keywords": [k for k, n in per_keyword_counts.items() if n > 0],
        "per_keyword_counts": per_keyword_counts,
        "filtered": True,
    }
