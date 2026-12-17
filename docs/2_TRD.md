# Technical Requirements Document — GeoAgent

## 1. Architecture Summary
Multi-agent system orchestrated by LangGraph, exposed via FastAPI, consumed by a Streamlit UI. See HLD for full diagram.

## 2. Tech Stack
| Layer | Technology | Notes |
|---|---|---|
| Orchestration | LangGraph + LangChain | StateGraph, conditional edges, Send API for fan-out |
| Primary LLM | Groq Llama 3.3 70B, keys GROQ_API_KEY_1..4 rotating | ~30 RPM per key, low latency; a 429/failure rotates to the next key |
| Fallback LLM | Google Gemini 2.5 Flash (AI Studio) | ~15 RPM / ~1,500 req/day free; last resort after Groq keys exhaust |
| Backend | FastAPI | Async endpoints, Pydantic validation |
| Frontend | Streamlit | Map-on-top UI, chat bar below map, file uploader, Folium maps inline |
| Geoprocessing | GeoPandas, Shapely, PyProj, OSMnx, NetworkX | Buffers, joins, routing graphs |
| File ingest | GeoPandas + Pyogrio/GDAL | GeoJSON/KML/GPX/CSV/GPKG/zipped-SHP, any geometry + attributes, normalized to EPSG:4326 (2D). QGIS project files (.qgz/.qgs) rejected with export guidance |
| Geodata APIs | Nominatim, Overpass API, GeoNames | Free, key-optional/registration-only |
| Database | MongoDB Atlas M0 or Supabase PostGIS | Session + query history |
| Cache | SQLite / in-memory LRU | Avoid repeat Overpass calls |
| Maps | Folium (Leaflet) | No API key required |
| Hosting | HF Spaces (backend) + Streamlit Community Cloud (frontend) | Free container hosting |

## 3. Functional Requirements
- FR1: Parse free-text query into structured intent `{location, feature_type, radius, filters, sort}`
- FR2: Geocode location string → lat/lon via Nominatim
- FR3: Fetch matching features from Overpass API within computed geometry
- FR4: Run spatial operation (buffer/intersect/nearest/route) via GeoPandas/Shapely/OSMnx
- FR5: Render results as an interactive map + ranked table
- FR6: Generate natural-language summary of results via LLM
- FR7: Support parallel multi-feature-type queries via LangGraph Send API
- FR8: Rotate Groq keys 1-4 on failure/rate-limit, then fall back to Gemini; surface a friendly error only when all fail
- FR9: Ingest user-uploaded GeoJSON/KML/GPX/CSV/GPKG/zipped-Shapefile of any
  geometry type (Point/LineString/Polygon + Multi*) with any attribute schema;
  render generically with attribute popups and filter by keyword query.
  CSVs map lon/lat columns (assumed EPSG:4326); lone .shp parts and QGIS
  project files (.qgz/.qgs/.qlr) get actionable guidance instead of raw errors
- FR10: Answer dynamic natural-language questions over an uploaded layer
  (NL-to-filter): translate to a whitelisted predicate IR
  (eq/neq/contains/gt/gte/lt/lte/in, and/or, limit, keyword fallback),
  execute with GeoPandas, render matches as a map highlight layer with
  auto-fit, and state the interpretation. Never interpolate user text
  into executable code

## 4. Non-Functional Requirements
- NFR1: End-to-end response time < 15s for a single-feature-type query on free tier
- NFR2: Zero recurring infrastructure cost
- NFR3: Graceful degradation — clear error messages, not raw stack traces, on API failures
- NFR4: All secrets (API keys) stored via platform secret manager, never committed

## 5. API Contracts (FastAPI)
```
POST /query
  body: { "query": string, "session_id": string }
  response: { "map_html": string, "summary": string, "table": [...], "errors": [...] }

GET /health
  response: { "status": "ok" }
```

## 6. LangGraph State Schema
```python
class GraphState(TypedDict):
    raw_query: str
    structured_intent: dict | None
    geodata: dict | None
    analysis_result: dict | None
    map_html: str | None
    summary: str | None
    errors: list[str]
    provider_used: str
```

## 7. Error Handling
- LLM call fails → rotate to next Groq key → Gemini last resort → surface friendly error only when all fail (keys never logged)
- Nominatim returns no match → clarification node prompts user to refine location
- Overpass returns 0 features → suggest wider radius, don't fail silently

## 8. Constraints
- Must operate entirely within free-tier rate limits of all third-party services
- No paid API keys anywhere in the stack
