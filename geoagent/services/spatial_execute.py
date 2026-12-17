"""Step 5 cursor execution — chunked GeoJSON + bbox for the live map.

All geometry is serialized by DuckDB (no Python shapely round-trip), heavy
polygons are simplified *only* for polygons/lines are left intact, and the
bbox is computed on the backend in both lon/lat and Leaflet's lat/lon order
so the frontend can call ``map.fitBounds(bbox_leaflet)`` directly.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Tuple

from geoagent.services.spatial_common import quote_ident
from geoagent.services.spatial_plan import CompiledPlan


def _feature_payload(compiled: CompiledPlan, simplify: Optional[float]) -> Tuple[str, Tuple[Any, ...]]:
    if simplify is not None:
        geom_expr = (
            "ST_AsGeoJSON(CASE WHEN ST_GeometryType(geom) IN ('POLYGON','MULTIPOLYGON') "
            "THEN ST_SimplifyPreserveTopology(geom, ?) ELSE geom END)"
        )
        params: Tuple[Any, ...] = (float(simplify),)
    else:
        geom_expr = "ST_AsGeoJSON(geom)"
        params = ()
    if compiled.columns:
        props_expr = "to_json(struct_pack({}))".format(
            ", ".join(f"{quote_ident(c)} := {quote_ident(c)}" for c in compiled.columns)
        )
    else:
        props_expr = "'{}'::JSON"
    sql = (
        f"SELECT {geom_expr} AS __geojson_geometry, "
        f"{props_expr} AS __geojson_properties "
        f"FROM ({compiled.sql}) AS q"
    )
    return sql, params + tuple(compiled.params)


def execute_compiled(
    con: Any,
    compiled: CompiledPlan,
    simplify: float = 0.00005,
    answer_layer: str = "layer",
) -> Dict[str, Any]:
    sql, params = _feature_payload(compiled, simplify)
    rows = con.execute(sql, params).fetchall()

    features = []
    for geometry_json, properties_json in rows:
        if geometry_json is None:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": json.loads(geometry_json),
                "properties": json.loads(properties_json) if properties_json else {},
            }
        )

    bbox_sql = (
        "SELECT MIN(ST_XMin(geom)), MIN(ST_YMin(geom)), "
        "MAX(ST_XMax(geom)), MAX(ST_YMax(geom)) "
        f"FROM ({compiled.sql}) AS q"
    )
    box = con.execute(bbox_sql, tuple(compiled.params)).fetchone()
    bbox = [float(v) for v in box] if box and box[0] is not None else None
    leaflet = [[bbox[1], bbox[0]], [bbox[3], bbox[2]]] if bbox else None
    degenerate = bool(bbox and bbox[0] == bbox[2] and bbox[1] == bbox[3])

    return {
        "answer_summary": f"Found {len(features)} matching features in {answer_layer}.",
        "feature_count": len(features),
        "bbox": bbox,  # [min_lon, min_lat, max_lon, max_lat]
        "bbox_leaflet": leaflet,  # [[min_lat, min_lon], [max_lat, max_lon]]
        "bbox_degenerate": degenerate,
        "geojson": {"type": "FeatureCollection", "features": features},
        "returned_sql": compiled.sql,
        "params": list(compiled.params),
    }
