#!/usr/bin/env bash
# Regenerate the UI's OpenAPI schema into a temp file and compare with the committed web/src/api/openapi.json.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
uv run python -m eaedit.ui.openapi >"$tmp"
if ! diff -q "$tmp" web/src/api/openapi.json >/dev/null; then
  echo "openapi.json out of date: run uv run python -m eaedit.ui.openapi > web/src/api/openapi.json && npm --prefix web run gen:api"
  exit 1
fi
