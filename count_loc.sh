#!/usr/bin/env bash
# Count lines of code in the project (excluding venvs, node_modules, .git, dist, build).

set -e
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Exclude: venvs, site-packages, node_modules, .git, __pycache__, dist, build
exclude_paths() {
  find "$@" -type f \
    ! -path "./.venv/*" \
    ! -path "./.venv-py39/*" \
    ! -path "*site-packages*" \
    ! -path "*node_modules*" \
    ! -path "./.git/*" \
    ! -path "*/__pycache__/*" \
    ! -path "*/dist/*" \
    ! -path "*/build/*" \
    2>/dev/null
}

count_lines() {
  local total=0
  while IFS= read -r f; do
    [ -z "$f" ] && continue
    total=$((total + $(wc -l < "$f" 2>/dev/null || echo 0)))
  done
  echo "$total"
}

echo "=== Lines of code (source only) ==="
echo ""

TOTAL=0
for ext in py js jsx ts tsx cjs mjs css sql yaml yml sh; do
  n=$(exclude_paths . -name "*.$ext" | count_lines)
  [ "$n" -gt 0 ] && printf "  .%-6s %6s\n" "$ext" "$n" && TOTAL=$((TOTAL + n))
done

echo "  ─────────────"
printf "  TOTAL   %6s\n" "$TOTAL"
echo ""
echo "Excluded: .venv, .venv-py39, site-packages, node_modules, .git, __pycache__, dist, build"
