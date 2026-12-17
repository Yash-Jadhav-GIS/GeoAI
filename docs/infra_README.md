# GIS Vector Infra (PostGIS backend)

Ingestion pipeline that normalizes heterogeneous GIS vector files (GeoJSON,
SHP, KML, GPKG, FileGDB) into one unified schema in Postgres/PostGIS, plus a
column-registry for semantic NL→SQL resolution.

## Layout

```
scripts/
  ingest.py             # ogr2ogr loader: file -> gis.<table> (+ registry row)
  classify_columns.py   # rule-based column -> canonical field classifier
  canonical_fields.py   # CANONICAL_ALIASES — extend this to teach new names
  common.py             # DB connection + identifier-safety helpers (internal)
docs/infra_README.md    # this file (moved from infra/)
data/raw/               # source files (git-ignored, local only)
```

## 1. Prerequisites

- `ogr2ogr` (GDAL) on PATH. Windows: OSGeo4W or the PostgreSQL bundle
  (`C:\Program Files\PostgreSQL\17\bin`). If reprojection fails with
  `Cannot find proj.db`, the ingest script auto-sets `PROJ_LIB` from the
  install layout; you can also export it yourself.
- Python deps: `pip install -r requirements.txt` (needs `psycopg[binary]`).
- A Postgres with PostGIS available (Supabase works on free tier).

## 2. Configure access (never commit credentials)

```powershell
$env:DATABASE_URL = "postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=require"
```

For persistence across sessions, add `DATABASE_URL=...` to the repo-root
`.env` (git-ignored). Scripts fail loudly if it is missing.

## 3. Enable PostGIS once per database

```sql
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS gis;
SELECT postgis_version();
```

## 4. Ingest a new file

```powershell
python scripts/ingest.py data/raw/states.shp states
```

What it does: loads via ogr2ogr (`-nlt PROMOTE_TO_MULTI -t_srs EPSG:4326
-lco GEOMETRY_NAME=geom`), then a GIST index on `geom` and an upsert into
`gis.dataset_registry` (source file, format, original SRID, geometry type,
row count).

Two load paths (chosen automatically): direct `-f PostgreSQL` when the
ogr2ogr build ships the driver; otherwise `PGDUMP → psql` with identical
flags and end state (this is the case for the PostgreSQL-bundled Windows
ogr2ogr). Column names are lowercased by GDAL in both paths — the
classifier regexes are case-insensitive so this is harmless.

Safety: refuses to overwrite a **non-empty** table — pass `--force` to
confirm. Table names must match `^[A-Za-z_][A-Za-z0-9_]*$`; all SQL uses
parameterized queries + quoted identifiers.

## 5. Classify its columns

```powershell
python scripts/classify_columns.py states
```

Rule-based match against `CANONICAL_ALIASES` first
(`STNAME/STATE/PROVINCE → state_name`, `POP/POP_EST/POPULATION →
population`, ...); the rest are sampled (5 values) and stored as
`resolution_method='unresolved'` with `canonical_field = NULL`. No LLM
calls — unresolved columns print in the summary for a human to map
(then extend `canonical_fields.py` and re-run).

Two more lists in `canonical_fields.py`:
- `PASSTHROUGH_FIELDS` (e.g. `zone_code`) — stored with
  `canonical_field` = raw name, method `'passthrough'` (exposed as-is).
- `EXCLUDED_TECHNICAL_FIELDS` (`ogc_fid`, `fid`, `objectid`) — never
  classified; stale rows for them are deleted on re-classify, so they
  never pollute the unresolved report.

## 6. Geometry ground-truth views

Per ingested table (polygons shown; lines get length only, points neither):

```sql
CREATE OR REPLACE VIEW gis.states_geom_stats AS
SELECT *,
  ST_Area(geom::geography) / 1e6 AS computed_area_sqkm
FROM gis.states;
```

Computed directly from geometry — sidesteps unit ambiguity in raw columns.

## 7. Useful verification queries

```sql
TABLE gis.dataset_registry;
SELECT * FROM gis.column_registry
 WHERE canonical_field IS NULL OR resolution_method = 'unresolved';
-- sanity: points within 50 km of Pune
SELECT name FROM gis.cities
 WHERE ST_DWithin(geom::geography,
       ST_SetSRID(ST_MakePoint(73.85, 18.52), 4326)::geography, 50000);
```

## Relationship to the app's in-memory NL→SQL

`geoagent/services/nl_sql.py` (`infer_roles`) solves the same naming problem
per-upload without a database. The registry here is the persistent,
auditable version of that idea: same canonical names (`population`,
`area`, `length`, `state_name`), same units. A future resolver step can
promote high-confidence registry rows into the agent's prompts.
