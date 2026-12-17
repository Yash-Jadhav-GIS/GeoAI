"""GeoAgent - Query Interpreter Agent

Parses free-text user queries into structured intent using LLM with Pydantic output.
"""

import json

from geoagent.core.state import StructuredIntent
from geoagent.core.exceptions import LLMError, ClarificationError
from geoagent.core.config import DEFAULT_RADIUS_KM, MAX_RADIUS_KM, MIN_RADIUS_KM
from geoagent.core.llm_chain import complete as llm_complete


async def interpret_query(raw_query: str, session_id: str = "default") -> StructuredIntent:
    """
    Parse a free-text query into structured intent.
    
    Extracts: location, feature_types, radius, filters, sort
    
    Args:
        raw_query: The user's natural language query
        session_id: Optional session identifier for tracking
        
    Returns:
        StructuredIntent with parsed components
        
    Raises:
        LLMError: If the LLM call fails
        ClarificationError: If location is missing and needs user input
    """
    try:
        # Strict guardrail BEFORE any LLM call: reject empty / greeting /
        # non-geospatial queries fast, without spending a provider call.
        from geoagent.services.eval import guardrail_check

        pre = guardrail_check(raw_query, intent=None)
        if not pre.passed:
            raise ClarificationError(question=pre.question or "; ".join(pre.failures))

        # Prompts live in geoagent/prompts/ — never inline here.
        from geoagent.prompts import render_prompt

        system_prompt = render_prompt("interpret_system")
        user_prompt = render_prompt("interpret_user", raw_query=raw_query)

        # Groq keys 1-4 rotate on failure; Gemini is the last resort.
        # Raises LLMError when every provider fails (or none configured).
        result = llm_complete(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0,
            max_tokens=1000,
        )

        # Parse the response text as JSON
        import json
        result_text = result.text
        # Strip any markdown formatting if present
        if result_text.startswith("```"):
            result_text = result_text.split("```")[1]
        if result_text.startswith("json"):
            result_text = result_text[4:].strip()
        
        parsed = json.loads(result_text)
        
        # Validate and construct StructuredIntent
        intent = StructuredIntent(
            location=parsed.get("location", ""),
            feature_types=parsed.get("feature_types", []) or [],
            radius_km=parsed.get("radius_km", DEFAULT_RADIUS_KM),
            filters=parsed.get("filters", {}),
            sort_by=parsed.get("sort_by"),
        )
        
        # Validate location is present
        if not intent.location:
            raise ClarificationError(
                question="I wasn't able to identify a location in your query. "
                "Could you please specify a city, address, or area?"
            )

        # Strict post-LLM guardrail: require BOTH location and feature type.
        # The old flow let empty feature_types through as a "default search",
        # which is why simple queries were misunderstood silently.
        post = guardrail_check(raw_query, intent.model_dump())
        if not post.passed:
            raise ClarificationError(question=post.question or "; ".join(post.failures))
        
        # Validate radius
        if intent.radius_km < MIN_RADIUS_KM or intent.radius_km > MAX_RADIUS_KM:
            intent.radius_km = max(MIN_RADIUS_KM, min(MAX_RADIUS_KM, intent.radius_km))
        
        return intent
        
    except ClarificationError:
        raise
    except LLMError:
        raise
    except Exception as e:
        # Check if it's a clarification need or a real error
        error_msg = str(e)
        if "location" in error_msg.lower() or "missing" in error_msg.lower():
            raise ClarificationError(question=error_msg)
        raise LLMError("chain", error_msg) from e