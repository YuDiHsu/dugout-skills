"""Fixtures of the Claude Code hook tests: a temporary project with an adapter, a fake `claude` program, a fake Anthropic API.

Importing this file also imports dc_testlib, which puts the scripts folder on sys.path."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from dc_testlib import DEMO, SCRIPTS, remove_tree

from dc_rules import claude as cc
from dc_rules.judge import JUDGE_IDS

HOOK = SCRIPTS / "claude_hook.py"
QUEUE_NAME = "danger-review-queue.json"
ASK_CMD = "oc -n other delete pod x"  # a write outside the owned namespaces: `ask`
JUDGE_CMD = "oc -n demo-app delete pod x"  # a delete inside the owned scope: `judge`
BLOCK_CMD = "git push --" + "force origin main"  # force-push to a protected branch: `block` (a test fixture, never run)

FAKE = r'''
import json, os, sys
data = sys.stdin.read()
rec = os.environ.get("FAKE_CLAUDE_RECORD")
if rec:
    with open(rec, "w", encoding="utf-8") as f:
        json.dump({"argv": sys.argv[1:], "nested": os.environ.get("DANGER_REVIEW_NESTED"), "stdin": data}, f)
if os.environ.get("FAKE_CLAUDE_SLEEP"):
    import time
    time.sleep(float(os.environ["FAKE_CLAUDE_SLEEP"]))
code = int(os.environ.get("FAKE_CLAUDE_EXIT", "0"))
if code:
    sys.exit(code)
answer = os.environ.get("FAKE_CLAUDE_ANSWER")
out = {"type": "result", "subtype": "success", "is_error": False, "result": ""}
if answer:
    out["structured_output"] = json.loads(answer)
print(json.dumps(out))
'''


def fake_claude(folder: Path) -> None:
    """A `claude` program in `folder` that records how it was called and answers with $FAKE_CLAUDE_ANSWER."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_claude.py"
    script.write_text(FAKE, encoding="utf-8")
    if os.name == "nt":
        (folder / "claude.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = folder / "claude"
        exe.write_text(f"#!{sys.executable}\n" + FAKE, encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)


class ApiServer:
    """A local stand-in for the Anthropic Messages API: records every request, answers with `reply` (status, body)."""

    def __init__(self, reply: tuple[int, Any]) -> None:
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("content-length", "0"))
                outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": json.loads(self.rfile.read(length))})
                status, body = reply
                data = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "ApiServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def judge_answer(reason: str = "", **yes: float) -> dict[str, Any]:
    """A judge's structured answer: 0 for every question but those given (`data_loss=0.9`)."""
    return {**{qid: yes.pop(qid.replace("-", "_"), 0.0) for qid in JUDGE_IDS}, **yes, "reason": reason}


def tool_use(reason: str = "", **yes: float) -> dict[str, Any]:
    return {"content": [{"type": "tool_use", "name": "report", "input": judge_answer(reason, **yes)}], "stop_reason": "tool_use"}


class HookCase(unittest.TestCase):
    """A temporary project folder with an adapter; `call` runs the hook in this process, `spawn` as Claude Code starts it."""

    adapter: dict[str, Any] = DEMO

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-claude-"))
        self.addCleanup(remove_tree, self.root)
        self.write_adapter(self.adapter)
        self.n = 0

    def write_adapter(self, data: dict[str, Any]) -> Path:
        path = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Adapter\n\n```json\n" + json.dumps(data) + "\n```\n", encoding="utf-8")
        return path

    def payload(self, command: str | None = None, *, tool: str = "Bash", mode: str = "default", event: str = "PreToolUse", call_id: str | None = None,
                tool_input: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
        self.n += 1
        return {
            "session_id": "sess-1", "cwd": str(self.root), "permission_mode": mode, "hook_event_name": event, "tool_name": tool,
            "tool_input": tool_input if tool_input is not None else {"command": command}, "tool_use_id": call_id or f"toolu_{self.n}", **more,
        }

    def call(self, event: str, payload: dict[str, Any], env: dict[str, str] | None = None) -> cc.Outcome:
        adapter = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        return cc.run(event, payload, env or {}, self.root, adapter, SCRIPTS.parent)

    def pre(self, command: str, env: dict[str, str] | None = None, **kw: Any) -> cc.Outcome:
        return self.call("pre", self.payload(command, **kw), env)

    def decision(self, out: cc.Outcome) -> tuple[str | None, str]:
        """(permissionDecision, reason) of an answer; (None, "") when the hook gave no decision."""
        spec = (out.output or {}).get("hookSpecificOutput") or {}
        return spec.get("permissionDecision"), spec.get("permissionDecisionReason", "")

    def spawn(self, event: str, payload: dict[str, Any] | str, env: dict[str, str] | None = None, *args: str) -> subprocess.CompletedProcess:
        full = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root), **(env or {})}
        for k in ("DANGER_REVIEW_NESTED", "DANGER_REVIEW_HEADLESS", "DANGER_REVIEW_APPROVE"):
            if not env or k not in env:
                full.pop(k, None)
        stdin = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run([sys.executable, str(HOOK), event, *args], input=stdin.encode("utf-8"), capture_output=True, env=full, cwd=str(self.root))

    def queued(self) -> list[dict[str, Any]]:
        """The lines of the queue report, as the owner reads them with `queue list`."""
        p = self.root / ".omp" / "state" / QUEUE_NAME
        return json.loads(p.read_text(encoding="utf-8"))["entries"] if p.exists() else []

    def log(self) -> list[dict[str, Any]]:
        p = self.root / ".omp" / "logs" / "danger-review.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def events(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.log() if e["event"] == name]
