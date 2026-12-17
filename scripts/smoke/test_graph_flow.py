"""Test script for LangGraph end-to-end flow."""

from geoagent.graph import create_graph
from geoagent.core.state import GraphState


def test_end_to_end():
    """Test the full LangGraph workflow."""
    print("=" * 60)
    print("TEST: End-to-end LangGraph flow")
    print("=" * 60)

    # Create the graph
    graph = create_graph()

    # Compile the graph
    compiled = graph.compile()

    # Test with a sample query
    initial_state = GraphState(raw_query="find schools near Boston")

    print(f"\nInitial query: {initial_state.raw_query}")

    # Run the graph
    result = compiled.invoke(initial_state)

    print(f"\n=== RESULTS ===")
    summary = result.get("summary", "N/A")
    print(f"Summary: {summary}")

    map_html = result.get("map_html", None)
    map_html_str = str(map_html)[:50] if map_html else "None"
    print(f"Map HTML: {map_html_str}")

    errors = result.get("errors", [])
    print(f"Errors: {errors if errors else 'None'}")

    feature_count = result.get("analysis_result", {}).get("feature_count", 0)
    print(f"Feature count: {feature_count}")

    provider = result.get("provider_used", "N/A")
    print(f"Provider used: {provider}")

    print()
    if errors:
        print("Note: Some errors occurred (expected with mock data)")
    else:
        print("Success: No errors!")

    print()
    print("=" * 60)
    print("END-TO-END FLOW TEST COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    test_end_to_end()