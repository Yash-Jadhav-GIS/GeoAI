"""GeoAgent - Streamlit Frontend UI.

Layout (vertical, per user request):
  1. Title + file uploader row
  2. MAP on top (full width)
  3. Chat bar JUST BELOW the map (text input + Send, NOT st.chat_input
     which Streamlit pins to the viewport bottom)
  4. Chat history, summary, attribute/results tables below

Supports uploaded layers of ANY geometry type (Point / LineString /
Polygon and Multi* variants) with ANY attribute schema (hospitals,
schools, rivers, roads, boundaries, ...).
"""

import sys
from pathlib import Path

# Ensure project root is on sys.path so `import geoagent` works
# when run as `streamlit run frontend/app.py` (script dir = frontend/).
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if not (_PROJECT_ROOT / "geoagent").is_dir():
    _PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st

from typing import Any, Dict, List, Optional

from geoagent.core import config
from geoagent.ui.api_client import (
    ApiError,
    cancel_upload_via_api,
    commit_upload_via_api,
    layer_query_via_api,
    layer_geojson_via_api,
    mode,
    prepare_upload_via_api,
    query_via_api,
    remove_layer_via_api,
    shadow_compare,
)

# Page config
st.set_page_config(
    page_title="GeoAgent",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="collapsed",
)


# --- CSS per UI/UX spec (accent: deep teal/green #1F6F54) ---
st.markdown("""
<style>
    .block-container {
        padding-top: 1rem;
        padding-bottom: 0rem;
    }
    .stButton > button {
        background-color: #1F6F54;
        color: white;
        border-radius: 4px;
    }
    .status-badge {
        display: inline-block;
        padding: 0.2rem 0.6rem;
        border-radius: 3px;
        font-size: 0.75rem;
        font-weight: bold;
        margin-right: 0.4rem;
    }
    .status-interpreting { background-color: #FFE0B2; color: #B56E00; }
    .status-fetching { background-color: #E0F7FA; color: #00838F; }
    .status-analyzing { background-color: #F3E5F5; color: #6A1B9A; }
    .status-rendering { background-color: #E8F5E9; color: #2E7D32; }
    .status-error { background-color: #FFEBEE; color: #B71C1C; }
    .layer-info {
        background-color: #F1F8F4;
        border-left: 4px solid #1F6F54;
        padding: 0.6rem 0.9rem;
        border-radius: 4px;
        margin: 0.5rem 0;
    }
</style>
""", unsafe_allow_html=True)


# --- Session state ---
import uuid as _uuid

if "messages" not in st.session_state:
    st.session_state.messages = []
if "upload" not in st.session_state:
    # {"filename", "summary", "geojson", "records"}
    st.session_state.upload = None
if "last_result" not in st.session_state:
    st.session_state.last_result = None
if "show_layer_metadata" not in st.session_state:
    # Controls the Metadata panel in the map header (upload flow only).
    st.session_state.show_layer_metadata = False
if "staged_upload" not in st.session_state:
    st.session_state.staged_upload = None
if "session_id" not in st.session_state:
    # Stable id per browser session: keys this session's stored history.
    _query_sid = st.query_params.get("sid") if hasattr(st, "query_params") else None
    st.session_state.session_id = str(_query_sid or _uuid.uuid4())


def _settings_sidebar() -> None:
    """Let users change keys/models without leaving the UI."""
    from geoagent import config_store
    from geoagent.core.paths import config_path

    with st.sidebar:
        with st.expander("⚙️ Settings (keys & models)", expanded=False):
            cfg = config_store.load()
            st.caption(f"Saved in `{config_path()}` — keys are never shown.")

            typed_keys = [
                st.text_input(
                    f"Groq API key #{i}", value="", type="password",
                    help="Leave blank to keep the saved key.", key=f"cfg_groq_{i}",
                )
                for i in range(1, 5)
            ]
            typed_gemini = st.text_input(
                "Gemini API key", value="", type="password",
                help="Leave blank to keep the saved key.", key="cfg_gemini",
            )

            models = [
                "openai/gpt-oss-20b",
                "openai/gpt-oss-120b",
                "llama-3.3-70b-versatile",
            ]

            def _index(options, current):
                return options.index(current) if current in options else 0

            primary = st.selectbox(
                "Primary model", models,
                index=_index(models, cfg.get("primary_model")), key="cfg_primary",
            )
            fallback = st.selectbox(
                "Fallback model", models,
                index=_index(models, cfg.get("fallback_model")), key="cfg_fallback",
            )

            color_options = {
                "Red": "#D32F2F", "Teal": "#1F6F54", "Blue": "#1976D2",
                "Orange": "#F57C00", "Purple": "#7B1FA2", "Cyan": "#0097A7",
                "Yellow": "#F9A825",
            }
            color_names = list(color_options)
            color_values = list(color_options.values())
            color_name = st.selectbox(
                "Highlight color", color_names,
                index=_index(color_values, cfg.get("highlight_color")),
                key="cfg_color",
            )

            if st.button("Save settings", key="cfg_save"):
                saved_keys = list(cfg.get("groq_keys") or [])
                new_keys = []
                for index, typed in enumerate(typed_keys):
                    if typed:
                        new_keys.append(typed)
                    elif index < len(saved_keys):
                        new_keys.append(saved_keys[index])
                updated = dict(cfg)
                updated["groq_keys"] = new_keys
                if typed_gemini:
                    updated["gemini_key"] = typed_gemini
                updated["primary_model"] = primary
                updated["fallback_model"] = fallback
                updated["highlight_color"] = color_options[color_name]
                config_store.save(updated)
                config_store.apply_to_env(updated, overwrite=True)
                config.HIGHLIGHT_COLOR = updated["highlight_color"]
                config.GROQ_PRIMARY_MODEL = updated["primary_model"]
                config.GROQ_FALLBACK_MODEL = updated["fallback_model"]
                st.success("Saved. New queries will use these settings.")
                st.rerun()


_settings_sidebar()

st.title("🗺️ GeoAgent")
st.caption("Ask anything about a place — or upload your own map data.")


