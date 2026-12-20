"""Dump the versioned OpenAPI contract to docs/openapi-v1.json.

CI diffs future specs against this checked-in file additively; no live API
server or developer environment is needed to generate types or run the diff.
"""

import json
from pathlib import Path

from geoagent.main import app

OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "openapi-v1.json"


def main() -> None:
    spec = app.openapi()
    OUTPUT.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(OUTPUT)


if __name__ == "__main__":
    main()
