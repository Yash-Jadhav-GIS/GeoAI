# App Flow — GeoAgent

## 1. Primary Flow: Single-Feature Spatial Query
1. User opens Streamlit app, sees chat input + empty map panel
2. User types: "Find hospitals within 5km of Nagpur Railway Station"
3. Frontend POSTs query + session_id to `/query`
4. **Query Interpreter agent** extracts: location="Nagpur Railway Station", feature="hospitals", radius=5km
5. **Geodata Fetcher agent** geocodes location via Nominatim → lat/lon; queries Overpass API for hospitals in buffer
6. **Spatial Analyst agent** builds the buffer geometry, spatial-joins features, computes distances
7. **Visualizer agent** renders Folium map with markers + builds ranked table; LLM writes a 2–3 sentence summary
8. Response returned to Streamlit → map + summary + table rendered in chat

## 1b. Upload Flow: User-Supplied Map Data (any geometry, any attributes)
1. User uploads `.geojson` / `.kml` / `.gpx` / `.csv` (lon/lat) / `.gpkg` /
   zipped shapefile (`.zip`). Lone `.shp` parts and QGIS projects
   (`.qgz`/`.qgs`) are rejected with instructions (zip the set / export layers)
2. **File Ingest service** parses it with GeoPandas, normalizes to EPSG:4326
   (2D), and summarizes: feature count, geometry types, attribute columns
3. Map (top) renders the layer immediately: points as markers, lines in
   accent color, polygons filled — popups expose ALL attributes
4. User asks a dynamic question in the chat bar below the map, e.g.
   "show hospitals", "beds more than 100", "category in health, education":
   the NL-to-filter service translates it to a whitelisted predicate IR
   (Groq keys 1-4 with rotation when set, else keyword fallback) and executes
   it with GeoPandas — user text is never interpolated into code
5. Matches render DIRECTLY on the map as a red highlight layer over the
   dimmed full layer, the map auto-fits to the matches, and the answer is
   drafted by the LLM from the matches + interpretation ("Understood as:
   beds gt 100") — templated fallback when offline — while the attribute
   table shows only the matching rows
6. With no upload, queries fall through to the Primary Flow (Overpass)

## 2. Clarification Sub-Flow
1. User types an ambiguous query: "find hospitals nearby" (no location)
2. Interpreter agent detects missing `location` field
3. Graph routes to **Clarification node** instead of Fetcher
4. App responds: "Which location should I search near?"
5. User replies with a location → flow resumes at step 5 of Primary Flow

## 3. Multi-Feature (Parallel) Sub-Flow
1. User types: "Show schools and hospitals within 3km of downtown"
2. Interpreter extracts two feature types: `["schools", "hospitals"]`
3. Graph fans out via **Send API**: two parallel Fetcher→Analyst worker pairs run concurrently
4. **Reducer node** merges both result sets
5. Visualizer renders both feature sets on one map with distinct marker colors + combined summary

## 4. Fallback Sub-Flow
1. Any agent's LLM call tries Groq key 1; on 429/connection/auth failure it
   rotates to keys 2 → 3 → 4 automatically (central `llm_chain`, one place)
2. After all Groq keys fail, Gemini is tried once as the last resort
3. Only when everything fails is a friendly error returned: "Having trouble
   reaching the AI service — please retry in a moment" (key material is
   scrubbed from all errors/logs; provider labels read "groq-2", "gemini")

## 5. Report Export Sub-Flow (P1)
1. User clicks "Export PDF" after receiving results
2. Backend calls ReportLab to generate a PDF from map snapshot + summary + table
3. Streamlit serves the PDF as a download

## 6. Session & History
- Each session_id persists prior queries + results in MongoDB/Supabase
- Follow-up queries ("now show only the top 3") reuse prior `geodata` from state instead of re-fetching
