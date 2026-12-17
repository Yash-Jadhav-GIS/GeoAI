"""GeoAgent - LangGraph Workflow with Multi-Feature Support and Robustness

Wires the core agents into a state graph with conditional edges for:
- Clarification (missing location)
- Empty results (suggest wider radius)
- Fallback LLM chain (Groq 1-4, then Gemini)
- Rate-limit awareness

Supports single-feature queries and multi-feature parallel queries.
"""

import asyncio
import time
from typing import Dict, Any
from langgraph.graph import StateGraph, END

from geoagent.core.state import GraphState, StructuredIntent
from geoagent.core.config import REQUESTS_PER_MINUTE, DEFAULT_RADIUS_KM, MAX_RADIUS_KM
from geoagent.core.exceptions import (
    GeoAgentError,
    GeocodeError,
    ClarificationError,
    LLMError,
)
from geoagent.agents.interpreter import interpret_query
from geoagent.agents.fetcher import fetch_geodata
from geoagent.agents.analyst import spatial_analyst
from geoagent.agents.visualizer import visualize_results


# Rate limiting tracking (in-memory for dev; use Redis/Memcached in production)
rate_limit_tracker: Dict[str, Dict] = {}


def check_rate_limit(key: str, max_requests: int = REQUESTS_PER_MINUTE) -> bool:
    """Check if we're within rate limits for a given key."""
    now = time.monotonic()

    if key not in rate_limit_tracker:
        rate_limit_tracker[key] = {"count": 0, "reset_time": now + 60}

    tracker = rate_limit_tracker[key]

    if now > tracker["reset_time"]:
        tracker["count"] = 0
        tracker["reset_time"] = now + 60

    if tracker["count"] >= max_requests:
        return False

    tracker["count"] += 1
    return True


async def interpret_node(state: GraphState) -> Dict[str, Any]:
    """Node 1: Interpret the user's query into structured intent."""
    print("  [Node 1] Interpreting query...")

    state_dict = state.model_dump()

    try:
        result = await interpret_query(
            raw_query=state_dict["raw_query"],
            session_id=state_dict.get("session_id", "default")
        )

        new_state = dict(state_dict)
        if hasattr(result, 'model_dump'):
            new_state["structured_intent"] = result.model_dump()
        elif hasattr(result, 'dict'):
            new_state["structured_intent"] = result.dict()
        else:
            new_state["structured_intent"] = dict(result)

        new_state["errors"] = state_dict.get("errors", [])

        # Set clarification flag if location missing
        if getattr(result, 'clarification_needed', False):
            new_state["clarification_needed"] = True
            new_state["errors"] = new_state["errors"] + [
                getattr(result, 'question', "Location missing - please specify a location")
            ]
            return new_state

        return new_state

    except ClarificationError as e:
        return {
            "errors": state_dict.get("errors", []) + [e.message],
            "clarification_needed": True,
        }
    except LLMError as e:
        # The interpreter already rotates every configured provider; an
        # LLMError here means the whole chain is exhausted.
        return {
            "errors": state_dict.get("errors", []) + [f"LLM error: {e.message}"],
            "clarification_needed": False,
        }
    except Exception as e:
        return {
            "errors": state_dict.get("errors", []) + [f"Unexpected error: {str(e)}"],
            "clarification_needed": False,
        }


