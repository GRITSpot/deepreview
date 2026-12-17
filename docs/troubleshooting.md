# Troubleshooting

**Claude doesn't start the skill when I say "deepreview".**
Check that `~/.claude/skills/deepreview/SKILL.md` exists (`ls -l ~/.claude/skills/deepreview`
should show a link to your checkout) and start a new Claude Code session.

**`context.sh` fails with `.venv/bin/python: No such file or directory`.**
The checkout has no virtualenv yet. Run `install.sh` in it, or set `DEEPREVIEW_HOME` to the
checkout that has one.

**`No reviewable changes.`**
Everything that changed is a skipped type (`*.md`, `*.json`, `*.yaml`, lock files, images),
or there are no changes against the base. Check `changed-files.txt` and the base line in it.

**The review includes changes I didn't make.**
The base is wrong. The default is the merge-base with `origin/HEAD`; if the PR targets
another branch, say `deepreview against origin/<branch>`. Run `git fetch` if your
`origin` refs are old.

**A changed function has no callers.**
Calls are matched by name, so dynamic calls (`apply/3`, `send`, PubSub messages, callbacks
called by a framework) aren't found. The reviewer still greps for them.

**Lots of unrelated callers for `handle_event`, `mount`, `render`.**
Expected: these are matched by name across every module. The reviewer is told to ignore them.

**`rg: command not found`.**
Install ripgrep (`brew install ripgrep`, or `apt-get install ripgrep`).

**Indexing is slow on the first run.**
The first run parses every tracked file; later runs only re-parse files whose mtime
changed. Delete `.deepreview/` in the repository to rebuild the cache.
