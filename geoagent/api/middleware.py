"""Request context + structured logging middleware (Phase 0).

The server owns request IDs and identity. Client labels are validated and
logged as untrusted metadata; middleware never infers a user action.
"""

import json
import logging
import re
import time
import uuid
from typing import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from geoagent.core import config
from geoagent.core.context import RequestContext, current, reset_context, set_context

logger = logging.getLogger("geoagent.request")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_UI_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_SKIP_LOG_PATHS = frozenset(
    {"/health", "/ready", "/docs", "/redoc", "/openapi.json"}
)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign a request ID, bind identity context, log once, always echo the ID."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        raw_id = request.headers.get("x-request-id", "")
        request_id = raw_id if _REQUEST_ID_RE.match(raw_id) else str(uuid.uuid4())

        raw_session = request.headers.get("x-session-id", "")
        session_id = raw_session if _SESSION_RE.match(raw_session) else "default"

        raw_ui = request.headers.get("x-ui", "unknown")
        ui = raw_ui if _UI_RE.match(raw_ui) else "unknown"

        # local posture: one trusted principal. hosted is blocked at startup
        # until auth exists, so there is no client-controlled principal here.
        principal_id = config.LOCAL_PRINCIPAL
        token = set_context(
            RequestContext(
                request_id=request_id,
                principal_id=principal_id,
                session_id=session_id,
                ui=ui,
            )
        )

        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            logger.exception(
                json.dumps(
                    {
                        "request_id": request_id,
                        "endpoint": request.url.path,
                        "status": 500,
                    }
                )
            )
            response = JSONResponse(
                status_code=500,
                content={
                    "error": {
                        "code": "INTERNAL",
                        "message": "Internal server error.",
                        "request_id": request_id,
                        "retry_after": None,
                    }
                },
            )
        finally:
            response.headers["X-Request-ID"] = request_id
            if request.url.path not in _SKIP_LOG_PATHS:
                ctx = current()
                payload = {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "request_id": request_id,
                    "principal_id": principal_id,
                    "session_id": session_id,
                    "ui": ui,
                    "action": ctx.action,
                    "endpoint": request.url.path,
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                    "status": status,
                    "provider": None,
                    "cache_hit": None,
                    "eval_score": None,
                }
                try:
                    logger.info(json.dumps(payload))
                except Exception:  # logging must never break a request
                    pass
            reset_context(token)
        return response
