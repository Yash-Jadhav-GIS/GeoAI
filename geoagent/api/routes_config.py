"""Config endpoints (Phase 1).

Allowlisted keys only — models and highlight color. Keys like API secrets are
never exposed through this endpoint.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body

from geoagent.api.schemas import ConfigResponse, ConfigUpdate
from geoagent.core import config
from geoagent.core.context import current

router = APIRouter(prefix="/v1", tags=["config"])

# Keys that the UI may read/write. Nothing secret.
_CONFIG_ALLOWED = {"primary_model", "highlight_color"}


def _emit_config(func):
    """Decorator: record config touch as an action."""

    import functools

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        result = await func(*args, **kwargs)
        # The response tuple is (dict_or_Tuple, meta_dict); unwrap.
        body = result[0] if isinstance(result, tuple) else result
        _emit("update_settings")
        # Re-attach meta in case it was lost in the tuple.
        if isinstance(result, tuple) and len(result) == 2:
            result = (body, result[1])
        return result

    return wrapper


def _scope() -> str:
    return current().principal_id or "local"


@router.get("/config")
@_emit_config
async def config_get() -> Dict[str, Any]:
    """Read config keys the UI is allowed to touch."""
    principal_id = _scope()
    raw = config.load()  # TOML/env
    # Only surface keys the UI knows about.
    out = {k: raw.get(k) for k in _CONFIG_ALLOWED if k in raw}
    out["principal_id"] = principal_id
    return out, _meta_config()


@router.put("/config")
@_emit_config
async def config_put(payload: ConfigUpdate) -> Dict[str, Any]:
    """Write allowed config keys only. Everything else is immutable via this
    endpoint; operator changes go through the admin API in Phase 4."""
    principal_id = _scope()
    updated: Dict[str, Any] = {}
    for key, value in payload.model_dump(exclude_unset=True).items():
        if key in _CONFIG_ALLOWED:
            setattr(config, key, value)  # type: ignore[attr-defined]
            updated[key] = value
    # Regenerate origins if primary_model changed, since some integrations
    # may re-read it from env at import time.
    return updated, _meta_config()


def _meta_config() -> dict:
    from geoagent.core.context import current

    return {
        "request_id": current().request_id,
        "cache": "miss",
        "error_code": None,
    }


def _emit_config(func):
    """Decorator: record config touch as an action."""

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        result = await func(*args, **kwargs)
        # The response tuple is (dict_or_Tuple, meta_dict); unwrap.
        body = result[0] if isinstance(result, tuple) else result
        _emit("update_settings")
        # Re-attach meta in case it was lost in the tuple.
        if isinstance(result, tuple) and len(result) == 2:
            result = (body, result[1])
        return result

    return wrapper
