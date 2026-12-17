# Troubleshooting

**Claude doesn't start the skill when I say "deepreview".**
Check that `~/.claude/skills/deepreview/SKILL.md` exists (`ls -l ~/.claude/skills/deepreview`
should show a link to your checkout) and start a new Claude Code session.

**`deepreview: no virtualenv in …; run …/install.sh`.**
The checkout has no virtualenv yet. Run `install.sh` in it, or set `DEEPREVIEW_HOME` to the
checkout that has one.

**`deepreview: no default branch found`.**
The repository has none of `origin/HEAD`, `origin/main`, `origin/master`, `main`, `master`.
Pass a base (`deepreview against origin/develop`), or set the remote's default with
`git remote set-head origin -a`.

**`install.sh` says Python 3.10 or newer is needed.**
On macOS the system `python3` is 3.9. Install a newer one (`brew install python`) and run
the installer again. On Debian or Ubuntu, a failing `python3 -m venv` needs the
`python3-venv` package.

**`No reviewable changes.`**
Only skipped files changed (Markdown, lock files, images, likely secrets such as `.env*`,
generated or vendored files), or nothing changed against the base. Config-only changes
(YAML, JSON, Helm templates) are still reviewed, from `config.diff`. Check `changed-files.txt`
and the base line in it.

**The review includes changes I didn't make.**
The base is wrong, or your branch merged in newer commits from main than your local
`origin/main` knows about. Run `git fetch`; if the PR targets another branch, say
`deepreview against origin/<branch>`.

**A changed function has no callers.**
Calls are matched by name, so dynamic calls (`apply/3`, `send`, PubSub messages, callbacks
called by a framework) aren't found. The reviewer still greps for them.

**Lots of unrelated callers for `handle_event`, `mount`, `render`.**
Expected: these are matched by name across every module. The reviewer is told to ignore them.

**`rg: command not found` (standalone CLI only).**
Install ripgrep (`brew install ripgrep`, or `apt-get install ripgrep`).

**Indexing is slow on the first run.**
The first run parses every file (tracked, and untracked ones that aren't gitignored); later runs only re-parse files whose mtime
changed. Delete `.deepreview/` in the repository to rebuild the cache.