def _bump_map():
    st.session_state.map_version = st.session_state.get("map_version", 0) + 1


# --- 1. File uploader row ---
with st.container():
    uploaded = st.file_uploader(
        "Upload map data (any geometry: points, lines, polygons)",
        type=["geojson", "json", "kml", "gpx", "csv", "zip", "gpkg"],
        help="GeoJSON (.geojson), KML (.kml), GPX tracks (.gpx), CSV with lon/lat "
             "columns (.csv), GeoPackage (.gpkg) or zipped Shapefile (.zip). "
             "Works with any attributes: hospitals, schools, rivers, roads, boundaries, ... "
             "Note: QGIS project files (.qgz/.qgs) hold no data — export layers first.",
    )
    if uploaded is not None:
        # Re-parse only when the file changes (name + size as cheap fingerprint).
        fingerprint = (uploaded.name, uploaded.size)
        if st.session_state.get("upload_fingerprint") != fingerprint:
            if mode() == "api":
                try:
                    review = prepare_upload_via_api(
                        uploaded.name,
                        uploaded.getvalue(),
                        st.session_state.session_id,
                    )
                    st.session_state.staged_upload = {**review, "filename": uploaded.name}
                    st.session_state.upload_fingerprint = fingerprint
                    st.session_state.upload = None
                except ApiError as exc:
                    st.session_state.staged_upload = None
                    st.error(f"{exc.code}: {exc}")
                except Exception as exc:
                    st.session_state.staged_upload = None
                    st.error(f"Could not prepare upload: {exc}")
            else:
                from geoagent.services.file_ingest import (
                    FileIngestError,
                    gdf_to_geojson_dict,
                    parse_upload,
                )

                try:
                    gdf, summary = parse_upload(uploaded.name, uploaded.getvalue())
                    st.session_state.upload = {
                        "filename": uploaded.name,
                        "size": uploaded.size,
                        "summary": summary,
                        "geojson": gdf_to_geojson_dict(gdf),
                        "records": gdf.drop(columns="geometry").to_dict(orient="records"),
                        "gdf": gdf,
                    }
                    st.session_state.upload_fingerprint = fingerprint
                    st.session_state.translate_cache = {}
                    st.session_state.pending_map = None
                    st.session_state.applied_map = None
                    st.session_state.show_layer_metadata = False
                    _bump_map()
                    st.success(
                        f"Loaded **{uploaded.name}**: "
                        f"{summary['feature_count']} features, "
                        f"{', '.join(f'{n} {t}' for n, t in summary['geometry_types'].items())}."
                    )
                except FileIngestError as exc:
                    st.session_state.upload = None
                    st.error(str(exc))
                except Exception as exc:
                    st.session_state.upload = None
                    st.error(f"Could not read '{uploaded.name}': {exc}")

    staged = st.session_state.staged_upload
    if staged:
        st.info(f"Review upload: {staged['filename']} ({staged['feature_count']} features)")
        if staged.get("warnings"):
            st.warning("\n".join(staged["warnings"]))
        ca, cb = st.columns(2)
        if ca.button("Confirm upload", key="confirm_api_upload"):
            try:
                committed = commit_upload_via_api(
                    staged["upload_id"],
                    st.session_state.session_id,
                )
                geojson_response = layer_geojson_via_api(
                    committed["layer_id"],
                    st.session_state.session_id,
                )
                st.session_state.upload = {
                    "filename": staged["filename"],
                    "layer_id": committed["layer_id"],
                    "summary": committed["summary"],
                    "geojson": geojson_response.get("geojson"),
                    "records": [],
                }
                st.session_state.staged_upload = None
                _bump_map()
                st.success("Upload committed.")
                st.rerun()
            except ApiError as exc:
                st.error(f"{exc.code}: {exc}")
        if cb.button("Cancel upload", key="cancel_api_upload"):
            try:
                cancel_upload_via_api(staged["upload_id"], st.session_state.session_id)
            except ApiError as exc:
                st.error(f"{exc.code}: {exc}")
            st.session_state.staged_upload = None
            st.session_state.upload_fingerprint = None

    upload = st.session_state.upload
    if upload:
        summary = upload["summary"]
        geom_bits = ", ".join(f"{n} {t}" for t, n in summary["geometry_types"].items())
        st.markdown(
            "<div class='layer-info'>"
            f"📁 <b>{upload.get('filename', 'Uploaded layer')}</b> — {summary['feature_count']} features "
            f"({geom_bits})"
            "</div>",
            unsafe_allow_html=True,
        )
        if st.button("✖ Remove uploaded layer"):
            if mode() == "api" and upload.get("layer_id"):
                try:
                    remove_layer_via_api(upload["layer_id"], st.session_state.session_id)
                except ApiError as exc:
                    st.error(f"{exc.code}: {exc}")
                    st.stop()
            st.session_state.upload = None
            st.session_state.pop("upload_fingerprint", None)
            st.session_state.pop("translate_cache", None)
            st.session_state.pending_map = None
            st.session_state.applied_map = None
            st.session_state.show_layer_metadata = False
            _bump_map()
            st.rerun()


