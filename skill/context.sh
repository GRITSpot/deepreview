#!/usr/bin/env bash
# Usage: context.sh [base-ref]
# Run inside a git repo. Builds deepreview's graph context for the current changes
# (committed and uncommitted) against the merge-base of base-ref (default: the remote's
# default branch) and HEAD, and prints the folder holding:
#   context.md        diff + changed functions with callers, callees, similar code
#   stats.txt         what was found per function
#   changed-files.txt every changed file, including types deepreview skips
#   config.diff       the diff of changed config files (YAML, JSON, TOML, Helm templates), which context.md leaves out
#   intent.md         what the change says it does: the PR title and description if gh finds one, and the commit messages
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

config_globs=('*.yaml' '*.yml' '*.json' '*.toml' '*.tpl' '*.tf' '*.ini' '*.conf' '*.properties')
config_files=()
while IFS= read -r f; do
  case "$f" in *lock*) continue ;; esac
  for g in "${config_globs[@]}"; do
    # shellcheck disable=SC2254
    case "$f" in $g) config_files+=("$f"); break ;; esac
  done
done < <(git -c core.quotePath=false diff --name-only "$base"; git -c core.quotePath=false ls-files --others --exclude-standard)
: > "$out/config.diff"
if [ ${#config_files[@]} -gt 0 ]; then
  for f in "${config_files[@]}"; do
    if git ls-files --error-unmatch -- "$f" >/dev/null 2>&1 || git cat-file -e "$base:$f" 2>/dev/null; then
      git --literal-pathspecs diff -U5 "$base" -- "$f" >> "$out/config.diff"
    elif [ -f "$f" ]; then
      git diff --no-index -U5 -- /dev/null "$f" >> "$out/config.diff" || true
    fi
  done
fi
if [ "$(wc -c < "$out/config.diff")" -gt 80000 ]; then
  head -c 80000 "$out/config.diff" > "$out/config.tmp"
  printf '\n... config diff truncated at 80,000 characters; read the rest with git diff\n' >> "$out/config.tmp"
  mv "$out/config.tmp" "$out/config.diff"
fi

{
  pr=""
  if command -v gh >/dev/null; then
    if [ -n "${DEEPREVIEW_PR:-}" ]; then
      pr=$(GH_PROMPT_DISABLED=1 gh pr view "$DEEPREVIEW_PR" --json title,body --template '# {{.title}}{{"\n\n"}}{{.body}}' 2>/dev/null || true)
    elif git symbolic-ref -q HEAD >/dev/null; then
      pr=$(GH_PROMPT_DISABLED=1 gh pr view --json title,body --template '# {{.title}}{{"\n\n"}}{{.body}}' 2>/dev/null || true)
    fi
  fi
  if [ -n "$pr" ]; then
    echo "## Pull request"
    echo
    echo "$pr"
    echo
  fi
  echo "## Commit messages"
  echo
  git log --reverse --format='- %s%n%w(0,2,2)%b' "$base..HEAD"
} > "$out/intent.md"

echo "$out"
