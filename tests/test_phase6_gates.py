import json
from pathlib import Path

from geoagent.api.schemas import QueryResponse
from geoagent.services import history
from scripts.check_openapi_compat import check_compatibility


def test_openapi_checker_accepts_additive_changes():
    baseline = {
        "paths": {"/geoagent/v1/query": {"post": {"parameters": []}}},
        "components": {
            "schemas": {
                "QueryResponse": {
                    "required": ["summary"],
                    "properties": {"summary": {"type": "string"}},
                }
            }
        },
    }
    generated = {
        "paths": {
            "/geoagent/v1/query": {"post": {"parameters": []}},
            "/geoagent/v1/layers": {"get": {"parameters": []}},
        },
        "components": {
            "schemas": {
                "QueryResponse": {
                    "required": ["summary"],
                    "properties": {
                        "summary": {"type": "string"},
                        "request_id": {"type": "string"},
                    },
                },
                "NewSchema": {"properties": {}},
            }
        },
    }
    assert check_compatibility(baseline, generated) == []


def test_openapi_checker_rejects_breaking_changes():
    baseline = {
        "paths": {"/geoagent/v1/query": {"post": {"parameters": []}}},
        "components": {
            "schemas": {
                "QueryResponse": {
                    "required": ["summary"],
                    "properties": {"summary": {"type": "string"}},
                }
            }
        },
    }
    generated = {
        "paths": {},
        "components": {
            "schemas": {
                "QueryResponse": {
                    "required": [],
                    "properties": {"summary": {"type": "integer"}},
                }
            }
        },
    }
    errors = check_compatibility(baseline, generated)
    assert any("removed path" in item for item in errors)
    assert any("weakened required field" in item for item in errors)
    assert any("changed property type" in item for item in errors)


def test_request_trace_gate_action_and_history(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "phase6.db"))
    request_id = "phase6-trace-1"
    history.record_action(
        request_id=request_id,
        principal_id="local",
        session_id="phase6",
        ui="react",
        action="slash_command",
        target="/help",
        status="ok",
    )
    history.record_query(
        session_id="phase6",
        raw_query="/help",
        source="command",
        summary="Help",
        request_id=request_id,
        result={"summary": "Help", "table": []},
    )

    trace = history.get_request_trace(request_id, "local")
    assert trace is not None
    assert trace["request_id"] == request_id
    assert trace["action"]["action"] == "slash_command"
    assert trace["history"]["raw_query_redacted"].startswith("<redacted:")


def test_react_and_streamlit_use_canonical_api_contract():
    root = Path(__file__).resolve().parents[1]
    react = (root / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    streamlit = (root / "geoagent" / "ui" / "api_client.py").read_text(encoding="utf-8")
    assert "/geoagent/v1/query" in react or "/geoagent/v1/layers" in react
    assert "/geoagent/v1/query" in streamlit
    assert "from geoagent.services" not in react
