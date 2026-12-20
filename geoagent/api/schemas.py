"""Pydantic response models shared across the API (Phase 1).

These are the *only* shapes used by endpoints. New fields are additive only;
existing v1 fields never move under a `data` wrapper.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class QueryResponse(BaseModel):
    map_html: Optional[str] = Field(default=None, description="Folium map HTML")
    summary: Optional[str] = Field(default=None, description="Natural language summary")
    table: List[Dict[str, Any]] = Field(default_factory=list, description="Ranked results table data")
    errors: List[str] = Field(default_factory=list, description="List of error messages")
    provider_used: str = Field(default="gemini", description="LLM provider that was used")
    eval: Optional[Dict[str, Any]] = Field(default=None, description="LLM-as-judge scores")
    source: Optional[str] = Field(default=None, description="instant|sql|filter|overpass|command")
    records: List[Dict[str, Any]] = Field(default_factory=list, description="Flat rows")
    sql: Optional[str] = Field(default=None, description="Validated SQL if source=sql")
    matches_geojson: Optional[Dict[str, Any]] = Field(
        default=None, description="Simplified GeoJSON for the map"
    )
    bounds: List[float] = Field(default_factory=list, description="Map bounds [W,S,E,N]")
    interpretation: Optional[str] = Field(
        default=None, description="Free-text restatement of the query"
    )
    map_note: Optional[str] = Field(default=None, description="Human note about the map")
    request_id: Optional[str] = Field(default=None, description="Server-generated request ID")
    cache: Optional[str] = Field(default="miss", description="hit|miss")
    error_code: Optional[str] = Field(default=None, description="Error code if any")


class ActionRecord(BaseModel):
    id: Optional[int] = None
    request_id: str
    principal_id: str
    session_id: str
    ui: str
    action: str
    target: Optional[str] = None
    status: str = "ok"
    duration_ms: Optional[int] = None
    created_at: Optional[str] = None


class ErrorContract(BaseModel):
    error: Dict[str, str] = Field(
        ...,
        description="Stable error code + message + request_id + retry_after",
    )


class UploadPrepareResult(BaseModel):
    upload_id: str
    feature_count: int
    summary: Dict[str, Any]
    warnings: List[str]
    request_id: str
    cache: str = "miss"


class UploadCommitResult(BaseModel):
    layer_id: str
    feature_count: int
    summary: Dict[str, Any]


class HistoryRow(BaseModel):
    id: int
    session_id: str
    raw_query: str
    source: str
    feature_count: int
    summary: Optional[str]
    provider_used: str
    errors_json: List[str]
    eval_score: Optional[float]
    eval_json: Optional[Dict[str, Any]]
    result_json: Optional[Dict[str, Any]]
    request_id: Optional[str]
    created_at: str


class ConfigResponse(BaseModel):
    models: List[str] = Field(default=["groq", "gemini"], description="Allowed LLM providers")
    primary_model: str = Field(default="groq", description="Default model")
    highlight_color: str = Field(default="#D32F2F", description="UI highlight accent")
    allowed_origins: List[str] = Field(
        default=["http://localhost:8501", "http://localhost:5173"],
        description="CORS allowed origins",
    )


class ConfigUpdate(BaseModel):
    """Only these keys may be updated via PUT /config."""

    primary_model: Optional[str] = None
    highlight_color: Optional[str] = None

