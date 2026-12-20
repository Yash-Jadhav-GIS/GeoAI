"""GeoAgent - Slash command executor (FastAPI + Streamlit entry point).

Parsed `Command`s run here. Three execution lanes (per spec):
- Session-only (/help, /history, /undo, /clarify, /schema, /generate-pdf,
  /export): no agent graph — history/session state only.
- Live-geo (/show, /buffer, /nearest, /within, /route, /stats): existing
  services (geocode, Overpass, analyst, visualizer) composed directly —
  the NL Interpreter is skipped since intent is already unambiguous.
- PostGIS (/filter-top, /filter, /compare, /schema, /intersect, /union,
  /difference): canonical-field resolution against gis.column_registry,
  then parameterized SQL with quoted identifiers. Unknown attributes route
  to the unresolved-clarification flow, never silent failure.

Every handler returns CommandResult and NEVER raises: failures become a
friendly errors list (unknown commands list all valid commands).
"""

from __future__ import annotations

import csv
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from geoagent.core import config
from geoagent.services import history
from geoagent.services.commands import (
    Command,
    help_text,
    parse_point,
    to_km,
)

TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
EXPORT_DIR = config.DATA_DIR / "exports"
VALID_EXPORTS = ("geojson", "csv", "shp")
MAX_RADIUS_KM = 50.0


@dataclass
class CommandResult:
    """Outcome of one slash command (maps 1:1 onto QueryResponse + UI)."""

    summary: str = ""
    table: List[Dict[str, Any]] = field(default_factory=list)
    map_html: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    provider_used: str = "command"
    intent: Optional[Dict[str, Any]] = None
    feature_count: int = 0
    # Shaped like LangGraph output so Streamlit reuses its map/table/eval UI.
    raw: Dict[str, Any] = field(default_factory=dict)
    # File payload for /export + /generate-pdf: {filename, mime, path}.
    artifact: Optional[Dict[str, str]] = None

    @property
    def ok(self) -> bool:
        return not self.errors


def _err(summary: str, errors: List[str], **kw: Any) -> CommandResult:
    return CommandResult(summary=summary, errors=errors, **kw)


def _unknown(cmd: Command) -> CommandResult:
    token = cmd.args.get("token", "")
    reason = cmd.args.get("reason", "")
    return _err(
        f"Unknown command `{token}` ({reason}).\n\n{help_text()}",
        [f"Unknown command {token or '(empty)'}. See /help."],
    )


# --------------------------------------------------------------------------
# Session-only lane (history reads; never touches the agent graph)
# --------------------------------------------------------------------------

def _cmd_help(cmd: Command, session_id: str) -> CommandResult:
    return CommandResult(summary=help_text(), intent={"command": "help"})


def _cmd_history(cmd: Command, session_id: str) -> CommandResult:
    rows = history.recent_queries(session_id, limit=20)
    if not rows:
        return CommandResult(summary="No queries in this session yet.",
                             intent={"command": "history"})
    lines = []
    for r in rows:
        ts = (r.get("created_at") or "")[:19].replace("T", " ")
        lines.append(f"- {ts} — {r.get('raw_query')} "
                     f"({r.get('source')}, {r.get('feature_count', 0)} features)")
    table = [{"time": (r.get("created_at") or "")[:19].replace("T", " "),
              "query": r.get("raw_query"), "features": r.get("feature_count")}
             for r in rows]
    return CommandResult(summary="**Session history** (newest first):\n" + "\n".join(lines),
                         table=table, feature_count=len(rows),
                         intent={"command": "history"})


def _last_payload(session_id: str, skip: int = 0) -> Optional[Dict[str, Any]]:
    """Most recent history row carrying a stored result payload."""
    for row in history.recent_queries(session_id, limit=20)[skip:]:
        payload = row.get("result_json")
        if isinstance(payload, dict) and (payload.get("table") or payload.get("summary")):
            return row
    return None


def _cmd_undo(cmd: Command, session_id: str) -> CommandResult:
    row = _last_payload(session_id)
    if row is None:
        return _err("Nothing to undo — no previous result in this session.",
                    ["Nothing to undo."])
    payload = row.get("result_json") or {}
    return CommandResult(
        summary=f"↩ Reverted to: **{row.get('raw_query')}**\n\n{payload.get('summary') or row.get('summary') or ''}",
        table=list(payload.get("table") or []),
        feature_count=int(row.get("feature_count") or 0),
        provider_used=row.get("provider_used") or "command",
        intent={"command": "undo", "of": row.get("raw_query")},
    )


