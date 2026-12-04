#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export PYTHONDONTWRITEBYTECODE=1

python3 "$REPO_ROOT/scripts/tree_guard.py" --repo "$REPO_ROOT" -- bash -euo pipefail -c '
  repo="$1"
  echo "==> Checking markdown docs (dashes and links)"
  python3 "$repo/scripts/check_docs.py" --repo "$repo"

  echo "==> Checking repository fact consistency"
  python3 "$repo/scripts/repo_facts.py" --repo "$repo" check

  echo "==> Checking twin specification graph in Relate"
  python3 "$repo/scripts/twin_graph.py" --repo "$repo" check

  echo "==> Running repository pytest suite"
  uv run --no-project --with pydexpi==2.1.0 --with lxml --with pydantic --with pyshacl --with rdflib --with fastapi --with "opentelemetry-api<1.46" --with sqlmodel --with httpx --with rapidfuzz --with hypothesis --with pypdf --with pytest python -m pytest -p no:cacheprovider -q "$repo/tests" --ignore="$repo/tests/e2e"
' _ "$REPO_ROOT"

echo "All checks passed."
