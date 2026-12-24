#!/usr/bin/env python3
"""Tests of a broken reviewer: it asks the owner once, not once per command, and its own read-only commands stay
possible so the adapter can be repaired. The omp extension's side is tested in test_dc_extension.py.

Run:  python test_dc_broken.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from dc_claudelib import ASK_CMD, HookCase
from dc_testlib import DEMO, SCRIPT, SCRIPTS, classify, dc

from dc_rules import claude as cc
from dc_rules.classify import is_repair

CLASSIFIER = SCRIPT.as_posix()
HOOK_FINDINGS = """def review(tool, text, **context):
    found = []
    if "unreachable" in text:
        found.append({"decision": "ask", "rule": "hook-error", "why": "the ownership service cannot be reached", "review_error": True})
    if "payroll" in text:
        found.append({"decision": "ask", "rule": "payroll", "why": "payroll data"})
    if "bad-flag" in text:
        found.append({"decision": "ask", "rule": "hook-error", "why": "x", "review_error": "yes"})
    return found
"""


class RepairCommandTests(unittest.TestCase):
    def repair(self, line: str, tool: str = "bash") -> bool:
        return is_repair(tool, line, SCRIPTS, SCRIPT)

    def test_the_read_only_commands_of_this_classifier_pass(self) -> None:
        for line in (
            f"python {CLASSIFIER} check-adapter",
            "python3 danger_classify.py check-adapter",
            "py -3 ./danger_classify.py queue list",
            "uv run --no-project python danger_classify.py queue list --json",
            "python danger_classify.py log",
            'python danger_classify.py explain "rm -rf / && echo done"',
            "  python 'danger_classify.py' explain 'a; b | c > d'  ",
        ):
            self.assertTrue(self.repair(line), line)

    def test_nothing_else_rides_along(self) -> None:
        base = "python danger_classify.py"
        for line in (
            f"{base} check-adapter; touch x", f"{base} check-adapter && touch x", f"{base} check-adapter || touch x", f"{base} check-adapter & touch x",
            f"{base} check-adapter | sh", f"{base} check-adapter\ntouch x", f"{base} check-adapter\rtouch x", f"{base} check-adapter > adapter.md",
            f"{base} check-adapter >> adapter.md", f"{base} check-adapter < x", f"{base} log <<< x", f"{base} check-adapter \\\ntouch x",
            f"{base} explain $(touch x)", f"{base} explain `touch x`", f'{base} explain "$(touch x)"', f'{base} explain "`touch x`"', f'{base} explain "a" ; touch x',
            f'{base} explain "a\\" ; touch x "', f"{base} explain <(touch x)", f"({base} check-adapter)", f"{{ {base} check-adapter; }}",
            f"{base} explain x --adapter evil.md", f"{base} explain --adapter", f"{base} explain a b", f"{base} explain", f"{base} --adapter evil.md check-adapter",
            f"{base} --root /tmp check-adapter", f"{base} check-adapter --log x", f"{base} queue add", f"{base} queue remove", f"{base} queue sweep",
            f"{base} queue list --log x", f"{base} grant", f"{base} classify", f"{base} claude-settings", f"X=1 {base} check-adapter", f"env {base} check-adapter",
            f"cd /tmp && {base} check-adapter", "python -c pass danger_classify.py check-adapter", "python -i danger_classify.py check-adapter",
            "python other.py check-adapter", "python ../danger_classify.py check-adapter", "bash danger_classify.py check-adapter", "danger_classify.py check-adapter",
            "python danger_classify.py", "python", "", f'{base} "unclosed',
        ):
            self.assertFalse(self.repair(line), line)
        self.assertFalse(self.repair(f"{base} check-adapter", tool="eval"))

    def test_the_command_allows_a_repair_only_when_the_adapter_is_broken_and_the_call_is_bare(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter = Path(tmp) / dc.ADAPTER_REL
            adapter.parent.mkdir(parents=True)
            adapter.write_text("```json\n{ not json\n```\n", encoding="utf-8")

            def verdict(text: str, bare: object) -> dict[str, Any]:
                payload = {"tool": "bash", "text": text, **({} if bare is None else {"bare": bare})}
                res = subprocess.run([sys.executable, str(SCRIPT), "--root", tmp, "--no-log", "classify"], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", check=True)
                return json.loads(res.stdout)

            repair = verdict(f"python {CLASSIFIER} check-adapter", True)
            self.assertEqual((repair["decision"], repair["repair"], "review_error" in repair), ("allow", True, False))
            for text, bare in ((f"python {CLASSIFIER} check-adapter", None), (f"python {CLASSIFIER} check-adapter", "yes"), ("ls", True)):
                res = verdict(text, bare)
                self.assertEqual((res["decision"], res["rules"]), ("ask", ["adapter-error"]), (text, bare))
                self.assertIn("adapter invalid", res["review_error"]["error"])


class MarkTests(unittest.TestCase):
    def test_only_a_verdict_made_of_review_failures_alone_is_marked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "hook.py").write_text(HOOK_FINDINGS, encoding="utf-8")
            ad = dc.validate_adapter({**DEMO, "hook": "hook.py"})

            def verdict(text: str) -> dict[str, Any]:
                return classify(text, adapter=ad, root=Path(tmp))

            failed = verdict("sync unreachable")
            self.assertEqual((failed["decision"], failed["rules"]), ("ask", ["hook-error"]))
            self.assertIn("cannot be reached", failed["review_error"]["error"])
            self.assertEqual(failed["review_error"]["key"], verdict("push unreachable")["review_error"]["key"])
            self.assertNotIn("review_error", verdict("sync unreachable payroll"))  # an ordinary finding asks as ever
            self.assertNotIn("review_error", verdict(f"{ASK_CMD} # unreachable"))
            self.assertEqual(verdict("git push --" + "force origin main unreachable")["decision"], "block")  # nothing is lowered
            bad = verdict("bad-flag")
            self.assertEqual(bad["rules"], ["project-hook-error"])
            self.assertIn("review_error must be true or false", bad["review_error"]["error"])


class ClaudeOnceTests(HookCase):
    def break_adapter(self, text: str = "{ not json") -> None:
        path = self.write_adapter(DEMO)
        path.write_text(f"```json\n{text}\n```\n", encoding="utf-8")

    def prompt(self) -> None:
        self.assertIsNone(self.call("prompt", {"session_id": "sess-1", "hook_event_name": "UserPromptSubmit", "prompt": "go on"}).output)

    def decide(self, command: str, **kw: Any) -> tuple[str | None, str]:
        return self.decision(self.pre(command, **kw))

    def test_asked_once_then_pending_until_the_next_prompt_or_another_error(self) -> None:
        self.break_adapter()
        self.prompt()
        decision, reason = self.decide("ls -la")
        self.assertEqual(decision, "ask")
        self.assertIn("The review itself is broken", reason)
        self.assertIn("check-adapter", reason)
        for command in ("ls -la", "cat README.md"):
            decision, reason = self.decide(command)
            self.assertEqual(decision, "deny", command)
            for words in ("the review itself is broken", "has been told", "pending, not refused", "Do not route around", "end the turn"):
                self.assertIn(words, reason)
        self.assertEqual(self.queued(), [])
        self.assertEqual([e["decided_by"] for e in self.events("owner-decision")], ["review-error", "review-error"])
        self.prompt()
        self.assertEqual(self.decide("ls -la")[0], "ask")
        self.assertEqual(self.decide("ls -la")[0], "deny")
        self.break_adapter('{"no_such_section": 1}')
        self.assertEqual(self.decide("ls -la")[0], "ask")

    def test_a_call_classified_without_the_error_resets_it(self) -> None:
        self.prompt()
        self.break_adapter()
        self.assertEqual([self.decide("ls")[0], self.decide("ls")[0]], ["ask", "deny"])
        self.write_adapter(DEMO)
        self.assertEqual(self.decide("oc -n demo-app-x get pods && terraform destroy")[0], "ask")  # an ordinary finding
        self.break_adapter()
        self.assertEqual(self.decide("ls")[0], "ask")

    def test_an_ordinary_finding_beside_the_failure_asks_every_time(self) -> None:
        self.break_adapter()
        self.prompt()
        self.assertEqual(self.decide("ls")[0], "ask")
        for _ in range(2):
            self.assertEqual(self.decide("claude --bare -p x")[0], "ask")  # the hook's own finding

    def test_without_a_prompt_on_record_or_a_writable_state_it_asks_every_time(self) -> None:
        self.break_adapter()
        self.assertEqual([self.decide("ls")[0], self.decide("ls")[0]], ["ask", "ask"])  # no UserPromptSubmit hook
        self.prompt()
        state = self.root / cc.STATE_REL
        state.unlink()
        state.mkdir()  # can neither be read nor written
        self.assertEqual([self.decide("ls")[0], self.decide("ls")[0]], ["ask", "ask"])

    def test_no_dialog_and_a_subagent_stay_as_ever(self) -> None:
        self.break_adapter()
        self.prompt()
        self.assertEqual(self.decide("ls")[0], "ask")
        decision, reason = self.decide("ls", mode="dontAsk")
        self.assertEqual(decision, "deny")
        self.assertNotIn("has been told", reason)
        decision, reason = self.decide("ls", agent_id="a1", agent_type="worker")
        self.assertNotIn("has been told", reason)

    def test_a_project_hooks_own_failure_asks_once_and_a_yes_covers_that_call_only(self) -> None:
        self.write_adapter({**DEMO, "hook": "hook.py", "grants": {"ttl_minutes": 60}})
        (self.root / "hook.py").write_text(HOOK_FINDINGS, encoding="utf-8")
        self.prompt()
        payload = self.payload("git push unreachable")
        decision, reason = self.decision(self.call("pre", payload))
        self.assertEqual(decision, "ask")
        self.assertIn("the review itself is broken", reason)  # the dialog's title
        self.assertEqual(self.events("explain"), [])
        self.call("post", {**payload, "hook_event_name": "PostToolUse"})
        self.assertEqual([(e["decision"], "granted" in e) for e in self.events("owner-decision")], [("allowed", False)])
        self.assertEqual(self.decide("git push unreachable")[0], "deny")
        self.assertEqual(self.decide("git push unreachable payroll")[0], "ask")  # a finding about the call

    def test_the_repair_commands_run_while_the_adapter_is_broken(self) -> None:
        self.break_adapter()
        self.prompt()
        command = f"python {CLASSIFIER} check-adapter"
        self.assertEqual(self.decide(command), (None, ""))
        self.assertEqual(self.decide(command, tool_input={"command": command, "description": "check", "timeout": 1000}), (None, ""))
        self.assertIn(self.decide(command, tool_input={"command": command, "run_in_background": True})[0], ("ask", "deny"))
        self.assertIn(self.decide(command + " > x")[0], ("ask", "deny"))
        payload = {**self.payload(command), "cwd": str(self.root / "elsewhere")}
        self.assertIn(self.decision(self.call("pre", payload))[0], ("ask", "deny"))
        self.assertIn(self.decide(command, tool="PowerShell")[0], ("ask", "deny"))

    def test_an_unattended_session_leaves_no_note(self) -> None:
        for env in ({"DANGER_REVIEW_NESTED": "1"}, {"CLAUDE_CODE_SESSION_ATTENDED": "0"}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            self.call("prompt", {"session_id": "model", "prompt": "explain"}, env)
        self.assertFalse((self.root / cc.STATE_REL).exists())

    def test_the_prompt_event_prints_nothing_and_never_blocks(self) -> None:
        self.break_adapter()
        for stdin in (json.dumps({"session_id": "s", "prompt": "rm -rf /"}), "not json", "{}"):
            res = self.spawn("prompt", stdin)
            self.assertEqual((res.returncode, res.stdout), (0, b""), stdin)


if __name__ == "__main__":
    unittest.main()
