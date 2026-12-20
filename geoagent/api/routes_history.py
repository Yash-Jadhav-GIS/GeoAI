"""History and eval endpoints (Phase 1)."""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from geoagent.api.schemas import ActionRecord, HistoryRow, QueryResponse
from geoagent.api.errors import ApiError
from geoagent.core import config
from geoagent.core.context import current
from geoagent.services import history

router = APIRouter(prefix="/v1", tags=["history"])


def _emit(action: str, target: str = "", status: str = "ok", duration_ms: int = 0) -> None:
    """Record an explicit action event from an endpoint.

    Middleware never infers user intent; endpoints must emit their own
    action labels against a finite vocabulary.
    """

    def decorator(func):
        import functools

        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            ctx = current()
            ctx.action = action
            try:
                result = await func(*args, **kwargs)
            except Exception:
                outcome = "error"
                raise
            else:
                outcome = status
                return result
            finally:
                history.record_action(
                    request_id=ctx.request_id,
                    principal_id=ctx.principal_id,
                    session_id=ctx.session_id,
                    ui=ctx.ui,
                    action=action,
                    target=target or None,
                    status=outcome,
                    duration_ms=duration_ms,
                )

        return wrapper

    return decorator


@router.get("/history")
@_emit("view_history", "", "ok", 0)
async def history_list(
    limit: int = Query(default=50, ge=1, le=500),
) -> Dict[str, Any]:
    """List explicitly emitted actions + their query rows for a principal/session."""
    rows = history.recent_actions(
        principal_id=current().principal_id,
        session_id=current().session_id,
        limit=limit,
    )
    out = [ActionRecord(**r).model_dump(exclude={"id"}) for r in rows]
    return {"actions": out, **_meta()}


@router.get("/history/{row_id}/eval")
@_emit("view_eval", "", "ok", 0)
async def eval_detail(row_id: int) -> Dict[str, Any]:
    """Show eval scores for a single history row."""
    row = history.get_query_row(row_id, current().session_id)
    if row is None:
        raise ApiError("HISTORY_NOT_FOUND", "History row not found.", 404)
    stats = history.eval_stats(current().session_id)
    return {
        "row": row,
        "eval": row.get("eval_json") or stats,
        "stats": stats,
        **_meta(),
    }


def _meta() -> dict:
    from geoagent.core.context import current

    return {
        "request_id": current().request_id,
        "cache": "miss",
        "error_code": None,
    }