def _cmd_clarify(cmd: Command, session_id: str) -> CommandResult:
    rows = history.recent_queries(session_id, limit=5)
    target = next((r for r in rows if r.get("intent_json")), None)
    if target is None:
        return CommandResult(
            summary="Nothing to clarify yet — ask a question first.",
            intent={"command": "clarify"})
    from geoagent.services.eval import guardrail_check

    intent = target.get("intent_json") or {}
    # Registry-style intents (filter/sql/instant) have no location contract.
    if not isinstance(intent, dict) or "location" not in intent:
        return CommandResult(
            summary=f"Last query was `{target.get('raw_query')}` — it needs no "
                    "location. Reply with a refinement (e.g. a bigger number, "
                    "another attribute) and I'll re-run it.",
            intent={"command": "clarify", "of": target.get("raw_query")})
    check = guardrail_check(target.get("raw_query", ""), intent)
    if check.passed:
        return CommandResult(
            summary=f"Last query (`{target.get('raw_query')}`) looks complete: "
                    f"{target.get('summary') or 'answered'}. "
                    "Reply with what to change and I'll adjust it.",
            intent={"command": "clarify", "of": target.get("raw_query")})
    return CommandResult(
        summary=check.question or "Please refine your query.",
        errors=list(check.failures),
        intent={"command": "clarify", "of": target.get("raw_query")})


# --------------------------------------------------------------------------
# PostGIS lane (canonical registry + parameterized SQL)
# --------------------------------------------------------------------------

def _pg_connect():
    """psycopg connection from DATABASE_URL, or a friendly failure."""
    url = _database_url()
    if not url:
        raise _FriendlyError(
            "PostGIS is not configured here (DATABASE_URL is missing). "
            "Table commands (/filter-top, /filter, /compare, /schema, "
            "/intersect, /union, /difference) need it — set DATABASE_URL "
            "and retry. See docs/infra_README.md.")
    import psycopg

    return psycopg.connect(url, autocommit=True)


class _FriendlyError(Exception):
    """Expected failure with a user-facing message (becomes errors, not 500)."""


def _database_url() -> Optional[str]:
    import os

    if os.getenv("DATABASE_URL"):
        return os.getenv("DATABASE_URL")
    try:
        dotenv_path = config.DOTENV_PATH
        if dotenv_path.is_file():
            for line in dotenv_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("DATABASE_URL="):
                    return line.split("=", 1)[1].strip().strip("\"'")
    except Exception:
        pass
    return None


def _check_table(table: str) -> str:
    if not table or not TABLE_RE.match(table):
        raise _FriendlyError(
            f"Invalid table name {table!r}: letters, digits, underscores only.")
    return table


def _resolve_column(table: str, attribute: str) -> tuple[str, Optional[str], str]:
    """(raw_column, canonical|None, method) for a table + attribute word.

    Accepts canonical names ("population") or raw names ("pop_est",
    any case). Unknown attributes raise _FriendlyError routed to the
    unresolved-clarification flow (never silent).
    """
    want = (attribute or "").strip()
    if not want:
        raise _FriendlyError("No attribute given — e.g. /schema <table> lists them.")
    lowered = want.lower()
    with _pg_connect() as conn:
        rows = conn.execute(
            "SELECT raw_column, canonical_field, resolution_method "
            "FROM gis.column_registry WHERE table_name = %s",
            (table,),
        ).fetchall()
    if not rows:
        raise _FriendlyError(
            f"No column registry for table '{table}'. Run "
            f"`python scripts/classify_columns.py {table}` first, or check "
            f"/schema {table}.")
    for raw_column, canonical, method in rows:
        if (raw_column or "").lower() == lowered:
            return raw_column, canonical, method or "unresolved"
    for raw_column, canonical, method in rows:
        if (canonical or "").lower() == lowered:
            return raw_column, canonical, method or "rule"
    known = ", ".join(
        f"{r}→{c}" if c else r for r, c, _m in rows)
    raise _FriendlyError(
        f"Unknown attribute '{attribute}' for table '{table}' "
        f"(unresolved — not guessed). Known columns: {known}. "
        f"See /schema {table}.")


def _cmd_schema(cmd: Command, session_id: str) -> CommandResult:
    table = _check_table(cmd.args.get("table", ""))
    with _pg_connect() as conn:
        rows = conn.execute(
            "SELECT raw_column, canonical_field, unit, confidence, resolution_method "
            "FROM gis.column_registry WHERE table_name = %s ORDER BY raw_column",
            (table,),
        ).fetchall()
    if not rows:
        return _err(f"No registry rows for '{table}' — classify it first.",
                    [f"No registry for {table}."])
    lines = [f"**Schema: {table}** (raw → canonical)"]
    table_out = []
    for raw_column, canonical, unit, confidence, method in rows:
        shown = canonical or "UNRESOLVED"
        lines.append(f"- `{raw_column}` → **{shown}** ({method}"
                     + (f", unit {unit}" if unit else "") + ")")
        table_out.append({"column": raw_column, "canonical": shown,
                          "unit": unit, "method": method})
    return CommandResult(summary="\n".join(lines), table=table_out,
                         feature_count=len(rows),
                         intent={"command": "schema", "table": table})


