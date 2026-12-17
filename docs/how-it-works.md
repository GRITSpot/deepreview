# How it works

```
git diff ──► changed functions ──► graph lookup (callers · callees · similar functions)
                                         │
                                    context.md
                                         │
                       reviewer(s): contracts → correctness → state → consistency
                                         │
                       verifier: re-checks every candidate against the code
                                         │
                                       report
```

## 1. Index (local, free)

`deepreview.py` walks the repository's files (tracked, plus untracked ones that aren't
gitignored) and runs tree-sitter "tags" queries
on each. That gives every definition (functions, methods, modules) with its line range,
and every call site by name. The result is cached in `.deepreview/index-cache.json`,
keyed by file mtime, so later runs only re-parse what changed. The folder contains its
own `.gitignore`.

Languages are the ones `tree-sitter-language-pack` ships a tags query for: Elixir,
Python, TypeScript/JavaScript, Go, Ruby, Java, Rust and more. Files without a query (for
example `.heex` templates) appear only in the diff.

Skipped by default: lock files, minified and generated files, `dist/`, `build/`,
`vendor/` and `node_modules/` at the repository root, `*.md`, `*.json`, `*.yaml`, `*.yml`,
Helm `*.tpl` templates, and likely secrets (`.env*`, `*.pem`, `*.key`, `*.p12`).
The skill also skips images, audio and fonts. Skipped files are left out of `context.md`;
the skill lists them in `changed-files.txt`. The diff of changed YAML, JSON and Helm
template files goes to `config.diff`, and the reviewer reads other skipped files with git
when they matter.

## 2. Diff and changed functions

The base is the merge-base of your branch with the default branch (the first of
`origin/HEAD`, `origin/main`, `origin/master`, `main`, `master` that exists), so commits
that landed on main after you branched are not reviewed. A base you name is also turned
into a merge-base. Uncommitted and untracked files are included (an untracked file over 200 KB is named but
not inlined); deleted files appear in the diff and are listed as deleted. In a shallow
clone without the merge-base, the diff falls back to the base itself, with a warning.

Each changed line range is mapped to the innermost definition that contains it. Changes
outside any definition become "loose hunks".

## 3. Context

For every changed function, the context holds:

- **the function** in its new version;
- **callers**: call sites of its name elsewhere, with the surrounding function;
- **callees**: definitions of the names it calls. Names with more than 3 candidate
  definitions are skipped, because matching is by name, not by type;
- **similar functions**: definitions whose names share tokens with it, so the reviewer
  can see what sibling code does (validation, broadcasts, error handling).

Plus the diff with 5 lines of context (cut at 60,000 characters, with a note saying so),
and `REVIEW_RULES.md` from the repository root if there is one. The context is capped at
about 45k tokens; functions that don't fit are named so the reviewer can read them.

## 4. Review

The skill runs one reviewer (two when more than 15 functions changed, split by files). It
first checks the change against what it says it does (PR description, commit messages):
a promise the code doesn't keep is a bug. Then four passes in order:

1. **Contracts & callers**: old vs new signature, return values, errors and side effects,
   then every caller and callee. Includes event names, assigns and payload shapes that
   templates, JS hooks, PubSub subscribers, workers or backends read.
2. **Correctness**: trace the code with concrete inputs.
3. **State & data**: validation, transactions, races, idempotency, untrusted params,
   lost or duplicated uploads.
4. **Consistency**: what similar functions do that this one doesn't.

The reviewer can read and grep the repository beyond the context. It returns at most 8
candidates as JSON, each with the evidence lines.

The standalone CLI runs the same four concerns as four API calls ("lenses") sharing a
prompt-cached context: the first one writes the cache, the other three then run in parallel.

When only config changed (YAML, Helm, JSON), there are no functions to graph. The skill
then runs one reviewer on `config.diff` that checks who reads each changed key, what the
change does at runtime (alerts, routes, selectors, zero values), and what is left behind.

## 5. Verify

A separate agent, which did not write the candidates, checks each one against the code.
It rejects anything already handled, impossible, speculative, style-only, or explicitly
accepted by a spec or design document in the change. It merges duplicates and gives each
remaining finding a confidence from 0 to 100. Findings at 70 or above are reported as
confirmed.

## Known limits

- Calls are matched by name. Common names (`handle_event`, `mount`, `render`, `call`,
  `run`, `get`) list unrelated callers; the reviewer prompt tells it to ignore those.
- "Similar" is name-based, so look-alikes with different names are missed.
- It reviews code, not product intent. If a spec in the change accepts a limit, the
  verifier drops findings about it.
