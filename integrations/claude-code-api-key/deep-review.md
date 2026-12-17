---
description: Deep, graph-context review of the current branch (callers, callees, similar code), then fix confirmed bugs
allowed-tools: Bash(*/.venv/bin/python:*), Bash(git:*), Read, Grep, Glob, Edit
---
Run the deep reviewer on the current changes:

!`rm -f /tmp/deepreview.md /tmp/deepreview.json; "${DEEPREVIEW_HOME:-$HOME/tools/deepreview}/.venv/bin/python" -I "${DEEPREVIEW_HOME:-$HOME/tools/deepreview}/deepreview.py" --out /tmp/deepreview.md --json /tmp/deepreview.json -v; echo "exit=$?"`

Then read /tmp/deepreview.md and /tmp/deepreview.json.

For each finding:
1. Open the cited file/lines and confirm the bug is real in the current code.
2. If real, fix it minimally. If you disagree, say why in one line.

If the report contains a Mermaid diagram, show it to me unchanged.
Finish with a short list: fixed / disputed / skipped. Do not re-run the review more than twice in a row.