def _select_rows(table: str, where: str = "", params: tuple = (),
                 order: str = "", limit: int = 100) -> List[Dict[str, Any]]:
    """SELECT * minus geometry (kept JSON-safe). Caller builds safe clauses."""
    from psycopg import sql

    with _pg_connect() as conn:
        cols = [r[0] for r in conn.execute(
            sql.SQL("SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'gis' AND table_name = {} "
                    "ORDER BY ordinal_position").format(sql.Literal(table))
        ).fetchall()]
    if not cols:
        raise _FriendlyError(f"Table 'gis.{table}' not found.")
    data_cols = [c for c in cols if c != "geom"]
    from psycopg import sql as _sql

    query = _sql.SQL("SELECT {} FROM gis.{}").format(
        _sql.SQL(", ").join(_sql.Identifier(c) for c in data_cols),
        _sql.Identifier(table))
    if where:
        query += _sql.SQL(" WHERE ") + _sql.SQL(where)
    if order:
        query += _sql.SQL(" ") + _sql.SQL(order)
    query += _sql.SQL(" LIMIT ") + _sql.SQL(str(max(1, min(int(limit), 100))))
    with _pg_connect() as conn:
        cur = conn.execute(query, params)
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def _cmd_filter_top(cmd: Command, session_id: str) -> CommandResult:
    table = _check_table(cmd.args.get("table", ""))
    raw_column, canonical, _method = _resolve_column(table, cmd.args.get("attribute", ""))
    direction = "ASC" if cmd.args.get("order") == "asc" else "DESC"
    order = f"ORDER BY {_qi(raw_column)} {direction}"
    rows = _select_rows(table, order=order, limit=cmd.args.get("n", 5))
    label = canonical or raw_column
    return CommandResult(
        summary=f"Top {len(rows)} **{table}** by **{label}** ({direction.lower()}):",
        table=rows, feature_count=len(rows),
        intent={"command": "filter-top", **{k: str(v) for k, v in cmd.args.items()}})


_OP_SQL = {">": ">", "<": "<", ">=": ">=", "<=": "<=",
           "=": "=", "==": "=", "!=": "<>", "<>": "<>"}


def _cmd_filter(cmd: Command, session_id: str) -> CommandResult:
    table = _check_table(cmd.args.get("table", ""))
    raw_column, canonical, _method = _resolve_column(table, cmd.args.get("attribute", ""))
    op = _OP_SQL.get(cmd.args.get("operator", ""))
    if not op:
        raise _FriendlyError(f"Bad operator {cmd.args.get('operator')!r}.")
    raw_value = cmd.args.get("value", "")
    try:
        value: Any = float(raw_value)
        value = int(value) if float(value).is_integer() else value
    except (TypeError, ValueError):
        value = raw_value
    where = f"{_qi(raw_column)} {op} %s"
    rows = _select_rows(table, where=where, params=(value,), limit=100)
    label = canonical or raw_column
    return CommandResult(
        summary=f"**{len(rows)}** rows in **{table}** where **{label}** {op} `{raw_value}`:",
        table=rows, feature_count=len(rows),
        intent={"command": "filter", **{k: str(v) for k, v in cmd.args.items()}})


def _find_row(table: str, text_cols: List[str], name: str) -> Optional[Dict[str, Any]]:
    from psycopg import sql as _sql

    for col in text_cols:
        try:
            with _pg_connect() as conn:
                # CAST keeps numeric/date columns searchable too.
                cur = conn.execute(
                    _sql.SQL("SELECT * FROM gis.{} WHERE CAST({} AS TEXT) ILIKE %s LIMIT 1").format(
                        _sql.Identifier(table), _sql.Identifier(col)),
                    (f"%{name}%",))
                if cur.description is None:
                    continue
                names = [d[0] for d in cur.description]
                row = cur.fetchone()
                if row:
                    return {k: v for k, v in zip(names, row) if k != "geom"}
        except Exception:
            continue
    return None


