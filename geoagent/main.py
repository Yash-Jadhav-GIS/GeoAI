"""GeoAgent - Main FastAPI Application"""

import os as _os
from typing import Dict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from geoagent.api.routes import router as api_router

# ---------------------------------------------------------------------------
# Rate limiter — keyed by client IP.
# Limits are conservative free-tier defaults; override via env:
#   RATE_LIMIT_QUERY   e.g. "30/minute"
#   RATE_LIMIT_DEFAULT e.g. "120/minute"
# ---------------------------------------------------------------------------
_RATE_DEFAULT = _os.getenv("RATE_LIMIT_DEFAULT", "120/minute")

limiter = Limiter(key_func=get_remote_address, default_limits=[_RATE_DEFAULT])

app = FastAPI(
    title="GeoAgent",
    description=(
        "Multi-agent geospatial AI assistant that answers natural language "
        "spatial queries with maps"
    ),
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# Attach rate-limiter state and its 429 handler.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS — origins from env, never wildcard in production.
_ALLOWED_ORIGINS = [
    o.strip()
    for o in _os.getenv("ALLOWED_ORIGINS", "http://localhost:8501").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],   # tighten: only what the API uses
    allow_headers=["Content-Type", "Authorization"],
)

# Include API routes (rate limits applied per-endpoint in routes.py).
app.include_router(api_router, prefix="/geoagent")


@app.get("/")
async def root() -> Dict[str, str]:
    """Root endpoint returning service info."""
    return {"name": "GeoAgent", "version": "0.1.0", "status": "operational"}


@app.get("/health")
async def health() -> Dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok"}
