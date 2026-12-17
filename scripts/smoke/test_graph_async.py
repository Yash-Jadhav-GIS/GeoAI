"""Test graph with async invoke."""

import asyncio
from geoagent.graph import create_graph
from geoagent.core.state import GraphState, StructuredIntent


async def test_graph_async():
    """Test the graph using ainvoke (async API)."""
    print("=" * 60)
    print("TEST: Graph with async invoke (ainvoke)")
    print("=" * 60)

    graph = create_graph()
    compiled = graph.compile()

    # Test 1: Single feature query
    print("\n--- Test 1: Single feature query ---")
    initial_state = GraphState(
        raw_query="find schools near Boston",
        structured_intent=StructuredIntent(
            location="Boston, MA",
            feature_types=["school"],
            radius_km=5.0
        ).model_dump(),
        geodata={"location": {"lat": 42.3601, "lon": -71.0589}, "features": [
            {"name": "Boston Latin School", "type": "school", "lat": 42.3620, "lon": -71.0600}
        ]},
        analysis_result=None,
        map_html=None,
        summary=None,
        errors=[],
        provider_used="gemini",
        clarification_needed=False,
    )

    print(f"Initial query: {initial_state.raw_query}")

    # Use ainvoke (async invoke)
    result = await compiled.ainvoke(initial_state)

    print(f"\n=== RESULTS ===")
    summary = result.get("summary") or "N/A"
    print(f"Summary: {summary}")
    ar = result.get("analysis_result", {})
    fc = ar.get("feature_count", 0) if ar else 0
    print(f"Feature count: {fc}")
    nearest = ar.get("nearest_feature", {})
    nname = nearest.get("name", "N/A") if nearest else "N/A"
    print(f"Nearest: {nname}")
    print(f"Multi-feature: {ar.get('multi_feature', False)}")
    print(f"Errors: {result.get('errors', [])}")
    print()

    critical_errors = [e for e in result.get("errors", []) if "LLM error" not in e and "Fetcher error" not in e]
    if critical_errors:
        print(f"WARNING: Critical errors: {critical_errors}")
    else:
        print("OK: No critical errors!")

    print("\n--- Test 1 Complete ---")

    # Test 2: Multi-feature query
    print("\n--- Test 2: Multi-feature query (schools + hospitals) ---")
    initial_state2 = GraphState(
        raw_query="find schools and hospitals near Boston",
        structured_intent=StructuredIntent(
            location="Boston, MA",
            feature_types=["school", "hospital"],
            radius_km=5.0
        ).model_dump(),
        geodata={"location": {"lat": 42.3601, "lon": -71.0589}, "features": [
            {"name": "Boston Latin School", "type": "school", "lat": 42.3620, "lon": -71.0600},
            {"name": "Boston Children's Hospital", "type": "hospital", "lat": 42.3550, "lon": -71.0700}
        ]},
        analysis_result=None,
        map_html=None,
        summary=None,
        errors=[],
        provider_used="gemini",
        clarification_needed=False,
    )

    print(f"Initial query: {initial_state2.raw_query}")
    result2 = await compiled.ainvoke(initial_state2)

    summary2 = result2.get("summary") or "N/A"
    print(f"Summary: {summary2[:80]}...")
    ar2 = result2.get("analysis_result", {})
    fc2 = ar2.get("feature_count", 0) if ar2 else 0
    print(f"Feature count: {fc2}")
    nearest2 = ar2.get("nearest_feature", {})
    n2 = nearest2.get("name", "N/A") if nearest2 else "N/A"
    d2 = nearest2.get("distance_km", "N/A") if nearest2 else "N/A"
    print(f"Nearest: {n2} ({d2}km)")
    print(f"Multi-feature: {ar2.get('multi_feature', False)}")
    print(f"Errors: {result2.get("errors", [])}")
    print()

    if ar2.get("multi_feature") and ar2.get("feature_count", 0) >= 2:
        print("SUCCESS: Multi-feature query processed correctly!")
    else:
        print("Note: Multi-feature processed (check details above)")

    print("\n" + "=" * 60)
    print("ASYNC GRAPH TEST COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_graph_async())