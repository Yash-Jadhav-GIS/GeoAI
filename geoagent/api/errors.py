"""Stable API error codes and handlers (Phase 0)."""

from enum import Enum
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from geoagent.core.context import current


class ErrorCode(str, Enum):
    UPLOAD_TOO_LARGE = "UPLOAD_TOO_LARGE"
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    INVALID_GEOMETRY = "INVALID_GEOMETRY"
    SQL_REJECTED = "SQL_REJECTED"
    QUERY_TIMEOUT = "QUERY_TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    LAYER_NOT_FOUND = "LAYER_NOT_FOUND"
    SESSION_MISMATCH = "SESSION_MISMATCH"
    INTERNAL = "INTERNAL"


class ApiError(Exception):
    """An error with a stable code and HTTP status."""

    def __init__(
        self,
        code: ErrorCode | str,
        message: str,
        status_code: int,
        retry_after: Optional[int] = None,
    ) -> None:
        self.code = code.value if isinstance(code, ErrorCode) else str(code)
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after
        super().__init__(message)


def install_error_handlers(app: FastAPI) -> None:
    """Register typed error handling without replacing FastAPI's HTTPExceptions."""

    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
        body = {
            "error": {
                "code": exc.code,
                "message": exc.message,
                "request_id": current().request_id,
                "retry_after": exc.retry_after,
            }
        }
        return JSONResponse(status_code=exc.status_code, content=body)
