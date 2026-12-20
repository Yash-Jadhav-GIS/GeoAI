"""GeoAgent - Core Configuration"""

import os
import sys
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv

from geoagent.core import paths

# Load .env so GROQ_API_KEY_1..4 etc. are visible to every entry point
# (streamlit, uvicorn, pytest) without shell exports. Real env wins.
SOURCE_ROOT = paths.source_root()
DOTENV_PATH = SOURCE_ROOT / ".env"
load_dotenv(DOTENV_PATH)
load_dotenv(paths.home_dir() / ".env")

# Streamlit Cloud secrets (from the previous GeoAI Assistant project).
# Only touch this when Streamlit is already importing, so the API/CLI stay light.
_st = sys.modules.get("streamlit")
if _st is not None:
    try:
        _secrets = getattr(_st, "secrets", None)
        if _secrets is not None:
            for _name in ("GROQ_API_KEY", "GEMINI_API_KEY"):
                if _name in _secrets and _name not in os.environ:
                    os.environ[_name] = str(_secrets[_name])
            if "GROQ_API_KEY" in _secrets and not os.getenv("GROQ_API_KEY_1"):
                os.environ["GROQ_API_KEY_1"] = str(_secrets["GROQ_API_KEY"])
    except Exception:
        # No secrets.toml on this host — .env / user config still apply.
        pass

# Source checkouts keep the legacy geoagent/data + geoagent/logs layout
# (seeded few-shots and golden datasets live there). Installed copies write
# to ~/.geoagent instead — never into site-packages.
BASE_DIR = SOURCE_ROOT / "geoagent" if paths.is_source_checkout() else paths.home_dir()
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"

# Ensure directories exist
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

# API Keys (loaded from environment secrets, never committed)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GEONAMES_USERNAME = os.getenv("GEONAMES_USERNAME")


def groq_api_keys() -> List[str]:
    """Groq keys in rotation order: GROQ_API_KEY_1..4, then legacy GROQ_API_KEY.

    Read at call time (not import time) so tests can monkeypatch env and
    so process env always wins. Duplicates and blanks are dropped.
    """
    keys: List[str] = []
    for i in range(1, 5):
        key = os.getenv(f"GROQ_API_KEY_{i}")
        if key and key not in keys:
            keys.append(key)
    legacy = os.getenv("GROQ_API_KEY")
    if legacy and legacy not in keys:
        keys.append(legacy)
    return keys


def gemini_api_key() -> Optional[str]:
    """Gemini key read at call time (keeps tests/env overrides working)."""
    return os.getenv("GEMINI_API_KEY")


# LLM Configuration — Groq rotation is primary, Gemini is last resort.
LLM_PROVIDERS = ["groq", "gemini"]
DEFAULT_LLM = "groq"
FALLBACK_LLM = "gemini"

# Model Names (overridable via env: PRIMARY_MODEL / FALLBACK_MODEL).
# NOTE: Groq retired the Llama 3.x hosted models (Sep 2026: llama-3.3-70b and
# llama-3.1-8b both 404). Defaults track the live list — verify with
# Groq's /models endpoint if calls start failing with model_not_found.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_PRIMARY_MODEL = os.getenv("PRIMARY_MODEL", GROQ_MODEL)
GROQ_FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "openai/gpt-oss-120b")

# Geocoding Configuration
NOMINATIM_USER_AGENT = "geoagent-demo/1.0"
# Overpass rejects generic/bot User-Agents with HTTP 406 — identify properly.
OVERPASS_USER_AGENT = "GeoAgent/1.0 (https://github.com/geoagent/geoagent)"
GEONAMES_BASE_URL = "https://api.geonames.org"

# Overpass API Configuration
OVERPASS_BASE_URL = "https://overpass-api.de/api/interpreter"
# Public instances go down independently; try the next one on failure.
OVERPASS_FALLBACK_URLS = [
    "https://overpass.private.coffee/api/interpreter",
    "https://z.overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
]
OVERPASS_TIMEOUT = 30  # seconds

# Spatial Configuration
DEFAULT_RADIUS_KM = 5.0
MAX_RADIUS_KM = 50.0
MIN_RADIUS_KM = 0.5

# Map Configuration
MAP_ZOOM_LEVEL = 10
MAP_ACCENT_COLOR = "#1F6F54"  # Deep teal/green per UI/UX spec
HIGHLIGHT_COLOR = os.getenv("GEOAGENT_HIGHLIGHT_COLOR", "#D32F2F")

# MongoDB Configuration
MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
DB_NAME = "geoagent"
SESSIONS_COLLECTION = "sessions"
QUERIES_COLLECTION = "queries"
RESULTS_COLLECTION = "results"

# Cache Configuration
CACHE_TTL_SECONDS = 3600  # 1 hour
CACHE_MAX_ENTRIES = 100

# API Endpoints
API_V1_PREFIX = "/api/v1"
HEALTH_ENDPOINT = "/health"
QUERY_ENDPOINT = "/query"

# Rate Limiting
REQUESTS_PER_MINUTE = 60  # Free tier conservative estimate
RATE_LIMIT_BUFFER = 0.8  # Use 80% of available rate limit

# Logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

# Runtime ports (overridable by the CLI config wizard)
API_PORT = int(os.getenv("GEOAGENT_API_PORT", "8001"))
UI_PORT = int(os.getenv("GEOAGENT_UI_PORT", "8501"))

# Environment
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")

# Deployment posture (Phase 0 — see docs/DUAL_UI_MIGRATION_PLAN.md)
DEPLOYMENT_MODE = os.getenv("GEOAGENT_DEPLOYMENT_MODE", "local").strip().lower()
LOCAL_PRINCIPAL = "local"
API_VERSION = "0.1.0"  # keep in sync with pyproject.toml
REQUEST_ID_MAX_LEN = 64
QUERY_TIMEOUT_S = float(os.getenv("GEOAGENT_QUERY_TIMEOUT_S", "120"))

# Upload / layer limits (Phase 1). Hard caps reject; thresholds only warn.
MAX_UPLOAD_BYTES = int(os.getenv("GEOAGENT_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
MAX_UPLOAD_FEATURES = int(os.getenv("GEOAGENT_MAX_UPLOAD_FEATURES", "200000"))
LARGE_LAYER_THRESHOLD = int(os.getenv("GEOAGENT_LARGE_LAYER_THRESHOLD", "50000"))
STAGED_UPLOAD_TTL_S = int(os.getenv("GEOAGENT_STAGED_UPLOAD_TTL_S", "900"))
MAX_STAGED_PER_PRINCIPAL = int(os.getenv("GEOAGENT_MAX_STAGED_PER_PRINCIPAL", "10"))


def query_timeout_s() -> float:
    """Read at call time so tests and operators can override without reload."""
    return float(os.getenv("GEOAGENT_QUERY_TIMEOUT_S", str(QUERY_TIMEOUT_S)))


def validate_deployment_mode(mode: str | None = None) -> None:
    """Fail fast for deployment profiles that are not safe yet.

    `hosted` is deliberately blocked until authentication and principal
    ownership exist. This keeps an insecure public deployment impossible.
    """
    selected = (mode or os.getenv("GEOAGENT_DEPLOYMENT_MODE", "local")).strip().lower()
    if selected not in ("local", "hosted"):
        raise RuntimeError(f"Unknown GEOAGENT_DEPLOYMENT_MODE: {selected!r}")
    if selected == "hosted":
        raise RuntimeError(
            "hosted deployment is blocked until authentication and principal "
            "ownership are implemented (see docs/DUAL_UI_MIGRATION_PLAN.md)."
        )