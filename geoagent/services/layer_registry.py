"""Durable layer registry + staged uploads (Phase 1).

SQLite is authoritative for metadata and ownership; source bytes live under a
principal-scoped directory. Redis/MinIO are deliberately absent in this phase.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from geoagent.core import config
from geoagent.core.context import current
from geoagent.services import history
from geoagent.services.file_ingest import FileIngestError, gdf_to_geojson_dict, parse_upload


class LayerError(Exception):
    def __init__(self, code: str, status: int, message: str):
        self.code = code
        self.status = status
        super().__init__(message)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS layers (
    layer_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    PRIMARY KEY (principal_id, layer_id)
);
CREATE TABLE IF NOT EXISTS staged_uploads (
    upload_id TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    feature_count INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_layers_principal ON layers (principal_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_staged_principal ON staged_uploads (principal_id, expires_at);
"""


def data_dir() -> Path:
    override = os.getenv("GEOAGENT_DATA_DIR")
    return Path(override) if override else config.DATA_DIR


@contextmanager
def _db() -> Any:
    """Reuse history's migrated connection, add registry tables, commit + close."""
    with history._connect() as conn:
        conn.executescript(_SCHEMA)
        yield conn


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _staging_dir(principal_id: str, upload_id: str) -> Path:
    return data_dir() / "staging" / principal_id / upload_id


def _layer_dir(principal_id: str, layer_id: str) -> Path:
    return data_dir() / "layers" / principal_id / layer_id


def _check_owner(row: Dict[str, Any], principal_id: str, session_id: Optional[str]) -> None:
    if row["principal_id"] != principal_id:
        raise LayerError("SESSION_MISMATCH", 403, "Access denied.")
    if session_id is not None and row["session_id"] != session_id:
        # Generic message: do not disclose whether the layer exists elsewhere.
        raise LayerError("SESSION_MISMATCH", 403, "Access denied.")


def cleanup_expired(principal_id: Optional[str] = None) -> None:
    now = _now().isoformat()
    with _db() as conn:
        conn.row_factory = history.sqlite3.Row
        if principal_id:
            rows = conn.execute(
                "SELECT upload_id, principal_id, source_path FROM staged_uploads"
                " WHERE principal_id = ? AND expires_at < ?",
                (principal_id, now),
            ).fetchall()
            conn.execute(
                "DELETE FROM staged_uploads WHERE principal_id = ? AND expires_at < ?",
                (principal_id, now),
            )
        else:
            rows = conn.execute(
                "SELECT upload_id, principal_id, source_path FROM staged_uploads WHERE expires_at < ?",
                (now,),
            ).fetchall()
            conn.execute("DELETE FROM staged_uploads WHERE expires_at < ?", (now,))
    for row in rows:
        shutil.rmtree(_staging_dir(row["principal_id"], row["upload_id"]), ignore_errors=True)
        try:
            Path(row["source_path"]).unlink(missing_ok=True)
        except OSError:
            pass


