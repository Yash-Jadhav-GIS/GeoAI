# Installing and configuring GeoAgent

GeoAgent is a Python package. You install it once, run a short setup wizard,
then start the web UI (and optionally the API).

## 1. Install

From a source checkout (Windows PowerShell shown; the same commands work on
macOS/Linux with `python3` and `.venv/bin/...`):

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
```

This installs the `geoagent` command. The editable install keeps pointing at
your checkout, so code changes take effect immediately.

## 2. Configure credentials and models

```powershell
geoagent init
```

The wizard asks for:

- up to **4 Groq API keys** (free tier keys from <https://console.groq.com>;
  they rotate automatically when one hits a rate limit),
- an optional **Gemini API key** (<https://aistudio.google.com/app/apikey>)
  used as the last-resort fallback,
- the **primary / fallback Groq models** and the **Gemini model**,
- the API and Streamlit ports, allowed CORS origins, and the map highlight color.

Answers are saved to `~/.geoagent/config.toml` with owner-only permissions.
Keys are masked when displayed:

```powershell
geoagent config show    # print settings with keys masked
geoagent config path    # print the config file location
geoagent config set primary_model openai/gpt-oss-120b
```

You can change the same settings later from the app's **⚙️ Settings (keys &
models)** panel in the sidebar.

### Environment overrides

Real environment variables always win over the config file, which is useful
for CI or one-off runs:

```powershell
$env:GROQ_API_KEY_1 = "gsk_..."
$env:PRIMARY_MODEL = "openai/gpt-oss-20b"
$env:GEOAGENT_HOME = "C:\path\to\custom\home"
```

Legacy `.env` files are still supported: the repo `.env` (or
`~/.geoagent/.env`) is loaded at startup. On Streamlit Cloud you can instead
use **Streamlit secrets** (`GROQ_API_KEY` / `GEMINI_API_KEY`); the UI picks
them up automatically, carried over from the earlier GeoAI Assistant project.

## 3. Verify

```powershell
geoagent doctor          # configuration health
geoagent doctor --check  # also makes a tiny live provider call
```

## 4. Run

```powershell
geoagent run    # starts API + UI together
```

Or start them separately:

```powershell
geoagent ui                       # http://localhost:8501
geoagent api                      # http://localhost:8001/docs
geoagent api --port 9000 --reload
geoagent ui --port 9001
```

Then open the UI, upload a vector file (GeoJSON, zipped Shapefile, KML, GPX,
CSV with lon/lat, GeoPackage) and chat with your data.

## Where things are stored

| Item | Location |
|---|---|
| Config / keys | `~/.geoagent/config.toml` |
| Databases, exports, caches, logs | `~/.geoagent/data/`, `~/.geoagent/logs/` |
| Source checkout | The repo root instead of `~/.geoagent` (auto-detected) |

Set `GEOAGENT_HOME` to move all writable state elsewhere.

## Troubleshooting

- **`geoagent: command not found`** — activate the virtualenv you installed into.
- **No LLM keys configured** — run `geoagent init` or set `GROQ_API_KEY_1`.
- **Port already in use** — use `geoagent config set api_port 8002` (or `--port`).
- **Place queries return "Overpass API request timed out"** — the public
  Overpass instances are down; uploaded-layer queries work offline.
- **`pip install -e .` fails** — use Python 3.11 or newer.