# --- Helpers (kept local: UI-only glue, no business logic) ---
def _render_map(
    overlay_geojson: Optional[Dict[str, Any]] = None,
    highlight_geojson: Optional[Dict[str, Any]] = None,
    point_features: Optional[List[Dict[str, Any]]] = None,
    center: Optional[List[float]] = None,
    bounds: Optional[List[float]] = None,
    key: str = "main_map",
):
    """Render the top map: base overlay + highlighted matches + markers.

    Heavy layers are simplified for DISPLAY only (query data untouched).
    Never raises — a map failure shows an error, never kills tables/chat.
    """
    # An empty landing page should not pay for Folium + Leaflet.  They are
    # imported only once a user has data to display, keeping first paint fast.
    has_map_data = bool(
        overlay_geojson
        or highlight_geojson
        or point_features
        or center
        or bounds
    )
    if not has_map_data:
        st.info("Upload a layer or ask a place query to load the interactive map.")
        return None

    try:
        import folium
        from streamlit_folium import st_folium
    except ImportError as exc:
        st.error(
            "Interactive maps require `folium` and `streamlit-folium`. "
            f"Install the project requirements. ({exc})"
        )
        return None

    from geoagent.agents.visualizer import add_geojson_layer, build_base_map
    from geoagent.services.geojson_viz import simplify_geojson_for_map

    try:
        lat, lon = (center or [20.0, 78.0])[:2]
        m = build_base_map(lat, lon, zoom_start=10 if center else 3)
        overlay_geojson = simplify_geojson_for_map(overlay_geojson)
        highlight_geojson = simplify_geojson_for_map(highlight_geojson)
        if overlay_geojson:
            m = add_geojson_layer(m, overlay_geojson, layer_name="Uploaded data")
        if highlight_geojson and (highlight_geojson.get("features") or []):
            m = add_geojson_layer(
                m, highlight_geojson, layer_name="Matches",
                highlight_color=config.HIGHLIGHT_COLOR
            )
        for feat in point_features or []:
            flat, flon = feat.get("lat"), feat.get("lon")
            if flat is None or flon is None:
                continue
            props = {k: v for k, v in feat.items() if k not in ("lat", "lon")}
            popup = "<br>".join(f"<b>{k}:</b> {v}" for k, v in props.items()) or feat.get("name", "Feature")
            folium.Marker([flat, flon], popup=popup).add_to(m)
        layer_control = next(
            (child for child in m._children.values() if isinstance(child, folium.LayerControl)),
            None,
        )
        if layer_control is not None:
            m._children.pop(layer_control.get_name(), None)
            layer_control.add_to(m)
        if bounds:
            minx, miny, maxx, maxy = bounds
            m.fit_bounds([[miny, minx], [maxy, maxx]])
        return st_folium(m, height=520, key=key, use_container_width=True)
    except Exception as exc:
        st.error(
            "Map failed to render "
            f"({type(exc).__name__}: {exc}). "
            "Your data and tables below are unaffected — try removing the "
            "layer and re-uploading, or a smaller file."
        )
        return None


def _render_layer_stats(upload) -> None:
    """On-demand overview stats for the uploaded layer (Get Stats button).

    Reads only the already-loaded summary + records (no re-parse), and never
    raises — stats must not break the map.
    """
    import pandas as pd

    summary = upload["summary"]
    st.markdown("#### 📊 Overview")
    st.metric("Features", f"{summary['feature_count']:,}")
    geom_types = summary["geometry_types"] or {}
    if geom_types:
        try:
            st.bar_chart(
                pd.DataFrame({"count": geom_types}),
                use_container_width=True,
            )
        except Exception:
            geom_bits = ", ".join(f"{n} {t}" for t, n in geom_types.items())
            st.caption(f"Geometry: {geom_bits}")
    st.caption(f"CRS: {summary.get('crs', '?')}")
    try:
        minx, miny, maxx, maxy = (float(v) for v in summary.get("bounds") or [])
        st.caption(f"Lon {minx:.3f} – {maxx:.3f}")
        st.caption(f"Lat {miny:.3f} – {maxy:.3f}")
    except (TypeError, ValueError):
        pass
    try:
        df = pd.DataFrame(upload.get("records") or [])
        if df.empty:
            return
        st.markdown("**Attributes**")
        st.caption(f"{len(df.columns)} columns · {int(df.notna().sum().sum()):,} values")
        missing = df.isna().sum()
        if int(missing.sum()) > 0:
            worst = missing[missing > 0].sort_values(ascending=False).head(3)
            st.caption("⚠ missing: " + ", ".join(f"{c} ({int(v)})" for c, v in worst.items()))
        numeric = df.select_dtypes(include="number")
        if not numeric.empty:
            ranges = numeric.agg(["min", "max", "mean"]).T.round(2)
            ranges.columns = ["min", "max", "avg"]
            st.dataframe(ranges, use_container_width=True)
        shown = 0
        for col in [c for c in df.columns if c not in numeric.columns]:
            if shown >= 5 or not pd.api.types.is_string_dtype(df[col]):
                continue
            top = df[col].astype(str).value_counts().head(3)
            if not top.empty:
                st.caption(f"{col}: " + ", ".join(f"{k} ({v})" for k, v in top.items()))
                shown += 1
    except Exception:
        st.caption("Detailed stats unavailable.")


