"""Additive response metadata shared by all API response models.

Existing v1 fields stay at the top level. These fields are only added.
"""

from typing import Literal, Optional

from pydantic import BaseModel


class ResponseMeta(BaseModel):
    request_id: Optional[str] = None
    cache: Optional[Literal["hit", "miss"]] = None
    error_code: Optional[str] = None


def meta(cache: Optional[str] = "miss") -> dict:
    """Additive metadata for endpoints that return plain dicts."""
    from geoagent.core.context import current

    return {
        "request_id": current().request_id,
        "cache": cache,
        "error_code": None,
    }
