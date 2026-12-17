# OpenCode Task: GIS Vector Data Infra Setup (PostGIS Backend)

## Objective
Set up a PostGIS-backed ingestion pipeline that normalizes heterogeneous
GIS vector files (GeoJSON, SHP, KML, GPKG, Esri FileGDB) into one unified
schema, and builds a column-registry mapping table for semantic NL→SQL
resolution. Do this end-to-end: connect, enable extension, write scripts,
run them, verify.

## Context
- Target DB: Supabase Postgres (connection string will be provided via
  `DATABASE_URL` env var — do not hardcode credentials anywhere)
- Source files live in `./data/raw/` (mixed formats, unknown schemas)
- Goal schema: every source file becomes one table in a `gis` schema,
  geometry always promoted to Multi*, always reprojected to EPSG:4326
- This infra feeds a downstream NL→SQL agent — column names across
  source files are inconsistent (e.g. STNAME/STATE/PROVINCE all mean
  "state name"; POP/POP_EST/POPULATION all mean "population") and must
  be resolved into canonical fields, not hardcoded.

## Tasks (do these in order, verify each before moving on)

### 1. Environment check
- Confirm `ogr2ogr` (GDAL) is installed; if not, install it
  (`apt-get install gdal-bin` or equivalent for this environment)
- Confirm `psycopg2` or `psycopg` Python package is available
- Read `DATABASE_URL` from environment — fail loudly if missing, do not
  prompt for a hardcoded fallback

### 2. Enable PostGIS
- Connect to the DB and run:
  ```sql
  CREATE EXTENSION IF NOT EXISTS postgis;
  CREATE SCHEMA IF NOT EXISTS gis;
  ```
- Verify with `SELECT postgis_version();`

### 3. Build the ingestion script: `scripts/ingest.py`
- Accepts a filepath and target table name
- Uses `ogr2ogr` via subprocess to load into schema `gis`, with:
  - `-nlt PROMOTE_TO_MULTI`
  - `-t_srs EPSG:4326`
  - `-lco GEOMETRY_NAME=geom`
  - `-overwrite`
- After load, runs `CREATE INDEX IF NOT EXISTS ON gis.<table> USING GIST (geom);`
- Records ingestion metadata (source filename, original CRS, geometry
  type, row count) into a `gis.dataset_registry` table (create this
  table first if it doesn't exist — see schema below)
- Should be runnable as: `python scripts/ingest.py data/raw/states.shp states`

### 4. Create supporting tables
```sql
CREATE TABLE IF NOT EXISTS gis.dataset_registry (
  table_name      text PRIMARY KEY,
  source_file     text,
  source_format   text,
  original_srid   int,
  geometry_type   text,
  row_count       int,
  ingested_at     timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gis.column_registry (
  table_name        text,
  raw_column        text,
  canonical_field   text,     -- e.g. 'state_name','population','area','length'
  unit              text,     -- e.g. 'sqkm','sqm','count', null for text fields
  confidence        float,
  resolution_method text,     -- 'rule' | 'embedding' | 'llm' | 'manual'
  PRIMARY KEY (table_name, raw_column)
);
```

### 5. Build the column-classifier script: `scripts/classify_columns.py`
For a given table, for every non-geometry column:
1. **Rule-based match first** (regex against a small alias dictionary —
   define this dictionary in `scripts/canonical_fields.py` so it's easy
   for me to extend later):
   ```python
   CANONICAL_ALIASES = {
     "state_name": r"^(st|state)_?name$|^province$|^admin.*name$",
     "population": r"^pop(_est)?$|^population$|^density$",
     "area":       r"^area.*$|^shape_?area$",
     "length":     r"^(shape_)?len(gth)?$|^dist(ance)?$",
   }
   ```
2. If no rule matches, sample 5 non-null values from the column and
   flag it as `resolution_method='unresolved'` — do NOT guess with an
   LLM call in this script; leave that for a separate resolver step I
   will wire in later. Just get unresolved columns clearly flagged.
3. Insert/update results into `gis.column_registry`
4. Print a summary table at the end: table_name, raw_column,
   canonical_field (or "UNRESOLVED"), confidence

### 6. Add ground-truth geometry helpers view
Create a view per ingested table that always exposes area/length
computed directly from geometry (sidesteps unit ambiguity in raw
attribute columns):
```sql
CREATE OR REPLACE VIEW gis.<table>_geom_stats AS
SELECT *,
  ST_Area(geom::geography) / 1e6 AS computed_area_sqkm,
  ST_Length(geom::geography) / 1000 AS computed_length_km
FROM gis.<table>;
```
(Only include the relevant column per geometry type — skip length for
polygons, skip area for lines/points.)

### 7. Verification
- Ingest at least one sample file per format if available in
  `./data/raw/` (or create tiny synthetic test files if none exist:
  one GeoJSON point, one SHP polygon)
- Confirm `gis.dataset_registry` and `gis.column_registry` are
  populated correctly
- Run `SELECT * FROM gis.column_registry WHERE canonical_field IS NULL
  OR resolution_method = 'unresolved';` and show me the output
- Run one sanity spatial query (`ST_DWithin` on the ingested points/
  polygons) and confirm it returns rows

### 8. Output
- Commit the two scripts + `canonical_fields.py` + a short
  `docs/infra_README.md` explaining how to run ingestion for a new file
- Do NOT commit `.env` or any credentials
- Report back: which tables were created, row counts, and the list of
  unresolved columns that need canonical mapping decisions from me

## Constraints
- Free-tier only — no paid extensions, no external services beyond
  Supabase/Postgres + local GDAL
- All SQL must be parameterized / use identifiers safely — no raw
  string interpolation of table/column names from user input anywhere
  in these scripts
- Ask me before making a destructive change (dropping a table,
  overwriting existing data) if the target table already has rows
