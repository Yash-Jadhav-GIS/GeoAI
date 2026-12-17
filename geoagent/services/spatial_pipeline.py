"""Assembled MongoDB-inspired spatial query pipeline.

Flow: cache lookup -> (plan generation) -> Pydantic validation -> deterministic
SQL compilation -> AST/EXPLAIN gate -> GeoJSON+bbox execution -> cache store,
with a bounded repair loop. Query-level failures never raise: they return a
``clarify`` result, matching the project's existing pg_pipeline contract.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Callable, Dict, List, Optional

from geoagent.services import spatial_cache, spatial_execute, spatial_store, spatial_validate
from geoagent.services.spatial_common import SpatialInfraError
from geoagent.services.spatial_context import build_all_context
from geoagent.services.spatial_plan import (
    SpatialPlanError,
    SpatialQueryPlan,
    compile_plan,
)
from geoagent.services.spatial_repair import repair_plan


Translator = Callable[[str, str, List[str]], Optional[str]]


def _clarify(reason: str, elapsed_ms: float, **extra: Any) -> Dict[str, Any]:
    out = {
        "status": "clarify",
        "answer_summary": reason,
        "question": reason,
        "bbox": None,
        "bbox_leaflet": None,
        "geojson": {"type": "FeatureCollection", "features": []},
        "plan": None,
        "sql": None,
        "shape_key": None,
        "cache_hit": False,
        "repaired": False,
        "uses_rtree": False,
        "warnings": [],
        "errors": [reason],
        "elapsed_ms": elapsed_ms,
    }
    out.update(extra)
    return out


def run_spatial_query(
    nl_query: str,
    session_id: str = "default",
    translator: Optional[Translator] = None,
    repair_translator: Optional[Translator] = None,
    db_path: Optional[str] = None,
    use_cache: bool = True,
    max_repairs: int = 2,
    simplify: float = 0.00005,
) -> Dict[str, Any]:
    """Run one NL spatial question over the session's uploaded layers."""
    started = time.perf_counter()
    elapsed = lambda: round((time.perf_counter() - started) * 1000, 1)
    try:
        con = spatial_store.connect(session_id, db_path)
        layers = spatial_store.list_layers(con, session_id)
        if not layers:
            return _clarify("No layers uploaded yet for this session.", elapsed())

        cache_key = spatial_cache.prompt_key(nl_query, session_id, layers)
        cached = spatial_cache.lookup(cache_key) if use_cache else None
        ctx = build_all_context(con, layers)
        contexts, block = ctx["contexts"], ctx["block"]
        schemas = {t: [c["raw"] for c in c["columns"]] for t, c in contexts.items()}

        if cached:
            plan = SpatialQueryPlan.model_validate(cached["plan"])
            cache_hit = True
            warnings: List[str] = []
        else:
            cache_hit = False
            warnings = []
            if translator is None:
                return _clarify("No query translator configured.", elapsed())
            try:
                raw = translator(nl_query.strip(), block, [l["table"] for l in layers])
                payload = json.loads(raw) if isinstance(raw, str) else (raw or {})
                plan = SpatialQueryPlan.model_validate(payload)
            except Exception as exc:
                return _clarify(f"Could not build a valid query plan: {str(exc)[:300]}", elapsed())

        repair_fn = repair_translator or translator
        for attempt in range(max_repairs + 1):
            try:
                compiled = compile_plan(plan, contexts)
                gate = spatial_validate.validate_and_gate(
                    con, compiled.sql, schemas, compiled.params
                )
                if not gate["ok"]:
                    raise SpatialPlanError("; ".join(gate["reasons"]))
                result = spatial_execute.execute_compiled(
                    con, compiled, simplify, answer_layer=compiled.target_layer
                )
                if use_cache:
                    spatial_cache.store(
                        cache_key, session_id, compiled.shape_key,
                        plan.model_dump(mode="json"), compiled.sql,
                    )
                return {
                    **result,
                    "status": "answered",
                    "plan": plan.model_dump(mode="json"),
                    "sql": compiled.sql,
                    "shape_key": compiled.shape_key,
                    "cache_hit": cache_hit,
                    "repaired": attempt > 0,
                    "uses_rtree": bool(gate["uses_rtree"]),
                    "warnings": warnings + gate["reasons"],
                    "errors": [],
                    "elapsed_ms": elapsed(),
                }
            except Exception as exc:
                if attempt >= max_repairs or repair_fn is None:
                    return _clarify(
                        f"Query could not be executed: {str(exc)[:300]}",
                        elapsed(), shape_key=None, warnings=warnings,
                    )
                repaired = repair_plan(
                    plan.model_dump(mode="json"), str(exc), block,
                    repair_fn, session_id, max_attempts=1,
                )
                warnings.append(f"repair attempt {attempt + 1}: {str(exc)[:200]}")
                if repaired["status"] != "repaired":
                    return _clarify(
                        "I couldn't build a working spatial query — please rephrase.",
                        elapsed(), warnings=warnings,
                    )
                plan = repaired["plan"]
        return _clarify("Repair loop exhausted.", elapsed(), warnings=warnings)
    except SpatialInfraError as exc:
        return _clarify(str(exc), elapsed())
    except Exception as exc:
        return _clarify(f"Pipeline failed: {str(exc)[:300]}", elapsed())


async def run_spatial_query_async(**kwargs: Any) -> Dict[str, Any]:
    """Async wrapper: DuckDB calls are blocking, so keep them off the loop."""
    return await asyncio.to_thread(run_spatial_query, **kwargs)
