#!/usr/bin/env bash
# Usage: ./install.sh [--api]
#   Creates .venv in this checkout and links the Claude Code skill into ~/.claude/skills/deepreview.
#   --api also installs the anthropic package and ripgrep, for the standalone CLI that needs ANTHROPIC_API_KEY.
set -euo pipefail
cd "$(dirname "$0")"
here=$(pwd)
api=false
[ "${1:-}" = "--api" ] && api=true

for tool in git python3; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }
done
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "deepreview needs Python 3.10 or newer; python3 is $(python3 -V 2>&1). On macOS: brew install python" >&2
  exit 1
fi
if $api && ! command -v rg >/dev/null; then
  if command -v brew >/dev/null; then brew install ripgrep; else echo "missing: ripgrep (rg)" >&2; exit 1; fi
fi

if ! python3 -m venv .venv; then
  echo "creating the virtualenv failed; on Debian/Ubuntu install python3-venv" >&2
  exit 1
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
if $api; then
  .venv/bin/pip install -q anthropic
fi

chmod +x skill/context.sh
skills="$HOME/.claude/skills"
target="$skills/deepreview"
mkdir -p "$skills"
# Claude Code loads every folder under ~/.claude/skills, so a backup there would be a second deepreview skill.
if [ -e "$target" ] && [ ! -L "$target" ]; then
  backups="$HOME/.claude/skill-backups"
  mkdir -p "$backups"
  backup="$backups/deepreview.$(date +%Y%m%d%H%M%S)"
  mv "$target" "$backup"
  echo "moved the existing skill folder to $backup"
fi
ln -sfn "$here/skill" "$target"

echo "installed: $target -> $here/skill"
echo "try it: in Claude Code, inside a repo with changes, say \"deepreview\""
