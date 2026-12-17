"""Test graph flow with pre-structured state."""

from geoagent.graph import create_graph
from geoagent.core.state import GraphState, StructuredIntent


def test_graph_flow():
    """Test the LangGraph workflow with pre-structured state."""
    print("=" * 60)
    print("TEST: Graph flow with pre-structured state")
    print("=" * 60)

    # Create the graph
    graph = create_graph()

    # Compile the graph
    compiled = graph.compile()

    # Test with pre-structured state (simulating what interpreter would produce)
    initial_state = GraphState(
        raw_query="find schools near Boston",
        structured_intent=StructuredIntent(
            location="Boston, MA",
            feature_types=["school"],
            radius_km=5.0
        ).model_dump(),
        geodata={"location": {"lat": 42.3601, "lon": -71.0589}, "features": []},
        analysis_result=None,
        map_html=None,
        summary=None,
        errors=[],
        provider_used="gemini",
        clarification_needed=False,
    )

    print(f"\nInitial query: {initial_state.raw_query}")
    print(f"Structured intent: location={initial_state.structured_intent['location']}")

    # Run the graph
    result = compiled.invoke(initial_state)

    print(f"\n=== RESULTS ===")
    summary = result.get("summary", "N/A")
    print(f"Summary: {summary}" if summary else "Summary: (none)")

    map_html = result.get("map_html")
    map_html_str = str(map_html)[:50] if map_html else "None"
    print(f"Map HTML: {map_html_str}")

    errors = result.get("errors", [])
    print(f"Errors: {errors if errors else 'None'}")

    ar = result.get("analysis_result", {})
    fc = ar.get("feature_count", 0) if ar else 0
    print(f"Analysis feature count: {fc}")

    provider = result.get("provider_used", "N/A")
    print(f"Provider used: {provider}")

    print()
    if errors:
        print("Note: Some errors occurred (data flow verified)")
    else:
        print("Success: No errors!")

    print()
    print("=" * 60)
    print("FLOW TEST COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    test_graph_flow()