def _render_layer_metadata(upload) -> None:
    """Show the uploaded layer's metadata (Metadata button in the map header).

    Uses only data already held in session state — no re-parsing, no network —
    and never raises, so the panel can't break the map or the query flow.
    """
    import pandas as pd

    def _size_text(num_bytes) -> str:
        try:
            n = float(num_bytes)
        except (TypeError, ValueError):
            return "—"
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
            n /= 1024
        return "—"

    summary = upload["summary"]
    filename = str(summary.get("filename") or upload.get("filename") or "—")
    ext = Path(filename).suffix.lower().lstrip(".") or "—"

    st.markdown("#### 📋 Layer metadata")

    st.markdown("**File**")
    st.markdown(
        f"- **Name:** `{filename}`\n"
        f"- **Format:** {ext.upper()}\n"
        f"- **Size:** {_size_text(upload.get('size'))}"
    )

    st.markdown("**Dataset**")
    geom_types = summary.get("geometry_types") or {}
    geom_bits = ", ".join(f"{n} {t}" for t, n in geom_types.items()) or "—"
    try:
        count_text = f"{int(summary.get('feature_count', 0)):,}"
    except (TypeError, ValueError):
        count_text = str(summary.get("feature_count", "—"))
    st.markdown(
        f"- **Features:** {count_text}\n"
        f"- **Geometry types:** {geom_bits}\n"
        f"- **CRS:** {summary.get('crs') or '—'}"
    )

    st.markdown("**Extent**")
    try:
        minx, miny, maxx, maxy = (float(v) for v in (summary.get("bounds") or []))
        center = summary.get("center") or []
        center_txt = (
            f"{float(center[0]):.5f}, {float(center[1]):.5f}"
            if len(center) == 2 else "—"
        )
        st.markdown(
            f"- **Bounding box (W, S, E, N):** {minx:.5f}, {miny:.5f}, {maxx:.5f}, {maxy:.5f}\n"
            f"- **Center (lat, lon):** {center_txt}\n"
            f"- **Span:** {maxx - minx:.3f}° lon × {maxy - miny:.3f}° lat"
        )
    except (TypeError, ValueError):
        st.caption("Extent unavailable.")

    st.markdown("**Attribute schema**")
    columns = summary.get("columns") or []
    if not columns:
        st.caption("Geometry only — no attribute columns.")
    else:
        try:
            df = pd.DataFrame(upload.get("records") or [])
            rows = []
            for col in columns:
                series = df[col] if col in df.columns else None
                sample = ""
                if series is not None:
                    sample = ", ".join(
                        str(v) for v in series.dropna().astype(str).unique()[:3]
                    )
                rows.append({
                    "column": col,
                    "type": str(series.dtype) if series is not None else "—",
                    "non-null": int(series.notna().sum()) if series is not None else 0,
                    "unique": int(series.nunique(dropna=True)) if series is not None else 0,
                    "sample": sample,
                })
            st.dataframe(pd.DataFrame(rows), hide_index=True)
        except Exception:
            st.caption("Attribute schema unavailable — columns: " + ", ".join(map(str, columns)))

    gdf = upload.get("gdf")
    if gdf is not None:
        try:
            invalid = int((~gdf.geometry.is_valid).sum())
            empty = int(gdf.geometry.is_empty.sum())
            st.caption(f"Geometry check: {invalid} invalid · {empty} empty")
        except Exception:
            pass

    with st.expander("Raw metadata (JSON)", expanded=False):
        st.json(summary)


