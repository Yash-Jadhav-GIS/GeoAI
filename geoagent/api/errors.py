"""Stable API error codes and handlers (Phase 0)."""

from enum import Enum
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from slowapi.errors import RateLimitExceeded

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
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"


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


async def rate_limit_error(_request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Return the same traceable error shape as every other API failure."""
    headers = dict(getattr(exc, "headers", None) or {})
    retry_after = headers.get("Retry-After")
    try:
        retry_after_value = int(retry_after) if retry_after is not None else None
    except (TypeError, ValueError):
        retry_after_value = None
    return JSONResponse(
        status_code=429,
        headers=headers,
        content={"error": {
            "code": ErrorCode.RATE_LIMITED.value,
            "message": "Rate limit exceeded. Try again later.",
            "request_id": current().request_id,
            "retry_after": retry_after_value,
        }},
    )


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

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"error": {
                "code": ErrorCode.VALIDATION_ERROR.value,
                "message": "Request validation failed.",
                "request_id": current().request_id,
                "retry_after": None,
            }},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = (
            ErrorCode.NOT_FOUND.value if exc.status_code == 404
            else ErrorCode.METHOD_NOT_ALLOWED.value if exc.status_code == 405
            else f"HTTP_{exc.status_code}"
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {
                "code": code,
                "message": str(exc.detail),
                "request_id": current().request_id,
                "retry_after": None,
            }},
        )