def _cmd_compare(cmd: Command, session_id: str) -> CommandResult:
    attribute = cmd.args.get("attribute", "")
    name_a, name_b = cmd.args.get("name_a", ""), cmd.args.get("name_b", "")
    with _pg_connect() as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT DISTINCT table_name FROM gis.column_registry").fetchall()]
    if not tables:
        raise _FriendlyError("Column registry is empty — ingest + classify a table first.")
    found = []
    for table in tables:
        with _pg_connect() as conn:
            reg = conn.execute(
                "SELECT raw_column, canonical_field FROM gis.column_registry "
                "WHERE table_name = %s", (table,)).fetchall()
        text_cols = [r for r, _c in reg]
        for name in (name_a, name_b):
            if any(n == name for n, _t, _c, _cn, _r in found):
                continue
            row = _find_row(table, text_cols, name)
            if row is not None:
                raw_column, canonical, _m = _resolve_column(table, attribute)
                found.append((name, table, raw_column, canonical, row))
    if len(found) < 2:
        raise _FriendlyError(
            f"Could not find both '{name_a}' and '{name_b}' in any registered "
            f"table (tried: {', '.join(tables)}).")
    table_out, lines = [], []
    for name, table, raw_column, canonical, row in found:
        value = row.get(raw_column)
        table_out.append({"side": name, "table": table,
                          "attribute": canonical or raw_column, "value": value})
        lines.append(f"- **{name}** ({table}): `{value}`")
    try:
        delta = float(table_out[0]["value"]) - float(table_out[1]["value"])
        lines.append(f"Δ ({name_a} − {name_b}): **{delta:g}**")
    except (TypeError, ValueError):
        pass
    label = found[0][3] or found[0][2]
    return CommandResult(
        summary=f"**{name_a} vs {name_b}** on **{label}**:\n" + "\n".join(lines),
        table=table_out, feature_count=2,
        intent={"command": "compare", **{k: str(v) for k, v in cmd.args.items()}})


def _check_gis_tables(*tables: str) -> None:
    for table in tables:
        _check_table(table)
    from psycopg import sql as _sql

    with _pg_connect() as conn:
        for table in tables:
            exists = conn.execute(
                _sql.SQL("SELECT to_regclass({})").format(
                    _sql.Literal(f"gis.{table}"))).fetchone()[0]
            if not exists:
                raise _FriendlyError(
                    f"Table 'gis.{table}' not found. Ingest it first "
                    f"(`python scripts/ingest.py <file> {table}`).")


def _cmd_setop(cmd: Command, session_id: str, op: str) -> CommandResult:
    from psycopg import sql as _sql

    a, b = cmd.args["layer_a"], cmd.args["layer_b"]
    _check_gis_tables(a, b)
    verb = {"intersect": "overlap", "union": "merged", "difference": "remainder"}[op]
    with _pg_connect() as conn:
        if op == "intersect":
            row = conn.execute(_sql.SQL(
                """SELECT COUNT(*),
                          COALESCE(SUM(ST_Area((ST_Intersection(a.geom, b.geom))::geography)), 0)
                   FROM gis.{} a JOIN gis.{} b ON ST_Intersects(a.geom, b.geom)"""
            ).format(_sql.Identifier(a), _sql.Identifier(b))).fetchone()
            count, area = int(row[0] or 0), float(row[1] or 0)
            geoms = conn.execute(_sql.SQL(
                """SELECT ST_AsGeoJSON(ST_Intersection(a.geom, b.geom))
                   FROM gis.{} a JOIN gis.{} b ON ST_Intersects(a.geom, b.geom)
                   LIMIT 50"""
            ).format(_sql.Identifier(a), _sql.Identifier(b))).fetchall()
            import json as _json

            features = [{"type": "Feature", "geometry": _json.loads(g[0]),
                         "properties": {}} for g in geoms if g[0]]
            geojson = {"type": "FeatureCollection", "features": features}
            summary = (f"**{count}** intersecting pairs between **{a}** and **{b}** "
                       f"(overlap ≈ {area:,.0f} m²).")
            table = [{"pairs": count, "overlap_sqm": round(area, 1)}]
        elif op == "union":
            row = conn.execute(_sql.SQL(
                """SELECT COUNT(*),
                          COALESCE(SUM(ST_Area(geom::geography)), 0),
                          ST_AsGeoJSON(ST_Union(geom))
                   FROM (SELECT geom FROM gis.{} UNION ALL SELECT geom FROM gis.{}) u"""
            ).format(_sql.Identifier(a), _sql.Identifier(b))).fetchone()
            count, area, union_geo = int(row[0] or 0), float(row[1] or 0), row[2]
            import json as _json

            geojson = ({"type": "FeatureCollection", "features": [
                {"type": "Feature", "geometry": _json.loads(union_geo),
                 "properties": {"layers": f"{a}+{b}"}}]} if union_geo else None)
            summary = (f"Union of **{a}** + **{b}**: **{count}** geometries, "
                       f"≈ {area:,.0f} m².")
            table = [{"geometries": count, "area_sqm": round(area, 1)}]
        else:  # difference
            row = conn.execute(_sql.SQL(
                """SELECT COUNT(*),
                          COALESCE(SUM(ST_Area((ST_Difference(
                            a.geom, (SELECT ST_Union(geom) FROM gis.{})))::geography)), 0)
                   FROM gis.{} a
                   WHERE NOT ST_IsEmpty(ST_Difference(
                       a.geom, (SELECT ST_Union(geom) FROM gis.{})))"""
            ).format(_sql.Identifier(b), _sql.Identifier(a),
                     _sql.Identifier(b))).fetchone()
            count, area = int(row[0] or 0), float(row[1] or 0)
            geojson = None
            summary = (f"**{a}** minus **{b}**: **{count}** geometries keep "
                       f"≈ {area:,.0f} m².")
            table = [{"geometries": count, "area_sqm": round(area, 1)}]
    result = CommandResult(
        summary=summary, table=table, feature_count=count,
        intent={"command": op, "layer_a": a, "layer_b": b})
    if geojson and geojson.get("features"):
        result.raw = {"setop_geojson": geojson}
    return result