@shadow_compare
def _handle_query(user_input: str) -> None:
    """Run one query: uploaded-layer search first, else the LangGraph pipeline."""
    import asyncio

    from geoagent.services.history import record_query

    sid = st.session_state.session_id

    def _rec(**kw) -> None:
        """Persist this query + result (never raises)."""
        record_query(session_id=sid, raw_query=user_input, **kw)

    st.session_state.messages.append({"role": "user", "content": user_input})
    upload = st.session_state.upload

    if mode() == "api":
        try:
            if upload and upload.get("layer_id"):
                result = layer_query_via_api(
                    upload["layer_id"],
                    user_input,
                    sid,
                )
                source = "upload"
                st.session_state.applied_map = {
                    "matches_geojson": result.get("matches_geojson"),
                    "bounds": result.get("bounds") or upload["summary"].get("bounds"),
                }
                _bump_map()
            else:
                result = query_via_api(user_input, sid)
                source = "query"
            answer = result.get("answer") or result.get("summary") or "Analysis complete."
            table = result.get("records") or result.get("table") or []
            st.session_state.messages.append({
                "role": "assistant",
                "content": answer,
                "status": "error" if result.get("error_code") or result.get("errors") else "rendering",
            })
            st.session_state.last_result = {
                "source": source,
                "geojson": None,
                "matches_geojson": result.get("matches_geojson"),
                "records": table,
                "table": table,
                "summary": answer,
                "bounds": result.get("bounds") or [],
                "interpretation": result.get("interpretation"),
                "map_note": result.get("map_note"),
                "request_id": result.get("request_id"),
                "errors": result.get("errors") or [],
                "map_html": result.get("map_html"),
            }
            if result.get("request_id"):
                st.caption(f"Request ID: `{result['request_id']}`")
            return
        except ApiError as exc:
            st.session_state.messages.append({
                "role": "assistant",
                "content": f"{exc.code}: {exc}",
                "status": "error",
            })
            st.error(f"{exc.code}: {exc}")
            return
        except Exception as exc:
            st.session_state.messages.append({
                "role": "assistant",
                "content": f"API request failed: {exc}",
                "status": "error",
            })
            st.error(f"API request failed: {exc}")
            return

    # Slash commands intercept BEFORE any NL parsing: intent is unambiguous.
    from geoagent.services.commands import is_command, parse_command

    if is_command(user_input):
        from geoagent.services.command_exec import execute_command

        with st.status(label="Running command...", state="running") as status:
            result = asyncio.run(execute_command(parse_command(user_input), sid))
            status.update(label="Done", state="complete")
        st.session_state.messages.append({
            "role": "assistant",
            "content": result.summary or "Done.",
            "status": "rendering" if result.ok else "error",
        })
        st.session_state.last_result = {
            "source": "command",
            "geojson": None,
            "records": {},
            "summary": result.summary,
            "raw": result.raw or {},
            "cmd_table": result.table,
            "artifact": result.artifact,
        }
        _rec(
            source="command",
            intent=result.intent,
            feature_count=result.feature_count,
            summary=result.summary,
            provider_used=result.provider_used,
            errors=result.errors,
            eval=(result.raw or {}).get("eval_result"),
            result={"table": result.table, "summary": result.summary},
        )
        return

    # Path A: uploaded layer present -> instant offline queries first
    # (top/bottom/comparisons, no LLM round-trip), then NL-to-SQL analytics,
    # then NL-to-filter keyword search as final fallback.
    if upload:
        import json as _json

        import geopandas as gpd

        from geoagent.services.nl_filter import (
            apply_filter,
            llm_narrator,
            llm_translator,
            narrate_answer,
            translate_query,
        )
        from geoagent.services.nl_sql import llm_sql_translator, query_layer_sql

        def _cached(translator, kind):
            """Per-session translation cache: repeat questions skip the LLM."""
            def _wrap(q, schema):
                cache = st.session_state.setdefault("translate_cache", {})
                key = (kind, (q or "").strip().lower())
                if key not in cache:
                    res = translator(q, schema)
                    if res:
                        if len(cache) >= 200:
                            cache.clear()
                        cache[key] = res
                    return res
                return cache[key]
            return _wrap

        def _cap_highlight(gdf):
            """Cap map features for render speed; table keeps all rows."""
            if len(gdf) > 1000:
                return gdf.iloc[:1000].copy(), f"map shows first 1,000 of {len(gdf):,} matches"
            return gdf, ""

        def _safe_match_layer(gdf_slice, fallback_bounds):
            """Serialize matches for the map. Never raises.

            Returns (geojson|None, bounds, note) — a serialization failure
            degrades to 'no map layer' (tables/answers still delivered)
            instead of killing the whole query.
            """
            if gdf_slice is None or len(gdf_slice) == 0:
                return None, fallback_bounds, ""
            try:
                capped, note = _cap_highlight(gdf_slice)
                geojson = _json.loads(capped.to_json())
                bounds = fallback_bounds
                try:
                    minx, miny, maxx, maxy = gdf_slice.total_bounds
                    bounds = [float(minx), float(miny), float(maxx), float(maxy)]
                except Exception:
                    pass
                return geojson, bounds, note
            except Exception as exc:
                return None, fallback_bounds, f"map layer skipped ({type(exc).__name__})"

        with st.status(label="Querying uploaded layer...", state="running") as status:
            cached = upload.get("gdf")
            gdf = cached if cached is not None else gpd.GeoDataFrame.from_features(
                upload["geojson"]["features"]
            )
            from geoagent.services.instant_query import query_instant

            instant_out, instant_info, instant_plan = query_instant(user_input, gdf)
            if instant_out is not None and instant_info is not None:
                # Instant path: deterministic top/bottom/comparison, offline.
                # Template answer (no narrator LLM call) — nothing to draft.
                n = int(len(instant_out))
                map_records = instant_out.drop(columns="geometry").to_dict(orient="records")
                answer = narrate_answer(
                    user_input,
                    upload["filename"],
                    {**instant_info, "matched_count": n},
                    "instant",
                    sample_rows=map_records[:3],
                    narrator=None,
                )
                status.update(label="Done", state="complete")
                st.session_state.messages.append({"role": "assistant", "content": answer, "status": "rendering"})
                _inst_matches, _inst_bounds, _inst_note = _safe_match_layer(
                    instant_out if n > 0 else None,
                    instant_info.get("bounds") or upload["summary"]["bounds"])
                st.session_state.last_result = {
                    "source": "upload",
                    "geojson": upload["geojson"],  # base layer stays visible
                    "matches_geojson": _inst_matches,
                    "records": map_records,
                    "summary": answer,
                    "bounds": _inst_bounds,
                    "interpretation": instant_info.get("interpretation"),
                    "map_note": _inst_note,
                }
                # Auto-apply: show results on map immediately (GeoAI behaviour).
                st.session_state.applied_map = {
                    "matches_geojson": _inst_matches,
                    "bounds": _inst_bounds,
                }
                st.session_state.pending_map = None
                _bump_map()
                from geoagent.services.eval import evaluate_upload as _eval_upload

                _inst_ev, _ = _eval_upload(
                    user_input, instant_info.get("interpretation", ""),
                    n, instant_info.get("total_count", n), source="instant",
                )
                st.session_state.last_result["eval"] = _inst_ev.model_dump()
                _rec(
                    source="upload",
                    intent={"instant": instant_plan},
                    feature_count=n,
                    summary=answer,
                    provider_used="upload/instant",
                    eval=_inst_ev,
                )
                return
            df, sql, sql_source, sql_info = query_layer_sql(
                user_input, gdf, translator=_cached(llm_sql_translator, "sql")
            )
            if df is not None:
                # SQL path: table answers directly; map highlights rows when
                # the query returned _row_id, else keeps the full layer.
                n = int(len(df))
                display_df = df.drop(
                    columns=[c for c in ("_row_id", "_lon", "_lat") if c in df.columns]
                )
                display_records = display_df.to_dict(orient="records")
                row_ids = sql_info.get("row_ids")
                if row_ids:
                    highlight = gdf.iloc[row_ids]
                    # Table keeps every match; only the map layer is capped.
                    map_records = highlight.drop(columns="geometry").to_dict(orient="records")
                    matches_geojson, bounds, _sql_note = _safe_match_layer(
                        highlight,
                        sql_info.get("bounds") or upload["summary"]["bounds"])
                else:  # aggregate (AVG/COUNT/...) — answer is the table itself
                    matches_geojson = None
                    map_records = display_records
                    bounds = upload["summary"]["bounds"]
                    _sql_note = ""
                answer = narrate_answer(
                    user_input,
                    upload["filename"],
                    {**sql_info, "matched_count": n},
                    sql_source,
                    sample_rows=display_records[:3],
                    narrator=llm_narrator,
                )
                status.update(label="Done", state="complete")
                st.session_state.messages.append({"role": "assistant", "content": answer, "status": "rendering"})
                st.session_state.last_result = {
                    "source": "upload",
                    "geojson": upload["geojson"],
                    "matches_geojson": matches_geojson,
                    "records": map_records if row_ids else display_records,
                    "sql_records": display_records,
                    "sql": sql,
                    "summary": answer,
                    "bounds": bounds,
                    "interpretation": sql_info.get("interpretation"),
                    "map_note": _sql_note,
                }
                # Auto-apply: show results on map immediately (GeoAI behaviour).
                st.session_state.applied_map = {
                    "matches_geojson": matches_geojson,
                    "bounds": bounds,
                }
                st.session_state.pending_map = None
                _bump_map()
                from geoagent.services.eval import evaluate_upload as _eval_sql

                _sql_ev, _ = _eval_sql(
                    user_input, sql_info.get("interpretation", ""),
                    n, sql_info.get("total_count", n), source=sql_source,
                )
                st.session_state.last_result["eval"] = _sql_ev.model_dump()
                _rec(
                    source="upload",
                    intent={"sql": sql, "sql_source": sql_source},
                    feature_count=n,
                    summary=answer,
                    provider_used=f"upload/sql-{sql_source}",
                    eval=_sql_ev,
                )
                return
            # SQL unavailable/rejected -> fall through to NL-to-filter.
            ir, source = translate_query(
                user_input, gdf, translator=_cached(llm_translator, "filter")
            )
            filtered, info = apply_filter(gdf, ir)
            n = info["matched_count"]
            # LLM-drafted answer when possible, templated fallback otherwise.
            answer = narrate_answer(
                user_input,
                upload["filename"],
                info,
                source,
                sample_rows=filtered.drop(columns="geometry").to_dict(orient="records")[:3],
                narrator=llm_narrator,
            )
            status.update(label="Done", state="complete")
        st.session_state.messages.append({"role": "assistant", "content": answer, "status": "rendering"})
        _flt_matches, _flt_bounds, _flt_note = _safe_match_layer(
            filtered if n > 0 else None,
            info.get("bounds") or upload["summary"]["bounds"])
        st.session_state.last_result = {
            "source": "upload",
            "geojson": upload["geojson"],  # base layer stays visible
            "matches_geojson": _flt_matches,
            "records": filtered.drop(columns="geometry").to_dict(orient="records"),
            "summary": answer,
            "bounds": _flt_bounds,
            "interpretation": info.get("interpretation"),
            "map_note": _flt_note,
        }
        # Auto-apply: show results on map immediately (GeoAI behaviour).
        st.session_state.applied_map = {
            "matches_geojson": _flt_matches,
            "bounds": _flt_bounds,
        }
        st.session_state.pending_map = None
        _bump_map()
        from geoagent.services.eval import evaluate_upload as _eval_filter

        _flt_ev, _ = _eval_filter(
            user_input, info.get("interpretation", ""),
            n, info.get("total_count", n), source=source,
        )
        st.session_state.last_result["eval"] = _flt_ev.model_dump()
        _rec(
            source="upload",
            intent={"filter": ir.model_dump(), "filter_source": source},
            feature_count=n,
            summary=answer,
            provider_used=f"upload/{source}",
            eval=_flt_ev,
        )
        return

    # Path B: no upload -> LangGraph pipeline (Overpass + LLM).
    from geoagent.graph import create_graph

    with st.status(label="Interpreting query...", state="running") as status:
        st.session_state.messages.append({
            "role": "assistant",
            "content": "Interpreting your query...",
            "status": "interpreting",
        })
        try:
            graph = create_graph()
            compiled = graph.compile()
            result = asyncio.run(compiled.ainvoke({
                "raw_query": user_input,
                "structured_intent": None,
                "geodata": None,
                "analysis_result": None,
                "map_html": None,
                "summary": None,
                "errors": [],
                "provider_used": "gemini",
                "clarification_needed": False,
            }))
            if result.get("clarification_needed"):
                status.update(label="Clarification needed", state="error")
                errs = result.get("errors") or ["Which location should I search near?"]
                st.session_state.messages[-1]["content"] = errs[0]
                st.session_state.messages[-1]["status"] = "error"
                # Keep the raw result (incl. eval_result) so the eval
                # expander still shows how the query was understood.
                st.session_state.last_result = {
                    "source": "query",
                    "geojson": None,
                    "records": {},
                    "summary": errs[0],
                    "raw": result,
                }
                _rec(
                    source="overpass",
                    intent=result.get("structured_intent"),
                    provider_used=result.get("provider_used", ""),
                    errors=errs,
                    eval=result.get("eval_result"),
                )
            else:
                status.update(label="Done", state="complete")
                st.session_state.messages[-1]["content"] = (
                    result.get("summary") or "Analysis complete. See the map and table below."
                )
                st.session_state.messages[-1]["status"] = "rendering"
                analysis = result.get("analysis_result", {}) or {}
                st.session_state.last_result = {
                    "source": "query",
                    "geojson": None,
                    "records": analysis.get("features_by_type", {}),
                    "summary": result.get("summary"),
                    "raw": result,
                }
                _rec(
                    source="overpass",
                    intent=result.get("structured_intent"),
                    feature_count=analysis.get("feature_count", 0),
                    summary=result.get("summary"),
                    provider_used=result.get("provider_used", ""),
                    errors=result.get("errors", []),
                    eval=result.get("eval_result"),
                )
        except Exception as exc:
            status.update(label="Error occurred", state="error")
            st.session_state.messages[-1]["content"] = f"An error occurred: {exc}"
            st.session_state.messages[-1]["status"] = "error"
            st.session_state.last_result = None
            _rec(source="overpass", errors=[str(exc)])


