"""DuckDB Spatial storage layer — MongoDB-inspired GeoAI pipeline, Step 1.

MongoDB concept ``BSON + 2dsphere index`` maps to ``DuckDB GEOMETRY + RTREE``.
Uploaded layers are normalized with the existing, battle-tested
``file_ingest`` parser (all formats, CRS repair, Z-drop, feature cap), stored
in a session-scoped DuckDB file, and indexed immediately on ingestion.

Each layer gets:
  * ``geom``      — EPSG:4326 geometry (web-map friendly)
  * ``geom_3857`` — EPSG:3857 copy for accurate metre-based ST_DWithin
  * two RTREE indexes (the 2dsphere equivalent)
Technical GDAL ids are dropped and column names are sanitized once here, so
every downstream layer sees the same safe identifiers.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import duckdb

from geoagent.core.config import DATA_DIR
from geoagent.services.file_ingest import MAX_FEATURES
from geoagent.services.spatial_common import (
    SpatialInfraError,
    canonical_for,
    check_session_id,
    check_table_name,
    quote_ident,
    sanitize_column,
)

SPATIAL_DIR = DATA_DIR / "spatial"


def default_db_path(session_id: str = "default") -> Path:
    check_session_id(session_id)
    return SPATIAL_DIR / f"{session_id}.duckdb"


def _init(con: duckdb.DuckDBPyConnection) -> None:
    # LOAD first: INSTALL needs network only on first use / fresh environment.
    try:
        con.execute("LOAD spatial")
    except Exception:
        try:
            con.execute("INSTALL spatial")
            con.execute("LOAD spatial")
        except Exception as exc:
            raise SpatialInfraError(f"DuckDB spatial extension unavailable: {exc}") from exc
    # DuckDB 2.x requires an explicit axis order for EPSG:4326 transforms.
    con.execute("SET geometry_always_xy = true")
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS spatial_layers (
            table_name     VARCHAR PRIMARY KEY,
            session_id     VARCHAR NOT NULL,
            source_file    VARCHAR,
            feature_count  INTEGER NOT NULL,
            geometry_types JSON NOT NULL,
            bbox           JSON NOT NULL,
            columns        JSON NOT NULL,
            crs            VARCHAR,
            schema_hash    VARCHAR NOT NULL,
            ingested_at    TIMESTAMP DEFAULT current_timestamp
        )
        """
    )


def connect(session_id: str = "default", db_path: Optional[str] = None) -> duckdb.DuckDBPyConnection:
    """Open a session-scoped DuckDB connection with spatial initialized.

    A file-backed database (default) is deliberate: an in-memory DB is tied
    to one worker/process and disappears between requests.
    """
    check_session_id(session_id)
    target = Path(db_path) if db_path else default_db_path(session_id)
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(target))
    _init(con)
    return con


def _duck_type(dtype: Any) -> str:
    name = str(dtype).lower()
    if "int" in name:
        return "BIGINT"
    if "float" in name or "double" in name:
        return "DOUBLE"
    if "bool" in name:
        return "BOOLEAN"
    if "date" in name:
        return "TIMESTAMP"
    return "VARCHAR"


def _column_map(gdf: Any) -> Dict[str, str]:
    """source column -> sanitized column, skipping technical/geometry fields."""
    used: set = set()
    out: Dict[str, str] = {}
    for col in gdf.columns:
        if str(col) == gdf.geometry.name:
            continue
        info = canonical_for(str(col))
        if info["method"] == "excluded":
            continue
        out[str(col)] = sanitize_column(str(col), used)
    if not out:
        raise SpatialInfraError("Layer has no usable attribute columns.")
    return out