# --------------------------------------------------------------------------
# Live-geo lane (Overpass / geocode / analyst / visualizer, no NL parsing)
# --------------------------------------------------------------------------

async def _resolve_point(location: str) -> Dict[str, Any]:
    """'lat,lon' -> point dict, else geocode. Raises _FriendlyError."""
    point = parse_point(location)
    if point:
        return {"lat": point["lat"], "lon": point["lon"],
                "display_name": location}
    from geoagent.services.geocoding import GeocodingService

    try:
        geo = await GeocodingService().geocode(location)
        return geo
    except Exception as exc:
        raise _FriendlyError(f"Could not locate '{location}': {exc}") from exc


async def _place_pipeline(feature_types: List[str], point: Dict[str, Any],
                          radius_km: float, name: str,
                          limit: Optional[int] = None) -> CommandResult:
    """Shared Overpass fetch -> analyze -> visualize lane for map commands."""
    from geoagent.agents.analyst import spatial_analyst
    from geoagent.agents.visualizer import visualize_results
    from geoagent.core.state import StructuredIntent
    from geoagent.services.eval import evaluate_intent
    from geoagent.services.overpass import OverpassService

    intent = StructuredIntent(location=name, feature_types=feature_types,
                              radius_km=radius_km, filters={}, sort_by="distance")
    service = OverpassService()
    try:
        from geoagent.services.overpass import area_name_from_display, is_area_query

        area_name = None
        if is_area_query(feature_types):
            # Region-scoped types search INSIDE the geocoded region —
            # a radius circle cannot express "only Maharashtra's districts".
            area_name = area_name_from_display(point.get("display_name"), name)
        raw = await service.fetch_features(service.build_query(
            feature_types=feature_types, lat=point["lat"], lon=point["lon"],
            radius_km=radius_km, area_name=area_name))
        features = service.format_results(raw)
    except Exception as exc:
        return _err(f"Feature fetch failed: {exc}", [str(exc)],
                    intent=intent.model_dump())
    # Never silently drop unmappable elements: if Overpass returned rows
    # but none had usable coordinates, say so instead of a blank map.
    dropped = len((raw or {}).get("elements", [])) - len(features)
    coord_note = ""
    if dropped > 0:
        if not features:
            return _err(
                f"Overpass returned {dropped} element(s) but none had usable "
                f"coordinates, so nothing could be drawn on the map.",
                ["No mappable coordinates in response."],
                intent=intent.model_dump())
        coord_note = f" ({dropped} element(s) had no coordinates and were skipped.)"
    geodata = {"location": point, "features": features,
               "feature_count": len(features)}
    analysis = await spatial_analyst(geodata=geodata, features=features, intent=intent)
    if limit is not None and features:
        scored = sorted(features,
                        key=lambda f: ((f.get("lat", 0) - point["lat"]) ** 2
                                       + (f.get("lon", 0) - point["lon"]) ** 2))
        features = scored[:max(1, min(int(limit), 20))]
        analysis = await spatial_analyst(geodata={**geodata, "features": features},
                                         features=features, intent=intent)
    map_html, summary, table = await visualize_results(
        analysis_result=analysis, geodata=geodata, features=features)
    if coord_note:
        summary = summary + coord_note
    scores, _ = evaluate_intent(
        raw_query=name, intent=intent.model_dump(),
        feature_count=analysis.get("feature_count", 0), errors=[])
    return CommandResult(
        summary=summary, table=table, map_html=map_html,
        feature_count=analysis.get("feature_count", 0),
        provider_used="command", intent=intent.model_dump(),
        raw={"geodata": {**geodata, "features": features},
             "analysis_result": analysis,
             "eval_result": scores.model_dump()},
    )


def _qi(name: str) -> str:
    """Quote a registry-sourced identifier (defense in depth — every dynamic
    identifier in hand-built SQL passes through here)."""
    if not name or not TABLE_RE.match(name):
        raise _FriendlyError(f"Unsafe identifier {name!r}.")
    return '"' + name.replace('"', '""') + '"'