async def fetcher_node(state: GraphState) -> Dict[str, Any]:
    """Node 2: Fetch geodata - handles single and multi-feature queries.

    Checks for:
    - Missing location → clarification_needed
    - Empty results → suggest wider radius
    - Rate limiting
    """
    print("  [Node 2] Fetching geodata...")

    state_dict = state.model_dump()

    try:
        intent = state_dict.get("structured_intent")
        if not intent:
            return {
                "errors": state_dict.get("errors", []) + ["No structured intent available"],
                "status": "error",
            }

        # Convert dict to StructuredIntent if needed
        if isinstance(intent, dict):
            intent = StructuredIntent(**intent)

        feature_types = intent.feature_types or []
        radius_km = intent.radius_km
        location = intent.location
        filters = intent.filters or {}

        if not feature_types:
            # Single default feature type search with rate limiting
            if not check_rate_limit(f"overpass_{state_dict.get('session_id', 'default')}"):
                raise GeoAgentError(
                    "Rate limit exceeded. Please wait a moment and try again.",
                    error_code="rate_limit"
                )

            result = await fetch_geodata(
                intent,
                session_id=state_dict.get("session_id", "default")
            )

            # Check for geocoding failure
            if not result.get("location"):
                return {
                    "errors": state_dict.get("errors", []) + [
                        "Could not geocode the location. Please specify a city, address, or area."
                    ],
                    "clarification_needed": True,
                }

            # Check for empty results - suggest wider radius
            feature_count = result.get("feature_count", 0)
            if feature_count == 0 and radius_km < MAX_RADIUS_KM:
                new_state = dict(state_dict)
                new_state["errors"] = state_dict.get("errors", []) + [
                    f"No features found within {radius_km}km. Would you like to try a wider radius?"
                ]
                new_state["suggest_wider_radius"] = min(radius_km * 2, MAX_RADIUS_KM)
                return new_state

            new_state = dict(state_dict)
            new_state["geodata"] = result
            new_state["errors"] = state_dict.get("errors", [])
            return new_state

        else:
            # MULTI-FEATURE: Fetch each type; one type failing must not kill
            # the others. The geocoded location DICT (lat/lon) is preserved
            # from the first success — downstream nodes need coordinates,
            # not the raw location string.
            print(f"  -> Multi-feature query: {feature_types}")

            all_features = []
            features_by_type = {}
            geocoded = None
            fetch_errors = []
            geocode_errors = []

            for ft in feature_types:
                single_intent = StructuredIntent(
                    location=location,
                    feature_types=[ft],
                    radius_km=radius_km,
                    filters=filters,
                )
                try:
                    result = await fetch_geodata(
                        single_intent,
                        session_id=state_dict.get("session_id", "default"),
                    )
                except GeocodeError as exc:
                    geocode_errors.append(exc.message)
                    continue
                except Exception as exc:
                    fetch_errors.append(f"{ft}: {exc}")
                    continue
                if geocoded is None:
                    geocoded = result.get("location")
                ft_features = result.get("features", [])
                all_features.extend(ft_features)
                features_by_type.setdefault(ft, []).extend(ft_features)

            if geocoded is None:
                errors = fetch_errors or geocode_errors or [
                    "Could not geocode the location. Please specify a city, address, or area."
                ]
                return {
                    "errors": state_dict.get("errors", []) + errors,
                    "clarification_needed": bool(geocode_errors) and not fetch_errors,
                }

            combined_geodata = {
                "location": geocoded,
                "features": all_features,
                "features_by_type": features_by_type,
                "feature_count": len(all_features),
                "parallel_fetch": True,
                "requested_types": feature_types,
            }

            new_state = dict(state_dict)
            new_state["geodata"] = combined_geodata
            new_state["errors"] = state_dict.get("errors", []) + fetch_errors
            return new_state

    except GeoAgentError as e:
        return {
            "errors": state_dict.get("errors", []) + [e.message],
            "status": "error",
        }
    except Exception as e:
        return {
            "errors": state_dict.get("errors", []) + [f"Fetcher error: {str(e)}"],
            "status": "error",
        }