# --- 2. MAP ON TOP (overview side panel appears only with an upload) ---
_last = st.session_state.last_result
_upload = st.session_state.upload
_overlay = None
_points = None
_highlight = None
_center = None
_bounds = None
if _last and _last.get("source") == "command" and (_last.get("raw") or {}).get("setop_geojson"):
    _overlay = _last["raw"]["setop_geojson"]
elif _last and _last.get("source") == "upload":
    _applied = st.session_state.get("applied_map") or {}
    _highlight = _applied.get("matches_geojson")
    _bounds = _applied.get("bounds")
    if _highlight and (_highlight.get("features") or []):
        # Results applied: show ONLY the highlight layer fitted to matches.
        # Skip the full base overlay — it can be huge (e.g. all states).
        _overlay = None
        if not _bounds and _upload:
            _bounds = _upload["summary"]["bounds"]
    else:
        # No matches applied yet: show the full uploaded layer.
        _overlay = _last.get("geojson") or (_upload["geojson"] if _upload else None)
        if _upload:
            _bounds = _upload["summary"]["bounds"]
elif _upload:
    _overlay = _upload["geojson"]
    _center = _upload["summary"]["center"]
    _bounds = _upload["summary"]["bounds"]
elif _last and _last.get("source") in ("query", "command"):
    raw = _last.get("raw") or {}
    feats = (raw.get("geodata") or {}).get("features", []) or []
    _points = feats
    loc = (raw.get("geodata") or {}).get("location") or {}
    if not isinstance(loc, dict):
        loc = {}
    if loc.get("lat") is not None:
        _center = [loc["lat"], loc.get("lon", 0)]
    # Region queries (districts of a state): fit the geocoded bounding box
    # so the whole area frames instead of a fixed zoom on its center.
    # Nominatim order: [south, north, west, east].
    try:
        south, north, west, east = (float(v) for v in (loc.get("boundingbox") or []))
        if south < north and west < east:
            _bounds = [west, south, east, north]
    except (TypeError, ValueError):
        pass

