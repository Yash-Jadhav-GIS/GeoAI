"""Owner-scoped artifact download (Phase 0).

Extracted from routes.py so ownership is enforced in one place.
"""

import re

from fastapi import APIRouter
from fastapi.responses import FileResponse

from geoagent.api.errors import ApiError, ErrorCode
from geoagent.core.context import current

router = APIRouter(tags=["artifacts"])

_ARTIFACT_MIME = {
    ".pdf": "application/pdf",
    ".geojson": "application/geo+json",
    ".csv": "text/csv",
    ".zip": "application/zip",
}
_NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,80}")


@router.get("/geoagent/v1/artifact/{filename}")
async def get_artifact(filename: str):
    # Imported at request time so tests can isolate EXPORT_DIR.
    from geoagent.services import command_exec, history

    if not _NAME_RE.fullmatch(filename or ""):
        raise ApiError(ErrorCode.INVALID_GEOMETRY, "Bad artifact name.", 400)

    owner = history.artifact_owner(filename)
    ctx = current()
    if owner is None:
        raise ApiError(ErrorCode.LAYER_NOT_FOUND, "Artifact not found.", 404)
    if owner["principal_id"] != ctx.principal_id:
        # Generic message: do not disclose whether the artifact exists elsewhere.
        raise ApiError(ErrorCode.SESSION_MISMATCH, "Access denied.", 403)

    base = command_exec.EXPORT_DIR.resolve()
    path = (base / filename).resolve()
    if path.parent != base or not path.is_file():
        raise ApiError(ErrorCode.LAYER_NOT_FOUND, "Artifact not found.", 404)
    return FileResponse(
        path=path,
        filename=filename,
        media_type=_ARTIFACT_MIME.get(path.suffix.lower(), "application/octet-stream"),
    )
