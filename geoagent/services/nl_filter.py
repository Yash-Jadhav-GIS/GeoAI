"""GeoAgent - Natural-Language Filter Service (NL-to-filter for GIS).

Translates a plain-English question about an uploaded layer into a small,
whitelisted predicate IR and executes it with GeoPandas. This is the GIS
equivalent of NL-to-SQL, minus the injection surface: user text is NEVER
interpolated into executable code — only validated ops/columns/values
from the IR are applied.

Pipeline: query + layer schema -> FilterIR (LLM, else keyword fallback)
       -> apply_filter -> (matching rows, human-readable interpretation).
"""

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

import geopandas as gpd
import pandas as pd
from pydantic import BaseModel, Field

from geoagent.services.file_ingest import extract_keywords, query_upload

ALLOWED_OPS = ("eq", "neq", "contains", "gt", "gte", "lt", "lte", "in")


class AttrCondition(BaseModel):
    """One attribute predicate, e.g. beds > 100."""

    column: str = Field(description="Attribute column name (matched case-insensitively)")
    op: str = Field(description=f"One of {ALLOWED_OPS}")
    value: Any = Field(description="Literal value or list (for 'in')")


class FilterIR(BaseModel):
    """Structured filter derived from a natural-language query."""

    combine: str = Field(default="or", description="'and' / 'or' across conditions")
    conditions: List[AttrCondition] = Field(default_factory=list)
    text_search: List[str] = Field(
        default_factory=list,
        description="Fallback keywords matched against ALL text columns",
    )
    limit: Optional[int] = Field(default=None, description="Max rows to return")


Translator = Callable[[str, Dict[str, Any]], Optional[Dict[str, Any]]]
"""LLM hook: (query, schema) -> raw IR dict, or None on failure."""


