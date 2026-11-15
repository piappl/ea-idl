"""Print the UI's OpenAPI schema (the TypeScript client is generated from it)."""

from __future__ import annotations

import json

from eaedit.mcp.models import Models
from eaedit.ui.app import create_app


def main() -> None:
    print(json.dumps(create_app(Models(), "x").openapi(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
