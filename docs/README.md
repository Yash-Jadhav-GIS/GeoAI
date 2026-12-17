# GeoAgent: Multi-Agent Geospatial AI Assistant

[![GeoAgent Demo](https://img.shields.io/badge/Demo-Portfolio%20Link-ff6b6b)](https://geoagent-demo.hf.space)
[![Built with LangGraph](https://img.shields.io/badge/Framework-LangGraph-ff6b6b)](https://langchain.com/langgraph)
[![Free Tier](https://img.shields.io/badge/Cost-Free%20Tier-ff6b6b)](https://github.com/georust/geoagent)

## 📖 Project Overview

**GeoAgent** answers plain-English geospatial questions with an interactive
map + explanation. Ask *"find schools near Boston"* or *"show me districts
in Maharashtra"* and get markers, a summary, a results table, and a
relevance score for how well the query was understood.

Three ways to ask: **place queries** (live OpenStreetMap data), **uploaded
layers** (your own GeoJSON/KML/CSV/… with NL-to-SQL analytics), and **slash
commands** (unambiguous shortcuts like `/nearest hospitals to Pune`).

### Core Features

| Feature | Status |
|---------|--------|
| Natural language place queries (radial + administrative-area search) | ✅ Working |
| Upload any layer → instant queries, NL-to-SQL, keyword search | ✅ Working |
| 19 slash commands (`/show`, `/nearest`, `/filter-top`, …) | ✅ Working |
| Interactive Folium maps (simplified for heavy layers) | ✅ Working |
| LLM-generated summaries (Groq rotation → Gemini fallback) | ✅ Working |
| LLM-as-judge eval (relevance score on every answer) | ✅ Working |
| Strict guardrails + clarification flow | ✅ Working |
| Empty results → wider radius suggestion | ✅ Working |
| Query history in SQLite (per session, with eval scores) | ✅ Working |
| PDF / GeoJSON / CSV / SHP export of results | ✅ Working |
| PostGIS ingestion pipeline + canonical column registry | ✅ Working |
| Streamlit chat UI + FastAPI backend | ✅ Working |

### 🏗️ Architecture

```mermaid
graph TD
    A[User Query] --> B{Slash command?}
    B -- /show /nearest ... --> C[Command Executor]
    B -- plain English --> D[Query Interpreter]
    D --> E[Geodata Fetcher<br/>radial or area search]
    C --> E
    E --> F[Spatial Analyst]
    F --> G[Reducer]
    G --> H[Visualizer]
    G --> I[LLM Eval Judge]
    H --> J[Map + Summary + Scores]
    I --> J

    style A fill:#f9f,stroke:#333,stroke-width:2px
    style B fill:#ffd,stroke:#333,stroke-width:2px
    style E fill:#bbf,stroke:#333,stroke-width:2px
    style I fill:#cfc,stroke:#333,stroke-width:2px
    style J fill:#bbf,stroke:#333,stroke-width:2px
```

Upload questions take a shorter path: instant offline parser → NL-to-SQL
(read-only, validated) → keyword fallback — with translated SQL shown in
the UI.

### Tech Stack

| Layer | Technology |
|-------|-----------|
| **Orchestration** | LangGraph + LangChain (parallel visualizer + eval fan-out) |
| **Primary LLM** | Groq `openai/gpt-oss-20b`, keys 1-4 rotating on 429/failure |
| **Fallback LLM** | Gemini 2.5 Flash (AI Studio, free tier, last resort) |
| **Backend** | FastAPI + Pydantic validation |
| **Frontend** | Streamlit + Folium maps |
| **Geoprocessing** | GeoPandas, Shapely, PyProj, OSMnx, NetworkX |
| **Geodata APIs** | Nominatim, Overpass API (free, no key required) |
| **Databases** | SQLite history/eval (built-in); optional PostGIS (Supabase/local) |
| **Exports** | ReportLab (PDF), GeoPandas (SHP), GeoJSON/CSV |
| **Hosting** | HF Spaces (backend) + Streamlit Community Cloud (frontend) |

### 🚀 Quick Start

```powershell
# 1. Clone and enter the project
git clone https://github.com/your-username/geoagent.git
cd geoagent

# 2. Create environment + install the package
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .

# 3. Configure keys and models (interactive wizard)
geoagent init
#   stores ~/.geoagent/config.toml (owner-only permissions)
#   you can also change keys/models later in the app's sidebar Settings panel

# 4. Check the setup
geoagent doctor

# 5. Run everything
geoagent run
# UI:  http://localhost:8501
# API: http://localhost:8001/docs
```

`geoagent api` and `geoagent ui` start the two services separately;
`geoagent config show` prints masked configuration. See
[`docs/INSTALL.md`](INSTALL.md) for full details, env overrides and troubleshooting.

### 💬 Query Examples

**Place queries** — live OpenStreetMap data, markers + buffer + summary:

| Query | Expected Result |
|-------|----------------|
| `find schools near Boston` | School markers, nearest school, distances |
| `find hospitals within 5km of Nagpur Railway Station` | Hospital markers + buffer polygon |
| `find parks and shops near San Francisco` | Two feature sets, distinct colors, merged summary |
| `show me districts in Maharashtra` | Only Maharashtra's districts (area search, map auto-fits the state) |
| `find hospitals nearby` | Clarification: *"Which location should I search near?"* |
| `hi` / `2+2` | Guardrail: redirected to map questions, no LLM call wasted |

**Uploaded layers** — upload `places.csv` / `hospitals.geojson` / zipped SHP, then ask.
Three tiers, fastest first (translated SQL shown in the UI):

| Query | Tier | Expected Result |
|-------|------|----------------|
| `top 10 by population` | ⚡ instant (offline, ms) | Top rows ranked, red map highlight |
| `beds > 100` / `rivers longer than 6 km` | ⚡ instant (units auto-converted) | Matches + map zoom |
| `average beds by category` | 🧮 NL-to-SQL | Aggregate table (AVG/COUNT/…) |
| `largest hospital by beds` | 🧮 NL-to-SQL | Single-row answer + SQL shown |
| `show hospitals` | 🔎 keyword fallback (offline) | Text-column matches |

**Slash commands** — unambiguous shortcuts, same in chat and API:

| Command | Example | What happens |
|---------|---------|--------------|
| `/show`, `/buffer`, `/nearest` | `/show hospitals in Nagpur` · `/buffer 5km around Pune` · `/nearest hospitals to 19.07,72.87 count=3` | Map + ranked results, no NL parsing |
| `/stats`, `/within`, `/route` | `/stats districts in Maharashtra` · `/within Andheri inside Mumbai` · `/route from Pune Station to Airport` | Aggregates / containment verdict / OSMnx drive route |
| `/filter-top`, `/filter`, `/compare` | `/filter-top 3 cities by pop_est desc` · `/filter cities where pop_est > 1000000` · `/compare Pune vs Nagpur on pop_est` | PostGIS queries on canonical fields (`pop_est` → `population`) |
| `/intersect`, `/union`, `/difference` | `/intersect districts with cities` | PostGIS `ST_*` set ops with areas |
| `/schema` | `/schema cities` | Shows raw → canonical mapping (`pop_est → population`) |
| `/export`, `/generate-pdf` | `/export geojson` | Downloads last result; PDF = summary + table |
| `/undo`, `/history`, `/clarify`, `/help` | `/history` | Session-only, never re-runs the graph |

### 🎯 Use Cases

- **Students & researchers** — explore any region hands-free: *"cities in Maharashtra"*, then `/compare Pune vs Nagpur on pop_est`.
- **Small business owners** — site selection: `/nearest hotels to <address> count=5`, competitors via `/show shops in <area>`.
- **Civic & election teams** — upload ward/booth shapefiles, ask `top 10 wards by population`, export matches as GeoJSON for field apps.
- **Environment & agriculture** — upload farm/river/forest layers; `area bigger than 50 acres`, average rainfall by district, download filtered sets.
- **Real estate & logistics** — `/buffer 2km around <station>`, `/route from warehouse to port`, containment checks with `/within`.
- **Data journalists** — one question → map + table + PDF report (`/generate-pdf`) ready to embed.
- **GIS learners** — `/schema` reveals exactly which column meant what; translated SQL is shown for every analytic answer.

### 📁 Project Structure

```
geoagent/
├── geoagent/             # Python package
│   ├── agents/          # LangGraph nodes (Interpreter, Fetcher, Analyst, Visualizer)
│   ├── core/            # Config, state, LLM chain (Groq rotation → Gemini), prompts glue
│   ├── services/        # Nominatim, Overpass, file ingest, NL-to-filter,
│   │                    # NL-to-SQL, instant queries, eval judge, slash commands
│   ├── prompts/         # All LLM prompts as Jinja templates (never inline)
│   ├── api/             # FastAPI routes (/query, /artifact/{file})
│   └── main.py          # FastAPI entry point
│
├── frontend/             # Dev shim; the real app is geoagent/ui/app.py
├── scripts/              # PostGIS ingestion (ingest.py, classify_columns.py)
├── data/raw/             # Sample source files (git-ignored)
├── tests/                # Test suite (395 passing; run: pytest -q)
├── docs/                 # All project documentation (this file + guides + design docs)
│   ├── USER_GUIDE.md     # Full user guide (formats, queries, limitations, roadmap)
│   ├── gis_infra.md      # PostGIS task spec (implemented)
│   ├── infra_README.md   # Infra runbook (PostGIS setup, verification queries)
│   ├── 1_PRD.md … 6_IMPLEMENTATION_PLAN.md  # Design docs
│   └── CODING_GUIDELINES.md  # Standards for contributors (incl. AI assistants)
├── Dockerfile            # Production backend container
├── pytest.ini            # Test configuration
└── requirements.txt      # All dependencies
```

### 📦 Deployment

Free-tier across the stack:

- **Backend**: Hugging Face Spaces (Docker container)
- **Frontend**: Streamlit Community Cloud
- **Database**: built-in SQLite; optional Supabase Postgres + PostGIS for table commands
- **Cost**: $0/month

### 🧪 Testing

```bash
.\.venv\Scripts\Activate.ps1
python -m pytest tests/ -q
```

279 tests cover parsing, guardrails, NL-to-SQL safety (injection
rejections), eval scoring, command routing, PostGIS classification, and
end-to-end place-query flows with stubbed networks. (4 pre-existing
`test_agents_integration.py` async-marker failures are unrelated.)

### 📜 License

This project is licensed under the MIT License - see the LICENSE file for details.

### 👨‍💻 Author

Built with ❤️ using LangGraph, Streamlit, and free-tier geospatial APIs.

### 🙏 Acknowledgments

- [LangChain](https://langchain.com/) for LangGraph framework
- [Hugging Face](https://huggingface.co/) for free-tier deployment
- [Streamlit](https://streamlit.io/) for the web interface
- [OpenStreetMap](https://openstreetmap.org/) for geospatial data
- [Overpass API](://overpass-api.de) for geospatial feature queries
- [Google AI Studio](://aistudio.google.com/) for Gemini LLM access
- [Groq](://groq.cloud/) for fast LLM inference