def llm_translator(query: str, schema: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Translate a query to FilterIR JSON via the chain. None on any failure.

    Uses Groq keys 1-4 with rotation, Gemini last — so the translator keeps
    working when a single key is rate-limited. translate_query() falls back
    to keyword search when this returns None.
    """
    try:
        import json as _json

        from geoagent.core.llm_chain import complete as llm_complete
        from geoagent.prompts import render_prompt

        prompt = render_prompt(
            "nl_filter",
            columns=schema.get("columns"),
            samples_json=_json.dumps(schema.get("sample_values"), default=str),
            geometry_json=_json.dumps(schema.get("geometry_types"), default=str),
            query=query,
        )
        result = llm_complete(
            [{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=800,
        )
        text = result.text.strip()
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def layer_schema(gdf: gpd.GeoDataFrame, sample_rows: int = 3) -> Dict[str, Any]:
    """Describe a layer so an LLM (or user) can target real columns."""
    cols = [c for c in gdf.columns if c != "geometry"]
    samples: Dict[str, List[Any]] = {}
    for c in cols:
        vals = gdf[c].dropna().astype(str).unique().tolist()[:sample_rows]
        samples[c] = vals
    return {
        "columns": cols,
        "sample_values": samples,
        "geometry_types": gdf.geom_type.value_counts().to_dict(),
        "feature_count": int(len(gdf)),
    }


def fallback_ir(query: str) -> FilterIR:
    """Keyword fallback when no LLM is available: search all text columns."""
    return FilterIR(combine="or", conditions=[], text_search=extract_keywords(query))


def translate_query(
    query: str,
    gdf: gpd.GeoDataFrame,
    translator: Optional[Translator] = None,
) -> Tuple[FilterIR, str]:
    """Translate a query to FilterIR. Returns (ir, source).

    source is 'llm' or 'keyword-fallback'. Never raises: any translator
    failure (or none configured) falls back to keyword search.
    """
    schema = layer_schema(gdf)
    if translator is not None:
        try:
            raw = translator(query, schema)
            if raw:
                ir = FilterIR(**raw)
                # Validate ops against the whitelist.
                for cond in ir.conditions:
                    if cond.op not in ALLOWED_OPS:
                        raise ValueError(f"op '{cond.op}' not allowed")
                if ir.combine not in ("and", "or"):
                    ir.combine = "or"
                return ir, "llm"
        except Exception:
            pass
    return fallback_ir(query), "keyword-fallback"


def resolve_column(gdf: gpd.GeoDataFrame, name: str) -> Optional[str]:
    """Resolve a column name case-insensitively (exact, then substring)."""
    cols = [c for c in gdf.columns if c != "geometry"]
    lowered = {c.lower(): c for c in cols}
    if name.lower() in lowered:
        return lowered[name.lower()]
    hits = [c for c in cols if name.lower() in c.lower()]
    return hits[0] if hits else None


def _singular_variants(word: str) -> List[str]:
    """Naive plural tolerance shared with keyword search semantics."""
    variants = [word]
    if word.endswith("ies") and len(word) > 3:
        variants.append(word[:-3] + "y")
    if word.endswith("es") and len(word) > 3:
        variants.append(word[:-2])
    if word.endswith("s") and len(word) > 2:
        variants.append(word[:-1])
    return variants


def _apply_condition(gdf: gpd.GeoDataFrame, cond: AttrCondition) -> Tuple[Any, str]:
    """Apply one validated condition. Returns (boolean mask, note)."""
    col = resolve_column(gdf, cond.column)
    if col is None:
        return None, f"unknown column '{cond.column}' (ignored)"
    series = gdf[col]
    op, value = cond.op, cond.value
    try:
        if op == "contains":
            texts = series.fillna("").astype(str).str.lower()
            mask = None
            for variant in _singular_variants(str(value).lower()):
                hit = texts.str.contains(variant, regex=False)
                mask = hit if mask is None else (mask | hit)
            return mask, ""
        if op == "in":
            wanted = value if isinstance(value, list) else [value]
            if pd.api.types.is_numeric_dtype(series):
                try:
                    wanted = [float(v) for v in wanted]
                    return series.isin(wanted), ""
                except (TypeError, ValueError):
                    pass
            lowered = series.fillna("").astype(str).str.lower()
            return lowered.isin([str(v).lower() for v in wanted]), ""
        if op in ("gt", "gte", "lt", "lte"):
            nums = pd.to_numeric(series, errors="coerce")
            target = float(value)
            if op == "gt":
                return nums > target, ""
            if op == "gte":
                return nums >= target, ""
            if op == "lt":
                return nums < target, ""
            return nums <= target, ""
        # eq / neq: numeric when possible, else case-insensitive text.
        if pd.api.types.is_numeric_dtype(series):
            try:
                target = float(value)
                mask = series == target
                return (mask, "") if op == "eq" else (~mask, "")
            except (TypeError, ValueError):
                pass
        lowered = series.fillna("").astype(str).str.lower()
        mask = lowered == str(value).lower()
        return (mask, "") if op == "eq" else (~mask, "")
    except Exception as exc:
        return None, f"could not apply {col} {op} {value!r} ({exc})"


def build_answer(query: str, filename: str, info: Dict[str, Any], source: str) -> str:
    """Templated answer for an upload query. Never needs network or keys."""
    n, total = info.get("matched_count", 0), info.get("total_count", 0)
    if n > 0:
        answer = (
            f"Found **{n}** of **{total}** features in **{filename}**. "
            f"{info.get('interpretation', '')}"
        )
    else:
        answer = (
            f"No features in **{filename}** matched. "
            f"{info.get('interpretation', '')} Try different words, or browse "
            "the attribute table below."
        )
    if info.get("warnings"):
        answer += " *(" + "; ".join(info["warnings"]) + ")*"
    if source == "keyword-fallback":
        answer += " _(keyword search — set GROQ_API_KEY_1 for smarter queries)_"
    return answer


def llm_narrator(query: str, context: Dict[str, Any]) -> Optional[str]:
    """Draft the upload answer via the chain (Groq 1-4, then Gemini).

    None on any failure/no keys — narrate_answer() then uses build_answer().
    """
    try:
        import json as _json

        from geoagent.core.llm_chain import complete as llm_complete
        from geoagent.prompts import render_prompt

        sample = _json.dumps(context.get("sample_rows", []), default=str)[:1500]
        prompt = render_prompt(
            "upload_answer",
            query=query,
            interpretation=context.get("interpretation", ""),
            matched_count=context.get("matched_count", 0),
            total_count=context.get("total_count", 0),
            filename=context.get("filename", ""),
            sample_json=sample,
            warnings_note="; ".join(context.get("warnings", [])) or "none",
        )
        result = llm_complete(
            [{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=500,
        )
        return result.text.strip() or None
    except Exception:
        return None


def narrate_answer(
    query: str,
    filename: str,
    info: Dict[str, Any],
    source: str,
    sample_rows: Optional[List[Dict[str, Any]]] = None,
    narrator: Optional[Callable[[str, Dict[str, Any]], Optional[str]]] = None,
) -> str:
    """Answer an upload query: LLM narration when available, else template.

    narrator hook keeps this testable without network/keys.
    """
    if narrator is not None:
        try:
            text = narrator(
                query,
                {
                    "interpretation": info.get("interpretation", ""),
                    "matched_count": info.get("matched_count", 0),
                    "total_count": info.get("total_count", 0),
                    "filename": filename,
                    "sample_rows": sample_rows or [],
                    "warnings": info.get("warnings", []),
                },
            )
            if text:
                return text
        except Exception:
            pass
    return build_answer(query, filename, info, source)


def describe_ir(ir: FilterIR) -> str:
    """Human-readable reading of the IR (transparency in the UI)."""
    bits = []
    for c in ir.conditions:
        if c.op == "contains":
            bits.append(f"{c.column} contains '{c.value}'")
        elif c.op == "in":
            bits.append(f"{c.column} in {c.value}")
        else:
            bits.append(f"{c.column} {c.op} {c.value!r}")
    if ir.text_search:
        bits.append("text search: " + ", ".join(f"'{k}'" for k in ir.text_search))
    text = f" {ir.combine.upper()} ".join(bits) if bits else "no filter"
    if ir.limit:
        text += f" (first {ir.limit})"
    return f"Understood as: {text}."


def apply_filter(gdf: gpd.GeoDataFrame, ir: FilterIR) -> Tuple[gpd.GeoDataFrame, Dict[str, Any]]:
    """Execute a FilterIR against a layer. Returns (matches, info).

    info: applied conditions, warnings, bounds of matches (for map fit),
    and a one-line interpretation.
    """
    warnings: List[str] = []
    masks: List[Any] = []
    applied: List[str] = []
    for cond in ir.conditions:
        mask, note = _apply_condition(gdf, cond)
        if note:
            warnings.append(note)
        if mask is not None:
            masks.append(mask)
            applied.append(f"{cond.column} {cond.op} {cond.value!r}")

    if masks:
        combined = masks[0]
        for extra in masks[1:]:
            combined = (combined & extra) if ir.combine == "and" else (combined | extra)
        out = gdf[combined.fillna(False)].copy()
    else:
        out = gdf

    # Keyword text search narrows further (AND) when conditions also exist,
    # and is the whole filter when they don't.
    if ir.text_search:
        searched, _info = query_upload(out, " ".join(ir.text_search))
        if not _info.get("filtered"):
            out = out.iloc[0:0].copy()
            warnings.append("no searchable text columns for keyword search")
        else:
            out = searched
        applied.append("text search: " + ", ".join(ir.text_search))

    if ir.limit is not None and ir.limit > 0:
        out = out.iloc[: ir.limit].copy()

    bounds: Optional[List[float]] = None
    if not out.empty:
        minx, miny, maxx, maxy = out.total_bounds
        bounds = [float(minx), float(miny), float(maxx), float(maxy)]

    return out, {
        "matched_count": int(len(out)),
        "total_count": int(len(gdf)),
        "applied": applied,
        "warnings": warnings,
        "bounds": bounds,
        "interpretation": describe_ir(ir),
    }
