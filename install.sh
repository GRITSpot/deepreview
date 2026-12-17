#!/usr/bin/env bash
# Usage: ./install.sh [--api]
#   Creates .venv in this checkout and links the Claude Code skill into ~/.claude/skills/deepreview.
#   --api also installs the anthropic package, for the standalone CLI that needs ANTHROPIC_API_KEY.
set -euo pipefail
cd "$(dirname "$0")"
here=$(pwd)

for tool in git python3; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
if ! command -v rg >/dev/null; then
  if command -v brew >/dev/null; then brew install ripgrep; else echo "missing: ripgrep (rg)" >&2; exit 1; fi
fi

python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
if [ "${1:-}" = "--api" ]; then
  .venv/bin/pip install -q anthropic
fi

chmod +x skill/context.sh
skills="$HOME/.claude/skills"
target="$skills/deepreview"
mkdir -p "$skills"
if [ -e "$target" ] && [ ! -L "$target" ]; then
  backup="$target.bak.$(date +%Y%m%d%H%M%S)"
  mv "$target" "$backup"
  echo "moved the existing skill folder to $backup"
fi
ln -sfn "$here/skill" "$target"

echo "installed: $target -> $here/skill"
echo "try it: in Claude Code, inside a repo with changes, say \"deepreview\""
