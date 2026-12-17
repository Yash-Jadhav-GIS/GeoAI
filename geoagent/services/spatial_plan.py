"""MongoDB-inspired query *generation* section (architecture Step 3).

MongoDB concept -> GeoAI equivalent used here:

  * Query Parser & Shape  -> strict Pydantic ``SpatialQueryPlan``
  * $geoIntersects        -> INTERSECTS  / ST_Intersects
  * $geoWithin            -> WITHIN      / ST_Within
  * $geoNear              -> DWITHIN     / ST_DWithin (on the 3857 copy)
  * $gt/$eq/$in/...       -> ``FieldFilter`` (structured, never raw SQL)

The LLM emits only the Pydantic plan. ``compile_plan`` turns that plan into
deterministic *parameterized* DuckDB Spatial SQL with no free-form SQL from
the model, which is what makes validation and the shape cache reliable.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from geoagent.services.spatial_common import SAFE_COL_RE, quote_ident


class SpatialPlanError(ValueError):
    """The generated plan is structurally invalid or ungrounded."""


class SpatialPredicate(str, Enum):
    INTERSECTS = "INTERSECTS"
    WITHIN = "WITHIN"
    CONTAINS = "CONTAINS"
    DWITHIN = "DWITHIN"


class FilterOp(str, Enum):
    EQ = "EQ"
    NE = "NE"
    GT = "GT"
    GTE = "GTE"
    LT = "LT"
    LTE = "LTE"
    IN = "IN"
    NIN = "NIN"
    LIKE = "LIKE"
    IS_NULL = "IS_NULL"
    NOT_NULL = "NOT_NULL"


class FieldFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Literal["target", "reference"] = "target"
    field: str
    op: FilterOp
    value: Any = None

    @field_validator("field")
    @classmethod
    def _field_is_identifier(cls, v: str) -> str:
        if not SAFE_COL_RE.match(v or ""):
            raise ValueError("filter field must be a plain column name")
        return v


class SpatialQueryPlan(BaseModel):
    """Strict, JSON-schema-backed output of the query parser."""

    model_config = ConfigDict(extra="forbid")

    target_layer: str
    reference_layer: Optional[str] = None
    reference_wkt: Optional[str] = None
    spatial_predicate: Optional[SpatialPredicate] = None
    distance_meters: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    target_filters: List[FieldFilter] = Field(default_factory=list)
    reference_filters: List[FieldFilter] = Field(default_factory=list)
    sort_field: Optional[str] = None
    sort_order: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=500, ge=1, le=5000)

    @field_validator("target_layer", "reference_layer")
    @classmethod
    def _layer_is_identifier(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not SAFE_COL_RE.match(v):
            raise ValueError("layer name must be a plain identifier")
        return v

    @field_validator("sort_field")
    @classmethod
    def _sort_is_identifier(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not SAFE_COL_RE.match(v):
            raise ValueError("sort_field must be a plain column name")
        return v

    @model_validator(mode="after")
    def _check_shape(self) -> "SpatialQueryPlan":
        if self.spatial_predicate is not None:
            if not self.reference_layer and not self.reference_wkt:
                raise ValueError("spatial predicate needs a reference_layer or reference_wkt")
        if self.reference_layer and self.reference_wkt:
            raise ValueError("use either reference_layer or reference_wkt, not both")
        if self.spatial_predicate is SpatialPredicate.DWITHIN:
            if self.distance_meters is None:
                raise ValueError("DWITHIN requires distance_meters")
        elif self.distance_meters is not None:
            raise ValueError("distance_meters is only valid with DWITHIN")
        if self.reference_filters and not self.reference_layer:
            raise ValueError("reference_filters require a reference_layer")
        return self


@dataclass(frozen=True)
class CompiledPlan:
    sql: str
    params: Tuple[Any, ...]
    columns: Tuple[str, ...]
    shape_key: str
    target_layer: str
    reference_layer: Optional[str]


def _coerce(value: Any, op: FilterOp) -> Any:
    if op in (FilterOp.GT, FilterOp.GTE, FilterOp.LT, FilterOp.LTE):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if op in (FilterOp.EQ, FilterOp.NE, FilterOp.IN, FilterOp.NIN):
        if isinstance(value, str) and re.fullmatch(r"-?\d+(\.\d+)?", value):
            return float(value)
    return value


def compile_filter(flt: FieldFilter, alias: str) -> Tuple[str, Tuple[Any, ...]]:
    """Compile one structured filter into SQL + bound parameters."""
    col = f"{alias}.{quote_ident(flt.field)}"
    op = flt.op
    if op is FilterOp.IS_NULL:
        return f"{col} IS NULL", ()
    if op is FilterOp.NOT_NULL:
        return f"{col} IS NOT NULL", ()
    if op in (FilterOp.IN, FilterOp.NIN):
        values = flt.value if isinstance(flt.value, (list, tuple)) else [flt.value]
        if not values:
            raise SpatialPlanError("IN/NIN need at least one value")
        sql = f"{col} {'IN' if op is FilterOp.IN else 'NOT IN'} ({', '.join('?' for _ in values)})"
        return sql, tuple(_coerce(v, FilterOp.EQ) for v in values)
    if op is FilterOp.LIKE:
        return f"LOWER(CAST({col} AS VARCHAR)) LIKE ?", (f"%{str(flt.value).lower()}%",)
    symbols = {
        FilterOp.EQ: "=",
        FilterOp.NE: "<>",
        FilterOp.GT: ">",
        FilterOp.GTE: ">=",
        FilterOp.LT: "<",
        FilterOp.LTE: "<=",
    }
    return f"{col} {symbols[op]} ?", (_coerce(flt.value, op),)


def _build_where(plan: SpatialQueryPlan, contexts: Dict[str, Any]) -> Tuple[str, List[Any]]:
    """Build WHERE in the exact order the ``?`` placeholders appear."""
    clauses: List[str] = []
    params: List[Any] = []

    for flt in plan.target_filters:
        sql, vals = compile_filter(flt, "t")
        clauses.append(sql)
        params.extend(vals)

    if plan.spatial_predicate is not None:
        pred = plan.spatial_predicate
        if plan.reference_layer:
            # MongoDB $geoNear uses the projected RTREE index for metres.
            ref = quote_ident(plan.reference_layer)
            if pred is SpatialPredicate.DWITHIN:
                cond = "ST_DWithin(t.geom_3857, r.geom_3857, ?)"
                params.append(plan.distance_meters)
            else:
                func = {
                    SpatialPredicate.INTERSECTS: "ST_Intersects",
                    SpatialPredicate.WITHIN: "ST_Within",
                    SpatialPredicate.CONTAINS: "ST_Contains",
                }[pred]
                # ST_Contains(a,b) means a contains b: reverse for CONTAINS.
                if pred is SpatialPredicate.CONTAINS:
                    cond = f"{func}(r.geom, t.geom)"
                else:
                    cond = f"{func}(t.geom, r.geom)"
            inner = [cond]
            for flt in plan.reference_filters:
                sql, vals = compile_filter(flt, "r")
                inner.append(sql)
                params.extend(vals)
            clauses.append(
                f"EXISTS (SELECT 1 FROM {ref} AS r WHERE {' AND '.join(inner)})"
            )
        else:
            ref_geom = "ST_GeomFromText(?, 4326)"
            params.append(plan.reference_wkt)
            if pred is SpatialPredicate.DWITHIN:
                ref_geom = (
                    "ST_Transform(ST_GeomFromText(?, 4326), "
                    "'EPSG:4326', 'EPSG:3857', true)"
                )
                # params already appended the WKT above; distance follows it.
                params.append(plan.distance_meters)
                cond = f"ST_DWithin(t.geom_3857, {ref_geom}, ?)"
            else:
                func = {
                    SpatialPredicate.INTERSECTS: "ST_Intersects",
                    SpatialPredicate.WITHIN: "ST_Within",
                    SpatialPredicate.CONTAINS: "ST_Contains",
                }[pred]
                cond = (
                    f"{func}({ref_geom}, t.geom)"
                    if pred is SpatialPredicate.CONTAINS
                    else f"{func}(t.geom, {ref_geom})"
                )
            clauses.append(cond)

    return (" AND ".join(clauses) if clauses else "TRUE"), params


def validate_plan_fields(plan: SpatialQueryPlan, contexts: Dict[str, Any]) -> None:
    """Ground every field/layer in extracted metadata (no hallucinated names)."""
    if plan.target_layer not in contexts:
        raise SpatialPlanError(
            f"Unknown target layer {plan.target_layer!r}; available: {sorted(contexts)}"
        )
    if plan.reference_layer and plan.reference_layer not in contexts:
        raise SpatialPlanError(
            f"Unknown reference layer {plan.reference_layer!r}; available: {sorted(contexts)}"
        )
    allowed = {
        "target": {c["raw"] for c in contexts[plan.target_layer]["columns"]},
        "reference": (
            {c["raw"] for c in contexts[plan.reference_layer]["columns"]}
            if plan.reference_layer
            else set()
        ),
    }
    for flt in plan.target_filters + plan.reference_filters:
        if flt.field not in allowed[flt.target]:
            raise SpatialPlanError(
                f"Column {flt.field!r} not in {flt.target} layer; "
                f"available: {sorted(allowed[flt.target])}"
            )
    if plan.sort_field and plan.sort_field not in allowed["target"]:
        raise SpatialPlanError(f"sort_field {plan.sort_field!r} not in target layer")
    if plan.reference_wkt:
        try:
            from shapely import wkt

            geom = wkt.loads(plan.reference_wkt)
            if geom.is_empty:
                raise ValueError("empty geometry")
        except Exception as exc:
            raise SpatialPlanError(f"Invalid reference_wkt: {exc}") from exc


def shape_key(plan: SpatialQueryPlan) -> str:
    """Query *shape* fingerprint: structure only, never literal filter values."""
    payload = {
        "target": plan.target_layer,
        "reference": plan.reference_layer,
        "wkt": bool(plan.reference_wkt),
        "predicate": plan.spatial_predicate.value if plan.spatial_predicate else None,
        "distance": plan.distance_meters is not None,
        "filters": sorted(
            (f.target, f.field, f.op.value) for f in plan.target_filters + plan.reference_filters
        ),
        "sort": (plan.sort_field, plan.sort_order) if plan.sort_field else None,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def compile_plan(plan: SpatialQueryPlan, contexts: Dict[str, Any]) -> CompiledPlan:
    """Deterministically compile a validated Pydantic plan to DuckDB SQL."""
    validate_plan_fields(plan, contexts)
    columns = tuple(c["raw"] for c in contexts[plan.target_layer]["columns"])
    select_cols = ", ".join(
        [f"t.{quote_ident(c)} AS {quote_ident(c)}" for c in columns] + ["t.geom AS geom"]
    )
    where_sql, params = _build_where(plan, contexts)
    sql = f"SELECT {select_cols} FROM {quote_ident(plan.target_layer)} AS t WHERE {where_sql}"
    if plan.sort_field:
        sql += f" ORDER BY t.{quote_ident(plan.sort_field)} {plan.sort_order.upper()}"
    sql += " LIMIT ?"
    params.append(plan.limit)
    return CompiledPlan(
        sql=sql,
        params=tuple(params),
        columns=columns,
        shape_key=shape_key(plan),
        target_layer=plan.target_layer,
        reference_layer=plan.reference_layer,
    )
