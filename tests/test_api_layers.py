"""Phase 1: staged upload lifecycle, durable registry, and layer query parity."""

import pytest
from fastapi.testclient import TestClient

from geoagent.services import layer_query
from geoagent.services.eval import UploadEval

CSV = (
    b"name,beds,lon,lat\n"
    b"City Hospital,120,77.2,28.6\n"
    b"Care Clinic,20,77.3,28.61\n"
    b"Central School,0,77.4,28.62\n"
)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "layers.db"))
    monkeypatch.setenv("GEOAGENT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(
        layer_query,
        "evaluate_upload",
        lambda *a, **k: (
            UploadEval(
                relevance_score=0.9, coverage=0.66, passed=True,
                source="heuristic", judge_provider="heuristic",
            ),
            "heuristic",
        ),
    )
    monkeypatch.setattr(layer_query.nl_sql, "llm_sql_translator", lambda *a, **k: None)
    monkeypatch.setattr(layer_query.nl_filter, "llm_translator", lambda *a, **k: None)
    monkeypatch.setattr(layer_query.nl_filter, "llm_narrator", lambda *a, **k: None)

    from geoagent.main import app

    return TestClient(app)


def _headers(session="s1"):
    return {"X-Session-Id": session, "X-Request-ID": "req-1", "X-UI": "react"}


def _prepare(client, session="s1"):
    return client.post(
        "/geoagent/v1/layers/uploads/prepare",
        files={"file": ("places.csv", CSV, "text/csv")},
        headers=_headers(session),
    )


def _commit(client, upload_id, session="s1"):
    return client.post(
        f"/geoagent/v1/layers/uploads/{upload_id}/commit", headers=_headers(session)
    )


def test_upload_query_layer_delete_lifecycle(client):
    prepared = _prepare(client)
    assert prepared.status_code == 200, prepared.text
    body = prepared.json()
    assert body["feature_count"] == 3
    assert body["upload_id"]
    assert body["request_id"] == "req-1"

    # Nothing is queryable until commit.
    assert client.get("/geoagent/v1/layers", headers=_headers()).json()["layers"] == []

    committed = _commit(client, body["upload_id"])
    assert committed.status_code == 200, committed.text
    layer_id = committed.json()["layer_id"]

    layers = client.get("/geoagent/v1/layers", headers=_headers()).json()["layers"]
    assert len(layers) == 1 and layers[0]["layer_id"] == layer_id

    meta = client.get(
        f"/geoagent/v1/layers/{layer_id}/metadata", headers=_headers()
    ).json()
    assert meta["summary"]["feature_count"] == 3
    stats = client.get(
        f"/geoagent/v1/layers/{layer_id}/stats", headers=_headers()
    ).json()
    assert stats["feature_count"] == 3

    answer = client.post(
        f"/geoagent/v1/layers/{layer_id}/query",
        json={"query": "top 1 by beds"},
        headers=_headers(),
    )
    assert answer.status_code == 200, answer.text
    result = answer.json()
    assert result["source"] in ("instant", "sql", "filter")
    assert result["records"]
    assert result["request_id"] == "req-1"

    deleted = client.delete(
        f"/geoagent/v1/layers/{layer_id}", headers=_headers()
    )
    assert deleted.status_code == 200
    assert client.get("/geoagent/v1/layers", headers=_headers()).json()["layers"] == []


def test_cancel_creates_no_layer(client):
    upload_id = _prepare(client).json()["upload_id"]
    cancelled = client.delete(
        f"/geoagent/v1/layers/uploads/{upload_id}", headers=_headers()
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["discarded"] is True
    assert _commit(client, upload_id).status_code == 404
    assert client.get("/geoagent/v1/layers", headers=_headers()).json()["layers"] == []


def test_cross_session_owner_check(client):
    upload_id = _prepare(client, session="s1").json()["upload_id"]
    denied = _commit(client, upload_id, session="s2")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "SESSION_MISMATCH"
    assert _commit(client, upload_id, session="s1").status_code == 200


def test_hard_upload_cap(client, monkeypatch):
    from geoagent.core import config

    monkeypatch.setattr(config, "MAX_UPLOAD_BYTES", 10)
    response = _prepare(client)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "UPLOAD_TOO_LARGE"


def test_layer_survives_a_new_client(client):
    """A fresh request/app handle sees the same durable registry."""
    layer_id = _commit(client, _prepare(client).json()["upload_id"]).json()["layer_id"]
    from geoagent.main import app

    fresh = TestClient(app)
    layers = fresh.get("/geoagent/v1/layers", headers=_headers()).json()["layers"]
    assert layer_id in [layer["layer_id"] for layer in layers]


def test_api_matches_inprocess_upload_query(client):
    """The golden parity gate: same fixture, same query, same business fields."""
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from geoagent.services.file_ingest import gdf_to_geojson_dict, parse_upload

    gdf, summary = parse_upload("places.csv", CSV)
    app_path = Path(__file__).resolve().parents[1] / "geoagent" / "ui" / "app.py"
    at = AppTest.from_file(str(app_path))
    at.session_state["upload"] = {
        "filename": "places.csv",
        "size": len(CSV),
        "summary": summary,
        "geojson": gdf_to_geojson_dict(gdf),
        "records": gdf.drop(columns="geometry").to_dict(orient="records"),
        "gdf": gdf,
    }
    at.run(timeout=20)
    assert not at.exception
    at.text_input[0].set_value("top 1 by beds")
    for button in at.button:
        if getattr(button, "label", "") == "Send":
            button.click()
            break
    at.run(timeout=20)
    local = at.session_state["last_result"]
    assert not at.exception

    layer_id = _commit(client, _prepare(client).json()["upload_id"]).json()["layer_id"]
    answer = client.post(
        f"/geoagent/v1/layers/{layer_id}/query",
        json={"query": "top 1 by beds"},
        headers=_headers(),
    )
    assert answer.status_code == 200, answer.text
    api = answer.json()
    assert api["answer"] == local["summary"]
    assert api["records"] == local["records"]
    assert api["source"] == "instant"


def test_matches_download_is_filtered_by_layer(client):
    from geoagent.services import history

    first = _commit(client, _prepare(client).json()["upload_id"]).json()["layer_id"]
    second = _commit(client, _prepare(client).json()["upload_id"]).json()["layer_id"]

    history.record_query(
        session_id="s1",
        raw_query="first",
        result={
            "layer_id": first,
            "matches_geojson": {"type": "FeatureCollection", "features": [{"id": "first"}]},
        },
    )
    history.record_query(
        session_id="s1",
        raw_query="second",
        result={
            "layer_id": second,
            "matches_geojson": {"type": "FeatureCollection", "features": [{"id": "second"}]},
        },
    )

    response = client.get(
        f"/geoagent/v1/layers/{first}/matches.geojson",
        headers=_headers(),
    )
    assert response.status_code == 200
    assert response.json()["matches_geojson"]["features"][0]["id"] == "first"
