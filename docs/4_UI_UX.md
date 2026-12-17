# UI/UX Specification — GeoAgent

## 1. Design Principles
- Chat-first: the primary interaction is a conversational text box, like talking to a GIS analyst
- Map-as-answer: results are never just text — the map is the centerpiece of every response
- Transparent reasoning: show which agent/step is running so the multi-agent nature is visible (a strong demo/interview signal)
- Zero clutter: no login walls, no unnecessary settings — optimized for a fast portfolio demo

## 2. Screen Layout (Streamlit, single page, vertical)
```
┌─────────────────────────────────────────────┐
│  GeoAgent — Ask anything about a place       │
├─────────────────────────────────────────────┤
│  File uploader (GeoJSON / KML / zipped SHP)  │
├─────────────────────────────────────────────┤
│                                             │
│   Map panel (TOP, full width)               │
│   Folium map render (~520px)                │
│                                             │
├─────────────────────────────────────────────┤
│   Chat bar JUST BELOW the map               │
│   [ text input .................. ] [Send]  │
├─────────────────────────────────────────────┤
│   Chat history + agent status badges        │
│   Summary card + attribute/results tables   │
└─────────────────────────────────────────────┘
```
> Layout change: map-on-top with the chat bar directly beneath it
> (replaces the earlier side-by-side chat-left/map-right sketch).
> `st.chat_input` is intentionally NOT used — Streamlit pins it to the
> viewport bottom, which would violate "chat bar just below the map".
> A `st.form` (text input + Send) is used instead so Enter also submits.

## 3. Key Components
| Component | Behavior |
|---|---|
| Chat input | Text box + send button; Enter submits |
| Agent status indicator | Small inline badges: "Interpreting…" → "Fetching…" → "Analyzing…" → "Rendering…" |
| File uploader | Accepts .geojson/.json/.kml/.gpx/.csv/.gpkg/.zip (shapefile); any geometry (point/line/polygon) + any attributes; guides on lone .shp / .qgz |
| Map panel | Folium map on top, auto-fits uploaded/query bounds; points + lines + polygons with attribute popups |
| Chat bar | Text input + Send button directly below the map (form, so Enter submits) |
| Summary card | LLM-written 2–3 sentence plain-language answer above the map |
| Results table | Sortable, columns: name, distance, type; collapsible |
| Clarification prompt | Renders as a normal chat bubble from the assistant when location is missing |
| Export button | Appears after a successful query; triggers PDF download |

## 4. Visual Style
- Palette: deep teal/green (#1F6F54) as accent — ties to the GIS/map theme, consistent with the HLD branding
- Typography: clean sans-serif, generous line height for readability on a demo screen-share
- Map markers: color-coded by feature type with a small legend

## 5. States to Design For
- Empty state: friendly prompt with 2–3 example queries a user can click to try instantly
- Loading state: per-agent status text (not just a generic spinner) — this is a deliberate demo/interview touch
- Empty results: "No hospitals found within 5km — try a wider radius?" with a quick-adjust button
- Error state: plain-language error, no stack traces, with a retry button

## 6. Accessibility & Responsiveness
- Streamlit's default responsive layout; chat panel stacks above map on narrow screens
- All map markers have text labels on hover/click, not color-only differentiation
