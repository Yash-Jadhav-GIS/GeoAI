"""Bounded self-repair for invalid generated plans (the missing Step 4 tail).

A structural/validation failure is fed back to the same structured-output
translator for at most ``max_attempts`` corrections. Every attempt is logged
for diagnosis; after the cap the pipeline routes to clarification instead of
looping or burning further free-tier LLM calls.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, Optional

from geoagent.prompts import render_prompt
from geoagent.services.spatial_cache import meta_conn
from geoagent.services.spatial_plan import SpatialQueryPlan


def repair_plan(
    plan: Dict[str, Any],
    error: str,
    context_block: str,
    translator: Callable[[str], Optional[str]],
    session_id: str = "default",
    max_attempts: int = 2,
) -> Dict[str, Any]:
    current = dict(plan)
    for attempt in range(1, max_attempts + 1):
        prompt = render_prompt(
            "spatial_repair",
            error=error[:500],
            context=context_block,
            plan=json.dumps(current, default=str),
        )
        try:
            text = translator(prompt)
            candidate = SpatialQueryPlan.model_validate(json.loads(text or ""))
        except Exception as exc:
            with meta_conn() as con:
                con.execute(
                    "INSERT INTO spatial_repair_log (created_at, session_id, error, original, "
                    "repaired, succeeded) VALUES (?, ?, ?, ?, ?, 0)",
                    (time.time(), session_id, str(exc)[:300], json.dumps(current, default=str), ""),
                )
            current_error = str(exc)
            continue
        with meta_conn() as con:
            con.execute(
                "INSERT INTO spatial_repair_log (created_at, session_id, error, original, "
                "repaired, succeeded) VALUES (?, ?, ?, ?, ?, 1)",
                (
                    time.time(),
                    session_id,
                    error[:300],
                    json.dumps(plan, default=str),
                    json.dumps(candidate.model_dump(), default=str),
                ),
            )
        return {"status": "repaired", "plan": candidate, "attempts": attempt}
    return {"status": "unrepaired", "plan": None, "attempts": max_attempts}