async def _cmd_show_run(cmd: Command, session_id: str) -> CommandResult:
    point = await _resolve_point(cmd.args["location"])
    return await _place_pipeline([cmd.args["feature"]], point, 5.0,
                                 f"show {cmd.args['feature']} in {cmd.args['location']}")


async def _cmd_buffer(cmd: Command, session_id: str) -> CommandResult:
    km = to_km(cmd.args["distance"], cmd.args["unit"])
    if km is None or km <= 0:
        return _err(f"Bad distance in `{cmd.raw}`.", [f"Bad distance {cmd.args['distance']}."])
    km = min(km, MAX_RADIUS_KM)
    point = await _resolve_point(cmd.args["location"])
    feature = cmd.args.get("feature")
    if not feature:
        # Pure buffer circle on the map, no feature fetch.
        from geoagent.agents.visualizer import build_base_map
        import folium

        m = build_base_map(point["lat"], point["lon"], zoom_start=11)
        folium.Circle([point["lat"], point["lon"]], radius=km * 1000,
                      color="#1F6F54", fill=True, fill_opacity=0.15,
                      popup=f"{km:g} km buffer").add_to(m)
        folium.Marker([point["lat"], point["lon"]],
                      popup=cmd.args["location"]).add_to(m)
        return CommandResult(
            summary=f"{km:g} km buffer around **{cmd.args['location']}**.",
            table=[{"location": cmd.args["location"], "buffer_km": km}],
            map_html=m._repr_html_(), feature_count=0,
            intent={"command": "buffer", **{k: str(v) for k, v in cmd.args.items()}},
            raw={"geodata": {"location": point, "features": []},
                 "analysis_result": {"feature_count": 0, "features_by_type": {}}})
    return await _place_pipeline(
        [feature], point, km,
        f"buffer {cmd.args['distance']}{cmd.args['unit']} {feature} around {cmd.args['location']}")


async def _cmd_nearest(cmd: Command, session_id: str) -> CommandResult:
    point = await _resolve_point(cmd.args["location"])
    result = await _place_pipeline(
        [cmd.args["feature"]], point, MAX_RADIUS_KM,
        f"nearest {cmd.args['feature']} to {cmd.args['location']}",
        limit=cmd.args.get("count", 3))
    result.intent = {"command": "nearest",
                     **{k: str(v) for k, v in cmd.args.items()}}
    if result.ok and not result.feature_count:
        result.errors.append("No features found in range.")
    return result


async def _cmd_stats(cmd: Command, session_id: str) -> CommandResult:
    point = await _resolve_point(cmd.args["location"])
    result = await _place_pipeline(
        [cmd.args["feature"]], point, 5.0,
        f"stats {cmd.args['feature']} in {cmd.args['location']}")
    if not result.ok:
        return result
    feats = (result.raw.get("geodata") or {}).get("features", [])
    types = sorted({f.get("type", "unknown") for f in feats})
    lats = [f["lat"] for f in feats if f.get("lat") is not None]
    lons = [f["lon"] for f in feats if f.get("lon") is not None]
    extent = ""
    if lats and lons:
        area_km2 = (max(lons) - min(lons)) * 111.0 * (max(lats) - min(lats)) * 111.0
        extent = f" Match extent ≈ {area_km2:,.1f} km²."
    result.summary = (f"**{result.feature_count}** {cmd.args['feature']} in "
                      f"**{cmd.args['location']}** ({', '.join(types) or '—'}).{extent}")
    result.intent = {"command": "stats",
                     **{k: str(v) for k, v in cmd.args.items()}}
    return result


async def _cmd_within(cmd: Command, session_id: str) -> CommandResult:
    a = await _resolve_point(cmd.args["location_a"])
    b = await _resolve_point(cmd.args["location_b"])

    def _bbox(p: Dict[str, Any]) -> Optional[tuple]:
        bb = p.get("boundingbox")
        try:
            s, n, w, e = (float(v) for v in bb)
            return (s, n, w, e)
        except (TypeError, ValueError):
            return None

    box_a, box_b = _bbox(a), _bbox(b)
    if box_a is None or box_b is None:
        return _err(f" containment check needs bounding boxes for both places.",
                    ["Missing bounding box."],
                    intent={"command": "within",
                            **{k: str(v) for k, v in cmd.args.items()}})
    inside = (box_b[0] <= box_a[0] and box_a[1] <= box_b[1]
              and box_b[2] <= box_a[2] and box_a[3] <= box_b[3])
    verdict = "is" if inside else "is NOT"
    return CommandResult(
        summary=f"**{cmd.args['location_a']}** {verdict} inside **{cmd.args['location_b']}** "
                f"(bounding-box check).",
        table=[{"place": cmd.args["location_a"], "bbox": list(box_a), "inside": inside},
               {"place": cmd.args["location_b"], "bbox": list(box_b), "inside": None}],
        feature_count=2,
        intent={"command": "within", **{k: str(v) for k, v in cmd.args.items()}})


