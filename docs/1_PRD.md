# Product Requirements Document — GeoAgent

## 1. Problem Statement
GIS analysis today requires specialist tools (ArcGIS/QGIS) and query syntax knowledge. Most people who need spatial answers — "which hospitals are near me," "where should I open a store" — can't write spatial queries. GeoAgent lets anyone ask a geospatial question in plain English and get a mapped, explained answer.

## 2. Target User
- Primary: recruiters/interviewers evaluating this as a portfolio project (signals agentic AI + GIS skill combo)
- Secondary: non-GIS users who want quick spatial answers (students, small business owners, researchers)

## 3. Goals
- G1: Answer natural-language spatial queries with a map + explanation in under 15 seconds
- G2: Demonstrate real multi-agent orchestration (not a single LLM call)
- G3: Run entirely on free-tier infrastructure ($0 cost)
- G4: Be deployable as a public, shareable demo link

## 4. Non-Goals (v1)
- No user accounts / authentication
- No real-time satellite imagery analysis
- No mobile app
- No multi-tenant / billing

## 5. Core User Stories
| ID | Story | Priority |
|---|---|---|
| U1 | As a user, I type a question like "find schools within 2km of X" and see them on a map | P0 |
| U2 | As a user, I get a plain-language summary alongside the map | P0 |
| U3 | As a user, if my query is missing a location, the app asks me to clarify | P0 |
| U4 | As a user, I can ask compound queries (e.g. schools AND hospitals) | P1 |
| U5 | As a user, I can export the result as a PDF report | P1 |
| U6 | As a user, I can see travel time/distance to nearest matching features | P2 |

## 6. Success Metrics
- Query → answer round trip under 15s on free-tier LLMs
- Correctly resolves location + intent for 90%+ of test queries
- Zero paid API usage across the full demo lifecycle
- Public repo + live demo link shared on resume/LinkedIn

## 7. Key Risks
- Free-tier rate limits (RPM/RPD) throttling live demos → mitigated via Groq key rotation (keys 1-4) plus Gemini last resort
- Overpass API fair-use limits on heavy queries → mitigated via caching
- Free hosting cold-starts → acceptable for portfolio use, documented in README

## 8. Out-of-Scope Assumptions
- English-language queries only (v1)
- Assumes internet access to OSM/Nominatim/Overpass APIs
