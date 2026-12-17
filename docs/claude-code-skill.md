# The Claude Code skill

The skill is `skill/SKILL.md`, linked into `~/.claude/skills/deepreview` by the
installer. It tells Claude how to build the context, which subagents to start with which
prompts, and how to write the report.

## When it runs

Only when you name it: "deepreview", "/deepreview", "run deepreview on this". The skill's
description tells Claude that a plain "review this", `/code-review` or a pre-push review
does not trigger it. If you want it in a pre-push routine, name it there.

## Steps

1. `skill/context.sh [base]` writes these files to a temporary folder:
   - `context.md`: the diff and every changed function with callers, callees and similar code;
   - `stats.txt`: one line per changed function with what was found;
   - `changed-files.txt`: every changed file, including the types deepreview skips;
   - `config.diff`: the diff of changed YAML, JSON and Helm template files;
   - `intent.md`: the PR title and description (when `gh` finds a PR for the branch, or
     `DEEPREVIEW_PR=<n>` names one; only an open PR for the branch) and up to 50 commit
     messages.
2. One `general-purpose` subagent reviews (two above 15 changed functions). It first checks
   the code against `intent.md`. When only config changed, it runs in config mode on
   `config.diff` instead.
3. If there are candidates, one more subagent verifies them.
4. Claude writes the report; in diagram mode it draws the flow first.

## Token use

Measured on BEAT81 workout-box PRs with the earlier four-reviewer version: about 100–140k
tokens per reviewer, so 0.5–0.6M per PR. The current version starts one reviewer and only
runs the verifier when there is something to verify, which brings a typical PR to roughly
a quarter of that. Large changes (more than 15 functions) use two reviewers.

The context step is local and uses no tokens.

## Diagram mode

Say "deepreview with diagram" (or "with images", "draw it"). The reviewer also returns
5–10 steps describing how control and data move through the change. Claude draws them as
an SVG flowchart where the visualisation tool is available, or as a Mermaid `flowchart TD`
otherwise. New or changed steps are purple, existing ones gray, and a step with a
confirmed finding gets a red outline.

## Customising

- **Project rules**: put a `REVIEW_RULES.md` at the repository root with what to always
  flag and what never to flag. It goes into the context.
- **Specs**: if the change includes a spec or design document, the reviewer reads it for
  intent and doesn't report limits it accepts.
- **Prompts**: edit `skill/SKILL.md` in your checkout. The reviewer prompt mentions Elixir
  and Phoenix specifics (callbacks, `phx-value` params, PubSub) because that is where it
  was tuned; they are harmless in other languages.
- **Excluded files**: `skill/context.sh` passes extra `--exclude` globs to `deepreview.py`.

## Privacy

The context step runs locally. The review sends the diff and the code the subagents read
to Claude through your normal Claude Code session, like any other Claude Code work in that
repository. Subagents can read gitignored files such as `.envrc` if they decide to, as
Claude Code can in general.
