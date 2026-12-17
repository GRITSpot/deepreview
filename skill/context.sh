#!/usr/bin/env bash
# Usage: context.sh [base-ref]
# Run inside a git repo. Builds deepreview's graph context for the current changes
# (committed and uncommitted) against the merge-base of base-ref (default: the remote's
# default branch) and HEAD, and prints the folder holding:
#   context.md        diff + changed functions with callers, callees, similar code
#   stats.txt         what was found per function
#   changed-files.txt every changed file, including types deepreview skips
#   config.diff       the diff of changed YAML, JSON and Helm template files, which context.md leaves out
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

is_config() {
  case "${1##*/}" in
    *.lock | *-lock.json | *-lock.yaml | *-lock.yml) return 1 ;;
    *.yaml | *.yml | *.json | *.tpl) return 0 ;;
  esac
  return 1
}

tracked=()
while IFS= read -r -d '' f; do
  is_config "$f" && tracked+=("$f")
done < <(git diff --no-renames --name-only -z "$base")
untracked=()
while IFS= read -r -d '' f; do
  is_config "$f" && untracked+=("$f")
done < <(git ls-files --others --exclude-standard -z)
: > "$out/config.diff"
if [ ${#tracked[@]} -gt 0 ]; then
  git -c core.quotePath=false --literal-pathspecs diff -M -U5 "$base" -- "${tracked[@]}" >> "$out/config.diff"
fi
if [ ${#untracked[@]} -gt 0 ]; then
  for f in "${untracked[@]}"; do
    git -c core.quotePath=false diff --no-index -U5 -- /dev/null "$f" >> "$out/config.diff" || true
  done
fi
cap() {  # cap <file> <chars> <what>
  if [ "$(wc -c < "$1")" -gt "$2" ]; then
    head -c "$2" "$1" > "$1.tmp"
    printf '\n... %s truncated at %s characters\n' "$3" "$2" >> "$1.tmp"
    mv "$1.tmp" "$1"
  fi
}
cap "$out/config.diff" 80000 "config diff; read the rest with git diff"

# gh can stall on a slow network and macOS has no timeout(1). gh is a Go program and
# ignores SIGALRM, so perl forks it and sends TERM at the deadline.
gh_quiet() {
  GH_PROMPT_DISABLED=1 perl -e '
    $p = fork; if (!$p) { exec @ARGV or exit 127 }
    $SIG{ALRM} = sub { kill "TERM", $p; exit 124 }; alarm 15;
    waitpid $p, 0; exit($? >> 8)' gh "$@" 2>/dev/null || true
}
{
  pr=""
  if command -v gh >/dev/null && command -v perl >/dev/null; then
    if [ -n "${DEEPREVIEW_PR:-}" ]; then
      pr=$(gh_quiet pr view "$DEEPREVIEW_PR" --json title,body --template '# {{.title}}{{"\n\n"}}{{.body}}')
    elif git symbolic-ref -q HEAD >/dev/null; then
      pr=$(gh_quiet pr view --json title,body,state --template '{{if eq .state "OPEN"}}# {{.title}}{{"\n\n"}}{{.body}}{{end}}')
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
  git log --reverse --max-count=50 --format='- %s%n%w(0,2,2)%b' "$base..HEAD"
  commits=$(git rev-list --count "$base..HEAD")
  if [ "$commits" -gt 50 ]; then
    echo "... the $((commits - 50)) oldest of $commits commits are left out; read them with git log"
  fi
} > "$out/intent.md"
cap "$out/intent.md" 20000 "intent"

echo "$out"
