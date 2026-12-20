"""Streamlit -> API transport with a shadow dual-run mode (Phase 0).

Modes (GEOAGENT_USE_API):
  - 0 / inprocess (default): current in-process behavior, unchanged.
  - shadow: keep in-process rendering, also call /query and log any field
    mismatch. This is the parity gate before the Phase 2 cutover.
  - 1 / api: reserved for Phase 2. Not implemented here; falls back to
    in-process with an explicit log entry rather than silently claiming parity.

The API's request_id is echoed in responses and can be shown to users once the
Phase 2 rendering cutover lands. Client IDs are correlation, not authority.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import uuid
from typing import Any, Callable, Dict

import httpx

logger = logging.getLogger("geoagent.ui.parity")


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, request_id: str, message: str):
        self.status_code = status_code
        self.code = code
        self.request_id = request_id
        super().__init__(message)


def mode() -> str:
    value = os.getenv("GEOAGENT_USE_API", "0").strip().lower()
    if value in ("0", "inprocess"):
        return "inprocess"
    if value == "shadow":
        return "shadow"
    if value in ("1", "api"):
        return "api"
    logger.error(json.dumps({"event": "unknown_use_api_mode", "requested": value}))
    return "inprocess"


def api_base_url() -> str:
    return os.getenv("GEOAGENT_API_URL", "http://localhost:8001").rstrip("/")


def query_via_api(query: str, session_id: str) -> Dict[str, Any]:
    """POST one query using the canonical contract."""
    request_id = str(uuid.uuid4())
    with httpx.Client(base_url=api_base_url(), timeout=(2.0, 30.0)) as client:
        response = client.post(
            "/geoagent/v1/query",
            json={"query": query, "session_id": session_id},
            headers={
                "X-Request-ID": request_id,
                "X-Session-Id": session_id,
                "X-UI": "streamlit",
            },
        )
    if response.status_code >= 400:
        body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        error = body.get("error", {}) if isinstance(body, dict) else {}
        raise ApiError(
            response.status_code,
            str(error.get("code") or "HTTP_ERROR"),
            str(error.get("request_id") or request_id),
            str(error.get("message") or response.text[:200]),
        )
    return response.json()


def _request(method: str, path: str, session_id: str, **kwargs: Any) -> Dict[str, Any]:
    request_id = str(uuid.uuid4())
    with httpx.Client(base_url=api_base_url(), timeout=(2.0, 60.0)) as client:
        response = client.request(
            method,
            path,
            headers={
                "X-Request-ID": request_id,
                "X-Session-Id": session_id,
                "X-UI": "streamlit",
            },
            **kwargs,
        )
    if response.status_code >= 400:
        body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        error = body.get("error", {}) if isinstance(body, dict) else {}
        raise ApiError(
            response.status_code,
            str(error.get("code") or "HTTP_ERROR"),
            str(error.get("request_id") or request_id),
            str(error.get("message") or response.text[:200]),
        )
    return response.json()


def prepare_upload_via_api(filename: str, data: bytes, session_id: str) -> Dict[str, Any]:
    import io

    return _request(
        "POST",
        "/geoagent/v1/layers/uploads/prepare",
        session_id,
        files={"file": (filename, io.BytesIO(data), "application/octet-stream")},
    )


def commit_upload_via_api(upload_id: str, session_id: str) -> Dict[str, Any]:
    return _request(
        "POST",
        f"/geoagent/v1/layers/uploads/{upload_id}/commit",
        session_id,
    )


def cancel_upload_via_api(upload_id: str, session_id: str) -> Dict[str, Any]:
    return _request(
        "DELETE",
        f"/geoagent/v1/layers/uploads/{upload_id}",
        session_id,
    )


def remove_layer_via_api(layer_id: str, session_id: str) -> Dict[str, Any]:
    return _request(
        "DELETE",
        f"/geoagent/v1/layers/{layer_id}",
        session_id,
    )


def layer_geojson_via_api(layer_id: str, session_id: str) -> Dict[str, Any]:
    return _request(
        "GET",
        f"/geoagent/v1/layers/{layer_id}/geojson",
        session_id,
    )


def layer_query_via_api(
    layer_id: str,
    query: str,
    session_id: str,
    tiles: str = "OpenStreetMap",
) -> Dict[str, Any]:
    return _request(
        "POST",
        f"/geoagent/v1/layers/{layer_id}/query",
        session_id,
        json={"query": query, "tiles": tiles},
    )


def _business_fields(result: Dict[str, Any], *, from_api: bool) -> Dict[str, Any]:
    """Map both response shapes to comparable business fields only."""
    summary = result.get("summary") or (result.get("raw") or {}).get("summary")
    if from_api:
        table = result.get("table") or []
    else:
        if result.get("source") == "command":
            table = result.get("cmd_table") or []
        else:
            table = result.get("records") or (result.get("raw") or {}).get("table") or []
    try:
        table_size = len(table)
    except TypeError:
        table_size = -1
    return {"summary": summary or "", "table_size": table_size}


def shadow_compare(func: Callable) -> Callable:
    """Run the in-process handler, then compare it with the API in shadow mode."""

    @functools.wraps(func)
    def wrapper(user_input: str, *args, **kwargs):
        result = func(user_input, *args, **kwargs)
        if mode() != "shadow":
            return result

        import streamlit as st

        # Uploaded-layer queries have no API endpoint until Phase 1.
        if st.session_state.get("upload") is not None and not str(user_input).startswith("/"):
            logger.info(json.dumps({"event": "parity_skipped", "reason": "no_layer_endpoint"}))
            return result

        session_id = str(st.session_state.get("session_id") or "default")
        try:
            api_result = query_via_api(user_input, session_id)
        except Exception as exc:  # shadow mode must never break the UI
            logger.warning(
                json.dumps({"event": "parity_call_failed", "error": str(exc)[:200]})
            )
            return result

        local = st.session_state.get("last_result") or {}
        local_fields = _business_fields(local, from_api=False)
        api_fields = _business_fields(api_result, from_api=True)
        matches = local_fields == api_fields
        logger.info(
            json.dumps(
                {
                    "event": "parity_compare",
                    "matches": matches,
                    "local": local_fields,
                    "api": api_fields,
                    "request_id": api_result.get("request_id"),
                }
            )
        )
        return result

    return wrapper
