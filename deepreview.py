#!/usr/bin/env python3
"""
deepreview - a Greptile-style, graph-context code reviewer you run yourself.

Pipeline
  1. index    : tree-sitter "tags" queries -> definitions + call sites for every file (local, free, cached)
  2. diff     : git diff -> changed functions
  3. context  : for each changed function, pull callers, callees and similar functions from the graph
  4. review   : N focused "lens" reviewers in parallel (shared, prompt-cached context; can grep/read more)
  5. verify   : one verifier re-checks every finding against the code and drops what it can't confirm
  6. diagram  : if the change is complex, a Mermaid diagram of the changed flow
  7. report   : markdown (+ JSON), optional PR comment, token/cost table

Usage
  python deepreview.py                       # review current branch vs its merge-base with the default branch
  python deepreview.py --base main --out review.md
  python deepreview.py --dry-run             # no LLM calls: shows context + token/cost estimate
  python deepreview.py --post 123            # post the report as a comment on PR #123 (needs gh)

Needs: git, ripgrep (rg), pip install anthropic tree-sitter tree-sitter-language-pack
Env:   ANTHROPIC_API_KEY
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

# ----------------------------------------------------------------------------- config

DEFAULT_MODEL = "claude-sonnet-5-5"     # lens reviewers + diagram
DEFAULT_VERIFY_MODEL = "claude-sonnet-5-5"  # use claude-opus-5-5 for higher precision

# USD per million tokens: (input, output, cache_write_5m, cache_read). Edit if prices change.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
}

DEFAULT_EXCLUDES = [
    "*.lock", "*lock.json", "*.min.js", "*.map", "*.snap", "*.svg", "*.pb.go", "*_pb2.py",
    "*.generated.*", "dist/*", "build/*", "vendor/*", "node_modules/*", "*.md", "*.json", "*.yaml", "*.yml",
    ".env*", "*/.env*", "*.pem", "*.key", "*.p12", "*.tpl",
]
MAX_UNTRACKED_BYTES = 200_000

LENSES = {
    "correctness": (
        "LOGIC & CORRECTNESS. Trace the changed code line by line with concrete inputs. Look for: wrong conditions, "
        "inverted checks, off-by-one, wrong variable used, unhandled None/null/undefined/empty, integer/float/rounding "
        "issues, wrong units, exceptions that escape, early returns that skip required work, async/await mistakes, "
        "mutation of shared objects, broken loop logic."
    ),
    "contracts": (
        "CONTRACTS & CALLERS (the most important lens). For every changed function, compare OLD vs NEW behaviour: "
        "signature, return type/shape, possible return values (e.g. now returns None instead of raising), thrown "
        "errors, side effects, units, ordering, defaults. Then check EVERY caller shown (and grep for more) to see "
        "whether it still works with the new behaviour. Also check callees: is the changed code using them correctly "
        "(arguments, return values, errors)?"
    ),
    "state_security": (
        "STATE, DATA & SECURITY. Look for: missing validation/authorization that sibling code performs, injection, "
        "secrets in code/logs, data written but not read back the same way, missing transactions, partial updates on "
        "failure, race conditions, resource leaks (files, connections, locks), caching/invalidation bugs, "
        "idempotency problems, timezone issues."
    ),
    "consistency": (
        "CONSISTENCY WITH THE CODEBASE. Compare the changed code with the SIMILAR functions shown (and grep for "
        "others). If siblings do something this code doesn't (validate input, emit an event, invalidate a cache, "
        "check permissions, handle an error, log/metric, update a related record), that is probably a bug. Also: "
        "renamed/moved things with stale references, config keys or enum values used inconsistently."
    ),
}

# ----------------------------------------------------------------------------- utils


def sh(args: list[str], cwd: str | None = None, check: bool = True) -> str:
    r = subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


GIT_DIFF = ["git", "--literal-pathspecs", "-c", "core.quotePath=false", "diff", "--no-color", "--no-ext-diff",
            "--src-prefix=a/", "--dst-prefix=b/"]


def git_files(root: Path, *args: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", *args], cwd=str(root), capture_output=True, check=True,
                         encoding="utf-8", errors="surrogateescape").stdout
    return [f for f in out.split("\0") if f]


def est_tokens(text: str) -> int:
    return int(len(text) / 3.5)


def ident_tokens(name: str) -> set[str]:
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).replace("_", " ").replace("-", " ").lower().split()
    return {p for p in parts if len(p) > 1}


def numbered(lines: list[str], start: int, max_lines: int) -> str:
    out = [f"{start + i:>5}| {l}" for i, l in enumerate(lines[:max_lines])]
    if len(lines) > max_lines:
        out.append(f"      ... ({len(lines) - max_lines} more lines, use read_file to see them)")
    return "\n".join(out)


# ----------------------------------------------------------------------------- 1. index


@dataclass
class Def:
    name: str
    kind: str
    file: str
    start: int  # 1-based inclusive
    end: int
    calls: set[str] = field(default_factory=set)

    @property
    def key(self) -> str:
        return f"{self.file}:{self.name}:{self.start}"


class Index:
    FUNC_KINDS = {"function", "method", "constructor"}

    def __init__(self, root: Path, excludes: list[str], verbose: bool = False):
        self.root = root
        self.excludes = excludes
        self.verbose = verbose
        self.defs: list[Def] = []
        self.by_name: dict[str, list[Def]] = {}
        self.callers_of: dict[str, list[Def]] = {}
        self.lines_cache: dict[str, list[str]] = {}
        self._parsers: dict[str, tuple] = {}

    def excluded(self, path: str) -> bool:
        return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(os.path.basename(path), g) for g in self.excludes)

    def lines(self, path: str) -> list[str]:
        if path not in self.lines_cache:
            try:
                self.lines_cache[path] = (self.root / path).read_text(errors="replace").splitlines()
            except OSError:
                self.lines_cache[path] = []
        return self.lines_cache[path]

    def _parser(self, lang: str):
        if lang not in self._parsers:
            import tree_sitter as ts
            import tree_sitter_language_pack as tslp
            q = tslp.get_tags_query(lang)
            if not q:
                self._parsers[lang] = None
            else:
                language = tslp.get_language(lang)
                self._parsers[lang] = (ts.Parser(language), ts.Query(language, q))
        return self._parsers[lang]

    def _parse_file(self, path: str) -> list[dict]:
        import tree_sitter as ts
        import tree_sitter_language_pack as tslp
        lang = tslp.detect_language_from_path(path)
        if not lang:
            return []
        try:
            pq = self._parser(lang)
        except Exception:
            return []
        if not pq:
            return []
        parser, query = pq
        src = (self.root / path).read_bytes()
        if len(src) > 1_000_000:
            return []
        tree = parser.parse(src)
        defs, calls = [], []
        for _, caps in ts.QueryCursor(query).matches(tree.root_node):
            name_nodes = caps.get("name") or []
            if not name_nodes:
                continue
            name = name_nodes[0].text.decode(errors="replace")
            for cap, nodes in caps.items():
                if cap.startswith("definition."):
                    n = nodes[0]
                    defs.append({"name": name, "kind": cap.split(".", 1)[1],
                                 "start": n.start_point[0] + 1, "end": n.end_point[0] + 1})
                elif cap == "reference.call":
                    calls.append((name, nodes[0].start_point[0] + 1))
        # attach each call to the innermost enclosing definition
        for name, line in calls:
            best = None
            for d in defs:
                if d["start"] <= line <= d["end"] and (best is None or d["end"] - d["start"] < best["end"] - best["start"]):
                    best = d
            if best is not None:
                best.setdefault("calls", []).append(name)
        return defs

    def build(self) -> "Index":
        t0 = time.time()
        cache_path = self.root / ".deepreview" / "index-cache.json"
        try:
            cache = json.loads(cache_path.read_text())
        except Exception:
            cache = {}
        new_cache = {}
        files = [f for f in dict.fromkeys(git_files(self.root, "--cached", "--others", "--exclude-standard"))
                 if not self.excluded(f)]
        parsed = 0
        for f in files:
            p = self.root / f
            try:
                st = p.stat()
            except OSError:
                continue
            if not p.is_file():
                continue
            sig = f"{st.st_mtime_ns}:{st.st_size}"
            entry = cache.get(f)
            if entry and entry["sig"] == sig:
                raw = entry["defs"]
            else:
                try:
                    raw = self._parse_file(f)
                except OSError:
                    raw = []
                parsed += 1
            new_cache[f] = {"sig": sig, "defs": raw}
            seen_defs: dict[tuple, Def] = {}
            for d in raw:  # some grammars tag a method as both function and method: merge
                k = (d["name"], d["start"], d["end"])
                if k in seen_defs:
                    seen_defs[k].calls |= set(d.get("calls", []))
                    if d["kind"] in self.FUNC_KINDS:
                        seen_defs[k].kind = d["kind"]
                    continue
                seen_defs[k] = Def(d["name"], d["kind"], f, d["start"], d["end"], set(d.get("calls", [])))
                self.defs.append(seen_defs[k])
        try:
            cache_path.parent.mkdir(exist_ok=True)
            (cache_path.parent / ".gitignore").write_text("*\n")
            cache_path.write_text(json.dumps(new_cache))
        except OSError:
            pass
        for d in self.defs:
            self.by_name.setdefault(d.name, []).append(d)
            for c in d.calls:
                self.callers_of.setdefault(c, []).append(d)
        if self.verbose:
            print(f"[index] {len(files)} files, {len(self.defs)} definitions, parsed {parsed} "
                  f"(rest cached) in {time.time() - t0:.1f}s", file=sys.stderr)
        return self

    def snippet(self, d: Def, max_lines: int = 60) -> str:
        ls = self.lines(d.file)[d.start - 1:d.end]
        return f"--- {d.file}:{d.start}-{d.end} ({d.kind} {d.name})\n" + numbered(ls, d.start, max_lines)

    def defs_in(self, path: str) -> list[Def]:
        return [d for d in self.defs if d.file == path]


# ----------------------------------------------------------------------------- 2. diff


def changed_ranges(root: Path, base: str, include_worktree: bool, excluded) -> dict[str, list[tuple[int, int]]]:
    rng = [base] if include_worktree else [f"{base}...HEAD"]
    out = sh([*GIT_DIFF, "-U0", *rng], cwd=str(root))
    files: dict[str, list[tuple[int, int]]] = {}
    cur = old = None
    in_header = False
    for line in out.split("\n"):
        if line.startswith("diff --git "):
            in_header, cur, old = True, None, None
        elif in_header and line.startswith("--- "):
            old = header_path(line[4:], "a/")
        elif in_header and line.startswith("+++ "):
            cur = header_path(line[4:], "b/")
            if cur:
                files.setdefault(cur, [])
            elif old:
                files.setdefault(old, [])  # deleted file: no new lines, still part of the change
        elif line.startswith("@@"):
            in_header = False
            if not cur:
                continue
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if m:
                s, n = int(m.group(1)), int(m.group(2) or 1)
                files[cur].append((s, s + max(n, 1) - 1))
    # untracked new files count as fully changed when reviewing the worktree
    if include_worktree:
        for f in git_files(root, "--others", "--exclude-standard"):
            if excluded(f):
                continue
            try:
                n = len((root / f).read_text(errors="replace").splitlines()) if (root / f).is_file() else 0
            except OSError:
                continue
            files[f] = [(1, max(n, 1))]
    return files


def header_path(raw: str, prefix: str) -> str | None:
    raw = raw.rstrip("\n").removesuffix("\t")
    if raw == "/dev/null":
        return None
    if raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1].encode().decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
    return raw[len(prefix):] if raw.startswith(prefix) else raw


def full_diff(root: Path, base: str, include_worktree: bool, files: list[str]) -> str:
    rng = [base] if include_worktree else [f"{base}...HEAD"]
    out = sh([*GIT_DIFF, "-U5", *rng, "--", *files], cwd=str(root)) if files else ""
    if include_worktree:
        untracked = set(git_files(root, "--others", "--exclude-standard"))
        for f in files:
            if f not in untracked:
                continue
            try:
                size = (root / f).stat().st_size
            except OSError:
                continue
            if size > MAX_UNTRACKED_BYTES:
                out += f"\n(new untracked file {f}: {size:,} bytes, too large to include; read it with the tools)\n"
            else:
                out += sh([*GIT_DIFF, "--no-index", "--", "/dev/null", f], cwd=str(root), check=False)
    return out


# ----------------------------------------------------------------------------- 3. context


@dataclass
class Unit:
    d: Def
    callers: list[Def]
    callees: list[Def]
    similar: list[Def]
    more_callers: int = 0


def build_units(idx: Index, ranges: dict[str, list[tuple[int, int]]]) -> tuple[list[Unit], list[str]]:
    units: list[Unit] = []
    loose: list[str] = []  # changed code outside any function
    for f, rs in ranges.items():
        if idx.excluded(f):
            continue
        fdefs = [d for d in idx.defs_in(f) if d.kind in Index.FUNC_KINDS]
        hit: dict[str, Def] = {}
        if not rs:
            loose.append(f"{f}: deleted")
        for s, e in rs:
            cands = [d for d in fdefs if d.start <= e and s <= d.end]
            if not cands:
                loose.append(f"{f}:{s}-{e}")
                continue
            # innermost function(s) only
            inner = [d for d in cands if not any(
                o is not d and d.start <= o.start and o.end <= d.end and (o.end - o.start) < (d.end - d.start)
                for o in cands)]
            for d in inner:
                hit[d.key] = d
        for d in hit.values():
            # callers: same file first, then by directory closeness
            callers = [c for c in idx.callers_of.get(d.name, []) if c.key != d.key]
            callers.sort(key=lambda c: (c.file != d.file, len(os.path.commonpath([c.file, d.file]) if os.path.dirname(c.file) and os.path.dirname(d.file) else "") * -1))
            # callees: resolve names, prefer same file
            callees = []
            for name in sorted(d.calls):
                cands = [x for x in idx.by_name.get(name, []) if x.kind in Index.FUNC_KINDS and x.key != d.key]
                if not cands:
                    continue
                cands.sort(key=lambda x: (x.file != d.file, x.file))
                if len(cands) <= 3:  # ambiguous common names (get, run, ...) are skipped
                    callees.append(cands[0])
            # similar: name-token overlap, same dir preferred (cheap stand-in for embeddings)
            toks = ident_tokens(d.name)
            scored = []
            for o in idx.defs:
                if o.key == d.key or o.kind not in Index.FUNC_KINDS or o in callers[:6]:
                    continue
                if o.name.startswith(("test", "__")) or o.name == d.name:
                    continue
                ot = ident_tokens(o.name)
                if not toks or not ot:
                    continue
                j = len(toks & ot) / len(toks | ot)
                if j < 0.34:
                    continue
                bonus = 0.25 if os.path.dirname(o.file) == os.path.dirname(d.file) else 0
                scored.append((j + bonus, o))
            scored.sort(key=lambda t: -t[0])
            similar = [o for s, o in scored if s >= 0.4][:3]
            units.append(Unit(d, callers[:6], callees[:6], similar, max(0, len(callers) - 6)))
    return units, loose


def render_context(idx: Index, units: list[Unit], diff: str, loose: list[str], rules: str,
                   max_chars: int = 160_000) -> str:
    parts = []
    if rules:
        parts.append(f"<team_review_rules>\n{rules.strip()}\n</team_review_rules>")
    max_diff = 60_000
    shown = diff if len(diff) <= max_diff else (
        diff[:max_diff] + f"\n... diff truncated at {max_diff:,} of {len(diff):,} characters; "
                          "read the remaining changed files with the tools")
    parts.append(f"<diff>\n{shown}\n</diff>")
    budget = max_chars - sum(len(p) for p in parts)
    seen: set[str] = set()
    for u in units:
        block = [f'<changed_function name="{u.d.name}" file="{u.d.file}" lines="{u.d.start}-{u.d.end}">',
                 "NEW VERSION:", idx.snippet(u.d, 200)]

        def add(title: str, defs: list[Def], n: int):
            if not defs:
                return
            block.append(f"\n{title}:")
            for x in defs:
                if x.key in seen:
                    block.append(f"(see {x.file}:{x.start} {x.name} above)")
                    continue
                seen.add(x.key)
                block.append(idx.snippet(x, n))

        add("CALLERS (code that calls this function)", u.callers, 50)
        if u.more_callers:
            block.append(f"... and {u.more_callers} more callers. Use grep to find them.")
        add("CALLEES (functions this one calls)", u.callees, 40)
        add("SIMILAR FUNCTIONS (siblings; compare patterns)", u.similar, 40)
        block.append("</changed_function>")
        text = "\n".join(block)
        if len(text) > budget:
            parts.append(f"<!-- context budget reached; {u.d.file}:{u.d.name} omitted, use tools -->")
            continue
        budget -= len(text)
        parts.append(text)
    if loose:
        parts.append("<changed_code_outside_functions>\n" + "\n".join(loose) + "\n</changed_code_outside_functions>")
    return "\n\n".join(parts)


def is_complex(units: list[Unit], ranges: dict) -> bool:
    if len(units) >= 3 or len([f for f in ranges if ranges[f]]) >= 3:
        return True
    names = {u.d.name for u in units}
    if sum(1 for u in units for c in u.d.calls if c in names) >= 1 and len(units) >= 2:
        return True
    return any((u.d.end - u.d.start) > 60 for u in units)


# ----------------------------------------------------------------------------- 4-6. LLM stages


class Usage:
    def __init__(self):
        self.lock = threading.Lock()
        self.by_model: dict[str, dict[str, int]] = {}
        self.calls = 0

    def add(self, model: str, u):
        with self.lock:
            self.calls += 1
            m = self.by_model.setdefault(model, {"in": 0, "out": 0, "cw": 0, "cr": 0})
            m["in"] += getattr(u, "input_tokens", 0) or 0
            m["out"] += getattr(u, "output_tokens", 0) or 0
            m["cw"] += getattr(u, "cache_creation_input_tokens", 0) or 0
            m["cr"] += getattr(u, "cache_read_input_tokens", 0) or 0

    def cost(self) -> float:
        total = 0.0
        for model, m in self.by_model.items():
            p = PRICES.get(model, PRICES[DEFAULT_MODEL])
            total += (m["in"] * p[0] + m["out"] * p[1] + m["cw"] * p[2] + m["cr"] * p[3]) / 1e6
        return total

    def table(self) -> str:
        rows = ["| model | input | cache write | cache read | output |", "|---|---|---|---|---|"]
        for model, m in self.by_model.items():
            rows.append(f"| {model} | {m['in']:,} | {m['cw']:,} | {m['cr']:,} | {m['out']:,} |")
        return "\n".join(rows) + f"\n\n**{self.calls} API calls, ~${self.cost():.3f}**"


TOOLS = [
    {"name": "grep", "description": "Search the repository with ripgrep (regex). Returns matching lines with file:line.",
     "input_schema": {"type": "object", "properties": {
         "pattern": {"type": "string"}, "glob": {"type": "string", "description": "optional file glob, e.g. *.py"}},
         "required": ["pattern"]}},
    {"name": "read_file", "description": "Read lines from a file in the repository.",
     "input_schema": {"type": "object", "properties": {
         "path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}},
         "required": ["path"]}},
]


def run_tool(root: Path, name: str, args: dict) -> str:
    try:
        if name == "grep":
            cmd = ["rg", "-n", "--no-heading", "--max-count", "20", "-e", str(args["pattern"])]
            if args.get("glob"):
                cmd += ["-g", str(args["glob"])]
            out = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=20).stdout
            return out[:6000] or "(no matches)"
        if name == "read_file":
            p = (root / str(args["path"])).resolve()
            if root.resolve() not in p.parents and p != root.resolve():
                return "error: path outside repository"
            ls = p.read_text(errors="replace").splitlines()
            s = max(1, int(args.get("start") or 1))
            e = min(len(ls), int(args.get("end") or s + 150), s + 300)
            return numbered(ls[s - 1:e], s, 400)
    except Exception as ex:
        return f"error: {ex}"
    return "error: unknown tool"


def retryable(ex: Exception) -> bool:
    status = getattr(ex, "status_code", None)
    if status is not None:
        return status == 429 or status >= 500
    return type(ex).__name__ in ("APIConnectionError", "APITimeoutError")


def confidence(item: dict) -> int:
    try:
        return int(float(str(item.get("confidence", 0)).rstrip("%")))
    except (TypeError, ValueError):
        return 0


def extract_json(text: str):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    raw = m.group(1) if m else text
    i, j = min([x for x in (raw.find("["), raw.find("{")) if x >= 0] or [0]), max(raw.rfind("]"), raw.rfind("}"))
    try:
        return json.loads(raw[i:j + 1])
    except Exception:
        return None


class LLM:
    def __init__(self, root: Path, usage: Usage, max_tool_turns: int):
        import anthropic
        self.client = anthropic.Anthropic()
        self.root = root
        self.usage = usage
        self.max_tool_turns = max_tool_turns

    def agent(self, model: str, system: str, context: str, task: str, tools: bool = True,
              max_tokens: int = 4000) -> str:
        sys_blocks = [{"type": "text", "text": system},
                      {"type": "text", "text": context, "cache_control": {"type": "ephemeral"}}]
        messages = [{"role": "user", "content": task}]
        for turn in range(self.max_tool_turns + 1):
            final_turn = turn == self.max_tool_turns
            kw = {"tools": TOOLS} if tools else {}
            if tools and final_turn:
                kw["tool_choice"] = {"type": "none"}
                last = messages[-1]["content"]
                if isinstance(last, list):
                    last.append({"type": "text", "text": "Tool budget used up. Give your final answer now."})
            # rolling cache breakpoint on the newest tool results, so later turns re-read history cheaply
            for m in messages:
                if isinstance(m["content"], list):
                    for b in m["content"]:
                        if isinstance(b, dict):
                            b.pop("cache_control", None)
            last = messages[-1]["content"]
            if isinstance(last, list) and last and isinstance(last[-1], dict):
                last[-1]["cache_control"] = {"type": "ephemeral"}
            for attempt in range(4):
                try:
                    resp = self.client.messages.create(model=model, max_tokens=max_tokens, system=sys_blocks,
                                                       messages=messages, **kw)
                    break
                except Exception as ex:
                    if attempt == 3 or not retryable(ex):
                        raise
                    time.sleep(2 ** attempt * 3)
            self.usage.add(model, resp.usage)
            if resp.stop_reason != "tool_use":
                return "".join(b.text for b in resp.content if b.type == "text")
            messages.append({"role": "assistant", "content": resp.content})
            results = [{"type": "tool_result", "tool_use_id": b.id, "content": run_tool(self.root, b.name, b.input)}
                       for b in resp.content if b.type == "tool_use"]
            messages.append({"role": "user", "content": results})
        return ""


SYSTEM_REVIEW = """You are a senior engineer doing a pre-merge code review. Your ONLY goal is to find REAL BUGS:
behaviour that is wrong, will crash, corrupts data, breaks a caller, or is a security problem.
Do NOT comment on style, naming, formatting, docs, or speculative "consider adding tests".
The context below contains the diff, each changed function, its callers, its callees and similar functions
from elsewhere in the codebase. Use the grep/read_file tools when you need more (e.g. more callers, a type
definition, a config value). Bugs that span files are the most valuable and the easiest to miss: always check
how callers use what changed."""

FINDING_FORMAT = """Return ONLY a JSON array (possibly empty) inside a ```json block. Each item:
{"file": "...", "line": <int, line in NEW version>, "severity": "high"|"medium"|"low",
 "title": "<one line>", "explanation": "<what goes wrong, with a concrete input/scenario>",
 "evidence": "<file:line references proving it, e.g. the caller that breaks>",
 "fix": "<short suggested fix>"}
Report at most 6 findings, most severe first. If you are not reasonably sure it is a real bug, leave it out."""

SYSTEM_VERIFY = """You are the verification step of a code review. Reviewers proposed candidate bugs. For EACH
candidate, check it against the actual code (use grep/read_file freely). Reject it if: the code already handles
it, the scenario is impossible, it's about style, it's speculative, or the evidence is wrong. Merge duplicates
(keep the clearest). Be strict but fair: a confirmed real bug is worth a lot; a false alarm costs reviewer trust."""

VERIFY_FORMAT = """Return ONLY a JSON array inside a ```json block, one item per KEPT finding (omit rejected ones):
{"id": <candidate id>, "confidence": <0-100>, "severity": "high"|"medium"|"low",
 "title": "...", "explanation": "...", "fix": "...", "file": "...", "line": <int>}"""

SYSTEM_DIAGRAM = """You draw precise Mermaid diagrams that explain code changes to reviewers."""

DIAGRAM_TASK = """Draw ONE Mermaid diagram that explains the logic of this change: how control/data flows through
the changed functions and their callers/callees. Pick `sequenceDiagram` for request/call flows between
components, or `flowchart TD` for branching logic. Max ~20 nodes. Mark changed functions with `:::changed`
(flowchart) or a note (sequence). Use real function names. For flowcharts add:
classDef changed fill:#fff3cd,stroke:#d39e00;
Return ONLY the diagram in a ```mermaid block, then one sentence (<=30 words) summarising the flow."""


def review(args, root: Path, context: str, usage: Usage, complex_change: bool) -> tuple[list[dict], str]:
    llm = LLM(root, usage, args.max_tool_turns)
    lenses = [l.strip() for l in args.lenses.split(",") if l.strip() in LENSES]

    def run_lens(name: str) -> list[dict]:
        task = f"Review lens: {LENSES[name]}\n\n{FINDING_FORMAT}"
        out = llm.agent(args.model, SYSTEM_REVIEW, context, task)
        items = extract_json(out) or []
        for it in items if isinstance(items, list) else []:
            it["lens"] = name
        return items if isinstance(items, list) else []

    def run_diagram() -> str:
        out = llm.agent(args.model, SYSTEM_DIAGRAM, context, DIAGRAM_TASK, tools=False, max_tokens=2000)
        m = re.search(r"```mermaid\s*(.*?)```", out, re.S)
        if not m:
            return ""
        summary = out[m.end():].strip()
        return f"```mermaid\n{m.group(1).strip()}\n```\n\n{summary}"

    t0 = time.time()
    candidates: list[dict] = []
    # first lens alone so it writes the prompt cache; the rest then read it (~95% cheaper input)
    first, rest = lenses[0], lenses[1:]
    failed: list[str] = []
    try:
        candidates += run_lens(first)
    except Exception as e:
        failed.append(first)
        print(f"[review] lens {first} failed: {e}", file=sys.stderr)
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(run_lens, l): l for l in rest}
        dfut = ex.submit(run_diagram) if complex_change and not args.no_diagram else None
        for f, name in futs.items():
            try:
                candidates += f.result()
            except Exception as e:
                failed.append(name)
                print(f"[review] lens {name} failed: {e}", file=sys.stderr)
        try:
            diagram = dfut.result() if dfut else ""
        except Exception as e:
            print(f"[review] diagram failed: {e}", file=sys.stderr)
            diagram = ""
    if len(failed) == len(lenses):
        sys.exit("every review lens failed; see the errors above")
    args.failed_lenses = failed
    if args.verbose:
        print(f"[review] {len(candidates)} candidate findings from {len(lenses)} lenses in {time.time() - t0:.0f}s",
              file=sys.stderr)
    if not candidates:
        return [], diagram
    for i, c in enumerate(candidates):
        c["id"] = i
    task = ("Candidate findings:\n```json\n" + json.dumps(candidates, indent=1) + "\n```\n\n" + VERIFY_FORMAT)
    try:
        kept = extract_json(llm.agent(args.verify_model, SYSTEM_VERIFY, context, task, max_tokens=6000))
    except Exception as e:
        print(f"[verify] failed: {e}", file=sys.stderr)
        kept = None
    if not isinstance(kept, list):
        print("[verify] no usable verifier answer; reporting the unverified candidates", file=sys.stderr)
        kept = [{**c, "confidence": None, "unverified": True} for c in candidates]
    else:
        by_id = {c["id"]: c for c in candidates}
        kept = [{**by_id.get(k.get("id"), {}), **k} for k in kept
                if isinstance(k, dict) and confidence(k) >= args.min_confidence]
    sev = {"high": 0, "medium": 1, "low": 2}
    kept.sort(key=lambda k: (sev.get(k.get("severity"), 3), -confidence(k)))
    if args.verbose:
        print(f"[verify] kept {len(kept)}/{len(candidates)}", file=sys.stderr)
    return kept, diagram


# ----------------------------------------------------------------------------- 7. report


def render_report(findings: list[dict], diagram: str, units: list[Unit], usage: Usage | None, elapsed: float,
                  failed_lenses: list[str] = ()) -> str:
    icon = {"high": "🔴", "medium": "🟠", "low": "🟡"}
    out = ["## 🔎 deepreview", ""]
    out.append(f"Reviewed {len(units)} changed function(s) with callers, callees and similar code as context.")
    out.append("")
    if failed_lenses:
        out.append(f"⚠️ These review lenses failed and found nothing: {', '.join(failed_lenses)}.")
        out.append("")
    if findings and findings[0].get("unverified"):
        out.append("⚠️ The verifier gave no usable answer; these are the reviewers' unverified candidates.")
        out.append("")
    if not findings:
        out.append("✅ No confirmed bugs found.")
    for f in findings:
        out.append(f"### {icon.get(f.get('severity'), '⚪')} {f.get('title', '')}")
        conf = "unverified" if f.get("unverified") else f"confidence {f.get('confidence')}"
        out.append(f"`{f.get('file')}:{f.get('line')}` · {f.get('severity')} · {conf}")
        out.append("")
        out.append(str(f.get("explanation", "")))
        if f.get("fix"):
            out.append(f"\n**Fix:** {f['fix']}")
        out.append("")
    if diagram:
        out += ["### How this change flows", "", diagram, ""]
    if usage:
        out += ["<details><summary>Cost</summary>", "", usage.table(), f"\nWall time {elapsed:.0f}s", "", "</details>"]
    return "\n".join(out)


def estimate(args, context: str, n_lenses: int, complex_change: bool) -> str:
    ctx = est_tokens(context) + 600
    turns = 1 + args.max_tool_turns * 0.6          # average tool turns actually used
    tool_growth = 2500                               # tokens of tool results/convo per extra turn
    p = PRICES.get(args.model, PRICES[DEFAULT_MODEL])
    pv = PRICES.get(args.verify_model, PRICES[DEFAULT_MODEL])
    # lens 1 writes cache, every later call reads it
    cw = ctx
    cr = ctx * (n_lenses * turns - 1)
    fresh = n_lenses * (turns - 1) * tool_growth * turns / 2 + n_lenses * 400
    out = n_lenses * 1500
    cost = (cw * p[2] + cr * p[3] + fresh * p[0] + out * p[1]) / 1e6
    v_cost = (ctx * pv[3] + 4000 * pv[0] + (turns - 1) * tool_growth * pv[0] + 2500 * pv[1]) / 1e6
    d_cost = (ctx * p[3] + 1200 * p[1]) / 1e6 if complex_change else 0
    total = cost + v_cost + d_cost
    return (f"context ≈ {ctx:,} tokens · {n_lenses} lenses · up to {args.max_tool_turns} tool turns each\n"
            f"estimated cost ≈ ${total:.3f} (lenses ${cost:.3f}, verify ${v_cost:.3f}, diagram ${d_cost:.3f})\n"
            f"estimated wall time ≈ {int(40 + 25 * turns)}-{int(70 + 40 * turns)}s")


# ----------------------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".", help="repository root")
    ap.add_argument("--base", default=None,
                    help="base ref; worktree mode diffs against its merge-base with HEAD "
                         "(default: origin/HEAD, origin/main, origin/master, main or master)")
    ap.add_argument("--committed-only", action="store_true", help="ignore uncommitted changes (CI mode)")
    ap.add_argument("--model", default=os.environ.get("DEEPREVIEW_MODEL", DEFAULT_MODEL))
    ap.add_argument("--verify-model", default=os.environ.get("DEEPREVIEW_VERIFY_MODEL", DEFAULT_VERIFY_MODEL))
    ap.add_argument("--lenses", default=",".join(LENSES))
    ap.add_argument("--max-tool-turns", type=int, default=4)
    ap.add_argument("--min-confidence", type=int, default=70)
    ap.add_argument("--rules", default="REVIEW_RULES.md", help="team rules file (optional)")
    ap.add_argument("--exclude", action="append", default=[], help="extra glob to skip (repeatable)")
    ap.add_argument("--no-diagram", action="store_true")
    ap.add_argument("--force-diagram", action="store_true")
    ap.add_argument("--out", help="write markdown report here (default: stdout)")
    ap.add_argument("--json", help="write findings JSON here")
    ap.add_argument("--post", help="post report as a comment on this PR number (uses gh)")
    ap.add_argument("--dry-run", action="store_true", help="no LLM calls; print context stats + cost estimate")
    ap.add_argument("--show-context", action="store_true", help="with --dry-run, print the full context")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    root = Path(sh(["git", "rev-parse", "--show-toplevel"], cwd=args.repo).strip())
    base = args.base
    if not base:
        for cand in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
            if subprocess.run(["git", "rev-parse", "--verify", "-q", cand], cwd=root, capture_output=True).returncode == 0:
                base = cand
                break
    if not base:
        sys.exit("could not find a base branch; pass --base")
    if not args.committed_only:
        try:
            base = sh(["git", "merge-base", base, "HEAD"], cwd=str(root)).strip()
        except RuntimeError:
            print(f"[base] no merge-base between {base} and HEAD (shallow clone?); diffing against {base} itself, "
                  "so its newer commits may show up as changes", file=sys.stderr)
    lenses = [l.strip() for l in args.lenses.split(",") if l.strip() in LENSES]
    if not lenses:
        sys.exit(f"--lenses: none of {args.lenses!r} is one of {', '.join(LENSES)}")

    idx = Index(root, DEFAULT_EXCLUDES + args.exclude, args.verbose).build()
    try:
        ranges = changed_ranges(root, base, not args.committed_only, idx.excluded)
    except RuntimeError as e:
        sys.exit(str(e))
    ranges = {f: r for f, r in ranges.items() if not idx.excluded(f)}
    if not ranges:
        print("No reviewable changes.")
        if args.out:
            Path(args.out).write_text("## 🔎 deepreview\n\nNo reviewable changes.\n")
        if args.json:
            Path(args.json).write_text("[]")
        return
    units, loose = build_units(idx, ranges)
    rules_path = root / args.rules
    rules = rules_path.read_text() if rules_path.is_file() else ""
    diff = full_diff(root, base, not args.committed_only, list(ranges))
    context = render_context(idx, units, diff, loose, rules)
    complex_change = args.force_diagram or is_complex(units, ranges)

    if args.verbose or args.dry_run:
        print(f"[context] base={base}, {len(ranges)} files, {len(units)} changed functions, "
              f"{len(loose)} loose hunks, complex={complex_change}", file=sys.stderr)
        for u in units:
            print(f"  {u.d.file}:{u.d.start} {u.d.name}: {len(u.callers)}(+{u.more_callers}) callers, "
                  f"{len(u.callees)} callees, {len(u.similar)} similar "
                  f"[{', '.join(s.name for s in u.similar)}]", file=sys.stderr)

    if args.dry_run:
        if args.show_context:
            print(context)
        print(estimate(args, context, len(lenses), complex_change), file=sys.stderr)
        return

    usage = Usage()
    findings, diagram = review(args, root, context, usage, complex_change)
    report = render_report(findings, diagram, units, usage, time.time() - t0, getattr(args, "failed_lenses", []))
    if args.out:
        Path(args.out).write_text(report)
    else:
        print(report)
    if args.json:
        Path(args.json).write_text(json.dumps(findings, indent=2))
    if args.post:
        sh(["gh", "pr", "comment", str(args.post), "--body", report], cwd=str(root))
    if args.verbose:
        print(f"[done] {time.time() - t0:.0f}s, ${usage.cost():.3f}", file=sys.stderr)
    # non-zero exit if high-severity bugs found (useful as a pre-push hook / CI gate)
    sys.exit(2 if any(f.get("severity") == "high" for f in findings) else 0)


if __name__ == "__main__":
    main()
