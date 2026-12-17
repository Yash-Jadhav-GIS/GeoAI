"""Ingest one GIS vector file into PostGIS (schema `gis`) via ogr2ogr.

Usage:
    python scripts/ingest.py data/raw/states.shp states [--force]

- Geometry promoted to Multi*, reprojected to EPSG:4326, stored as `geom`.
- Refuses to overwrite a NON-EMPTY table without --force (destructive guard).
- Records metadata into gis.dataset_registry (created if missing).
- Password travels via PGPASSWORD child env, never the command line.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import connect, fail, pg_conn_string, pg_ogr_parts, database_url, require_table_name

SCHEMA = "gis"

FORMAT_BY_EXT = {
    ".geojson": "GeoJSON", ".json": "GeoJSON",
    ".shp": "Shapefile", ".zip": "Zipped Shapefile",
    ".kml": "KML", ".gpkg": "GeoPackage", ".gdb": "FileGDB",
}

REGISTRY_DDL = """
CREATE SCHEMA IF NOT EXISTS gis;
CREATE TABLE IF NOT EXISTS gis.dataset_registry (
  table_name      text PRIMARY KEY,
  source_file     text,
  source_format   text,
  original_srid   int,
  geometry_type   text,
  row_count       int,
  ingested_at     timestamptz DEFAULT now()
);
"""


def ogr_binary() -> str:
    path = shutil.which("ogr2ogr")
    if not path:
        fail(
            "ogr2ogr (GDAL) not found on PATH. Install it first: "
            "Windows -> OSGeo4W (https://trac.osgeo.org/osgeo4w) or "
            "PostgreSQL Application Stack Builder; "
            "Debian/Ubuntu -> 'apt-get install gdal-bin'; macOS -> 'brew install gdal'."
        )
    return path


def source_info(filepath: Path) -> dict:
    """Original SRID + geometry type via pyogrio (no DB round-trip)."""
    info = {"srid": None, "geometry_type": None}
    try:
        from pyogrio import read_info

        meta = read_info(str(filepath))
        crs = str(meta.get("crs") or "")
        match = re.search(r"EPSG:(\d+)", crs)
        if match:
            info["srid"] = int(match.group(1))
        geom = str(meta.get("geometry_type") or "")
        info["geometry_type"] = geom.split()[0] or None  # '3D Polygon' -> 'Polygon'
    except Exception as exc:
        print(f"WARN: could not read source metadata ({exc}); continuing.", file=sys.stderr)
    return info


def table_row_count(table: str) -> int | None:
    """Row count of gis.<table>, or None if the table does not exist."""
    from psycopg import sql

    with connect() as conn:
        exists = conn.execute(
            sql.SQL("SELECT to_regclass({})").format(sql.Literal(f"{SCHEMA}.{table}"))
        ).fetchone()[0]
        if not exists:
            return None
        return conn.execute(
            sql.SQL("SELECT COUNT(*) FROM {}.{}").format(
                sql.Identifier(SCHEMA), sql.Identifier(table)
            )
        ).fetchone()[0]


def ensure_proj_lib(env: dict) -> None:
    """Point GDAL at proj.db when the install doesn't (PG-bundled ogr2ogr
    on Windows fails with 'Cannot find proj.db' otherwise). Only fills in
    a missing PROJ_LIB; never overrides an explicit one."""
    import glob

    if env.get("PROJ_LIB"):
        return
    anchor = Path(shutil.which("ogr2ogr") or "ogr2ogr").resolve().parent
    roots = [anchor, anchor.parent]  # binary dir, then install root (PG bundle)
    candidates = []
    for root in roots:
        candidates.append(root / "share" / "proj" / "proj.db")
    for root in roots:
        candidates += [Path(p) for p in glob.glob(str(root / "share" / "contrib" / "*" / "proj" / "proj.db"))]
    for cand in candidates:
        if cand.is_file():
            env["PROJ_LIB"] = str(cand.parent)
            print(f"PROJ_LIB auto-set to {cand.parent}")
            return


def ogr_has_pg_driver() -> bool:
    """True when this ogr2ogr build can write PostgreSQL directly."""
    import re

    try:
        proc = subprocess.run([ogr_binary(), "--formats"],
                              capture_output=True, text=True, timeout=60)
        return bool(re.search(r"^\s*PostgreSQL\s+-vector-", proc.stdout, re.MULTILINE))
    except Exception:
        return False


def psql_binary() -> str:
    """psql next to ogr2ogr (PG bundle) or on PATH. Needed for PGDUMP apply."""
    anchor = Path(shutil.which("ogr2ogr") or "ogr2ogr").resolve().parent
    for cand in (anchor / "psql.exe", anchor / "psql"):
        if cand.is_file():
            return str(cand)
    path = shutil.which("psql")
    if not path:
        fail("psql not found: required to apply the PGDUMP fallback. "
             "Install PostgreSQL client tools and retry.")
    return path


def pg_env(url: str, base_env: dict) -> dict:
    """PGHOST/PGPORT/... env from DATABASE_URL (no secrets on command lines)."""
    from urllib.parse import urlparse

    env = dict(base_env)
    parsed = urlparse(url)
    query = dict(part.split("=", 1) for part in (parsed.query or "").split("&") if "=" in part)
    env["PGHOST"] = parsed.hostname or "localhost"
    env["PGPORT"] = str(parsed.port or 5432)
    env["PGDATABASE"] = (parsed.path or "/postgres").lstrip("/") or "postgres"
    env["PGUSER"] = parsed.username or "postgres"
    if parsed.password:
        env["PGPASSWORD"] = parsed.password
    if query.get("sslmode"):
        env["PGSSLMODE"] = query["sslmode"]
    return env


def run_ogr2ogr(filepath: Path, table: str) -> None:
    url = database_url()
    parts, password = pg_ogr_parts(url)
    env = dict(os.environ)
    ensure_proj_lib(env)
    if password:
        env["PGPASSWORD"] = password
    transform_flags = [
        str(filepath),
        "-nln", f"{SCHEMA}.{table}",
        "-nlt", "PROMOTE_TO_MULTI",
        "-t_srs", "EPSG:4326",
        "-lco", "GEOMETRY_NAME=geom",
    ]
    if ogr_has_pg_driver():
        cmd = ([ogr_binary(), "-f", "PostgreSQL", pg_conn_string(parts)]
               + transform_flags
               + ["-overwrite", "--config", "PG_USE_COPY", "YES"])
        print(f"Running: ogr2ogr -f PostgreSQL ... {filepath.name} -> {SCHEMA}.{table}")
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if proc.returncode != 0:
            fail(f"ogr2ogr failed (exit {proc.returncode}):\n{proc.stderr.strip()[-2000:]}")
        if proc.stderr.strip():
            print(proc.stderr.strip()[-1000:])
        return
    # Fallback: PGDUMP to a temp .sql (same normalization flags), then psql.
    # The dump contains its own DROP TABLE IF EXISTS; our --force guard above
    # already enforces the overwrite policy before we get here.
    import tempfile

    print("ogr2ogr has no PostgreSQL driver here; using PGDUMP -> psql fallback.")
    with tempfile.TemporaryDirectory() as tmpdir:
        dump = str(Path(tmpdir) / "load.sql")
        cmd = [ogr_binary(), "-f", "PGDump", dump] + transform_flags
        print(f"Running: ogr2ogr -f PGDump ... {filepath.name} -> {SCHEMA}.{table}")
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if proc.returncode != 0:
            fail(f"ogr2ogr PGDUMP failed (exit {proc.returncode}):\n{proc.stderr.strip()[-2000:]}")
        apply = [psql_binary(), "-v", "ON_ERROR_STOP=1", "-q", "-f", dump]
        proc = subprocess.run(apply, env=pg_env(url, env), capture_output=True, text=True)
        if proc.returncode != 0:
            fail(f"psql apply failed (exit {proc.returncode}):\n{proc.stderr.strip()[-2000:]}")


def post_load(table: str, filepath: Path, meta: dict) -> int:
    """GIST index + registry upsert. Returns final row count."""
    from psycopg import sql

    with connect() as conn:
        conn.execute(sql.SQL(REGISTRY_DDL))
        conn.execute(
            sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {}.{} USING GIST (geom)").format(
                sql.Identifier(f"{table}_geom_idx"),
                sql.Identifier(SCHEMA), sql.Identifier(table),
            )
        )
        row_count = conn.execute(
            sql.SQL("SELECT COUNT(*) FROM {}.{}").format(
                sql.Identifier(SCHEMA), sql.Identifier(table)
            )
        ).fetchone()[0]
        conn.execute(
            sql.SQL(
                """INSERT INTO gis.dataset_registry
                   (table_name, source_file, source_format, original_srid,
                    geometry_type, row_count, ingested_at)
                   VALUES (%s, %s, %s, %s, %s, %s, now())
                   ON CONFLICT (table_name) DO UPDATE SET
                     source_file = EXCLUDED.source_file,
                     source_format = EXCLUDED.source_format,
                     original_srid = EXCLUDED.original_srid,
                     geometry_type = EXCLUDED.geometry_type,
                     row_count = EXCLUDED.row_count,
                     ingested_at = now()"""
            ),
            (table, filepath.name,
             FORMAT_BY_EXT.get(filepath.suffix.lower(), filepath.suffix or "unknown"),
             meta["srid"], meta["geometry_type"], row_count),
        )
    return row_count


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest a GIS file into PostGIS.")
    parser.add_argument("filepath", help="Source file, e.g. data/raw/states.shp")
    parser.add_argument("table", help="Target table in the gis schema")
    parser.add_argument("--force", action="store_true",
                        help="Allow overwriting a non-empty existing table")
    args = parser.parse_args()

    table = require_table_name(args.table)
    filepath = Path(args.filepath)
    if not filepath.is_file():
        fail(f"Source file not found: {filepath}")

    existing = table_row_count(table)
    if existing and not args.force:
        fail(
            f"Table gis.{table} already has {existing} rows. Re-running would "
            f"OVERWRITE it (ogr2ogr -overwrite). Pass --force to confirm."
        )

    meta = source_info(filepath)
    run_ogr2ogr(filepath, table)
    rows = post_load(table, filepath, meta)
    print(f"OK: gis.{table} <- {filepath.name} "
          f"({rows} rows, src SRID={meta['srid']}, geom={meta['geometry_type']})")


if __name__ == "__main__":
    main()
