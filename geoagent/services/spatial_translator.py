"""Structured-output translator for the MongoDB-inspired query parser.

The LLM never writes SQL. It returns JSON that is validated into
``SpatialQueryPlan`` by Pydantic before any compilation happens.
"""

from __future__ import annotations

import json
import re
from typing import List, Optional

from geoagent.services.spatial_plan import SpatialQueryPlan

SYSTEM = """You convert an English geospatial question into ONE JSON object.
Never output SQL or prose. Output only JSON with these keys:
 target_layer, reference_layer (or null), reference_wkt (or null),
 spatial_predicate (INTERSECTS|WITHIN|CONTAINS|DWITHIN|null),
 distance_meters (only for DWITHIN), target_filters, reference_filters,
 sort_field, sort_order (asc|desc), limit.
Each filter is {"target":"target"|"reference","field":"<column>",
"op":"EQ|NE|GT|GTE|LT|LTE|IN|NIN|LIKE|IS_NULL|NOT_NULL","value":...}.
Use ONLY columns/layers shown in the grounded context. Use two filters when
the question mentions a named reference feature (e.g. 'Ward 12') AND an
attribute of the target (e.g. 'more than 20 beds'). INTERSECTS includes
boundaries, WITHIN excludes them. Prefer a reference_layer over raw WKT.
"""


def _strip_fences(text: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.I)


def translate(nl_query: str, context_block: str, layers: List[str]) -> Optional[str]:
    """Call the existing Groq->Gemini chain; return canonical plan JSON."""
    from geoagent.core.llm_chain import complete

    user = f"Available layers: {', '.join(layers)}\n{context_block}\n\nQuestion: {nl_query}"
    result = complete(
        [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user},
        ],
        temperature=0.0,
        max_tokens=700,
    )
    plan = SpatialQueryPlan.model_validate_json(_strip_fences(result.text))
    return json.dumps(plan.model_dump(mode="json"))
