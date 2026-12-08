"""Write the API's OpenAPI schema for the frontend's generated types.

    python -m app.export_openapi [path]      (default: ../frontend/openapi.json)

`npm run gen:api` in frontend/ runs this and then openapi-typescript. tests/test_batch5.py
fails when the committed file differs from what the code produces, so the UI's types
cannot silently drift from the API."""
from __future__ import annotations

import json
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[2] / "frontend" / "openapi.json"


def render() -> str:
    from .main import app
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    out.write_text(render())
    print(f"wrote {out}")
