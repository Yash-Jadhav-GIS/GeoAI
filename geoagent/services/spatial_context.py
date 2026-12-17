"""Layer metadata extractor — MongoDB Compass schema sampling equivalent.

Produces compact, grounded context for the LLM: safe column names + types,
canonical hints, 3 non-null sample values per column, *all* distinct geometry
types (uploads can be mixed), bbox, approximate row count from the registry
(never a full COUNT(*)), and the RTREE index inventory.
"""

from __future__ import annotations

from typing import Any, Dict, List

from geoagent.services.spatial_common import canonical_for, quote_ident
from geoagent.services.spatial_store import get_metadata


def build_layer_context(con: Any, table: str) -> Dict[str, Any]:
    meta = get_metadata(con, table)
    rows = con.execute(f"SELECT * FROM {quote_ident(table)} LIMIT 50").fetchall()
    names = [d[0] for d in con.execute(f"SELECT * FROM {quote_ident(table)} LIMIT 0").description]
    by_name = {name: [row[i] for row in rows] for i, name in enumerate(names)}

    described = {d[0]: str(d[1]) for d in con.execute(f"DESCRIBE {quote_ident(table)}").fetchall()}
    columns: List[Dict[str, Any]] = []
    for name in meta["columns"]["columns"]:
        dtype = described.get(name, "VARCHAR")
        info = canonical_for(name)
        samples: List[Any] = []
        seen = set()
        for value in by_name.get(name, []):
            if value is None or value == "":
                continue
            key = str(value)
            if key in seen:
                continue
            seen.add(key)
            samples.append(value)
            if len(samples) == 3:
                break
        columns.append(
            {
                "raw": name,
                "type": dtype,
                "canonical": info["canonical"],
                "unit": info["unit"],
                "resolution": info["method"],
                "samples": samples,
            }
        )

    try:
        indexes = [
            {"name": r[0], "type": "RTREE" if "USING RTREE" in (r[1] or "").upper() else "OTHER"}
            for r in con.execute(
                "SELECT index_name, sql FROM duckdb_indexes() WHERE table_name = ?",
                (table,),
            ).fetchall()
        ]
    except Exception:
        indexes = []

    return {
        "layer": table,
        "geometry_types": meta["geometry_types"],
        "columns": columns,
        "bbox": meta["bbox"],
        "approx_rows": meta["feature_count"],
        "indexes": indexes,
        "schema_hash": meta["schema_hash"],
    }


def format_context_block(ctx: Dict[str, Any]) -> str:
    """Compact prompt block (lines, not raw JSON) — keep under ~300 tokens."""
    col_bits = []
    for c in ctx["columns"]:
        bit = f"{c['raw']}:{c['type']}"
        if c.get("canonical"):
            bit += f"->{c['canonical']}"
            if c.get("unit"):
                bit += f"[{c['unit']}]"
        if c.get("samples"):
            bit += "={" + ",".join(str(v)[:24] for v in c["samples"]) + "}"
        col_bits.append(bit)
    idx_bits = [f"{i['type'] if i['type'] != 'OTHER' else 'INDEX'}:{i['name']}" for i in ctx["indexes"]]
    return "\n".join(
        [
            f"LAYER {ctx['layer']} (~{ctx['approx_rows']} rows; "
            f"geometry={','.join(ctx['geometry_types']) or 'unknown'}; "
            f"bbox={','.join(str(round(v, 4)) for v in ctx['bbox'])})",
            "COLUMNS " + ", ".join(col_bits),
            "INDEXES " + (", ".join(idx_bits) if idx_bits else "none"),
        ]
    )


def build_all_context(con: Any, layers: List[Dict[str, Any]]) -> Dict[str, Any]:
    contexts = {layer["table"]: build_layer_context(con, layer["table"]) for layer in layers}
    block = "\n\n".join(format_context_block(c) for c in contexts.values())
    return {"contexts": contexts, "block": block}
