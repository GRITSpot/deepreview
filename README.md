# deepreview

A bug-finding code reviewer that looks at a change together with the code around it.
For every changed function it finds the callers, the callees and similar functions
elsewhere in the repository. It hands that context to a reviewer, and then a second
agent checks each finding against the code before anything is reported.

You can run it two ways:

| | Claude Code skill (recommended) | Standalone CLI |
|---|---|---|
| Needs an Anthropic API key | no: runs on your Claude plan | yes |
| How you start it | say "deepreview" in Claude Code | `python deepreview.py` |
| Reviewers | 1 reviewer (2 for big changes) + 1 verifier, as subagents | 4 parallel "lenses" + verifier via the API |
| Good for | reviewing your branch before you push | CI on every PR, other editors and agents |

Both use the same local step: a tree-sitter index of the repository, built on your
machine for free and cached in `.deepreview/` (self-ignored by git).

## Getting started (5 minutes)

**1. Install**

```bash
git clone git@github.com:GRITSpot/deepreview.git ~/tools/deepreview
```

```bash
~/tools/deepreview/install.sh
```

This needs `git` and `python3`. It installs `ripgrep` with Homebrew if it is missing,
creates `.venv` in the checkout, and links the skill into `~/.claude/skills/deepreview`.
If you already had a folder there, it is moved to a `.bak.<timestamp>` folder first.

**2. Check it**

From inside any repository with a branch or uncommitted changes:

```bash
~/.claude/skills/deepreview/context.sh
```

It prints a temporary folder. `stats.txt` in it lists the changed functions and how many
callers, callees and similar functions were found for each. That step costs nothing.

**3. Review**

Open Claude Code in the repository and say:

> deepreview

Claude builds the context, runs the reviewer and the verifier, and reports the confirmed
bugs with file links, a concrete failure scenario and a suggested fix. It does not edit
code unless you then ask it to fix something.

Other ways to ask:

- `deepreview against origin/release-1.2`: review against another base.
- `deepreview with diagram`: also draws how control and data flow through the change,
  with the changed steps highlighted.

The skill only runs when you name it. "Review this", `/code-review` and other review
requests don't start it.

**4. Update**

```bash
git -C ~/tools/deepreview pull
```

The skill is a symlink into the checkout, so a pull updates it.

## Documentation

- [Getting started](docs/getting-started.md): install, first run, how to read the report.
- [How it works](docs/how-it-works.md): the index, the context, the review and verify steps.
- [Claude Code skill](docs/claude-code-skill.md): triggering, diagram mode, token use, customising.
- [Standalone CLI and CI](docs/standalone-cli.md): API-key mode, options, GitHub Action.
- [Troubleshooting](docs/troubleshooting.md)

## Repository layout

```
deepreview.py              the indexer, context builder and (with an API key) the reviewer
skill/SKILL.md             the Claude Code skill: steps and prompts for reviewer and verifier
skill/context.sh           builds the context for the skill (no API key)
install.sh                 venv + skill symlink
requirements.txt           tree-sitter packages for the local step
integrations/github/       GitHub Action for the standalone CLI
integrations/claude-code-api-key/  slash command that runs the CLI with an API key
tests/mock_run.py          runs the whole CLI pipeline against a fake API client
```
