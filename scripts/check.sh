#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export PYTHONDONTWRITEBYTECODE=1

if ! command -v node >/dev/null 2>&1; then
  echo "Error: Node 22+ is required for scripts/check.sh (not found in PATH)." >&2
  exit 1
fi
NODE_MAJOR=$(node -p "process.versions.node.split('.')[0]" 2>/dev/null || echo 0)
NODE_MINOR=$(node -p "process.versions.node.split('.')[1]" 2>/dev/null || echo 0)
if [ "$NODE_MAJOR" -lt 22 ] || { [ "$NODE_MAJOR" -eq 22 ] && [ "$NODE_MINOR" -lt 6 ]; }; then
  echo "Error: Node 22.6+ is required for scripts/check.sh (found $(node -v))." >&2
  exit 1
fi

python3 "$REPO_ROOT/scripts/tree_guard.py" --repo "$REPO_ROOT" -- bash -euo pipefail -c '
  repo="$1"
  echo "==> Checking markdown docs (dashes and links)"
  python3 "$repo/scripts/check_docs.py" --repo "$repo"

  echo "==> Checking repository fact consistency"
  python3 "$repo/scripts/repo_facts.py" --repo "$repo" check

  echo "==> Checking vendored PPC unit5a-v1/ bundle integrity and D18 SVG parity"
  python3 "$repo/scripts/verify_upstream_unit5a.py" --repo "$repo"

  echo "==> Checking vendored PPC unit5a-v2/ domain bundle integrity"
  python3 "$repo/scripts/verify_upstream_unit5a_v2.py" --repo "$repo"

  echo "==> Checking twin specification graph in Relate"
  python3 "$repo/scripts/twin_graph.py" --repo "$repo" check

  echo "==> Running repository pytest suite"
  uv run --no-project --with pydexpi==2.1.0 --with lxml --with pydantic --with pyshacl --with rdflib --with fastapi --with "opentelemetry-api<1.46" --with sqlmodel --with httpx --with rapidfuzz --with hypothesis --with pypdf --with pytest python -m pytest -p no:cacheprovider -q "$repo/tests" --ignore="$repo/tests/e2e" --ignore="$repo/tests/integration"

  echo "==> Taking each guard of the world-bundle reader away once"
  uv run --no-project --with pydexpi==2.1.0 --with lxml --with pydantic --with pyshacl --with rdflib --with fastapi --with "opentelemetry-api<1.46" --with sqlmodel --with httpx --with rapidfuzz --with hypothesis --with pypdf --with pytest python "$repo/scripts/world_bundle_controls.py"
' _ "$REPO_ROOT"

echo "All checks passed."