def ingest_gdf(
    con: duckdb.DuckDBPyConnection,
    gdf: Any,
    table_name: str,
    session_id: str = "default",
    source_file: str = "",
) -> Dict[str, Any]:
    """Store a normalized GeoDataFrame as an indexed DuckDB spatial layer."""
    from shapely import wkb

    check_table_name(table_name)
    check_session_id(session_id)
    import geopandas as gpd

    if gdf is None or gdf.empty:
        raise SpatialInfraError("No features to ingest.")
    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)
    elif gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)
    if len(gdf) > MAX_FEATURES:
        gdf = gdf.iloc[:MAX_FEATURES].copy()

    colmap = _column_map(gdf)
    safe_cols = list(colmap.values())
    definitions = ", ".join(
        f"{quote_ident(c)} {_duck_type(gdf[src].dtype)}" for src, c in colmap.items()
    )
    qtable = quote_ident(table_name)
    con.execute(
        f"CREATE OR REPLACE TABLE {qtable} ({definitions}, geom GEOMETRY, geom_3857 GEOMETRY)"
    )

    placeholders = ", ".join("?" for _ in safe_cols)
    insert_sql = (
        f"INSERT INTO {qtable} ({', '.join(quote_ident(c) for c in safe_cols)}, geom) "
        f"VALUES ({placeholders}, ST_GeomFromWKB(?))"
    )
    rows: List[Tuple[Any, ...]] = []
    for _, row in gdf.iterrows():
        values: List[Any] = []
        for src in colmap:
            val = row[src]
            if hasattr(val, "item") and not isinstance(val, (str, bytes)):
                try:
                    val = val.item()
                except Exception:
                    pass
            values.append(val)
        rows.append(tuple(values) + (wkb.dumps(row[gdf.geometry.name]),))
    if rows:
        con.executemany(insert_sql, rows)

    # Stored projected copy: no per-row ST_Transform at query time, and the
    # second RTREE index accelerates metre-based ST_DWithin.
    con.execute(
        f"UPDATE {qtable} SET geom_3857 = "
        "ST_Transform(geom, 'EPSG:4326', 'EPSG:3857', true)"
    )
    idx_geom = f"idx_{table_name}_geom"
    idx_proj = f"idx_{table_name}_proj"
    con.execute(f"CREATE INDEX {idx_geom} ON {qtable} USING RTREE (geom)")
    con.execute(f"CREATE INDEX {idx_proj} ON {qtable} USING RTREE (geom_3857)")

    minx, miny, maxx, maxy = (float(v) for v in gdf.total_bounds)
    # Shapely returns mixed case ("Polygon"); DuckDB ST_GeometryType and the
    # rest of the pipeline use uppercase ("POLYGON"). Normalize once here.
    geometry_types = sorted({str(t).upper() for t in gdf.geom_type.unique()})
    schema_hash = hashlib.sha256(
        ("|".join(sorted(safe_cols)) + "::" + ",".join(geometry_types)).encode("utf-8")
    ).hexdigest()[:16]

    con.execute(
        """
        INSERT OR REPLACE INTO spatial_layers
            (table_name, session_id, source_file, feature_count, geometry_types,
             bbox, columns, crs, schema_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            table_name,
            session_id,
            source_file or None,
            int(len(gdf)),
            json.dumps(geometry_types),
            json.dumps([minx, miny, maxx, maxy]),
            json.dumps({"columns": safe_cols, "source": colmap}),
            str(gdf.crs),
            schema_hash,
        ),
    )
    return {
        "table": table_name,
        "session_id": session_id,
        "feature_count": int(len(gdf)),
        "geometry_types": geometry_types,
        "columns": safe_cols,
        "source_columns": colmap,
        "bbox": [minx, miny, maxx, maxy],
        "schema_hash": schema_hash,
    }


def ingest_file(
    con: duckdb.DuckDBPyConnection,
    filename: str,
    data: bytes,
    table_name: str,
    session_id: str = "default",
) -> Dict[str, Any]:
    """Parse an uploaded file with the existing ingest service, then index it."""
    from geoagent.services.file_ingest import parse_upload

    gdf, _summary = parse_upload(filename, data)
    return ingest_gdf(con, gdf, table_name, session_id, source_file=filename)


def list_layers(
    con: duckdb.DuckDBPyConnection, session_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    if session_id is None:
        rows = con.execute(
            "SELECT table_name, session_id, feature_count, geometry_types, bbox, "
            "schema_hash FROM spatial_layers ORDER BY table_name"
        ).fetchall()
    else:
        check_session_id(session_id)
        rows = con.execute(
            "SELECT table_name, session_id, feature_count, geometry_types, bbox, "
            "schema_hash FROM spatial_layers WHERE session_id = ? ORDER BY table_name",
            (session_id,),
        ).fetchall()
    out = []
    for table, sid, count, geoms, bbox, shash in rows:
        out.append(
            {
                "table": table,
                "session_id": sid,
                "feature_count": count,
                "geometry_types": json.loads(geoms),
                "bbox": json.loads(bbox),
                "schema_hash": shash,
            }
        )
    return out


def get_metadata(con: duckdb.DuckDBPyConnection, table_name: str) -> Dict[str, Any]:
    check_table_name(table_name)
    row = con.execute(
        "SELECT source_file, feature_count, geometry_types, bbox, columns, crs, "
        "schema_hash FROM spatial_layers WHERE table_name = ?",
        (table_name,),
    ).fetchone()
    if not row:
        raise SpatialInfraError(f"Layer {table_name!r} has not been ingested.")
    return {
        "source_file": row[0],
        "feature_count": row[1],
        "geometry_types": json.loads(row[2]),
        "bbox": json.loads(row[3]),
        "columns": json.loads(row[4]),
        "crs": row[5],
        "schema_hash": row[6],
    }


def drop_layer(con: duckdb.DuckDBPyConnection, table_name: str) -> None:
    """Explicitly remove one layer (caller must confirm destructive actions)."""
    check_table_name(table_name)
    con.execute(f"DROP TABLE IF EXISTS {quote_ident(table_name)}")
    con.execute("DELETE FROM spatial_layers WHERE table_name = ?", (table_name,))
