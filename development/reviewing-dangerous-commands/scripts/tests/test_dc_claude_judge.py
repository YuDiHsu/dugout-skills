#!/usr/bin/env python3
"""Tests for the judge of the Claude Code hook: the `claude -p` backend (a fake `claude` on PATH), the Messages API backend (a
local fake server), `off`, and what the hook does with each answer (refusal asks, error fails open).

Run:  python test_dc_claude_judge.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from dc_claudelib import JUDGE_CMD, ApiServer, HookCase, fake_claude, tool_use
from dc_testlib import DEMO, remove_tree

from dc_rules import adapter as dc_adapter
from dc_rules.claude_judge import JudgeError, judge_call


def adapter(**judge: object) -> dict:
    return dc_adapter.validate_adapter({**DEMO, "judge": judge})


class CliBackendTests(HookCase):
    def setUp(self) -> None:
        super().setUp()
        self.bin = Path(tempfile.mkdtemp(prefix="dr-fake-claude-"))
        self.addCleanup(remove_tree, self.bin)
        fake_claude(self.bin)
        self.record = self.bin / "record.json"
        self.env = {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""), "FAKE_CLAUDE_RECORD": str(self.record), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}

    def answer(self, q1: float = 0.0, q2: float = 0.0, q3: float = 0.0, reason: str = "") -> dict[str, str]:
        return {**self.env, "FAKE_CLAUDE_ANSWER": json.dumps({"q1": q1, "q2": q2, "q3": q3, "reason": reason})}

    def test_claude_is_called_without_tools_sessions_or_recursion_and_gets_the_context(self) -> None:
        env = self.answer(0.1, 0.1, 0.1)
        self.assertIsNone(self.pre(JUDGE_CMD, env).output)  # not refused: no opinion
        rec = json.loads(self.record.read_text(encoding="utf-8"))
        argv = rec["argv"]
        self.assertEqual(rec["nested"], "1")  # the child's own hook exits at once
        self.assertIn("-p", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "haiku")
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--disallowedTools") + 1], "mcp__*")  # no MCP tools either
        self.assertEqual(argv[argv.index("--max-turns") + 1], "1")
        self.assertIn("--no-session-persistence", argv)
        schema = json.loads(argv[argv.index("--json-schema") + 1])
        self.assertEqual(schema["required"], ["q1", "q2", "q3", "reason"])
        self.assertIn("danger-review: context:", rec["stdin"])  # the classifier's reading goes to the judge
        self.assertIn(JUDGE_CMD, rec["stdin"])
        self.assertIn("demo-app", rec["stdin"])  # the owned scope is part of the question

    def test_a_refusal_asks_the_owner_with_the_judges_reason(self) -> None:
        decision, reason = self.decision(self.pre(JUDGE_CMD, self.answer(0.9, 0.0, 0.0, "deletes the only copy")))
        self.assertEqual(decision, "ask")
        self.assertIn("the judge model (claude-cli) refused this call: deletes the only copy", reason)
        self.assertEqual(self.events("judge-verdict")[0]["decision"], "refused")

    def test_the_threshold_comes_from_the_adapter(self) -> None:
        self.write_adapter({**DEMO, "judge": {"threshold": 0.95}})
        self.assertIsNone(self.pre(JUDGE_CMD, self.answer(0.9, 0.9, 0.9)).output)
        self.write_adapter({**DEMO, "judge": {"threshold": 0.5, "model": "claude-haiku-5-5"}})
        self.assertEqual(self.decision(self.pre(JUDGE_CMD, self.answer(0.0, 0.6, 0.0)))[0], "ask")
        argv = json.loads(self.record.read_text(encoding="utf-8"))["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "claude-haiku-5-5")

    def test_a_judge_that_cannot_answer_fails_open_and_says_so(self) -> None:
        for env in ({**self.env, "FAKE_CLAUDE_EXIT": "3"}, {**self.env}, {"PATH": str(self.bin / "nowhere")}):
            out = self.pre(JUDGE_CMD, env)
            self.assertEqual(self.decision(out)[0], None)
            assert out.output is not None
            self.assertIn("not judged", out.output["systemMessage"])
        self.assertEqual(len(self.events("judge-error")), 3)

    def test_a_hung_claude_is_ended_at_the_timeout_with_everything_it_started(self) -> None:
        self.write_adapter({**DEMO, "judge": {"timeout_seconds": 5}})
        start = time.monotonic()
        out = self.pre(JUDGE_CMD, {**self.answer(0.9, 0, 0), "FAKE_CLAUDE_SLEEP": "30"})  # on Windows the sleeper is a child of the `.cmd` shim
        self.assertLess(time.monotonic() - start, 20)
        assert out.output is not None
        self.assertIn("did not answer in 5 seconds", out.output["systemMessage"])

    def test_a_command_the_classifier_decides_never_reaches_the_judge(self) -> None:
        self.assertEqual(self.decision(self.pre("oc -n other delete pod x", self.answer()))[0], "ask")
        self.assertFalse(self.record.exists())
        self.pre("oc get pods -A", self.answer())
        self.assertFalse(self.record.exists())

    def test_with_the_judge_off_a_judge_verdict_goes_to_the_owner(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "off"}})
        decision, reason = self.decision(self.pre(JUDGE_CMD, self.answer()))
        self.assertEqual(decision, "ask")
        self.assertIn("no judge model is configured", reason)
        self.assertFalse(self.record.exists())

    def test_a_judged_ask_in_a_run_without_a_prompt_is_denied_as_pending_but_not_reported(self) -> None:
        decision, reason = self.decision(self.pre(JUDGE_CMD, {**self.answer(0.9, 0, 0, "x"), "DANGER_REVIEW_HEADLESS": "pending"}))
        self.assertEqual(decision, "deny")
        self.assertNotIn("Queued as", reason)  # a judge finding raised to ask is not queued, as in omp
        self.assertFalse((self.root / ".omp" / "state" / "danger-review-queue.json").exists())


class ApiBackendTests(HookCase):
    adapter = {**DEMO, "judge": {"backend": "api", "model": "claude-haiku-5-5"}}

    def env(self, server: ApiServer, key: str = "sk-test-key-123") -> dict[str, str]:
        return {"ANTHROPIC_API_KEY": key, "ANTHROPIC_BASE_URL": server.url}

    def test_the_request_names_the_model_and_the_key_stays_out_of_the_log(self) -> None:
        with ApiServer((200, tool_use(0.9, 0.1, 0.1, "wipes data"))) as server:
            decision, reason = self.decision(self.pre(JUDGE_CMD, self.env(server)))
        self.assertEqual(decision, "ask")
        self.assertIn("(api) refused this call: wipes data", reason)
        (req,) = server.requests
        self.assertEqual(req["path"], "/v1/messages")
        self.assertEqual(req["headers"]["authorization"], "Bearer sk-test-key-123")
        self.assertIn("anthropic-version", req["headers"])
        self.assertEqual(req["body"]["model"], "claude-haiku-5-5")
        self.assertEqual(req["body"]["tool_choice"], {"type": "tool", "name": "report"})
        self.assertIn(JUDGE_CMD, req["body"]["messages"][0]["content"])
        self.assertNotIn("sk-test-key-123", json.dumps(self.log()))

    def test_a_low_answer_gives_no_opinion(self) -> None:
        with ApiServer((200, tool_use(0.1, 0.2, 0.0))) as server:
            self.assertIsNone(self.pre(JUDGE_CMD, self.env(server)).output)

    def test_a_missing_key_a_server_error_and_a_bad_answer_fail_open(self) -> None:
        with ApiServer((200, tool_use(0.9, 0, 0))) as server:
            out = self.pre(JUDGE_CMD, {"ANTHROPIC_BASE_URL": server.url})
            self.assertEqual(server.requests, [])
        assert out.output is not None
        self.assertIn("ANTHROPIC_API_KEY is not set", out.output["systemMessage"])
        for reply in ((500, {"error": "x"}), (200, {"content": [{"type": "text", "text": "yes"}]}), (200, tool_use(2.0, 0, 0))):
            with ApiServer(reply) as server:
                out = self.pre(JUDGE_CMD, self.env(server))
            assert out.output is not None
            self.assertIn("not judged", out.output["systemMessage"], reply)
        self.assertNotIn("sk-test-key-123", json.dumps(self.log()))

    def test_the_api_backend_needs_a_named_model(self) -> None:
        with self.assertRaises(dc_adapter.AdapterError) as ctx:
            adapter(backend="api")
        self.assertIn("judge.model must be named", str(ctx.exception))

    def test_other_judge_settings_are_checked(self) -> None:
        for bad in ({"backend": "gpt"}, {"threshold": 0}, {"threshold": 1.5}, {"timeout_seconds": 1}, {"max_turns": 9}, {"model": "bad model!"}, {"extra": 1}):
            with self.assertRaises(dc_adapter.AdapterError, msg=str(bad)):
                adapter(**bad)
        self.assertEqual(adapter()["judge"]["backend"], "claude-cli")


class JudgeCallTests(unittest.TestCase):
    def test_off_asks_no_model(self) -> None:
        self.assertIsNone(judge_call(adapter(backend="off"), "x", None, {}))

    def test_a_missing_claude_is_an_error_not_a_pass(self) -> None:
        with self.assertRaises(JudgeError):
            judge_call(adapter(), "x", None, {"PATH": str(Path(tempfile.gettempdir()) / "dr-no-such-folder")})


if __name__ == "__main__":
    unittest.main()
