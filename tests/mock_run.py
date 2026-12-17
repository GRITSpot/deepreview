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
    def create(self, model, max_tokens, system, messages, tools=None):
        task = messages[0]["content"]
        if "mermaid" in task:
            return Resp([Block(type="text", text="```mermaid\nflowchart TD\n A[send_invoice]-->B[get_user]:::changed\n"
                                                 "classDef changed fill:#fff3cd;\n```\nInvoice flow calls get_user.")], "end_turn")
        if "Candidate findings" in task:
            return Resp([Block(type="text", text="```json\n" + json.dumps([{**FINDING[0], "id": 0, "confidence": 92}]) + "\n```")], "end_turn")
        if tools and len(messages) == 1:  # first turn: use a tool
            return Resp([Block(type="tool_use", id="t1", name="grep", input={"pattern": "get_user\\("})], "tool_use")
        assert messages[-1]["content"][-1].get("cache_control"), "rolling cache breakpoint missing"
        return Resp([Block(type="text", text="```json\n" + json.dumps(FINDING) + "\n```")], "end_turn")


fake = types.ModuleType("anthropic")
fake.Anthropic = lambda: Block(messages=Messages())
sys.modules["anthropic"] = fake

import deepreview  # noqa: E402

REPO_OLD = {
    "app/users/repo.py": "USERS = {}\n\n\ndef get_user(user_id):\n    if user_id not in USERS:\n        raise KeyError(user_id)\n    return USERS[user_id]\n",
    "app/api/billing.py": "from app.users.repo import get_user\n\n\ndef send_invoice(user_id):\n    try:\n        user = get_user(user_id)\n    except KeyError:\n        return None\n    return user[\"email\"]\n",
}
REPO_NEW = {"app/users/repo.py": "USERS = {}\n\n\ndef get_user(user_id):\n    return USERS.get(user_id)\n"}


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def make_repo(repo: Path):
    git(repo, "init", "-q", "-b", "main")
    for name, text in REPO_OLD.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "change")
    for name, text in REPO_NEW.items():
        (repo / name).write_text(text)


with tempfile.TemporaryDirectory() as tmp:
    repo, out = Path(tmp, "repo"), Path(tmp, "out")
    repo.mkdir()
    out.mkdir()
    make_repo(repo)
    sys.argv = ["deepreview", "--repo", str(repo), "--base", "main", "--out", str(out / "report.md"),
                "--json", str(out / "f.json"), "-v"]
    try:
        deepreview.main()
        code = 0
    except SystemExit as e:
        code = e.code
    report = (out / "report.md").read_text()
    print(report)
    assert code == 2, f"expected exit code 2 for a high-severity finding, got {code}"
    assert "send_invoice crashes" in report
    print("ok")
