#!/usr/bin/env bash
# Rebuild the web app into a temp dir and compare with the committed bundle.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
npm --prefix web run build --silent -- --outDir "$tmp/static" --emptyOutDir >/dev/null
if ! diff -r "$tmp/static" src/eaedit/ui/static >/dev/null; then
  echo "bundle out of date: run npm --prefix web run build and stage src/eaedit/ui/static"
  exit 1
fi
