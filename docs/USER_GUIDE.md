# GeoAgent — User Guide

**Multi-agent geospatial AI assistant: ask in plain English, get a map + explanation.**

- **Frontend:** Streamlit + Folium (`geoagent/ui/app.py`, shim at `frontend/app.py`) — map on top, chat bar just below map
- **Backend (optional for UI):** FastAPI (`geoagent/main.py`) — `POST /geoagent/query`, `GET /health`
- **Agents (LangGraph):** Interpreter → Fetcher (Nominatim + Overpass) → Analyst → Reducer → Visualizer
- **LLM chain:** Groq `openai/gpt-oss-20b` keys 1–4 (rotate on 429/failure) → Gemini 2.5 Flash last resort

---

## 1. Quick Start

### 1.1 Prerequisites
- Python 3.12 / 3.13, internet access (Nominatim / Overpass / LLM APIs)
- Free keys: 1–4x Groq keys, 1x Gemini (AI Studio) key, GeoNames username (optional)

### 1.2 Install & Run

GeoAgent is an installable package:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
geoagent init      # wizard: API keys, models, ports
geoagent doctor    # verify setup
geoagent run       # starts UI + API
```

Keys and model choices are stored in `~/.geoagent/config.toml`; you can also
change them in the app's sidebar **⚙️ Settings** panel. Full details:
[`docs/INSTALL.md`](INSTALL.md).

### 1.3 Running the services separately

```powershell
geoagent ui        # http://localhost:8501
geoagent api       # http://localhost:8001/docs
```

The Streamlit UI runs **standalone** — it calls `geoagent/graph.py` directly.
No backend is needed for normal use. For API/integrations:

```
POST http://localhost:8001/geoagent/v1/query
GET  http://localhost:8001/health
```

Docker (backend only):
```bash
docker build -t geoagent .
docker run -p 8000:8000 --env-file .env geoagent
```

---

## 2. How to Use — Two Modes

### Mode A: Place query (no upload) — live OSM data
1. Open app, ignore uploader.
2. Type in chat bar **just below the map**, press Send (or Enter).
3. Watch badges: `Interpreting → Fetching → Analyzing → Rendering`.
4. Result: Folium map + 2–3 sentence summary + `Query results table` expander + stored history.

### Mode B: Upload your own data + ask
1. Top uploader → select file → wait for `Loaded <name>: N features ...`.
2. Check green layer-info box: filename, count, geometry types, attribute columns.
3. Ask in chat bar below map. The answer + Result Preview table update immediately, and `N records ready` stages the matches.
4. Press **🗺 Show on Map** to draw the staged matches as **red highlight** over the dimmed full layer (map auto-fits). **⬇ Download Result** exports them; **🔄 Reset** restores the base-only map.
5. `✖ Remove uploaded layer` to go back to Mode A. `🗑️ Clear chat` to reset conversation.

> Note: when a layer is uploaded, queries run **only** against that layer (NL-to-filter). Remove it to query Overpass again.

---

## 3. Sample Data Formats

Supported: `.geojson` / `.json`, `.kml`, `.gpx`, `.csv`, `.gpkg`, `.zip` (zipped shapefile).
Rejected with guidance: lone `.shp` / `.shx` / `.dbf` (zip them first), QGIS projects `.qgz` / `.qgs` / `.qlr` (export layers first), `.pdf` / `.xlsx`, etc.
Limits: max 5000 features (truncated), normalized to `EPSG:4326` 2D, CSV assumed `EPSG:4326`.

| Format | Requirement |
|--------|-------------|
| GeoJSON | `FeatureCollection`, any geometry Point/LineString/Polygon/Multi*, any `properties` |
| CSV | Must have lon+lat columns (case-insensitive: `lon/long/longitude/x` + `lat/latitude/y`), values numeric, lon ±180 / lat ±90 |
| KML | Placemarks, Z dropped to 2D |
| GPX | Waypoints + routes + tracks merged (`route_points`/`track_points` skipped to avoid doubles) |
| GPKG | Any layer readable by GeoPandas/GDAL |
| ZIP | Must contain at least one `.shp` (+ sidecars `.shx/.dbf/.prj`) |

### Copy-paste samples

**1. hospitals.geojson (points)**
```json
{
  "type": "FeatureCollection",
  "features": [
    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.2, 28.6]},
     "properties": {"name": "City Hospital", "category": "health", "beds": 120}},
    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.3, 28.61]},
     "properties": {"name": "Care Clinic", "category": "health", "beds": 20}},
    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.4, 28.62]},
     "properties": {"name": "Central School", "category": "education", "beds": 0}}
  ]
}
```

**2. places.csv**
```csv
name,category,lon,lat
City Hospital,health,77.2,28.6
Central School,education,77.3,28.61
Yamuna Ghat,water,77.25,28.62
```

**3. roads.geojson (lines)**
```json
{
  "type": "FeatureCollection",
  "features": [
    {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[77.0, 28.5],[77.5, 28.9]]},
     "properties": {"name": "NH-44", "type": "highway"}}
  ]
}
```

**4. districts.geojson (polygons)**
```json
{
  "type": "FeatureCollection",
  "features": [
    {"type": "Feature",
     "geometry": {"type": "Polygon", "coordinates": [[[77.0,28.0],[78.0,28.0],[78.0,29.0],[77.0,29.0],[77.0,28.0]]]},
     "properties": {"district": "Central", "population": 500000}}
  ]
}
```

**5. lakes.csv (for NL-filter demo)**
```csv
name,district,type,lon,lat
Pashan Lake,Pune,lake,73.78,18.53
Khadakwasla Lake,Pune,lake,73.77,18.44
Khadki Lake,Pune,lake,73.83,18.56
City Hospital,Mumbai,hospital,72.9,19.1
```

---

## 4. Sample Queries

### A. Place queries (Mode A — Overpass)
```
find schools near Boston
find hospitals within 5km of New York
Find hospitals within 5km of Nagpur Railway Station
find parks near San Francisco
find schools within 2km of Connaught Place Delhi
```

Multi-feature (parallel fetch + merged map):
```
find parks and shops near San Francisco
Show schools and hospitals within 3km of downtown
```

Administrative areas (region-constrained search — only that region's areas map):
```
show me districts in Maharashtra
cities in Maharashtra
```
District/state/city questions search *within* the geocoded region (typos forgiven via the geocoder: `maharastra` → Maharashtra), not a radius circle. The map auto-fits the region's bounding box.

Clarification / empty-result flows:
```
find hospitals nearby
→ assistant: "Which location should I search near?" → reply e.g. "Pune"
find schools within 2km of X
→ if 0 results: "No features found within 2km. Try a wider radius?" (auto-suggests 2x up to max)
```

### B. Upload queries (Mode B — instant → NL-to-SQL → NL-to-filter)
Questions run through three tiers, fastest first:
1. **Instant (offline, milliseconds)** — rankings and comparisons, no LLM call.
Answered from a template, and repeat questions reuse cached translations:
```
top 10 by population
bottom 5 by area
largest 3 rivers
beds > 100
rivers longer than 6 km
```
Column names need not be exact (`population` matches `POP2020`, `area` matches `Shape_Area`); units convert automatically (km→m, acres→sqm).
2. **NL-to-SQL** — analytic questions (averages/counts, translated SQL shown in the `🧮 Translated SQL` expander):
```
average beds by category
count samples for each category
show hospitals with beds greater than 100
largest hospital by beds
min and max beds for health category
```
Row-style matches highlight in red on the map; aggregates (AVG/COUNT/…) answer
with the result table while the full layer stays on the map.

Simple keyword questions still work via NL-to-filter fallback (also used offline):
```
show hospitals
beds more than 100
category in health, education
show highways
how many schools?
```

With `lakes.csv` uploaded:
```
How many lakes in Pune?
show lakes
district Pune
```

How it’s understood (shown in answer):
- SQL path → `SQL: SELECT "category", AVG("beds") ... GROUP BY "category" LIMIT 100`
- Filter path → `Understood as: beds gt 100`
- No LLM keys → keyword fallback: `show hospitals` searches all text columns (plural-tolerant), note `_(keyword search — set GROQ_API_KEY_1 for smarter queries)_`

Supported ops: `eq / neq / contains / gt / gte / lt / lte / in` + `and/or` + `limit`, plus SQL `AVG/COUNT/MIN/MAX/SUM/GROUP BY/ORDER BY`. Safety: single `SELECT` only, 100-row cap, unknown columns rejected, execution under a read-only SQLite authorizer — user text is never executed as code.

Attribute-name mapping (the LLM identifies which column holds which value):
| You ask about | Matches columns like | Unit handling |
|---|---|---|
| length (`rivers longer than 10 km`) | `length`, `shape_length`, `size` (on lines) | m ↔ km ×1000, m ↔ miles ×1609.34, converted in SQL |
| area (`largest district by area`) | `area`, `Shape_Area`, `acres`, `size` (on polygons) | sqm ↔ sqkm ×1e6, sqm ↔ acres ×4046.86, sqm ↔ hectares ×1e4 |
| population (`most populated ward`) | `pop`, `POP2020`, `population`, `residents` | counts compared directly |
| names / types | `name`/`WardName`, `category`/`landuse` | text match |

The prompt receives per-column role hints + sample values, so `shape_length` in meters correctly answers `longer than 10 km` as `WHERE "shape_length" > 10*1000`. Unknown names fall back to sample magnitudes; invented columns are rejected.

---

## 5. Reading Results

- **Map (top):** Mode A = markers + popups (name/distance/type); Mode B = full layer dimmed + matches in red, auto-fit to matches (aggregates keep the full layer).
- **Layer stats (Mode B):** `📊 Get Stats` button by the map opens the overview on demand (counts, geometry chart, CRS/bounds, min/max/avg, top values, missing values). Map stays full-width.
- **Matching features:** filtered attribute table + `⬇ Download matches (GeoJSON)` for the current matches.
- **Chat:** user bubble + assistant summary (2–3 sentences, LLM or templated fallback).
- **Translated SQL (Mode B):** `🧮` expander shows the generated `SELECT` when NL-to-SQL answered.
- **Matching features (attribute table):** current matches (Mode B), all columns, generic for any schema.
- **Query results table:** raw Overpass features (Mode A).
- **Stored query history:** per-`session_id`, in local SQLite `data/geoagent.db` — time, query, source (`upload`/`overpass`), feature count, provider (`groq-N`/`gemini`), errors. Recording never breaks answering.

API shape (if using FastAPI):
```json
POST /geoagent/query
{"query": "find schools near Boston", "session_id": "uuid"}
→ {"map_html": "<...>", "summary": "...", "table": [...], "errors": [...]}
```

---

## 6. Use Cases

- Quick POI lookup: hospitals / schools / parks / shops near a place
- Multi-category comparison on one map (schools + hospitals)
- Explore your own file without GIS software: hospitals, wards, rivers, roads, boundaries, survey GPX, election booths
- Filter by attributes in plain English (`beds > 100`) with transparent interpretation
- Portfolio demo of LangGraph multi-agent orchestration with visible agent badges

---

## 7. Limitations (v1)

- **English queries only.**
- **Free-tier rate limits:** Groq ~30 RPM/key (4-key rotation), Gemini ~15 RPM / ~1500 req/day; Overpass fair-use + Nominatim (User-Agent required). Heavy/rapid queries throttle or cold-start on free hosting.
- **Data accuracy = OpenStreetMap.** Incomplete areas return few/no results; geocoding may fail on vague names → clarification prompt.
- **Radius-bounded:** needs a location; `nearby` alone always asks for location. Empty results only suggest wider radius (no auto re-run beyond max).
- **Uploads:** 5000-feature cap, `EPSG:4326` assumed for CSV, KML Z dropped, GPX vertex layers skipped, lone `.shp` / `.qgz` rejected, no `.xlsx/.pdf`.
- **No auth / sessions are local:** `session_id` is random UUID, history in local SQLite only (MongoDB optional, not wired by default), 30-day TTL is design-only.
- **No PDF map snapshot** — `/generate-pdf` (or the Export PDF button) covers summary + table; map image export is future work. No satellite imagery, no mobile app, no multitenancy/billing.
- **Errors are friendly by design** — no stack traces; check `errors` field / history expander for detail. Keys never logged (labels `groq-2`, `gemini`).

Troubleshooting:
| Symptom | Fix |
|---------|-----|
| `Missing map dependency folium` | Activate `.venv`, `pip install -r requirements.txt`, re-run with same Python |
| `Could not geocode` / clarification loop | Use full name: `Nagpur Railway Station` not `station` |
| `No features ... wider radius?` | Increase radius, e.g. `within 10km of ...` |
| `Rate limit exceeded` / `Having trouble reaching AI` | Wait 60s, check `.env` keys, Gemini as last resort |
| CSV rejected | Check `lon/lat` column names, numeric, in range |
| `.shp` / `.qgz` rejected | Zip `.shp+.shx+.dbf+.prj` → upload `.zip`; QGIS → Export layer as GeoJSON/KML/GPKG |

---

## 8. Upcoming Development

From `docs/6_IMPLEMENTATION_PLAN.md` Phases 6–7 + PRD P1/P2:

- [ ] **PDF export (P1):** ReportLab PDF from map snapshot + summary + table (button exists as placeholder)
- [ ] **Deployment:** HF Spaces (Docker backend) + Streamlit Community Cloud (frontend), secrets via platform managers, public demo link + smoke test
- [ ] **Persistence:** MongoDB Atlas M0 / Supabase PostGIS for sessions/queries/results; Overpass cache (`(location, feature, radius)` LRU) to protect fair-use
- [ ] **Polish & resume assets:** full README diagram, 5–10 min demo video, tech blog/LinkedIn post, ≥3 query types demoed, $0-cost verified
- [ ] **P2 / stretch:** travel time/distance to nearest (OSMnx/NetworkX routing in UI), ratings/feedback table, follow-up queries reusing `geodata` (`now show only top 3`), MCP server exposure for other agent platforms
---

## 9. Slash commands (skip NL parsing — unambiguous intents)

Messages starting with `/` bypass the Interpreter entirely, in both the
Streamlit chat bar and `POST /geoagent/v1/query`. Unknown commands return
the valid list instead of failing silently. Discover them via **⌨ Slash
commands** in the empty state.

| Command | Example |
|---|---|
| `/show`, `/buffer`, `/nearest`, `/within`, `/stats` | `/show hospitals in Nagpur` · `/buffer 5km around Pune` · `/nearest hospitals to 19.07,72.87 count=3` · `/stats districts in Maharashtra` |
| `/route` | `/route from Pune Station to Airport` (OSMnx drive network; honest error when unavailable) |
| `/filter-top`, `/filter`, `/compare`, `/schema` | `/filter-top 3 cities by pop_est desc` · `/filter cities where pop_est > 1000000` · `/compare Pune vs Nagpur on pop_est` · `/schema cities` — canonical fields from `gis.column_registry`; unknown attributes explain themselves + point at `/schema` |
| `/intersect`, `/union`, `/difference` | `/intersect districts with cities` — PostGIS set ops on `gis.*` layers (needs `DATABASE_URL`) |
| `/export`, `/generate-pdf` | `/export geojson` (+`csv`, `shp` best-effort) · `/generate-pdf` — act on the last stored result; download via `GET /geoagent/v1/artifact/<file>` or the Streamlit download button (PDF covers summary + table, no map snapshot in v1) |
| `/undo`, `/history`, `/clarify`, `/help` | session-only, never re-run the graph |

---

*Tip: start with `find schools near Boston` (Mode A), then upload `lakes.csv` and ask `How many lakes in Pune?` (Mode B) — covers both pipelines in 2 minutes.*