def stage_upload(
    filename: str,
    data: bytes,
    *,
    principal_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse and stage an upload without creating a queryable layer."""
    principal_id = principal_id or current().principal_id
    session_id = session_id or current().session_id
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise LayerError(
            "UPLOAD_TOO_LARGE", 413,
            f"Upload exceeds the {config.MAX_UPLOAD_BYTES} byte limit.",
        )
    cleanup_expired(principal_id)
    with _db() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM staged_uploads WHERE principal_id = ?",
            (principal_id,),
        ).fetchone()[0]
    if count >= config.MAX_STAGED_PER_PRINCIPAL:
        raise LayerError("SESSION_MISMATCH", 429, "Too many staged uploads; cancel one first.")

    try:
        gdf, summary = parse_upload(filename, data)
    except FileIngestError as exc:
        raise LayerError("UNSUPPORTED_FORMAT", 415, str(exc))
    except Exception as exc:
        raise LayerError("INVALID_GEOMETRY", 422, f"Could not read upload: {exc}")

    feature_count = int(summary.get("feature_count") or 0)
    if feature_count > config.MAX_UPLOAD_FEATURES:
        raise LayerError(
            "UPLOAD_TOO_LARGE", 413,
            f"Upload has {feature_count} features; limit is {config.MAX_UPLOAD_FEATURES}.",
        )
    warnings: List[str] = []
    if feature_count > config.LARGE_LAYER_THRESHOLD:
        warnings.append(
            f"Large layer ({feature_count} features); map rendering may be slow."
        )
    if not summary.get("crs"):
        warnings.append("CRS missing; ingestion will assume WGS84.")

    upload_id = uuid.uuid4().hex
    directory = _staging_dir(principal_id, upload_id)
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name
    path = directory / safe_name
    path.write_bytes(data)
    now = _now()
    with _db() as conn:
        conn.execute(
            "INSERT INTO staged_uploads (upload_id, principal_id, session_id, filename,"
            " source_path, feature_count, summary_json, warnings_json, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                upload_id, principal_id, session_id, safe_name, str(path), feature_count,
                json.dumps(summary, default=str), json.dumps(warnings), now.isoformat(),
                (now + timedelta(seconds=config.STAGED_UPLOAD_TTL_S)).isoformat(),
            ),
        )
    return {
        "upload_id": upload_id,
        "feature_count": feature_count,
        "summary": summary,
        "warnings": warnings,
    }


def _staged(upload_id: str) -> Optional[Dict[str, Any]]:
    with _db() as conn:
        conn.row_factory = history.sqlite3.Row
        row = conn.execute(
            "SELECT * FROM staged_uploads WHERE upload_id = ?", (upload_id,)
        ).fetchone()
    return dict(row) if row else None


def commit_upload(
    upload_id: str,
    *,
    principal_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a durable layer from a staged upload."""
    principal_id = principal_id or current().principal_id
    session_id = session_id or current().session_id
    row = _staged(upload_id)
    if row is None:
        raise LayerError("LAYER_NOT_FOUND", 404, "Staged upload not found or expired.")
    _check_owner(row, principal_id, session_id)
    if row["expires_at"] < _now().isoformat():
        discard_upload(upload_id, principal_id=principal_id, session_id=session_id)
        raise LayerError("LAYER_NOT_FOUND", 404, "Staged upload expired.")

    source = Path(row["source_path"])
    if not source.is_file():
        raise LayerError("LAYER_NOT_FOUND", 404, "Staged bytes missing; re-upload required.")

    layer_id = uuid.uuid4().hex
    target_dir = _layer_dir(principal_id, layer_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / row["filename"]
    shutil.copyfile(source, target)
    with _db() as conn:
        conn.execute(
            "INSERT INTO layers (layer_id, principal_id, session_id, filename, source_path,"
            " summary_json, revision, created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
            (
                layer_id, principal_id, session_id, row["filename"], str(target),
                row["summary_json"], _now().isoformat(),
            ),
        )
        conn.execute("DELETE FROM staged_uploads WHERE upload_id = ?", (upload_id,))
    shutil.rmtree(_staging_dir(principal_id, upload_id), ignore_errors=True)
    return {
        "layer_id": layer_id,
        "feature_count": row["feature_count"],
        "summary": json.loads(row["summary_json"]),
    }


def discard_upload(
    upload_id: str,
    *,
    principal_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> bool:
    principal_id = principal_id or current().principal_id
    session_id = session_id or current().session_id
    row = _staged(upload_id)
    if row is None:
        return False
    _check_owner(row, principal_id, session_id)
    with _db() as conn:
        conn.execute("DELETE FROM staged_uploads WHERE upload_id = ?", (upload_id,))
    shutil.rmtree(_staging_dir(principal_id, upload_id), ignore_errors=True)
    return True


def get_layer(
    layer_id: str,
    *,
    principal_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    principal_id = principal_id or current().principal_id
    with _db() as conn:
        conn.row_factory = history.sqlite3.Row
        row = conn.execute(
            "SELECT * FROM layers WHERE layer_id = ? AND principal_id = ?",
            (layer_id, principal_id),
        ).fetchone()
    if row is None:
        raise LayerError("LAYER_NOT_FOUND", 404, "Layer not found.")
    data = dict(row)
    _check_owner(data, principal_id, session_id)
    data["summary"] = json.loads(data.pop("summary_json"))
    return data


def list_layers(
    *,
    principal_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    principal_id = principal_id or current().principal_id
    with _db() as conn:
        conn.row_factory = history.sqlite3.Row
        if session_id:
            rows = conn.execute(
                "SELECT * FROM layers WHERE principal_id = ? AND session_id = ?"
                " ORDER BY rowid DESC",
                (principal_id, session_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM layers WHERE principal_id = ? ORDER BY rowid DESC",
                (principal_id,),
            ).fetchall()
    out = []
    for row in rows:
        data = dict(row)
        data["summary"] = json.loads(data.pop("summary_json"))
        data.pop("source_path", None)
        out.append(data)
    return out


def delete_layer(
    layer_id: str,
    *,
    principal_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> bool:
    layer = get_layer(layer_id, principal_id=principal_id, session_id=session_id)
    with _db() as conn:
        conn.execute(
            "DELETE FROM layers WHERE layer_id = ? AND principal_id = ?",
            (layer_id, layer["principal_id"]),
        )
    shutil.rmtree(_layer_dir(layer["principal_id"], layer_id), ignore_errors=True)
    return True


def load_gdf(layer: Dict[str, Any]):
    """Rebuild the frame from durable bytes (no process-local state)."""
    path = Path(layer["source_path"])
    if not path.is_file():
        raise LayerError("LAYER_NOT_FOUND", 404, "Layer source bytes are missing.")
    gdf, _summary = parse_upload(layer["filename"], path.read_bytes())
    return gdf


def base_geojson(layer: Dict[str, Any]) -> Dict[str, Any]:
    return gdf_to_geojson_dict(load_gdf(layer))