async def analyst_node(state: GraphState) -> Dict[str, Any]:
    """Node 3: Perform spatial analysis on fetched features.

    Checks for empty results and suggests wider radius.
    """
    print("  [Node 3] Running spatial analysis...")

    state_dict = state.model_dump()

    try:
        geodata = state_dict.get("geodata")
        intent = state_dict.get("structured_intent")

        if not geodata or not intent:
            return {
                "errors": state_dict.get("errors", []) + ["Missing geodata or intent"],
                "status": "error",
            }

        # Convert intent dict to StructuredIntent if needed
        if isinstance(intent, dict):
            intent = StructuredIntent(**intent)

        features = geodata.get("features", [])
        is_parallel = geodata.get("parallel_fetch", False)

        if is_parallel and features:
            # For parallel queries, analyze combined features
            radius_km = intent.radius_km

            result = await spatial_analyst(
                geodata=geodata,
                features=features,
                intent=intent,
            )

            new_state = dict(state_dict)
            new_state["analysis_result"] = result
            new_state["errors"] = state_dict.get("errors", [])

            # Check for empty analysis results
            if result.get("feature_count", 0) == 0:
                new_state["analysis_result"] = result
                new_state["errors"] = state_dict.get("errors", []) + [
                    f"No spatial analysis results. Would you like to try a wider radius?"
                ]
                new_state["suggest_wider_radius"] = min(radius_km * 2, MAX_RADIUS_KM)

            return new_state

        else:
            # Single feature path
            if not features:
                return {
                    "errors": state_dict.get("errors", []) + ["No features to analyze"],
                    "status": "error",
                }

            radius_km = intent.radius_km

            result = await spatial_analyst(
                geodata=geodata,
                features=features,
                intent=intent,
            )

            new_state = dict(state_dict)
            new_state["analysis_result"] = result
            new_state["errors"] = state_dict.get("errors", [])

            # Check for empty results
            if result.get("feature_count", 0) == 0:
                new_state["errors"] = state_dict.get("errors", []) + [
                    f"No features found within {radius_km}km. Try widening the search area?"
                ]
                new_state["suggest_wider_radius"] = min(radius_km * 2, MAX_RADIUS_KM)

            return new_state

    except Exception as e:
        return {
            "errors": state_dict.get("errors", []) + [f"Analyst error: {str(e)}"],
            "status": "error",
        }


async def reducer_node(state: GraphState) -> Dict[str, Any]:
    """Node 4: Reduce/merge analysis results."""
    print("  [Node 4] Reducing/merging results...")

    state_dict = state.model_dump()

    try:
        geodata = state_dict.get("geodata")

        if not geodata:
            return {
                "errors": state_dict.get("errors", []) + ["Missing geodata for reduction"],
                "status": "error",
            }

        is_parallel = geodata.get("parallel_fetch", False)
        feature_types = geodata.get("requested_types", [])

        if is_parallel and feature_types:
            # MULTI-FEATURE: Build merged analysis structure. Keeps the
            # analyst's nearest/average when available (single-type queries).
            features_by_type = geodata.get("features_by_type", {}) or {}
            prior = state_dict.get("analysis_result") or {}
            total_count = sum(len(features_by_type.get(ft, [])) for ft in feature_types)

            merged = {
                "feature_count": total_count,
                "nearest_feature": prior.get("nearest_feature"),
                "average_distance": prior.get("average_distance", 0.0),
                "features_by_type": features_by_type,
                "analysis_per_type": {},
                "multi_feature": True,
                "feature_types": feature_types,
            }

            # Check if any feature types have results
            any_results = any(
                len(features_by_type.get(ft, [])) > 0
                for ft in feature_types
            )

            if not any_results:
                merged["errors"] = "No features found for any requested type. Try widening the search radius."
                merged["suggest_wider_radius"] = max(
                    geodata.get("requested_radius", DEFAULT_RADIUS_KM) * 2,
                    1.0
                )

            new_state = dict(state_dict)
            new_state["analysis_result"] = merged
            new_state["errors"] = state_dict.get("errors", [])

            return new_state

        else:
            # Single feature path
            analysis = state_dict.get("analysis_result")
            if analysis:
                # Check for empty results in merged output
                if analysis.get("feature_count", 0) == 0:
                    analysis["errors"] = state_dict.get("errors", []) + [
                        "No features found. Try widening the search radius?"
                    ]
                    analysis["suggest_wider_radius"] = state_dict.get("structured_intent", {}).get(
                        "radius_km", DEFAULT_RADIUS_KM
                    ) * 2

                new_state = dict(state_dict)
                new_state["analysis_result"] = analysis
                new_state["errors"] = state_dict.get("errors", [])
                return new_state
            else:
                return {
                    "errors": state_dict.get("errors", []) + ["No analysis result to reduce"],
                    "status": "error",
                }

    except Exception as e:
        return {
            "errors": state_dict.get("errors", []) + [f"Reducer error: {str(e)}"],
            "status": "error",
        }