async def _cmd_route(cmd: Command, session_id: str) -> CommandResult:
    a = await _resolve_point(cmd.args["point_a"])
    b = await _resolve_point(cmd.args["point_b"])
    try:
        import osmnx as ox

        mid_lat, mid_lon = (a["lat"] + b["lat"]) / 2, (a["lon"] + b["lon"]) / 2
        straight_m = max(1.0, (((a["lat"] - b["lat"]) ** 2
                                + (a["lon"] - b["lon"]) ** 2) ** 0.5) * 111000.0)
        dist = min(15000.0, straight_m * 0.75 + 3000.0)
        graph = ox.graph_from_point((mid_lat, mid_lon), dist=dist, network_type="drive")
        orig = ox.nearest_nodes(graph, a["lon"], a["lat"])
        dest = ox.nearest_nodes(graph, b["lon"], b["lat"])
        route = ox.shortest_path(graph, orig, dest, weight="length")
        meters = sum(ox.utils_graph.get_route_edge_attributes(
            graph, route, "length"))
        km = meters / 1000.0
    except Exception as exc:
        return _err(f"Routing unavailable right now ({exc}).",
                    [f"Routing failed: {exc}"],
                    intent={"command": "route",
                            **{k: str(v) for k, v in cmd.args.items()}})
    return CommandResult(
        summary=f"Shortest drive **{cmd.args['point_a']} → {cmd.args['point_b']}**: "
                f"**{km:.1f} km** ({len(route)} segments).",
        table=[{"from": cmd.args["point_a"], "to": cmd.args["point_b"],
                "distance_km": round(km, 2), "segments": len(route)}],
        feature_count=1,
        intent={"command": "route", **{k: str(v) for k, v in cmd.args.items()}})


# --------------------------------------------------------------------------
# Output lane (artifacts for /export + /generate-pdf)
# --------------------------------------------------------------------------

def _artifact_path(session_id: str, stem: str, ext: str) -> Path:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    safe_session = re.sub(r"[^A-Za-z0-9_-]", "", (session_id or "default"))[:16]
    path = EXPORT_DIR / f"{safe_session}_{int(time.time())}_{stem}.{ext}"
    # Record ownership at creation time; the download endpoint checks it.
    history.register_artifact(path.name, session_id or "default")
    return path


def _rows_to_geojson(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    import json as _json

    features = []
    for row in rows:
        geom = None
        props = dict(row)
        if isinstance(row.get("_geojson"), dict):
            geom = row.get("_geojson")
            props = {k: v for k, v in row.items() if k != "_geojson"}
        elif isinstance(row.get("geojson"), str):
            try:
                geom = _json.loads(row["geojson"])
                props = {k: v for k, v in row.items() if k != "geojson"}
            except Exception:
                geom = None
        if geom is None and row.get("lat") is not None and row.get("lon") is not None:
            try:
                geom = {"type": "Point",
                        "coordinates": [float(row["lon"]), float(row["lat"])]}
            except (TypeError, ValueError):
                geom = None
        if geom is None:
            continue
        props = {k: (None if v is None else v) for k, v in props.items()
                 if k not in ("lat", "lon")}
        features.append({"type": "Feature", "geometry": geom, "properties": props})
    if not features:
        return None
    return {"type": "FeatureCollection", "features": features}


def _cmd_export(cmd: Command, session_id: str) -> CommandResult:
    fmt = cmd.args.get("format", "geojson")
    row = _last_payload(session_id)
    if row is None:
        return _err("Nothing to export — run a query first.", ["Nothing to export."])
    payload = row.get("result_json") or {}
    table = list(payload.get("table") or [])
    if not table:
        return _err("Last result has no rows to export.", ["Empty export."])
    stem = re.sub(r"[^A-Za-z0-9_-]", "", (row.get("raw_query") or "result"))[:24] or "result"
    try:
        if fmt == "geojson":
            import json as _json

            geojson = _rows_to_geojson(table)
            if geojson is None:
                return _err("Last result has no mappable rows (need lat/lon).",
                            ["Nothing mappable to export."])
            path = _artifact_path(session_id, stem, "geojson")
            path.write_text(_json.dumps(geojson), encoding="utf-8")
            mime = "application/geo+json"
        elif fmt == "csv":
            path = _artifact_path(session_id, stem, "csv")
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(table[0].keys()))
                writer.writeheader()
                writer.writerows(table)
            mime = "text/csv"
        else:  # shp — best effort (single geometry type + field limits)
            import json as _json

            import geopandas as gpd

            geojson = _rows_to_geojson(table)
            if geojson is None:
                return _err("Last result has no mappable rows (need lat/lon).",
                            ["Nothing mappable to export."])
            path = _artifact_path(session_id, stem, "shp")
            if path.exists():
                import shutil as _shutil

                _shutil.rmtree(path, ignore_errors=True)
            gpd.GeoDataFrame.from_features(
                geojson["features"]).to_file(path, driver="ESRI Shapefile")
            import zipfile as _zipfile

            zpath = path.with_suffix(".zip")
            with _zipfile.ZipFile(zpath, "w", _zipfile.ZIP_DEFLATED) as zf:
                for part in path.glob("*"):
                    zf.write(part, part.name)
            path, mime = zpath, "application/zip"
    except Exception as exc:
        return _err(f"Export failed: {exc}", [f"Export failed: {exc}"])
    return CommandResult(
        summary=f"Exported **{len(table)}** rows as **{fmt.upper()}**: `{path.name}`.",
        table=table[:10], feature_count=len(table),
        intent={"command": "export", "format": fmt},
        artifact={"filename": path.name, "mime": mime, "path": str(path)})


