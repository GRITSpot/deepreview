# Standalone CLI and CI

`deepreview.py` can do the whole review itself through the Anthropic API. Use this for CI,
or from editors and agents other than Claude Code.

## Setup

```bash
~/tools/deepreview/install.sh --api
```

This also installs `ripgrep` with Homebrew, which the reviewers' grep tool uses; on Linux,
install it first (`apt-get install ripgrep`).

```bash
export ANTHROPIC_API_KEY=...
```

## Run

```bash
~/tools/deepreview/.venv/bin/python ~/tools/deepreview/deepreview.py --dry-run -v
```

Free: shows the context found and a cost estimate.

```bash
~/tools/deepreview/.venv/bin/python ~/tools/deepreview/deepreview.py --out review.md --json findings.json
```

Reviews the current branch and uncommitted changes against the merge-base with the
first of `origin/HEAD`, `origin/main`, `origin/master`, `main`, `master`. It exits with
code `2` when it finds a high-severity bug, so it can gate a pre-push hook or a CI job.
If the verifier fails or its answer can't be read, the report lists the unverified
candidates instead of a clean result, and it names any review lens that failed. With no
reviewable changes it still writes `--out` and `--json`, so an old report is never left in place.

## Options

| flag | default | notes |
|---|---|---|
| `--base` | the default branch | any ref; without `--committed-only` the diff is against its merge-base with HEAD |
| `--committed-only` | off | ignore uncommitted changes; diffs `base...HEAD` (CI mode) |
| `--model` | `claude-sonnet-5-5` | reviewers and diagram; env `DEEPREVIEW_MODEL` |
| `--verify-model` | `claude-sonnet-5-5` | `claude-opus-5-5` gives fewer false alarms; env `DEEPREVIEW_VERIFY_MODEL` |
| `--lenses` | all 4 | comma-separated: `correctness,contracts,state_security,consistency`; fewer is cheaper |
| `--max-tool-turns` | 4 | how far each reviewer may search |
| `--min-confidence` | 70 | cutoff after verification |
| `--rules` | `REVIEW_RULES.md` | team rules file, read from the repository root |
| `--exclude` | | extra glob to skip, repeatable |
| `--force-diagram` / `--no-diagram` | auto | a Mermaid diagram is added for complex changes |
| `--out` | stdout | report file |
| `--json` | | findings file; nothing is written without it |
| `--post <PR>` | | post the report as a PR comment with `gh` |
| `--dry-run`, `--show-context` | | no API calls; print stats, estimate, and optionally the context |

## Cost (Sonnet 5.5 list prices)

| PR size | context | estimated cost | wall time |
|---|---|---|---|
| small (1–3 functions) | 2–12k tokens | $0.20–0.25 | 2–3 min |
| medium (5–15 functions) | 20–50k tokens | $0.30–0.50 | 3–4 min |
| large (context capped at ~45k) | | $0.50–0.80 | 4–5 min |

Prices are in `PRICES` at the top of `deepreview.py`; `--dry-run` uses them for the estimate.

## GitHub Action

`integrations/github/deepreview.yml` reviews every non-draft PR and posts the report as a
comment. To use it in a repository:

1. copy the workflow to `.github/workflows/deepreview.yml`;
2. copy `deepreview.py` into the repository at `tools/deepreview.py`, as the workflow
   expects. Checking this repository out in a step instead needs a token that can read
   it: the job's default `GITHUB_TOKEN` can't read another private repository;
3. add an `ANTHROPIC_API_KEY` repository secret.

## Slash command with an API key

`integrations/claude-code-api-key/deep-review.md` is a Claude Code slash command that runs
the CLI and then fixes the confirmed findings. Copy it to `~/.claude/commands/` only if
you have an API key; otherwise use the skill.

## Tests

```bash
~/tools/deepreview/.venv/bin/python -I ~/tools/deepreview/tests/mock_run.py
```

Runs the whole pipeline on a small generated repository against a fake API client: a
normal review, a reviewer that uses up its tool budget, and a verifier answer that can't
be read.
