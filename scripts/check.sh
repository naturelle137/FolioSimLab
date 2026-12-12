#!/usr/bin/env bash
# Project gate: the same steps CI runs. Parts that do not exist yet are skipped.
set -euo pipefail
cd "$(dirname "$0")/.."

for f in README.md README.en.md AGENTS.md LICENSE docs/vision.md docs/roadmap.md docs/architecture.md; do
  [[ -f $f ]] || { echo "missing $f" >&2; exit 1; }
done

echo "== documentation"
python3 -m unittest discover -s scripts -p test_check_docs.py
python3 scripts/check_docs.py

if [[ -f backend/pyproject.toml ]]; then
  echo "== backend"
  (cd backend && uv sync --frozen --all-extras --no-extra chronos --dev \
    && uv run ruff check . && uv run ruff format --check . \
    && uv run mypy && uv run pytest -q)
fi

if [[ -f frontend/package.json ]]; then
  echo "== frontend"
  if command -v pnpm >/dev/null; then pnpm=(pnpm); else pnpm=(corepack pnpm); fi
  (cd frontend && "${pnpm[@]}" install --frozen-lockfile \
    && "${pnpm[@]}" lint && "${pnpm[@]}" typecheck \
    && "${pnpm[@]}" test && "${pnpm[@]}" build && "${pnpm[@]}" e2e)
fi
echo "gate ok"
