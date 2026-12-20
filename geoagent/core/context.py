"""Request-scoped identity and correlation context (Phase 0).

Everything that needs to know *who* is calling reads from here, never from a
client-controlled header. `X-Session-Id` is a correlation key only.
"""

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class RequestContext:
    request_id: str = ""
    principal_id: str = "local"
    session_id: str = "default"
    ui: str = "unknown"
    # Set explicitly by endpoints via record_action(); never inferred by middleware.
    action: str = ""


_current: ContextVar[RequestContext] = ContextVar(
    "geoagent_request_context", default=RequestContext()
)


def current() -> RequestContext:
    """Return the context for the current task/coroutine."""
    return _current.get()


def set_context(ctx: RequestContext):
    """Install a context; returns a token for reset_context()."""
    return _current.set(ctx)


def reset_context(token) -> None:
    _current.reset(token)
