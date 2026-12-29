"""Fixtures of the Codex hook tests: a temporary project with an adapter, the events Codex sends, the owner's answer.

Importing this file also imports dc_testlib, which puts the scripts folder on sys.path."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from dc_testlib import DEMO, SCRIPTS, remove_tree

from dc_rules import codex as cx

HOOK = SCRIPTS / "codex_hook.py"
SKILL = "reviewing-dangerous-commands"
ASK_CMD = "./deploy.sh --env prod"  # the demo adapter's rule `no-prod-deploy`: `ask`, and its finding can be granted
JUDGE_CMD = "./reindex.sh --all"  # the demo adapter's rule `reindex-judge`: `judge`
BLOCK_CMD = "./tool wipe-all"  # the demo adapter's rule `no-wipe`: `block`


class CodexCase(unittest.TestCase):
    """A temporary project folder with an adapter; `call` runs the hook in this process, `spawn` as Codex starts it."""

    adapter: dict[str, Any] = {**DEMO, "judge": {"backend": "off"}}
    platform = "posix"

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-codex-")).resolve()
        self.addCleanup(remove_tree, self.root)
        self.adapter_path = self.write_adapter(self.adapter)
        self.n = 0

    def write_adapter(self, data: dict[str, Any]) -> Path:
        path = self.root / ".agents" / "adapters" / SKILL / "adapter.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Adapter\n\n```json\n" + json.dumps(data) + "\n```\n", encoding="utf-8")
        return path

    def payload(self, command: Any = None, *, event: str = "PreToolUse", tool: str = "Bash", mode: str = "default", call_id: str | None = None,
                cwd: Path | None = None, session: str = "sess-1", **more: Any) -> dict[str, Any]:
        self.n += 1
        return {
            "session_id": session, "turn_id": "turn-1", "cwd": str(cwd or self.root), "permission_mode": mode, "hook_event_name": event, "model": "mock-model",
            "tool_name": tool, "tool_input": {"command": command}, "tool_use_id": call_id or f"call_{self.n}", **more,
        }

    def call(self, event: str, payload: dict[str, Any], env: dict[str, str] | None = None, platform: str | None = None) -> cx.Outcome:
        return cx.run(event, payload, env or {}, self.root, self.adapter_path, SCRIPTS.parent, platform=platform or self.platform)

    def pre(self, command: Any, env: dict[str, str] | None = None, platform: str | None = None, **kw: Any) -> cx.Outcome:
        return self.call("pre", self.payload(command, **kw), env, platform)

    def decision(self, out: cx.Outcome) -> tuple[str | None, str]:
        """(permissionDecision, reason) of an answer; (None, "") when the hook gave no decision."""
        spec = (out.output or {}).get("hookSpecificOutput") or {}
        return spec.get("permissionDecision"), spec.get("permissionDecisionReason", "")

    def gate(self, out: cx.Outcome) -> str:
        """The gate command a call was rewritten to; "" when it was not rewritten."""
        spec = (out.output or {}).get("hookSpecificOutput") or {}
        return (spec.get("updatedInput") or {}).get("command", "") if spec.get("permissionDecision") == "allow" else ""

    def asked(self, command: str, call_id: str = "call_ask", **kw: Any) -> str:
        """Send a call the owner must decide and return the gate command it became."""
        gate = self.gate(self.pre(command, call_id=call_id, **kw))
        self.assertTrue(gate, f"{command!r} was not rewritten into the gate")
        return gate

    def nonce(self, gate: str) -> str:
        found = cx.GATE_RE.search(gate)
        assert found is not None, gate
        return found.group(1)

    def prompt_shown(self, gate: str, **kw: Any) -> cx.Outcome:
        """Codex is about to prompt for the gate: PermissionRequest carries the rewritten command and no tool call id."""
        pay = self.payload(gate, event="PermissionRequest", **kw)
        del pay["tool_use_id"]
        return self.call("permission", pay)

    def gate_ran(self, gate: str, call_id: str = "call_ask", response: Any = None, **kw: Any) -> cx.Outcome:
        """The gate ran: PostToolUse carries the rewritten command, the id of the rewritten call and the gate's output."""
        response = f"danger-review gate {self.nonce(gate)}: nothing ran.\r\n" if response is None else response
        return self.call("post", self.payload(gate, event="PostToolUse", call_id=call_id, tool_response=response, **kw))

    def approve(self, command: str, **kw: Any) -> cx.Outcome:
        """Ask about a call and answer Codex's prompt with yes."""
        gate = self.asked(command, **kw)
        self.assertEqual(self.prompt_shown(gate).output, None)
        return self.gate_ran(gate)

    def context(self, out: cx.Outcome) -> str:
        return ((out.output or {}).get("hookSpecificOutput") or {}).get("additionalContext", "")

    def spawn(self, event: str, payload: dict[str, Any] | str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        full = {**os.environ, **(env or {})}
        for k in ("DANGER_REVIEW_NESTED", "DANGER_REVIEW_HEADLESS", "CODEX_HOME"):
            if not env or k not in env:
                full.pop(k, None)
        stdin = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.run([sys.executable, str(HOOK), event, "--root", str(self.root)], input=stdin.encode("utf-8"), capture_output=True, env=full, cwd=str(self.root))

    def state(self, prefix: str = "") -> list[Path]:
        folder = self.root / cx.STATE_REL
        return sorted(p for p in folder.iterdir() if p.name.startswith(prefix)) if folder.is_dir() else []

    def queued(self) -> list[dict[str, Any]]:
        p = self.root / ".omp" / "state" / "danger-review-queue.json"
        return json.loads(p.read_text(encoding="utf-8"))["entries"] if p.exists() else []

    def log(self) -> list[dict[str, Any]]:
        p = self.root / ".omp" / "logs" / "danger-review.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def events(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.log() if e["event"] == name]