_render_map_kwargs = dict(
    overlay_geojson=_overlay,
    highlight_geojson=_highlight,
    point_features=_points,
    center=_center,
    bounds=_bounds,
    key=f"main_map_{st.session_state.get('map_version', 0)}",
)

# --- 2. MAP ON TOP (full width) ---
if _upload:
    _head_map, _stats_btn, _meta_btn = st.columns([5, 1, 1])
    with _head_map:
        st.markdown("### Map")
    with _stats_btn:
        _stats_open = st.session_state.get("show_layer_stats", False)
        if st.button("📊 Get Stats" if not _stats_open else "◀ Hide Stats", key="toggle_stats"):
            st.session_state.show_layer_stats = not _stats_open
            st.rerun()
    with _meta_btn:
        _meta_open = st.session_state.get("show_layer_metadata", False)
        if st.button(
            "Metadata" if not _meta_open else "◀ Hide Metadata",
            icon=":material/description:",
            key="toggle_metadata",
        ):
            st.session_state.show_layer_metadata = not _meta_open
            st.rerun()
else:
    st.markdown("### Map")
_api_map_html = _last.get("map_html") if _last else None
if _api_map_html:
    st.iframe(_api_map_html, height=520)
else:
    _render_map(**_render_map_kwargs)
if _upload and st.session_state.get("show_layer_stats", False):
    with st.expander("📊 Layer stats (overview)", expanded=True):
        _render_layer_stats(_upload)
if _upload and st.session_state.get("show_layer_metadata", False):
    with st.expander("📋 Layer metadata", expanded=True):
        _render_layer_metadata(_upload)


# --- 3. CHAT BAR JUST BELOW THE MAP ---
with st.form(key="chat_bar", clear_on_submit=True):
    col_q, col_send = st.columns([6, 1])
    with col_q:
        typed = st.text_input(
            "Ask about this map",
            placeholder="e.g. show hospitals · beds more than 100 · find parks near Boston",
            label_visibility="collapsed",
        )
    with col_send:
        sent = st.form_submit_button("Send", use_container_width=True)
if sent and typed and typed.strip():
    _handle_query(typed.strip())
    st.rerun()

# --- Action buttons (upload flow) ---
if _upload:
    import json as _json_dl2

    _last_matches = (_last.get("matches_geojson")
                     if _last and _last.get("source") == "upload" else None)
    ar1, ar2 = st.columns(2)
    with ar1:
        st.download_button(
            "⬇ Download Result",
            _json_dl2.dumps(_last_matches) if _last_matches else "",
            file_name="geoagent_result.geojson",
            mime="application/geo+json",
            disabled=not _last_matches,
            key="dl_action_result",
        )
    with ar2:
        if st.button("🔄 Reset", key="reset_map"):
            st.session_state.applied_map = None
            st.session_state.pending_map = None
            st.session_state.last_result = None
            _bump_map()
            st.rerun()

col_clear, _ = st.columns([1, 6])
with col_clear:
    if st.button("🗑️ Clear chat"):
        st.session_state.messages = []
        st.session_state.last_result = None
        st.rerun()


# --- Result Preview (always visible, like the map): current matches after
# a query, else the full uploaded layer, else place-query features. Tables
# in expanders below hold the complete data + downloads.
_preview_recs: list = []
_preview_note = ""
if _last and _last.get("source") == "upload" and (_last.get("records") or []):
    _preview_recs = _last.get("records") or []
    if _upload:
        _preview_note = (f"{len(_preview_recs)} matching of "
                         f"{_upload['summary']['feature_count']:,} rows")
elif _upload:
    _preview_recs = _upload["records"]
    _preview_note = f"{len(_preview_recs):,} rows in uploaded layer — ask something above"
elif _last and _last.get("source") in ("query", "command"):
    if _last.get("source") == "command" and _last.get("cmd_table"):
        _preview_recs = _last["cmd_table"]
    else:
        _preview_recs = ((_last.get("raw") or {}).get("geodata") or {}).get("features", []) or []
    if _preview_recs:
        _preview_note = f"{len(_preview_recs)} result rows"
if _preview_recs:
    st.markdown("### 📄 Result Preview")
    import pandas as pd

    st.dataframe(pd.DataFrame(_preview_recs[:15]), use_container_width=True)
    extra = "" if len(_preview_recs) <= 15 else f" (showing first 15)"
    st.caption(f"{_preview_note}{extra}")


# --- 4. Chat history + tables below ---
if not st.session_state.messages:
    st.markdown("#### Try these examples")
    examples = [
        ("🏫 Find schools near Boston", "find schools near Boston"),
        ("🏥 Show hospitals", "show hospitals"),
        ("🌳 Find parks near San Francisco", "find parks near San Francisco"),
        ("🛣️ Show highways", "show highways"),
    ]
    cols = st.columns(2)
    for i, (label, query) in enumerate(examples):
        with cols[i % 2]:
            if st.button(label, key=f"example_{i}"):
                _handle_query(query)
                st.rerun()

    with st.expander("⌨ Slash commands", expanded=False):
        st.caption("Structured shortcuts — no NL parsing, unambiguous intent.")
        cmd_examples = [
            ("/show", "/show hospitals in Nagpur"),
            ("/buffer", "/buffer 5km around Mumbai Railway Station"),
            ("/nearest", "/nearest hospitals to 19.07,72.87 count=3"),
            ("/stats", "/stats districts in Maharashtra"),
            ("/within", "/within Andheri inside Mumbai"),
            ("/route", "/route from Pune Station to Airport"),
            ("/filter-top", "/filter-top 3 cities by pop_est desc"),
            ("/filter", "/filter cities where pop_est > 1000000"),
            ("/compare", "/compare Pune vs Nagpur on pop_est"),
            ("/intersect", "/intersect districts with cities"),
            ("/union", "/union districts and districts"),
            ("/difference", "/difference districts minus cities"),
            ("/schema", "/schema cities"),
            ("/export", "/export geojson"),
            ("/pdf", "/generate-pdf"),
            ("/undo", "/undo"),
            ("/history", "/history"),
            ("/clarify", "/clarify"),
            ("/help", "/help"),
        ]
        cmd_cols = st.columns(3)
        for i, (label, query) in enumerate(cmd_examples):
            with cmd_cols[i % 3]:
                if st.button(label, key=f"cmd_example_{i}"):
                    _handle_query(query)
                    st.rerun()

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if "status" in msg:
            st.markdown(
                f"<span class='status-badge status-{msg['status']}'>"
                f"{msg['status'].replace('_', ' ').title()}</span>",
                unsafe_allow_html=True,
            )

