"""Runs the full pipeline against a fake Anthropic client (no API key needed) to test the wiring."""
import json
import subprocess
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Resp:
    def __init__(self, content, stop):
        self.content = content
        self.stop_reason = stop
        self.usage = Block(input_tokens=500, output_tokens=300, cache_creation_input_tokens=1400,
                           cache_read_input_tokens=0)


FINDING = [{"file": "app/api/billing.py", "line": 8, "severity": "high",
            "title": "send_invoice crashes: get_user now returns None instead of raising",
            "explanation": "try/except no longer triggers; user['email'] raises TypeError for unknown ids",
            "evidence": "app/users/repo.py:7, app/api/billing.py:5-8", "fix": "restore raise or check None"}]


class Messages:
    def __init__(self, mode):
        self.mode = mode
        self.calls = []

    def create(self, model, max_tokens, system, messages, tools=None, tool_choice=None):
        self.calls.append({"system": system, "messages": messages, "tools": tools, "tool_choice": tool_choice})
        task = messages[0]["content"]
        if "mermaid" in task:
            return Resp([Block(type="text", text="```mermaid\nflowchart TD\n A[send_invoice]-->B[get_user]:::changed\n"
                                                 "classDef changed fill:#fff3cd;\n```\nInvoice flow calls get_user.")], "end_turn")
        if "Candidate findings" in task:
            if self.mode == "bad_verifier":
                return Resp([Block(type="text", text="I could not finish the review")], "max_tokens")
            return Resp([Block(type="text", text="```json\n" + json.dumps([{**FINDING[0], "id": 0, "confidence": 92}]) + "\n```")], "end_turn")
        can_use_tools = tools and (tool_choice or {}).get("type") != "none"
        if can_use_tools and (len(messages) == 1 or self.mode == "greedy_tools"):
            return Resp([Block(type="tool_use", id=f"t{len(messages)}", name="grep", input={"pattern": "get_user\\("})], "tool_use")
        assert messages[-1]["content"][-1].get("cache_control"), "rolling cache breakpoint missing"
        return Resp([Block(type="text", text="```json\n" + json.dumps(FINDING) + "\n```")], "end_turn")


fake = types.ModuleType("anthropic")
sys.modules["anthropic"] = fake

import deepreview  # noqa: E402

REPO_OLD = {
    "app/users/repo.py": "USERS = {}\n\n\ndef get_user(user_id):\n    if user_id not in USERS:\n        raise KeyError(user_id)\n    return USERS[user_id]\n",
    "app/api/billing.py": "from app.users.repo import get_user\n\n\ndef send_invoice(user_id):\n    try:\n        user = get_user(user_id)\n    except KeyError:\n        return None\n    return user[\"email\"]\n",
}
REPO_NEW = {"app/users/repo.py": "USERS = {}\n\n\ndef get_user(user_id):\n    return USERS.get(user_id)\n"}
MAIN_LATER = {"app/later.py": "def added_on_main_later():\n    return 1\n"}


def git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                   cwd=repo, check=True, capture_output=True)


def write(repo: Path, files: dict):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)


def make_repo(repo: Path):
    git(repo, "init", "-q", "-b", "main")
    write(repo, REPO_OLD)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "change")
    write(repo, MAIN_LATER)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "main moves on")
    git(repo, "checkout", "-q", "change")
    write(repo, REPO_NEW)


def run(mode: str, *extra: str) -> tuple[int, str, Messages]:
    msgs = Messages(mode)
    fake.Anthropic = lambda: Block(messages=msgs)
    with tempfile.TemporaryDirectory() as tmp:
        repo, out = Path(tmp, "repo"), Path(tmp, "out")
        repo.mkdir()
        out.mkdir()
        make_repo(repo)
        sys.argv = ["deepreview", "--repo", str(repo), "--out", str(out / "report.md"), "--lenses", "contracts",
                    "--no-diagram", *extra]
        try:
            deepreview.main()
            code = 0
        except SystemExit as e:
            code = e.code
        return code, (out / "report.md").read_text(), msgs


code, report, msgs = run("normal")
context = msgs.calls[0]["system"][1]["text"]
assert code == 2, f"expected exit code 2 for a high-severity finding, got {code}"
assert "send_invoice crashes" in report
assert "CALLERS" in context and "def send_invoice" in context, "the caller is missing from the context"
assert "added_on_main_later" not in context, "commits on main after the branch point leaked into the diff"
print("ok: finding reported, caller in context, diff against the merge-base")

code, report, msgs = run("greedy_tools", "--max-tool-turns", "2")
final = msgs.calls[2]
assert final["tools"] and final["tool_choice"] == {"type": "none"}, "final turn must keep tools with tool_choice none"
assert any(b.get("type") == "text" and "budget" in b.get("text", "") for b in final["messages"][-1]["content"])
assert code == 2 and "send_invoice crashes" in report
print("ok: tool budget ends with tool_choice none and a final answer")

code, report, msgs = run("bad_verifier")
assert "unverified" in report and code == 2, "an unreadable verifier answer must not look like a clean review"
print("ok: unreadable verifier answer reports the unverified candidates")
