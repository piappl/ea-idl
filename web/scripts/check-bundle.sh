#!/usr/bin/env bash
# Rebuild the web app into a temp dir and compare with the committed bundle.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ ! -d web/node_modules ]; then
  echo "web/node_modules missing: run npm --prefix web ci"
  exit 1
fi
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# Call vite directly (not the npm build script) so the committed dir is never an output target.
(cd web && npx --no-install vite build --outDir "$tmp/static" --emptyOutDir >/dev/null)
rc=0
diff -r "$tmp/static" src/eaedit/ui/static >"$tmp/diff.txt" 2>&1 || rc=$?
if [ "$rc" -eq 1 ]; then
  echo "bundle out of date: run npm --prefix web run build and stage src/eaedit/ui/static"
  exit 1
elif [ "$rc" -ne 0 ]; then
  cat "$tmp/diff.txt"
  exit 2
fi
