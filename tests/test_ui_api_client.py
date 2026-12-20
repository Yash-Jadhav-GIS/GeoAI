"""Streamlit transport and dual-run flag contract."""

from geoagent.ui import api_client


def test_mode_defaults_and_shadow(monkeypatch):
    monkeypatch.delenv("GEOAGENT_USE_API", raising=False)
    assert api_client.mode() == "inprocess"
    monkeypatch.setenv("GEOAGENT_USE_API", "shadow")
    assert api_client.mode() == "shadow"
    # API-only mode is reserved for Phase 2; never claim it works early.
    monkeypatch.setenv("GEOAGENT_USE_API", "1")
    assert api_client.mode() == "api"


def test_business_fields_are_comparable():
    local_upload = {"source": "upload", "summary": "top 2", "records": [{"a": 1}, {"a": 2}]}
    local_command = {"source": "command", "summary": "help", "cmd_table": [{"x": 1}]}
    api = {"summary": "top 2", "table": [{"a": 1}, {"a": 2}]}

    assert api_client._business_fields(local_upload, from_api=False) == {
        "summary": "top 2",
        "table_size": 2,
    }
    assert api_client._business_fields(local_command, from_api=False)["table_size"] == 1
    assert api_client._business_fields(api, from_api=True) == {
        "summary": "top 2",
        "table_size": 2,
    }


def test_query_via_api_uses_canonical_contract(monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"summary": "s", "table": [], "request_id": "r-1"}

    class FakeClient:
        def __init__(self, base_url, timeout):
            captured["base_url"] = base_url
            captured["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def post(self, path, json, headers):
            captured["path"] = path
            captured["json"] = json
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setenv("GEOAGENT_API_URL", "http://api.test:8001")
    monkeypatch.setattr(api_client.httpx, "Client", FakeClient)

    result = api_client.query_via_api("find schools", "sess-1")

    assert captured["base_url"] == "http://api.test:8001"
    assert captured["path"] == "/geoagent/v1/query"
    assert captured["json"] == {"query": "find schools", "session_id": "sess-1"}
    headers = captured["headers"]
    assert headers["X-Session-Id"] == "sess-1"
    assert headers["X-UI"] == "streamlit"
    assert headers["X-Request-ID"]
    assert result["request_id"] == "r-1"
