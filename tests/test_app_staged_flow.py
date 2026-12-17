"""Auto-apply UI flow tests (GeoAI-style: results appear on map immediately).

Runs the real frontend/app.py via Streamlit AppTest on a tiny CSV with an
offline instant query (no LLM, no network): query auto-applies results to
the map, Reset restores the base layer.
"""

import os

import pytest
from streamlit.testing.v1 import AppTest

from geoagent.services.eval import UploadEval

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "geoagent", "ui", "app.py")
CSV = (b"name,beds,lon,lat\n"
       b"City Hospital,120,77.2,28.6\n"
       b"Care Clinic,20,77.3,28.61\n"
       b"Central School,0,77.4,28.62\n")


@pytest.fixture()
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "ui.db"))

    import geoagent.services.eval as eval_mod

    def _offline_eval(*args, **kwargs):
        return (UploadEval(relevance_score=0.9, coverage=0.66, passed=True,
                           source="heuristic", judge_provider="heuristic"),
                "heuristic")

    monkeypatch.setattr(eval_mod, "evaluate_upload", _offline_eval)

    from geoagent.services.file_ingest import gdf_to_geojson_dict, parse_upload

    gdf, summary = parse_upload("places.csv", CSV)
    at = AppTest.from_file(APP)
    at.session_state["upload"] = {
        "filename": "places.csv", "summary": summary,
        "geojson": gdf_to_geojson_dict(gdf),
        "records": gdf.drop(columns="geometry").to_dict(orient="records"),
        "gdf": gdf,
    }
    at.run(timeout=15)
    assert not at.exception
    return at


def _ss(at, name, default=None):
    try:
        return at.session_state[name]
    except (KeyError, AttributeError):
        return default


def _click_label(at, label):
    for button in at.button:
        if (getattr(button, "label", "") or "") == label:
            button.click().run()
            return
    raise AssertionError(f"button {label!r} not found")


def _no_errors(at):
    assert not at.exception, [str(e.value)[:200] for e in at.exception]
    assert not at.error, [e.value for e in at.error]


def test_auto_apply_flow_query_then_reset(app):
    """Query auto-applies results to map immediately; Reset clears them."""
    at = app

    # No staged button present (removed in favour of auto-apply).
    keys = [getattr(b, "key", None) for b in at.button]
    assert "show_on_map" not in keys

    at.text_input[0].set_value("top 2 by beds")
    _click_label(at, "Send")
    assert not at.exception

    # Results auto-applied — no pending_map, applied_map has matches.
    assert _ss(at, "pending_map") is None
    applied = _ss(at, "applied_map") or {}
    assert (applied.get("matches_geojson") or {}).get("features")

    last = _ss(at, "last_result") or {}
    assert len(last.get("records", [])) == 2

    _click_label(at, "🔄 Reset")
    assert not at.exception
    assert (_ss(at, "applied_map") or {}) == {}
    assert _ss(at, "pending_map") is None

    # Remove layer exercises the upload-clear path.
    _click_label(at, "✖ Remove uploaded layer")
    _no_errors(at)
    assert _ss(at, "upload") is None


def test_polygon_auto_apply_renders_without_errors(monkeypatch, tmp_path):
    """Polygon layer uploaded through the real UI path, query auto-applies
    results to the map without errors."""
    import json as _json

    monkeypatch.setenv("GEOAGENT_DB_PATH", str(tmp_path / "ui2.db"))

    import geoagent.services.eval as eval_mod

    def _offline_eval(*args, **kwargs):
        return (UploadEval(relevance_score=0.9, coverage=0.66, passed=True,
                           source="heuristic", judge_provider="heuristic"),
                "heuristic")

    monkeypatch.setattr(eval_mod, "evaluate_upload", _offline_eval)

    def _poly(x0, y0, z=None):
        def _pt(x, y):
            return (x, y, 0) if z else (x, y)
        ring = [_pt(x0, y0), _pt(x0 + 1, y0), _pt(x0 + 1, y0 + 1), _pt(x0, y0)]
        return {"type": "Polygon", "coordinates": [ring]}

    features = [
        {"type": "Feature",
         "geometry": _poly(73.0, 18.0),
         "properties": {"DISTRICT": "A", "Shape_Area": 120.0}},
        {"type": "Feature",
         "geometry": _poly(74.0, 19.0, z=True),  # 3D -> flattened on ingest
         "properties": {"DISTRICT": "B", "Shape_Area": 20.0}},
        {"type": "Feature", "geometry": None,     # dropped on ingest
         "properties": {"DISTRICT": "C", "Shape_Area": 5.0}},
        {"type": "Feature",
         "geometry": {"type": "Polygon", "coordinates": []},  # dropped
         "properties": {"DISTRICT": "D", "Shape_Area": 1.0}},
    ]
    payload = _json.dumps(
        {"type": "FeatureCollection", "features": features}).encode()

    at = AppTest.from_file(APP)
    at.run(timeout=15)
    _no_errors(at)

    at.file_uploader[0].upload("districts.geojson", payload).run()
    _no_errors(at)
    upload = _ss(at, "upload")
    assert upload and upload["summary"]["feature_count"] == 2
    assert any("Loaded" in (getattr(s, "value", "") or "") for s in at.success)

    at.text_input[0].set_value("top 1 by Shape_Area")
    _click_label(at, "Send")
    _no_errors(at)

    # Auto-applied immediately — no pending_map.
    assert _ss(at, "pending_map") is None
    applied = _ss(at, "applied_map") or {}
    assert (applied.get("matches_geojson") or {}).get("features")
    assert _ss(at, "map_version", 0) >= 1  # remount forced
