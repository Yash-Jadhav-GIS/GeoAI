# GeoAI Spatial Query Pipeline — DuckDB Spatial implementation

MongoDB-inspired design from `GeoAI Spatial Query Pipeline Architecture`,
adapted to the existing GeoAgent project. This file is the source of truth for
the **uploaded-layer query path** (the PostGIS `pg_*` pipeline remains the
path for curated `gis.*` tables).

## Concept mapping

| MongoDB concept | This implementation | Module |
| :--- | :--- | :--- |
| BSON + `2dsphere` index | DuckDB `GEOMETRY` + two `RTREE` indexes (`geom` 4326, `geom_3857` for metres) | `geoagent/services/spatial_store.py` |
| Compass schema sampling | Layer metadata extractor: safe columns/types, canonical hints, 3 non-null samples, **all** geometry types, bbox, approx count, index inventory | `geoagent/services/spatial_context.py` |
| Query parser & shape | Strict Pydantic `SpatialQueryPlan` + deterministic parameterized SQL compiler (no LLM-written SQL) | `geoagent/services/spatial_plan.py` |
| Plan cache | Prompt+schema-hash cache storing the validated plan; structure-only `shape_key` for observability | `geoagent/services/spatial_cache.py` |
| Cursor execution | GeoJSON FeatureCollection + bbox (lon/lat **and** Leaflet order) | `geoagent/services/spatial_execute.py` |

MongoDB predicate mapping: `$geoIntersects` → `INTERSECTS` (`ST_Intersects`,
boundary-inclusive), `$geoWithin` → `WITHIN` (`ST_Within`, boundary-exclusive),
`CONTAINS` → `ST_Contains`, `$geoNear` → `DWITHIN` (`ST_DWithin` on the 3857
copy, in metres), `$gt/$eq/$in/...` → structured `FieldFilter` objects bound
as SQL parameters.

## Corrections applied vs. the original sketch

1. **Storage**: session-scoped on-disk DuckDB file instead of `:memory:`
   (in-memory DB is lost between requests/workers). Uploads still go through
   the existing `file_ingest.parse_upload` so GPX/CSV/zipped-SHP/KML/GPKG,
   CRS repair, geometry repair, Z-drop and the 5,000-feature cap keep working.
2. **Axis order**: `SET geometry_always_xy = true` is required by DuckDB 2.x
   for EPSG:4326 transforms; without it the sketch's `ST_Transform` errors.
3. **Projected copy**: `geom_3857` is stored and indexed at ingest, so
   `ST_DWithin` does not transform every row at query time.
4. **Property serialization**: `struct_pack(* EXCLUDE (geom))` is invalid in
   DuckDB 2.x (it expands to one struct per column). Properties are built from
   explicitly validated column names: `struct_pack("c" := "c", ...)`.
5. **Generation safety**: `attribute_filter` is *not* a raw SQL string from
   the LLM. It is a structured `FieldFilter` (field/op/value) and all values
   are bound parameters. The Pydantic model also gained `reference_filters`
   (the sketch could not express "Ward 12" **and** "more than 20 beds"),
   `reference_wkt`, `CONTAINS`, `ge=1` limits and layer/field allowlists.
6. **Validation**: `sqlglot` AST check replaces the substring DDL/DML blocklist
   (single SELECT, known tables/columns, mandatory LIMIT). EXPLAIN is inline-
   parameterized for planning only and reports RTREE usage as a warning rather
   than assuming it.
7. **Repair/clarify** path added (bounded, logged) — the sketch had none.
8. **Context quality**: technical ids (`ogc_fid`, `fid`, `objectid`) excluded;
   all distinct geometry types reported (mixed-type uploads are common);
   non-null, de-duplicated sample values; canonical alias hints reused from
   `scripts/canonical_fields.py` instead of duplicating the regex table.
9. **Map payload**: bbox returned in both `[min_lon,min_lat,max_lon,max_lat]`
   and Leaflet `[[min_lat,min_lon],[max_lat,max_lon]]`, with a
   `bbox_degenerate` flag for point-only results; polygons only are simplified.
10. **Concurrency**: sync DuckDB work is wrapped with `asyncio.to_thread` in
    `run_spatial_query_async` and the FastAPI endpoints.

## API

- `POST /geoagent/v1/spatial/upload` — `{filename, data_base64, table_name, session_id}`
  → layer summary. Destructive re-ingest replaces that one layer's table.
- `POST /geoagent/v1/spatial/query` — `{query, session_id, plan?}`. With `plan` the LLM
  is skipped entirely (useful for tests/deterministic clients); otherwise the
  structured translator (`spatial_translator.translate`) uses the existing
  Groq → Gemini chain. Returns `status`, `answer_summary`, `bbox`,
  `bbox_leaflet`, `geojson`, `plan`, `sql`, `shape_key`, `cache_hit`,
  `repaired`, `uses_rtree`, `warnings`.

## Verification

```bash
.venv/Scripts/python.exe -m pytest tests/test_spatial_pipeline.py -q
```

Covers: RTREE index creation, context extraction, mixed geometry types,
two-filter parameterization, shape-key stability, SQL injection/DDL rejection,
DWITHIN on the projected index, end-to-end GeoJSON+bbox response, LLM-skip
cache hit on a normalized prompt, and bounded repair logging.
