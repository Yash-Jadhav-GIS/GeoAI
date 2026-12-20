"""GeoAgent - Main FastAPI Application"""

import os as _os
from typing import Dict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from geoagent.api.errors import install_error_handlers
from geoagent.api.rate_limit import limiter
from geoagent.api.middleware import RequestContextMiddleware
from geoagent.api.routes import router as api_router
from geoagent.api.routes_artifacts import router as artifact_router
from geoagent.api.routes_config import router as config_router
from geoagent.api.routes_history import router as history_router
from geoagent.api.routes_layers import router as layer_router
from geoagent.api.routes_system import router as system_router
from geoagent.config_store import load as load_user_config
from geoagent.core import config

# Fail fast for profiles that are not safe to expose. See Phase -1 decision gate.
config.validate_deployment_mode(config.DEPLOYMENT_MODE)

# ---------------------------------------------------------------------------
# Rate limiter — keyed by client IP.
# Limits are conservative free-tier defaults; override via env:
#   RATE_LIMIT_QUERY   e.g. "30/minute"
#   RATE_LIMIT_DEFAULT e.g. "120/minute"
# ---------------------------------------------------------------------------
app = FastAPI(
    title="GeoAgent",
    description=(
        "Multi-agent geospatial AI assistant that answers natural language "
        "spatial queries with maps"
    ),
    version=config.API_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
)

# Attach rate-limiter state and its 429 handler.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
install_error_handlers(app)

# Request context first; CORS is added last so it wraps preflight handling.
app.add_middleware(RequestContextMiddleware)

# CORS — origins from config/env, never wildcard in production.
_user_config = load_user_config()
_origins = _os.getenv(
    "ALLOWED_ORIGINS",
    _user_config.get("allowed_origins", "http://localhost:8501,http://localhost:5173"),
)
_ALLOWED_ORIGINS = [o.strip() for o in _origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "Authorization",
        "X-Session-Id",
        "X-UI",
        "X-Request-ID",
        "Idempotency-Key",
    ],
)

# System endpoints are registered without a prefix; data endpoints keep
# the historical /geoagent + /v1 mount.
app.include_router(system_router)
app.include_router(config_router, prefix="/geoagent")
app.include_router(history_router, prefix="/geoagent")
app.include_router(artifact_router)
app.include_router(api_router, prefix="/geoagent")
app.include_router(layer_router, prefix="/geoagent")


@app.get("/")
async def root() -> Dict[str, str]:
    """Root endpoint returning service info."""
    return {
        "name": "GeoAgent",
        "version": config.API_VERSION,
        "status": "operational",
    }
