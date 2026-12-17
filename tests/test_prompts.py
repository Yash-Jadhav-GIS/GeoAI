"""Tests for Jinja prompt templates (all LLM prompts live in geoagent/prompts/)."""

import pytest

from geoagent.prompts import render_prompt


def _assert_clean(text: str):
    assert "{{" not in text and "{%" not in text


def test_interpret_templates_render():
    system = render_prompt("interpret_system")
    user = render_prompt("interpret_user", raw_query="find schools near Boston")
    _assert_clean(system + user)
    assert "location" in system and "feature_types" in system
    assert "find schools near Boston" in user


def test_summary_templates_render():
    gemini = render_prompt(
        "summary_gemini",
        lat=28.6,
        lon=77.2,
        feature_count=2,
        nearest_name="City Hospital",
        nearest_type="hospital",
        nearest_distance_km=0.5,
        avg_distance_km=1.2,
        table_json="[]",
    )
    _assert_clean(gemini)
    assert "City Hospital" in gemini and "2-3 sentence" in gemini


def test_nl_filter_template_embeds_schema():
    text = render_prompt(
        "nl_filter",
        columns=["name", "beds"],
        samples_json='{"beds": ["120"]}',
        geometry_json='{"Point": 2}',
        query="big hospitals",
    )
    _assert_clean(text)
    # Schema must reach the model or it will invent column names.
    assert "beds" in text and "big hospitals" in text


def test_upload_answer_template_renders():
    text = render_prompt(
        "upload_answer",
        query="How many lakes in Pune?",
        interpretation="Understood as: text search: 'lakes'.",
        matched_count=4,
        total_count=10,
        filename="lakes.geojson",
        sample_json='[{"name": "Pashan Lake"}]',
        warnings_note="none",
    )
    _assert_clean(text)
    assert "4" in text and "Pashan Lake" in text
    assert "Do not invent" in text


def test_spatial_repair_template_renders():
    text = render_prompt(
        "spatial_repair",
        error="unknown column",
        context="layers: hospitals",
        plan='{"op": "filter"}',
    )
    _assert_clean(text)
    assert "unknown column" in text and "hospitals" in text


def test_extension_optional():
    assert "location" in render_prompt("interpret_system")


def test_missing_template_fails_fast():
    with pytest.raises(FileNotFoundError, match="no_such_prompt"):
        render_prompt("no_such_prompt")


def test_missing_variable_fails_fast():
    with pytest.raises(ValueError, match="interpret_user"):
        render_prompt("interpret_user")  # raw_query omitted
