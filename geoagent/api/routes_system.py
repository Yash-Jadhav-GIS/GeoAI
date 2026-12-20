"""System and trace endpoints (Phase 0)."""

from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Query

from geoagent.core import config
from geoagent.core.context import current
from geoagent.services import history

router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> Dict[str, str]:
    """Liveness. Never depends on downstream services."""
    return {"status": "ok", "version": config.API_VERSION}


@router.get("/ready")
async def ready() -> Dict[str, Any]:
    """Readiness. Only dependencies required by the active profile count."""
    return {
        "status": "ready",
        "profile": config.DEPLOYMENT_MODE,
        "dependencies": {},  # local profile has no required dependencies
    }


@router.get("/geoagent/version")
async def version() -> Dict[str, str]:
    return {"version": config.API_VERSION}


@router.get("/geoagent/v1/actions")
async def actions(
    limit: int = Query(default=50, ge=1, le=200),
) -> Dict[str, List[Dict[str, Any]]]:
    """Replay a journey for the resolved principal and session.

    Scope comes from request context only. A client-supplied session (header
    or query) is correlation metadata, never an authorization boundary.
    """
    ctx = current()
    return {
        "actions": history.recent_actions(
            principal_id=ctx.principal_id,
            session_id=ctx.session_id,
            limit=limit,
        )
    }


@router.get("/geoagent/v1/requests/{request_id}")
async def request_trace(request_id: str) -> Dict[str, Any]:
    """Show one request's action + history row with query text redacted."""
    ctx = current()
    trace = history.get_request_trace(request_id, ctx.principal_id)
    if trace is None:
        raise HTTPException(
            status_code=404, detail="Request trace not found."
        )
    return trace
