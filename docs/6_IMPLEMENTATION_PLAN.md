# Implementation Plan — GeoAgent

## Phase 0 — Setup (Day 1)
- [x] Init GitHub repo, README skeleton, `.gitignore`, license
- [x] Set up Python env, install LangGraph/LangChain, FastAPI, Streamlit, GeoPandas stack
- [x] Get free API keys: Gemini (AI Studio), Groq, GeoNames username
- [x] Set up project structure and configuration files

## Phase 1 — Core Agents (Days 2–4)
- [x] Build LangGraph `GraphState` schema
- [x] Implement **Query Interpreter** node (LLM + Pydantic structured output)
- [x] Implement **Geodata Fetcher** node (Nominatim + Overpass wrappers)
- [x] Implement **Spatial Analyst** node (buffer/join/distance with GeoPandas/Shapely)
- [x] Wire linear graph: Interpreter → Fetcher → Analyst → (stub) Visualizer
- [x] Test with hardcoded example queries end-to-end

## Phase 2 — Visualization & API (Days 5–6)
- [x] Implement **Visualizer** node (Folium map + ranked table + LLM summary)
- [x] Wrap graph in FastAPI `/query` endpoint with Pydantic request/response models
- [x] Persist every query + result to local SQLite history (API + Streamlit, all paths)
- [ ] Add MongoDB persistence for sessions/queries/results (optional hosted step)
- [ ] Add local caching layer for Overpass calls

## Phase 3 — Robustness (Days 7–8)
- [x] Central LLM chain: Groq keys 1-4 rotate on failure/rate-limit, Gemini last resort (keys never logged)
- [x] Add clarification flag + handling (missing location)
- [x] Add empty-results handling (suggest wider radius)
- [x] Add in-memory rate-limit tracker in the graph gateway

## Phase 4 — Multi-Feature & Parallelism (Days 9–10)
- [x] Extend Interpreter to detect multiple feature types
- [x] Implement parallel Fetcher+Analyst pairs
- [x] Implement Reducer node to merge parallel results
- [x] Test compound queries (e.g. "schools and hospitals")

## Phase 5 — Frontend (Days 11–12)
- [x] Build Streamlit UI: map-on-top, chat bar directly below map
- [x] Render Folium map + summary + collapsible tables
- [x] Add per-agent status indicators during processing
- [x] Add example-query quick-start buttons for empty state
- [x] Add file uploader (GeoJSON/KML/GPX/CSV/GPKG/zipped-SHP, any geometry + attributes)
- [x] Generic keyword search over uploaded attributes + attribute table
- [x] NL-to-filter over uploads (whitelisted IR + LLM translator w/ fallback),
  matches as map highlight layer with auto-fit + stated interpretation

## Phase 6 — Deployment (Day 13)
- [ ] Containerize FastAPI backend, deploy to Hugging Face Spaces (Docker)
- [ ] Deploy Streamlit frontend to Streamlit Community Cloud
- [ ] Configure secrets (API keys) via platform secret managers
- [ ] Smoke-test the full public demo end-to-end

## Phase 7 — Polish & Resume Assets (Days 14–15)
- [ ] Write comprehensive README (architecture diagram, setup, demo link)
- [ ] Add PDF export feature (P1)
- [ ] Record a 5–10 min demo video walkthrough
- [ ] Write a technical blog post / LinkedIn post on the multi-agent architecture
- [ ] Optional (stretch): expose tools via MCP server for interoperability with other agent platforms

## Definition of Done (v1)
- Public demo link live and stable under free-tier rate limits
- GitHub repo with README, architecture diagram, and setup instructions
- At least 3 working query types demoed (single-feature, clarification, multi-feature)
- Zero paid API usage confirmed across the full stack