#!/usr/bin/env bash
# Usage: context.sh [base-ref]
# Run inside a git repo. Builds deepreview's graph context for the current changes
# (committed and uncommitted) and prints the folder holding:
#   context.md        diff + changed functions with callers, callees, similar code
#   stats.txt         what was found per function
#   changed-files.txt every changed file, including types deepreview skips
set -euo pipefail

# The installer symlinks this file into ~/.claude/skills, so resolve the link to find the checkout.
self=$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$0")
DR="${DEEPREVIEW_HOME:-$(cd "$(dirname "$self")/.." && pwd)}"

root=$(git rev-parse --show-toplevel)
cd "$root"
if [ $# -ge 1 ] && [ -n "$1" ]; then
  base="$1"
else
  default=$(git symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || echo origin/main)
  git fetch -q origin "${default#origin/}" 2>/dev/null || true
  base=$(git merge-base "$default" HEAD)
fi

out=$(mktemp -d "${TMPDIR:-/tmp}/deepreview.XXXXXX")
excludes=()
for g in '*.png' '*.jpg' '*.jpeg' '*.gif' '*.webp' '*.ico' '*.pdf' '*.mp3' '*.wav' '*.mp4' '*.woff' '*.woff2' '*.ttf'; do
  excludes+=(--exclude "$g")
done
"$DR/.venv/bin/python" -I "$DR/deepreview.py" --base "$base" --dry-run --show-context -v "${excludes[@]}" \
  > "$out/context.md" 2> "$out/stats.txt"
{
  echo "base: $base ($(git log -1 --format='%h %s' "$base"))"
  git diff --name-status "$base"
  git ls-files --others --exclude-standard | sed 's/^/??\t/'
} > "$out/changed-files.txt"
echo "$out"
