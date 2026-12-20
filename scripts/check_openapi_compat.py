"""Check that a generated OpenAPI spec is compatible with the checked-in v1 spec."""

from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "docs" / "openapi-v1.json"


def _removed_items(old: dict, new: dict, prefix: str) -> list[str]:
    errors: list[str] = []
    for key, value in old.items():
        if key not in new:
            errors.append(f"{prefix}.{key}")
            continue
        if isinstance(value, dict) and isinstance(new[key], dict):
            errors.extend(_removed_items(value, new[key], f"{prefix}.{key}"))
    return errors


def check_compatibility(baseline: dict, generated: dict) -> list[str]:
    errors: list[str] = []

    for path, old_path in baseline.get("paths", {}).items():
        new_path = generated.get("paths", {}).get(path)
        if new_path is None:
            errors.append(f"removed path: {path}")
            continue
        for method, old_operation in old_path.items():
            if method not in new_path:
                errors.append(f"removed operation: {method.upper()} {path}")
                continue
            old_required = set(
                parameter.get("name")
                for parameter in old_operation.get("parameters", [])
                if parameter.get("in") == "query" and parameter.get("required")
            )
            new_parameters = new_path[method].get("parameters", [])
            new_required = set(
                parameter.get("name")
                for parameter in new_parameters
                if parameter.get("in") == "query" and parameter.get("required")
            )
            for name in old_required:
                if name not in new_required:
                    errors.append(f"weakened required query parameter: {method.upper()} {path} {name}")

    old_components = baseline.get("components", {}).get("schemas", {})
    new_components = generated.get("components", {}).get("schemas", {})
    for name, old_schema in old_components.items():
        new_schema = new_components.get(name)
        if new_schema is None:
            errors.append(f"removed schema: {name}")
            continue
        for required in old_schema.get("required", []):
            if required not in new_schema.get("required", []):
                errors.append(f"weakened required field: {name}.{required}")
        old_props = old_schema.get("properties", {})
        new_props = new_schema.get("properties", {})
        for prop_name, old_prop in old_props.items():
            new_prop = new_props.get(prop_name)
            if new_prop is None:
                errors.append(f"removed property: {name}.{prop_name}")
                continue
            if old_prop.get("type") and old_prop.get("type") != new_prop.get("type"):
                errors.append(
                    f"changed property type: {name}.{prop_name} "
                    f"{old_prop.get('type')} -> {new_prop.get('type')}"
                )

    return errors


def main() -> int:
    from geoagent.main import app

    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    generated = app.openapi()
    errors = check_compatibility(baseline, generated)
    if errors:
        print("OpenAPI compatibility errors:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("OpenAPI v1 contract is additive-compatible.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
