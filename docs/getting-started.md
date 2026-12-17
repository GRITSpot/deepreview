# Getting started

## What you need

- macOS or Linux with `git` and Python 3.10 or newer (on macOS: `brew install python`;
  the system `python3` 3.9 is too old)
- [Claude Code](https://claude.com/claude-code), for the skill

No Anthropic API key is needed for the skill. The review runs as subagents in your
Claude Code session and counts against your Claude plan.

## Install

```bash
git clone git@github.com:GRITSpot/deepreview.git ~/tools/deepreview
```

```bash
~/tools/deepreview/install.sh
```

The installer:

1. creates `~/tools/deepreview/.venv` with `tree-sitter` and `tree-sitter-language-pack`;
2. links `~/.claude/skills/deepreview` to `~/tools/deepreview/skill`. An existing folder
   at that path is moved to `~/.claude/skill-backups/deepreview.<timestamp>` first, outside
   the skills folder, so Claude Code doesn't load two deepreview skills.

You can clone anywhere: the skill finds its checkout through the symlink. To point it at
another checkout, set `DEEPREVIEW_HOME`.

Restart Claude Code, or open a new session, so it picks up the skill.

## Your first review

1. Check out a branch with changes, or leave changes uncommitted. Both are reviewed.
2. Optionally, look at the free context step first:

   ```bash
   ~/.claude/skills/deepreview/context.sh
   cat <printed folder>/stats.txt
   ```

   Example:

   ```
   [context] base=3e2dec161…, 11 files, 26 changed functions, 40 loose hunks, complex=True
     lib/beat_box/workouts/x.ex:120 build_logs: 3(+0) callers, 4 callees, 2 similar [build_result, build_entry]
   ```

   "Loose hunks" are changes outside a function (tests, templates, config). The reviewer
   still reads them in the diff, but has no graph context for them.

3. In Claude Code, inside the repository, say **deepreview**.

Claude tells you the base, the number of files and functions, and how many reviewers it
starts, then reports back after a few minutes.

## Reading the report

Each confirmed finding has:

- a severity (high, medium, low) and a one-line title;
- a link to the file and line;
- what goes wrong, as a concrete scenario;
- a suggested fix.

Below that you get the findings the verifier kept but below the confidence cutoff (70),
how many candidates were rejected and why, and which changed files had no graph context.

"No confirmed bugs" is a normal result. Most changes have none, and the verifier is there
to keep false alarms out.

When there are findings, Claude asks whether to fix them. Nothing is edited until you say so.

## Options when you ask

| You say | What happens |
|---|---|
| `deepreview` | review the current branch + uncommitted changes against the merge-base with the default branch |
| `deepreview against <ref>` | diff against the merge-base of `<ref>` and your branch, e.g. for a PR into a release branch |
| `deepreview with diagram` | also draw the flow of the change; changed steps in purple, a step with a finding outlined in red |

To review a merged or someone else's PR, check its head out in a worktree and point the
base at the commit before it:

```bash
git worktree add /tmp/pr-review <head-sha>
```

Then open Claude Code in `/tmp/pr-review` and say `deepreview against <base-sha>`.

## Next

- [How it works](how-it-works.md)
- [Claude Code skill](claude-code-skill.md): cost, triggering, adjusting the prompts
- [Standalone CLI and CI](standalone-cli.md)
