#!/usr/bin/env bash
# Build the function's files in build/lambda: the server, its runtime dependencies (not the
# eval's) for Linux on arm64, (its config rides inside the package). `aws cloudformation package` zips and uploads it.
set -euo pipefail
cd "$(dirname "$0")/.."
out=build/lambda
rm -rf "$out"
mkdir -p "$out/deps" "$out/src"
uv export --frozen --no-default-groups --no-emit-project --format requirements-txt \
  --output-file build/requirements.txt >/dev/null
uv pip install --requirement build/requirements.txt --target "$out/deps" \
  --python-platform aarch64-manylinux_2_28 --python-version 3.12 --only-binary :all: --quiet
cp -R src/fhir_over_mcp "$out/src/"
cp deploy/run.sh "$out/run.sh"
chmod 755 "$out/run.sh"
find "$out" -name __pycache__ -type d -prune -exec rm -rf {} +
du -sh "$out"
