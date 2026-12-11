#!/usr/bin/env bash
# PostToolUse hook for Edit/Write: format the file that was just changed, then
# type-check it. Formatter output is silent; type errors go to stderr with exit 2
# so Claude sees them and fixes them.
#   *.py                      -> ruff format, mypy (that file)
#   web/**.{ts,tsx,css,json}  -> prettier --write; tsc for ts/tsx (whole web project)
set -uo pipefail

root="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
f=$(jq -r '.tool_input.file_path // .tool_response.filePath // empty')
[ -n "$f" ] && [ -f "$f" ] || exit 0
case "$f" in "$root"/*) rel="${f#"$root"/}" ;; *) exit 0 ;; esac   # outside the project
cd "$root" || exit 0

problems=""
case "$rel" in
  *.py)
    uv run --quiet ruff format --quiet "$rel" >/dev/null 2>&1
    # mypy also reports errors in imported modules; keep only this file's
    out=$(uv run --quiet mypy --no-error-summary "$rel" 2>&1 | grep -F "$rel:")
    [ -n "$out" ] && problems="mypy:
$out"
    ;;
  web/*.ts|web/*.tsx|web/*.css|web/*.json)
    case "$rel" in web/node_modules/*|web/.next/*|web/test-results/*|web/package-lock.json) exit 0 ;; esac
    (cd web && npx --no-install prettier --write --log-level warn "${rel#web/}") >/dev/null 2>&1
    case "$rel" in *.ts|*.tsx)
      out=$(cd web && npx --no-install tsc --noEmit --pretty false 2>&1) || problems="tsc:
$out" ;;
    esac
    ;;
esac

if [ -n "$problems" ]; then
  printf 'Type errors after editing %s:\n%s\n' "$rel" "$problems" >&2
  exit 2
fi
exit 0