async def visualizer_node(state: GraphState) -> Dict[str, Any]:
    """Node 5: Generate map HTML and LLM summary."""
    print("  [Node 5] Visualizing results...")

    state_dict = state.model_dump()

    try:
        analysis = state_dict.get("analysis_result")
        geodata = state_dict.get("geodata")

        if not analysis or not geodata:
            return {
                "errors": state_dict.get("errors", []) + ["Missing analysis result or geodata"],
                "status": "error",
            }

        vm = await visualize_results(
            analysis_result=analysis,
            geodata=geodata,
            features=geodata.get("features", []),
            with_provider=True,
        )
        map_html, summary, table_data, provider = vm

        return {
            "map_html": map_html,
            "summary": summary,
            "table": table_data,
            "provider_used": provider,
        }

    except Exception as e:
        return {
            "errors": state_dict.get("errors", []) + [f"Visualizer error: {str(e)}"],
            "status": "error",
        }


async def eval_node(state: GraphState) -> Dict[str, Any]:
    """Node 6: LLM-as-judge eval of intent understanding. Never blocks answers."""
    print("  [Node 6] Evaluating intent understanding...")
    state_dict = state.model_dump()
    try:
        from geoagent.services.eval import evaluate_intent

        analysis = state_dict.get("analysis_result") or {}
        feature_count = int(analysis.get("feature_count", 0) or 0)
        scores, _source = await asyncio.to_thread(
            evaluate_intent,
            state_dict.get("raw_query", ""),
            state_dict.get("structured_intent"),
            feature_count,
            state_dict.get("errors", []),
        )
        return {"eval_result": scores.model_dump()}
    except Exception as exc:
        return {
            "eval_result": {
                "location_score": 0.0, "feature_score": 0.0, "radius_score": 0.0,
                "relevance_score": 0.0, "issues": [f"eval failed: {exc}"],
                "passed": False, "source": "heuristic", "judge_provider": "heuristic",
            }
        }


def create_graph() -> StateGraph:
    """
    Create and return the LangGraph StateGraph workflow.

    workflow:
    - Single feature: Interpreter → Fetcher → Analyst → Reducer → ┬ Visualizer ─┐
                                                                      └ Eval ─────┴ → END
      (Visualizer and Eval fan out in parallel: disjoint state writes, and
      the two LLM calls overlap instead of stacking latency.)
      └─ if clarification_needed=True → user prompted for location
      └─ if suggest_wider_radius=True → UI shows wider radius prompt
    - Multi feature: Interpreter → (parallel fetches) → Analyst → Reducer → ┬ Visualizer ─┐
                                                                              └ Eval ─────┴ → END
      └─ LLM fallback: Groq 1-4 → Gemini handled in interpret_node
    
    Key robustness features:
    - Conditional state flags: clarification_needed, suggest_wider_radius
    - Rate-limit tracking via in-memory tracker
    - LLM fallback: Groq keys 1-4 primary, Gemini last resort
    - Empty results → suggest wider radius at multiple stages
    - Eval node scores intent understanding (LLM judge, heuristic fallback)
    """
    workflow = StateGraph(GraphState)

    # Add nodes
    workflow.add_node("interpret", interpret_node)
    workflow.add_node("fetcher", fetcher_node)
    workflow.add_node("analyst", analyst_node)
    workflow.add_node("reducer", reducer_node)
    workflow.add_node("visualizer", visualizer_node)
    workflow.add_node("eval", eval_node)

    # Reducer fans out to visualizer + eval; both converge at END with
    # disjoint state writes (map/summary/table vs eval_result).
    workflow.set_entry_point("interpret")
    workflow.add_edge("interpret", "fetcher")
    workflow.add_edge("fetcher", "analyst")
    workflow.add_edge("analyst", "reducer")
    workflow.add_edge("reducer", "visualizer")
    workflow.add_edge("reducer", "eval")
    workflow.add_edge("visualizer", END)
    workflow.add_edge("eval", END)

    return workflow