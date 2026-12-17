# Backend Schema — GeoAgent

## 1. Database Choice
MongoDB Atlas M0 (free) for session/query documents — flexible schema fits variable agent-state payloads. (Alternative: Supabase Postgres+PostGIS free tier if relational/spatial-indexed storage is preferred later.)

> Implemented today: local SQLite history (`data/geoagent.db`, table `queries`)
> via `geoagent/services/history.py` — stdlib only, zero deps, works offline.
> Every API and Streamlit query (success AND error/clarification paths) is
> recorded with intent, feature count, summary, provider, and errors; the UI
> shows per-session history. Recording never raises, so storage can never
> break answering. MongoDB remains the optional hosted step.

## 2. Collections

### `sessions`
```json
{
  "_id": "ObjectId",
  "session_id": "string (uuid)",
  "created_at": "datetime",
  "last_active_at": "datetime"
}
```

### `queries`
```json
{
  "_id": "ObjectId",
  "session_id": "string (uuid, indexed)",
  "raw_query": "string",
  "structured_intent": {
    "location": "string",
    "feature_types": ["string"],
    "radius_km": "number",
    "filters": "object",
    "sort": "string"
  },
  "provider_used": "string (gemini | groq | openrouter)",
  "status": "string (success | clarification_needed | error)",
  "created_at": "datetime"
}
```

### `results`
```json
{
  "_id": "ObjectId",
  "query_id": "ObjectId (ref: queries._id, indexed)",
  "geojson": "object (feature collection, raw)",
  "analysis_summary": "string",
  "feature_count": "number",
  "map_html_ref": "string (path or blob ref)",
  "created_at": "datetime"
}
```

### `feedback` (optional, P2)
```json
{
  "_id": "ObjectId",
  "query_id": "ObjectId",
  "rating": "number (1-5)",
  "comment": "string"
}
```

## 3. Indexes
- `sessions.session_id` — unique
- `queries.session_id` — for session history lookup
- `results.query_id` — for fast result retrieval

## 4. Caching Layer
- Local SQLite (or `functools.lru_cache` for dev) keyed on `(geocoded_location, feature_type, radius)` to avoid repeat Overpass API calls within a session — protects the free-tier fair-use limit

## 5. Data Retention
- No PII collected (no auth in v1) — session_id is a random UUID, not tied to identity
- Query/result documents auto-expire after 30 days via a MongoDB TTL index (portfolio-project scale, keeps free-tier storage small)

## 6. External API Contracts Consumed
| API | Purpose | Auth |
|---|---|---|
| Nominatim | Geocoding | None (User-Agent header required) |
| Overpass API | Feature/POI queries | None |
| GeoNames | Place/admin boundary lookups | Free username registration |
