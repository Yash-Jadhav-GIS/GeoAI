"""Layer upload/query endpoints (Phase 1)."""

import asyncio
import functools
import json
from typing import Any, Dict

from fastapi import APIRouter, Body, File, Header, Request, UploadFile
from pydantic import BaseModel, Field

from geoagent.api.errors import ApiError
from geoagent.api.response_meta import meta
from geoagent.core import config
from geoagent.core.context import current
from geoagent.services import command_exec, geojson_viz, history, layer_query, layer_registry
from geoagent.services.layer_registry import LayerError

router = APIRouter(prefix="/v1", tags=["layers"])


class LayerQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)


def _as_api_error(exc: LayerError) -> ApiError:
    return ApiError(exc.code, str(exc), exc.status)


def _layer_errors(func):
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except LayerError as exc:
            raise _as_api_error(exc)

    return wrapper


def _emit(action: str, target: str = "", status: str = "ok", duration_ms: int = 0) -> None:
    """Explicit action event; middleware never infers actions."""
    ctx = current()
    ctx.action = action
    history.record_action(
        request_id=ctx.request_id,
        principal_id=ctx.principal_id,
        session_id=ctx.session_id,
        ui=ctx.ui,
        action=action,
        target=target or None,
        status=status,
        duration_ms=duration_ms,
    )


@router.post("/layers/uploads/prepare")
@_layer_errors
async def prepare_upload(file: UploadFile = File(...)) -> Dict[str, Any]:
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    result = layer_registry.stage_upload(
        file.filename or "upload", data,
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    _emit("upload_layer", result["upload_id"], "prepared")
    return {**result, **meta()}


@router.post("/layers/uploads/{upload_id}/commit")
@_layer_errors
async def commit_upload(upload_id: str) -> Dict[str, Any]:
    result = layer_registry.commit_upload(
        upload_id,
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    _emit("upload_layer", result["layer_id"], "committed")
    return {**result, **meta()}


@router.delete("/layers/uploads/{upload_id}")
@_layer_errors
async def discard_upload(upload_id: str) -> Dict[str, Any]:
    removed = layer_registry.discard_upload(
        upload_id,
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    _emit("upload_layer", upload_id, "cancelled" if removed else "missing")
    return {"discarded": removed, **meta()}


@router.get("/layers")
@_layer_errors
async def list_layers() -> Dict[str, Any]:
    layers = layer_registry.list_layers(
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    _emit("list_layers")
    return {"layers": layers, **meta()}


@router.get("/layers/{layer_id}/metadata")
@_layer_errors
async def layer_metadata(layer_id: str) -> Dict[str, Any]:
    layer = layer_registry.get_layer(
        layer_id,
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    _emit("view_metadata", layer_id)
    return {
        "layer_id": layer_id,
        "filename": layer["filename"],
        "revision": layer["revision"],
        "summary": layer["summary"],
        **meta(),
    }


@router.get("/layers/{layer_id}/stats")
@_layer_errors
async def layer_stats(layer_id: str) -> Dict[str, Any]:
    layer = layer_registry.get_layer(
        layer_id,
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    _emit("view_stats", layer_id)
    summary = layer["summary"]
    return {
        "layer_id": layer_id,
        "feature_count": summary.get("feature_count", 0),
        "geometry_types": summary.get("geometry_types", {}),
        "columns": summary.get("columns", []),
        "bounds": summary.get("bounds", []),
        "crs": summary.get("crs"),
        **meta(),
    }


@router.get("/layers/{layer_id}/geojson")
@_layer_errors
async def layer_geojson(layer_id: str) -> Dict[str, Any]:
    layer = layer_registry.get_layer(
        layer_id,
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    return {
        "layer_id": layer_id,
        "geojson": geojson_viz.simplify_geojson_for_map(layer_registry.base_geojson(layer)),
        **meta(),
    }


@router.get("/layers/{layer_id}/matches.geojson")
@_layer_errors
async def layer_matches(layer_id: str) -> Dict[str, Any]:
    ctx = current()
    layer_registry.get_layer(
        layer_id, principal_id=ctx.principal_id, session_id=ctx.session_id
    )
    rows = history.recent_queries(ctx.session_id, limit=50)
    matches = None
    for row in rows:
        try:
            result = row.get("result_json") or {}
            if isinstance(result, dict) and result.get("layer_id") == layer_id:
                matches = result.get("matches_geojson")
                if matches:
                    break
        except Exception:
            continue
    if not matches:
        raise ApiError("LAYER_NOT_FOUND", "No saved matches for this layer.", 404)
    _emit("download_result", layer_id)
    return {"layer_id": layer_id, "matches_geojson": matches, **meta()}


@router.post("/layers/{layer_id}/query")
@_layer_errors
async def layer_query_endpoint(layer_id: str, payload: LayerQueryRequest) -> Dict[str, Any]:
    ctx = current()
    started = asyncio.get_running_loop().time()
    layer = layer_registry.get_layer(
        layer_id, principal_id=ctx.principal_id, session_id=ctx.session_id
    )
    try:
        async with asyncio.timeout(config.query_timeout_s()):
            result = await asyncio.to_thread(
                layer_query.run_layer_query,
                payload.query,
                gdf=layer_registry.load_gdf(layer),
                filename=layer["filename"],
                summary=layer["summary"],
                principal_id=ctx.principal_id,
                layer_id=layer_id,
                revision=layer["revision"],
            )
    except TimeoutError:
        _emit("submit_query", layer_id, "timeout")
        return {
            "answer": "Query timed out. Try a narrower query.",
            "source": "timeout", "records": [], "sql": None,
            "matches_geojson": None, "bounds": [], "interpretation": None,
            "eval": None, "map_note": None, "error_code": "QUERY_TIMEOUT",
            **meta(),
        }

    history.record_query(
        session_id=ctx.session_id,
        raw_query=payload.query,
        source=f"upload/{result['source']}",
        intent=result.get("intent"),
        feature_count=result.get("feature_count", 0),
        summary=result.get("answer"),
        provider_used=result.get("provider_used", ""),
        eval=result.get("eval"),
        result={
            "table": result.get("records") or [],
            "summary": result.get("answer"),
            "matches_geojson": result.get("matches_geojson"),
            "layer_id": layer_id,
        },
    )
    _emit(
        "submit_query", layer_id,
        duration_ms=int((asyncio.get_running_loop().time() - started) * 1000),
    )
    return {**result, **meta()}


@router.delete("/layers/{layer_id}")
@_layer_errors
async def remove_layer(layer_id: str) -> Dict[str, Any]:
    removed = layer_registry.delete_layer(
        layer_id,
        principal_id=current().principal_id,
        session_id=current().session_id,
    )
    _emit("remove_layer", layer_id)
    # History is intentionally preserved: removal does not erase the record.
    return {"removed": removed, **meta()}