def _cmd_generate_pdf(cmd: Command, session_id: str) -> CommandResult:
    row = _last_payload(session_id)
    if row is None:
        return _err("Nothing to export — run a query first.", ["Nothing to export."])
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import cm
        from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer,
                                        Table, TableStyle)
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
    except ImportError:
        return _err("PDF export needs `pip install reportlab`.", ["reportlab missing."])
    payload = row.get("result_json") or {}
    table_rows = list(payload.get("table") or [])
    path = _artifact_path(session_id, "report", "pdf")
    try:
        styles = getSampleStyleSheet()
        story: list = [Paragraph("GeoAgent report", styles["Title"]),
                       Paragraph(str(row.get("raw_query") or ""), styles["Normal"]),
                       Paragraph(str(row.get("created_at") or "")[:19].replace("T", " "),
                                 styles["Normal"]),
                       Spacer(1, 0.4 * cm),
                       Paragraph(str(payload.get("summary")
                                     or row.get("summary") or ""), styles["Normal"]),
                       Spacer(1, 0.4 * cm)]
        if table_rows:
            header = list(table_rows[0].keys())[:6]
            data = [header] + [[str(r.get(h, ""))[:60] for h in header]
                               for r in table_rows[:50]]
            grid = Table(data, repeatRows=1)
            grid.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F6F54")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
            ]))
            story += [grid]
        story += [Spacer(1, 0.4 * cm),
                  Paragraph("Map snapshot not included in v1.", styles["Italic"])]
        SimpleDocTemplate(str(path), pagesize=A4).build(story)
    except Exception as exc:
        return _err(f"PDF failed: {exc}", [f"PDF failed: {exc}"])
    return CommandResult(
        summary=f"PDF report ready: `{path.name}`.",
        table=table_rows[:10], feature_count=len(table_rows),
        intent={"command": "generate-pdf"},
        artifact={"filename": path.name, "mime": "application/pdf",
                  "path": str(path)})


# --------------------------------------------------------------------------
# Dispatcher
# --------------------------------------------------------------------------

_ASYNC_HANDLERS = {
    "show": _cmd_show_run,
    "buffer": _cmd_buffer,
    "nearest": _cmd_nearest,
    "stats": _cmd_stats,
    "within": _cmd_within,
    "route": _cmd_route,
}

_SYNC_HANDLERS = {
    "help": _cmd_help,
    "history": _cmd_history,
    "undo": _cmd_undo,
    "clarify": _cmd_clarify,
    "schema": _cmd_schema,
    "filter-top": _cmd_filter_top,
    "filter": _cmd_filter,
    "compare": _cmd_compare,
    "intersect": lambda c, s: _cmd_setop(c, s, "intersect"),
    "union": lambda c, s: _cmd_setop(c, s, "union"),
    "difference": lambda c, s: _cmd_setop(c, s, "difference"),
    "export": _cmd_export,
    "generate-pdf": _cmd_generate_pdf,
}


async def execute_command(cmd: Command, session_id: str = "default") -> CommandResult:
    """Run a parsed command. Never raises — failures become error results."""
    session_id = session_id or "default"
    try:
        if cmd.name in _ASYNC_HANDLERS:
            return await _ASYNC_HANDLERS[cmd.name](cmd, session_id)
        if cmd.name in _SYNC_HANDLERS:
            return _SYNC_HANDLERS[cmd.name](cmd, session_id)
        return _unknown(cmd)
    except _FriendlyError as exc:
        return _err(str(exc), [str(exc)],
                    intent={"command": cmd.name, "args": str(cmd.args)})
    except Exception as exc:
        return _err(f"Command failed: {exc}", [f"Command failed: {exc}"],
                    intent={"command": cmd.name})
