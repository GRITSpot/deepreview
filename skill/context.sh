#!/usr/bin/env bash
# Usage: context.sh [base-ref]
# Run inside a git repo. Builds deepreview's graph context for the current changes
# (committed and uncommitted) against the merge-base of base-ref (default: the remote's
# default branch) and HEAD, and prints the folder holding:
#   context.md        diff + changed functions with callers, callees, similar code
#   stats.txt         what was found per function
#   changed-files.txt every changed file, including types deepreview skips
set -euo pipefail

# The installer symlinks the skill folder into ~/.claude/skills, so resolve the link to find the checkout.
self=$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$0")
DR="${DEEPREVIEW_HOME:-$(cd "$(dirname "$self")/.." && pwd)}"
if [ ! -x "$DR/.venv/bin/python" ]; then
  echo "deepreview: no virtualenv in $DR; run $DR/install.sh" >&2
  exit 1
fi

root=$(git rev-parse --show-toplevel)
cd "$root"
if [ $# -ge 1 ] && [ -n "$1" ]; then
  ref="$1"
else
  ref=""
  for cand in "$(git symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || true)" \
              origin/main origin/master main master; do
    if [ -n "$cand" ] && git rev-parse --verify -q "$cand" >/dev/null; then
      ref="$cand"
      break
    fi
  done
  if [ -z "$ref" ]; then
    echo "deepreview: no default branch found; pass a base: context.sh <ref>" >&2
    exit 1
  fi
  case "$ref" in
    origin/*) GIT_TERMINAL_PROMPT=0 git fetch -q origin "${ref#origin/}" 2>/dev/null || true ;;
  esac
fi
if ! git rev-parse --verify -q "$ref^{commit}" >/dev/null; then
  echo "deepreview: unknown ref $ref" >&2
  exit 1
fi
if ! base=$(git merge-base "$ref" HEAD 2>/dev/null); then
  echo "deepreview: no merge-base between $ref and HEAD (shallow clone?); diffing against $ref itself" >&2
  base=$(git rev-parse "$ref^{commit}")
fi

out=$(mktemp -d "${TMPDIR:-/tmp}/deepreview.XXXXXX")
excludes=()
for g in '*.png' '*.jpg' '*.jpeg' '*.gif' '*.webp' '*.ico' '*.pdf' '*.mp3' '*.wav' '*.mp4' '*.woff' '*.woff2' '*.ttf'; do
  excludes+=(--exclude "$g")
done
if ! "$DR/.venv/bin/python" -I "$DR/deepreview.py" --base "$base" --dry-run --show-context -v "${excludes[@]}" \
  > "$out/context.md" 2> "$out/stats.txt"; then
  echo "deepreview: building the context failed:" >&2
  cat "$out/stats.txt" >&2
  exit 1
fi
grep -v -e '^context ≈' -e '^estimated ' "$out/stats.txt" > "$out/stats.tmp" || true
mv "$out/stats.tmp" "$out/stats.txt"
{
  echo "base: $base ($ref, $(git log -1 --format='%h %s' "$base"))"
  git -c core.quotePath=false diff --name-status "$base"
  git -c core.quotePath=false ls-files --others --exclude-standard | sed 's/^/??	/'
} > "$out/changed-files.txt"
echo "$out"
