"""GeoAgent - Slash command parser (FastAPI + Streamlit entry point).

Intercepts messages starting with "/" BEFORE the LangGraph Interpreter —
commands carry unambiguous structured intent, so NL parsing is skipped and
`structured_intent` is constructed directly. Pure parsing, no I/O: safe to
unit-test exhaustively. Never raises; unrecognized input becomes an
"unknown" command whose executor prints the valid list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

# command -> one-line help (single source for /help + unknown-command errors).
VALID_COMMANDS: Dict[str, str] = {
    "show": "/show <feature> in <location> — map matching features, no analysis",
    "buffer": "/buffer [feature] <distance><unit> around <location> — buffer zone + features inside",
    "intersect": "/intersect <layer_a> with <layer_b> — overlap of two layers",
    "union": "/union <layer_a> and <layer_b> — merged geometry set",
    "difference": "/difference <layer_a> minus <layer_b> — area in A not in B",
    "nearest": "/nearest <feature> to <location|lat,lon> [count=N] — N closest, ranked",
    "within": "/within <location_a> inside <location_b> — containment check",
    "route": "/route from <point_a> to <point_b> — shortest path on roads",
    "filter-top": "/filter-top <n> <table> by <attribute> [asc|desc] — top-N by canonical field",
    "filter": "/filter <table> where <attribute> <op> <value> — attribute filter",
    "compare": "/compare <name_a> vs <name_b> on <attribute> — side-by-side stats",
    "generate-pdf": "/generate-pdf — export last result (map + summary + table) as PDF",
    "export": "/export <geojson|csv|shp> — download last result in that format",
    "stats": "/stats <feature> in <location> — count, types, nearest, extent",
    "undo": "/undo — revert to the previous query result in this session",
    "history": "/history — list this session's past queries with timestamps",
    "clarify": "/clarify — re-ask what the last query was missing",
    "schema": "/schema <table> — show resolved canonical fields for a table",
    "help": "/help — list all slash commands",
}

_DISTANCE_RE = r"([\d.]+)\s*(km|kilometers?|m|meters?|miles?|mi)\b"


@dataclass(frozen=True)
class Command:
    """Parsed slash command. name == "unknown" when nothing matched."""

    name: str
    args: Dict[str, Any] = field(default_factory=dict)
    raw: str = ""


def is_command(text: str) -> bool:
    """True when the message should be routed to the command parser."""
    return (text or "").strip().startswith("/")


def parse_command(text: str) -> Command:
    """Parse a slash command. Never raises — garbage becomes unknown."""
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return Command(name="unknown", args={"token": "", "reason": "not-a-command"}, raw=raw)
    body = raw[1:].strip()
    if not body:
        return Command(name="unknown", args={"token": "/", "reason": "empty"}, raw=raw)
    verb = body.split(None, 1)[0].lower()
    rest = body[len(body.split(None, 1)[0]):].strip()

    try:
        if verb == "show":
            m = re.fullmatch(r"(.+?)\s+in\s+(.+)", rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("show", {"feature": m.group(1).strip(),
                                        "location": m.group(2).strip()}, raw)
        elif verb == "buffer":
            m = re.fullmatch(rf"(?:(.+?)\s+)?{_DISTANCE_RE}\s+around\s+(.+)",
                             rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("buffer", {"feature": (m.group(1) or "").strip() or None,
                                          "distance": float(m.group(2)),
                                          "unit": m.group(3).lower(),
                                          "location": m.group(4).strip()}, raw)
        elif verb == "intersect":
            m = re.fullmatch(r"(.+?)\s+with\s+(.+)", rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("intersect", {"layer_a": m.group(1).strip(),
                                             "layer_b": m.group(2).strip()}, raw)
        elif verb == "union":
            m = re.fullmatch(r"(.+?)\s+and\s+(.+)", rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("union", {"layer_a": m.group(1).strip(),
                                         "layer_b": m.group(2).strip()}, raw)
        elif verb == "difference":
            m = re.fullmatch(r"(.+?)\s+minus\s+(.+)", rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("difference", {"layer_a": m.group(1).strip(),
                                              "layer_b": m.group(2).strip()}, raw)
        elif verb == "nearest":
            m = re.fullmatch(r"(.+?)\s+to\s+(.+?)(?:\s+count\s*=\s*(\d+))?\s*$",
                             rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("nearest", {"feature": m.group(1).strip(),
                                           "location": m.group(2).strip(),
                                           "count": int(m.group(3)) if m.group(3) else 3}, raw)
        elif verb == "within":
            m = re.fullmatch(r"(.+?)\s+inside\s+(.+)", rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("within", {"location_a": m.group(1).strip(),
                                          "location_b": m.group(2).strip()}, raw)
        elif verb == "route":
            m = re.fullmatch(r"from\s+(.+?)\s+to\s+(.+)", rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("route", {"point_a": m.group(1).strip(),
                                         "point_b": m.group(2).strip()}, raw)
        elif verb == "filter-top":
            m = re.fullmatch(r"(\d+)\s+(.+?)\s+by\s+(\S+)(?:\s+(asc|desc))?\s*$",
                             rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("filter-top", {"n": int(m.group(1)),
                                              "table": m.group(2).strip(),
                                              "attribute": m.group(3).strip(),
                                              "order": (m.group(4) or "desc").lower()}, raw)
        elif verb == "filter":
            m = re.fullmatch(r"(.+?)\s+where\s+(\S+)\s*(>=|<=|==|!=|<>|>|<|=)\s*(.+)",
                             rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("filter", {"table": m.group(1).strip(),
                                          "attribute": m.group(2).strip(),
                                          "operator": m.group(3),
                                          "value": m.group(4).strip().strip("\"'")}, raw)
        elif verb == "compare":
            m = re.fullmatch(r"(.+?)\s+vs\.?\s+(.+?)\s+on\s+(\S+)\s*$",
                             rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("compare", {"name_a": m.group(1).strip(),
                                           "name_b": m.group(2).strip(),
                                           "attribute": m.group(3).strip()}, raw)
        elif verb == "generate-pdf":
            return Command("generate-pdf", {}, raw)
        elif verb == "export":
            fmt = rest.split(None, 1)[0].lower() if rest else ""
            if fmt in ("geojson", "csv", "shp"):
                return Command("export", {"format": fmt}, raw)
            return Command("unknown", {"token": "/" + verb,
                                       "reason": f"bad format {rest!r} (want geojson|csv|shp)"}, raw)
        elif verb == "stats":
            m = re.fullmatch(r"(.+?)\s+in\s+(.+)", rest, re.IGNORECASE | re.DOTALL)
            if m:
                return Command("stats", {"feature": m.group(1).strip(),
                                         "location": m.group(2).strip()}, raw)
        elif verb in ("undo", "history", "clarify", "help"):
            return Command(verb, {}, raw)
        elif verb == "schema":
            if rest:
                return Command("schema", {"table": rest.split(None, 1)[0]}, raw)
    except Exception:
        pass
    if verb in VALID_COMMANDS:
        return Command("unknown", {"token": "/" + verb,
                                   "reason": f"bad syntax; usage: {VALID_COMMANDS[verb]}"}, raw)
    return Command("unknown", {"token": "/" + verb,
                               "reason": f"unknown command; {len(VALID_COMMANDS)} available"}, raw)


def help_text() -> str:
    """Full command listing for /help and unknown-command errors."""
    lines = ["**Slash commands**"]
    for name in VALID_COMMANDS:
        lines.append(f"- `{VALID_COMMANDS[name]}`")
    return "\n".join(lines)


_POINT_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")

_UNIT_TO_KM = {
    "m": 0.001, "meter": 0.001, "meters": 0.001,
    "km": 1.0, "kilometer": 1.0, "kilometers": 1.0,
    "mi": 1.60934, "mile": 1.60934, "miles": 1.60934,
}


def parse_point(text: str) -> Optional[Dict[str, float]]:
    """'lat,lon' -> {'lat','lon'} or None. Validates ranges."""
    m = _POINT_RE.match(text or "")
    if not m:
        return None
    try:
        lat, lon = float(m.group(1)), float(m.group(2))
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"lat": lat, "lon": lon}


def to_km(distance: float, unit: str) -> Optional[float]:
    """Distance unit -> kilometers. None for unknown units."""
    factor = _UNIT_TO_KM.get((unit or "").lower())
    return float(distance) * factor if factor is not None else None