# Generic attribute table: shows the CURRENT matches after a question,
# else the full uploaded layer. Works for any columns.
if _upload:
    _last_sql = (_last.get("sql") if _last and _last.get("source") == "upload" else None)
    if _last_sql:
        with st.expander("🧮 Translated SQL", expanded=False):
            st.code(_last_sql, language="sql")
            st.caption("Generated from your question — read-only SELECT, 100-row cap.")
    with st.expander("📊 Matching features (attribute table)", expanded=False):
        import json as _json_dl

        import pandas as pd

        recs = (_last.get("records") if _last and _last.get("source") == "upload"
                else _upload["records"])
        st.dataframe(pd.DataFrame(recs), use_container_width=True)
        st.caption(f"{len(recs)} of {_upload['summary']['feature_count']} rows · "
                   f"columns: {', '.join(_upload['summary']['columns'])}")
        if _last and _last.get("map_note"):
            st.caption(f"🗺️ {_last['map_note']} (table above is complete)")
        _matches = (_last.get("matches_geojson")
                    if _last and _last.get("source") == "upload" else None)
        if _matches and (_matches.get("features") or []):
            st.download_button(
                "⬇ Download matches (GeoJSON)",
                _json_dl.dumps(_matches),
                file_name="geoagent_matches.geojson",
                mime="application/geo+json",
                key="dl_matches",
            )

with st.expander("🎯 Query understanding (LLM eval)", expanded=False):
    last = st.session_state.last_result
    ev = None
    if last and last.get("source") in ("query", "command"):
        ev = (last.get("raw") or {}).get("eval_result")
    elif last and last.get("source") == "upload":
        ev = last.get("eval")
    if not ev:
        st.markdown("No eval yet — ask something above. Scores how well the LLM understood your query.")
    else:
        score = float(ev.get("relevance_score", 0.0) or 0.0)
        dot = "🟢" if score >= 0.7 else ("🟡" if score >= 0.4 else "🔴")
        if "location_score" in ev:
            details = (f"(location {float(ev.get('location_score', 0) or 0):.2f} · "
                       f"feature {float(ev.get('feature_score', 0) or 0):.2f} · "
                       f"radius {float(ev.get('radius_score', 0) or 0):.2f})")
        elif ev.get("coverage") is not None:
            try:
                details = f"(coverage {float(ev['coverage']):.0%} of layer)"
            except (TypeError, ValueError):
                details = ""
        else:
            details = ""
        st.markdown(
            f"{dot} **Relevance {score:.2f}** {details} — "
            f"{'passed' if ev.get('passed') else 'needs review'} "
            f"via `{ev.get('source', '?')}/{ev.get('judge_provider', '?')}`"
        )
        if ev.get("issues"):
            st.markdown("Issues: " + "; ".join(ev["issues"]))

with st.expander("🕘 Stored query history (this session)", expanded=False):
    from geoagent.services.history import eval_stats, recent_queries

    rows = recent_queries(st.session_state.session_id, limit=20)
    if not rows:
        st.markdown("No stored queries yet — ask something above.")
    else:
        import pandas as pd

        stats = eval_stats(st.session_state.session_id)
        if stats.get("count"):
            st.caption(
                f"Eval over {stats['count']} scored queries: "
                f"avg relevance {stats['avg_relevance']} · pass rate {stats['pass_rate']}"
            )
        st.dataframe(
            pd.DataFrame([
                {
                    "time": (r.get("created_at") or "")[:19].replace("T", " "),
                    "query": r.get("raw_query"),
                    "source": r.get("source"),
                    "features": r.get("feature_count"),
                    "provider": r.get("provider_used"),
                    "eval": (
                        f"{float(r['eval_score']):.2f}"
                        if r.get("eval_score") is not None else "—"
                    ),
                    "errors": "; ".join(r.get("errors_json") or []) or "—",
                }
                for r in rows
            ]),
            use_container_width=True,
        )
        st.caption("Stored in local SQLite (`data/geoagent.db`) — every query with its result + eval.")


# --- PDF Export (P1 placeholder) ---
st.markdown("---")
_last_artifact = (st.session_state.last_result or {}).get("artifact")
if _last_artifact:
    from pathlib import Path as _Path

    _artifact_path = _Path(_last_artifact.get("path", ""))
    if _artifact_path.is_file():
        st.download_button(
            f"⬇ {_last_artifact.get('filename', 'download')}",
            _artifact_path.read_bytes(),
            file_name=_last_artifact.get("filename", "download"),
            mime=_last_artifact.get("mime", "application/octet-stream"),
            key="dl_command_artifact",
        )
    else:
        st.caption("Artifact expired — re-run the command to regenerate it.")
if st.session_state.messages:
    if st.button("📄 Export PDF Report", help="Generate PDF report of results"):
        _handle_query("/generate-pdf")
        st.rerun()

st.markdown("---")
st.markdown(
    "💡 **Tip**: upload a GeoJSON / KML / zipped Shapefile with any geometry "
    "(points, lines, polygons) and ask about it — e.g. *'show hospitals'*, "
    "*'average beds by category'*, *'how many schools?'* — or ask a place query like *'find parks near Boston'*."
)
