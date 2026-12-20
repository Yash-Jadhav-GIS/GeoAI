"""GeoAgent - API Routes (FastAPI)"""

import asyncio
import json
import re
import time

from fastapi import APIRouter, HTTPException, Request

from geoagent.api.rate_limit import RATE_LIMIT_QUERY, limiter
from geoagent.api.response_meta import ResponseMeta
from geoagent.core import config
from geoagent.core.context import current
from geoagent.core.state import initial_graph_state
from pydantic import BaseModel, Field, field_validator, ConfigDict
from typing import List, Optional, Dict, Any

router = APIRouter(prefix="/v1", tags=["geoagent"])

# Session-id whitelist: alphanumeric + hyphens/underscores, max 64 chars.
_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class QueryRequest(BaseModel):
    """Request model for the /query endpoint."""

    model_config = ConfigDict(extra="forbid")  # reject unknown fields

    query: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Natural language geospatial query (max 500 chars)",
    )
    session_id: Optional[str] = Field(
        default=None,
        description="Optional session identifier (alphanumeric/hyphens/underscores, max 64 chars)",
    )
    tiles: str = Field(
        default="OpenStreetMap",
        description=(
            "Basemap tileset: OpenStreetMap, CartoDB.Positron, "
            "CartoDB.DarkMatter, Esri.WorldStreetMap, Esri.WorldImagery, "
            "Esri.WorldTopoMap, OpenTopoMap"
        ),
    )

    @field_validator("tiles")
    @classmethod
    def _validate_tiles(cls, v: str) -> str:
        allowed = {
            "OpenStreetMap", "CartoDB.Positron", "CartoDB.DarkMatter",
            "Esri.WorldStreetMap", "Esri.WorldImagery", "Esri.WorldTopoMap",
            "OpenTopoMap",
        }
        if v not in allowed:
            raise ValueError(f"tiles must be one of: {', '.join(allowed)}")
        return v

    @field_validator("query")
    @classmethod
    def _strip_query(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("query must not be blank")
        return stripped

    @field_validator("session_id")
    @classmethod
    def _validate_session_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not _SESSION_RE.match(v):
            raise ValueError(
                "session_id must be 1-64 alphanumeric characters, hyphens, or underscores"
            )
        return v


class QueryResponse(ResponseMeta):
    """Response model for the /query endpoint.

    Current fields stay top-level; metadata fields are additive only.
    """
    
    map_html: Optional[str] = Field(default=None, description="Folium map HTML")
    summary: Optional[str] = Field(default=None, description="Natural language summary")
    table: List[Dict[str, Any]] = Field(
        default_factory=list, description="Ranked results table data"
    )
    errors: List[str] = Field(
        default_factory=list, description="List of error messages"
    )
    provider_used: str = Field(
        default="gemini", description="LLM provider that was used"
    )
    eval: Optional[Dict[str, Any]] = Field(
        default=None, description="LLM-as-judge intent-understanding scores"
    )


def _finish(response: QueryResponse, action: str, started: float) -> QueryResponse:
    """Attach additive metadata and emit the explicit action event."""
    from geoagent.services import history

    ctx = current()
    ctx.action = action
    response.request_id = ctx.request_id
    response.cache = "miss"  # Redis is optional and never authoritative
    history.record_action(
        request_id=ctx.request_id,
        principal_id=ctx.principal_id,
        session_id=ctx.session_id,
        ui=ctx.ui,
        action=action,
        status="error" if response.errors else "ok",
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    return response


async def _with_timeout(awaitable):
    """Bound async work. Cancellation propagates into awaited LLM/HTTP calls.

    Synchronous/threaded work (DuckDB, geopandas) cannot be interrupted this
    way; it must be bounded inside that work before claiming a hard deadline.
    """
    async with asyncio.timeout(config.query_timeout_s()):
        return await awaitable


def _timeout_response(action: str, started: float) -> QueryResponse:
    response = QueryResponse(
        summary="Query timed out. Try a narrower query.",
        errors=["QUERY_TIMEOUT"],
        error_code="QUERY_TIMEOUT",
    )
    return _finish(response, action, started)


@router.post("/query", response_model=QueryResponse)
@limiter.limit(RATE_LIMIT_QUERY)
async def query_endpoint(request: Request, payload: QueryRequest) -> QueryResponse:
    """Rate-limited transport wrapper. Business logic stays in handle_query."""
    return await handle_query(payload)


async def handle_query(request: QueryRequest) -> QueryResponse:
    """
    Handle a geospatial natural language query via the LangGraph pipeline.

    Slash commands bypass the graph (intent is already unambiguous).
    All other queries run through create_graph() so rate-limiting,
    clarification routing, wider-radius suggestion, and eval fan-out
    are all active — identical to the Streamlit path.
    """
    from geoagent.services.commands import is_command, parse_command
    from geoagent.services.history import record_query

    started = time.perf_counter()
    # Body field is a deprecated compatibility shim; context is authoritative.
    session_id = request.session_id or current().session_id or "default"

    # --- Slash command lane (no graph needed) ---
    if is_command(request.query):
        from geoagent.services.command_exec import execute_command

        try:
            result = await _with_timeout(
                execute_command(parse_command(request.query), session_id)
            )
        except TimeoutError:
            return _timeout_response("slash_command", started)
        response = QueryResponse(
            map_html=result.map_html,
            summary=result.summary,
            table=result.table,
            errors=result.errors,
            provider_used=result.provider_used,
            eval=(result.raw or {}).get("eval_result"),
        )
        if result.artifact:
            response.summary = (response.summary or "") + (
                f"\n\n📎 `{result.artifact['filename']}` — "
                f"GET /geoagent/v1/artifact/{result.artifact['filename']}")
        record_query(
            session_id=session_id,
            raw_query=request.query,
            source="command",
            intent=result.intent,
            feature_count=result.feature_count,
            summary=result.summary,
            provider_used=result.provider_used,
            errors=result.errors,
            eval=(result.raw or {}).get("eval_result"),
            result={"table": result.table, "summary": result.summary},
        )
        return _finish(response, "slash_command", started)

    # --- NL query lane: run the full LangGraph pipeline ---
    from geoagent.graph import create_graph

    graph = create_graph()
    compiled = graph.compile()
    try:
        result = await _with_timeout(
            compiled.ainvoke(initial_graph_state(request.query, session_id, request.tiles))
        )
    except TimeoutError:
        return _timeout_response("submit_query", started)

    errors = result.get("errors") or []
    analysis = result.get("analysis_result") or {}
    feature_count = int(analysis.get("feature_count", 0))

    if result.get("clarification_needed"):
        clarification = errors[0] if errors else "Which location should I search near?"
        response = QueryResponse(
            summary=clarification,
            errors=errors,
            provider_used=result.get("provider_used", ""),
            eval=result.get("eval_result"),
        )
    else:
        response = QueryResponse(
            map_html=result.get("map_html"),
            summary=result.get("summary") or "Analysis complete.",
            table=result.get("table") or [],
            errors=errors,
            provider_used=result.get("provider_used", ""),
            eval=result.get("eval_result"),
        )

    record_query(
        session_id=session_id,
        raw_query=request.query,
        source="overpass",
        intent=result.get("structured_intent"),
        feature_count=feature_count,
        summary=response.summary,
        provider_used=response.provider_used,
        errors=errors,
        eval=result.get("eval_result"),
    )
    return _finish(response, "submit_query", started)


@router.get("/health")
async def health_check() -> Dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok"}


class SpatialUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(..., description="Uploaded file name with extension")
    data_base64: str = Field(..., description="Base64-encoded file bytes")
    table_name: str = Field(..., description="Safe layer name (letters/digits/_)")
    session_id: Optional[str] = Field(default=None)

    @field_validator("session_id")
    @classmethod
    def _sid(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not _SESSION_RE.match(v):
            raise ValueError("invalid session_id")
        return v


class SpatialQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=500)
    session_id: Optional[str] = Field(default=None)
    plan: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Optional explicit SpatialQueryPlan JSON (skips the LLM call)",
    )

    @field_validator("session_id")
    @classmethod
    def _sid(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not _SESSION_RE.match(v):
            raise ValueError("invalid session_id")
        return v


@router.post("/spatial/upload", tags=["spatial"])
async def spatial_upload(request: SpatialUploadRequest) -> Dict[str, Any]:
    """Ingest an uploaded vector file into an indexed DuckDB spatial layer."""
    import asyncio
    import base64

    from geoagent.services import spatial_store
    from geoagent.services.spatial_common import SpatialInfraError

    try:
        data = base64.b64decode(request.data_base64, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid base64 data: {exc}")
    sid = request.session_id or "default"

    def _ingest() -> Dict[str, Any]:
        con = spatial_store.connect(sid)
        try:
            return spatial_store.ingest_file(
                con, request.filename, data, request.table_name, sid
            )
        finally:
            con.close()

    try:
        return await asyncio.to_thread(_ingest)
    except SpatialInfraError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/spatial/query", tags=["spatial"])
async def spatial_query(request: SpatialQueryRequest) -> Dict[str, Any]:
    """Run the MongoDB-inspired DuckDB Spatial pipeline over uploaded layers."""
    from geoagent.services.spatial_pipeline import run_spatial_query_async
    from geoagent.services.spatial_translator import translate

    translator = None
    if request.plan is not None:
        translator = lambda *_args: json.dumps(request.plan)
    else:
        translator = translate
    result = await run_spatial_query_async(
        nl_query=request.query,
        session_id=request.session_id or "default",
        translator=translator,
        repair_translator=None,
    )
    if result["status"] != "answered":
        raise HTTPException(status_code=422, detail=result["answer_summary"])
    return result


# Artifact download moved to geoagent/api/routes_artifacts.py so ownership
# is enforced in one place (Phase 0). Path /geoagent/v1/artifact/{filename}
# is unchanged for existing clients.
