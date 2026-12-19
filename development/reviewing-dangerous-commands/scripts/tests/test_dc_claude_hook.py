#!/usr/bin/env python3
"""Tests for the Claude Code hook (claude_hook.py, dc_rules/claude.py): what Claude Code is told for each verdict, where no
owner prompt can be shown, what an owner's yes leaves behind, and the guards on the review's own files.

Run:  python test_dc_claude_hook.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import unittest

from dc_claudelib import ASK_CMD, BLOCK_CMD, HookCase
from dc_testlib import DEMO

from dc_rules import claude as cc
from dc_rules.queue import call_hash


class VerdictTests(HookCase):
    def test_allowed_commands_give_no_opinion(self) -> None:
        for cmd in ("ls -la", "oc get pods -A"):
            out = self.pre(cmd)
            self.assertEqual((out.output, out.code), (None, 0), cmd)
        self.assertEqual([e["decision"] for e in self.log()], ["allow"])  # `ls` names no risky word: not even classified

    def test_a_block_is_denied_with_the_reason(self) -> None:
        decision, reason = self.decision(self.pre(BLOCK_CMD))
        self.assertEqual(decision, "deny")
        self.assertIn("refused", reason)
        self.assertEqual(self.events("classified")[0]["decision"], "block")

    def test_an_ask_goes_to_claude_codes_own_prompt(self) -> None:
        decision, reason = self.decision(self.pre(ASK_CMD))
        self.assertEqual(decision, "ask")
        self.assertIn("the demo owner", reason)
        self.assertIn("pending, not refused", reason)  # what Claude reads if the prompt is not answered

    def test_runs_as_claude_code_starts_it(self) -> None:
        res = self.spawn("pre", self.payload(BLOCK_CMD))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        quiet = self.spawn("pre", self.payload("oc get pods -A"))
        self.assertEqual((quiet.returncode, quiet.stdout), (0, b""))

    def test_unreadable_input_blocks_a_call_and_ignores_a_result(self) -> None:
        pre = self.spawn("pre", "not json")
        self.assertEqual(pre.returncode, 2)
        self.assertIn(b"blocked", pre.stderr)
        self.assertEqual(self.spawn("post", "not json").returncode, 0)

    def test_the_nested_judge_session_is_not_reviewed(self) -> None:
        res = self.spawn("pre", self.payload(BLOCK_CMD), {"DANGER_REVIEW_NESTED": "1"})
        self.assertEqual((res.returncode, res.stdout), (0, b""))

    def test_a_broken_adapter_asks_about_every_command(self) -> None:
        (self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md").write_text("```json\n{ nope }\n```\n", encoding="utf-8")
        decision, reason = self.decision(self.pre("ls"))
        self.assertEqual(decision, "ask")
        self.assertIn("adapter invalid", reason)

    def test_a_failure_inside_the_review_asks_instead_of_letting_the_call_through(self) -> None:
        original = cc.classify
        cc.classify = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[assignment]
        try:
            decision, reason = self.decision(self.pre(ASK_CMD))
        finally:
            cc.classify = original  # type: ignore[assignment]
        self.assertEqual(decision, "ask")
        self.assertIn("RuntimeError", reason)

    def test_other_tools_are_not_reviewed(self) -> None:
        out = self.call("pre", self.payload(tool="WebFetch", tool_input={"url": "https://example.com"}))
        self.assertEqual(out.output, None)


class NoDialogTests(HookCase):
    def test_bypass_and_dont_ask_modes_deny_as_pending_and_queue_the_call(self) -> None:
        for mode in ("bypassPermissions", "dontAsk"):
            decision, reason = self.decision(self.pre(ASK_CMD, mode=mode))
            self.assertEqual(decision, "deny", mode)
            self.assertIn("pending, not refused", reason)
            self.assertIn("Do not route around it", reason)
            self.assertIn("Queued as #1", reason)
        report = json.loads((self.root / DEMO_QUEUE).read_text(encoding="utf-8"))["entries"]
        self.assertEqual([e["id"] for e in report], [1])  # the same call keeps its number
        self.assertEqual(report[0]["hash"], call_hash("bash", None, ASK_CMD))
        self.assertEqual([e["decision"] for e in self.events("owner-decision")], ["pending", "pending"])

    def test_the_adapter_can_say_that_ask_prompts_in_bypass_mode(self) -> None:
        self.write_adapter({**DEMO, "claude_code": {"ask_in_bypass": True}})
        self.assertEqual(self.decision(self.pre(ASK_CMD, mode="bypassPermissions"))[0], "ask")

    def test_headless_runs_are_pending_or_deferred(self) -> None:
        self.assertEqual(self.decision(self.pre(ASK_CMD, {"DANGER_REVIEW_HEADLESS": "pending"}))[0], "deny")
        decision, reason = self.decision(self.pre(ASK_CMD, {"DANGER_REVIEW_HEADLESS": "defer"}))
        self.assertEqual(decision, "defer")
        self.assertIn("can be resumed", reason)
        self.assertEqual(len(json.loads((self.root / DEMO_QUEUE).read_text(encoding="utf-8"))["entries"]), 1)

    def test_the_owner_approves_a_call_for_a_run_by_its_hash(self) -> None:
        env = {"DANGER_REVIEW_HEADLESS": "defer", "DANGER_REVIEW_APPROVE": call_hash("bash", None, ASK_CMD)[:12]}
        self.assertEqual(self.decision(self.pre(ASK_CMD, env))[0], "allow")
        self.assertEqual(self.decision(self.pre("oc -n other delete pod y", env))[0], "defer")  # another call is not covered
        self.assertEqual(self.decision(self.pre(BLOCK_CMD, {"DANGER_REVIEW_APPROVE": call_hash("bash", None, BLOCK_CMD)}))[0], "deny")  # a block is never approved
        self.assertEqual(self.events("owner-decision")[0]["decided_by"], "user")

    def test_a_short_prefix_approves_nothing(self) -> None:
        env = {"DANGER_REVIEW_HEADLESS": "pending", "DANGER_REVIEW_APPROVE": call_hash("bash", None, ASK_CMD)[:6]}
        self.assertEqual(self.decision(self.pre(ASK_CMD, env))[0], "deny")

    def test_a_subagents_ask_is_reported_and_leaves_the_report_when_it_ran(self) -> None:
        pay = self.payload(ASK_CMD, agent_id="a1", agent_type="Explore", call_id="toolu_sub")
        self.assertEqual(self.decision(self.call("pre", pay))[0], "ask")
        self.assertEqual(len(json.loads((self.root / DEMO_QUEUE).read_text(encoding="utf-8"))["entries"]), 1)
        self.call("post", {**pay, "hook_event_name": "PostToolUse", "tool_response": {}})
        self.assertEqual(json.loads((self.root / DEMO_QUEUE).read_text(encoding="utf-8"))["entries"], [])


DEMO_QUEUE = ".omp/state/danger-review-queue.json"


class OwnerYesTests(HookCase):
    adapter = {**DEMO, "grants": {"ttl_minutes": 5}}
    CMD = "oc -n demo-app delete deployment demo-db"  # a protected object: `ask`, and the finding is grantable

    def test_a_call_that_ran_after_the_prompt_is_logged_and_granted(self) -> None:
        pay = self.payload(self.CMD, call_id="toolu_yes")
        self.assertEqual(self.decision(self.call("pre", pay))[0], "ask")
        self.assertIsNone(self.call("post", {**pay, "hook_event_name": "PostToolUse", "tool_response": {}}).output)
        (line,) = self.events("owner-decision")
        self.assertEqual((line["decision"], line["decided_by"]), ("allowed", "user"))
        self.assertEqual(line["granted"], ["k8s-protected delete deployment/demo-db"])
        again = self.pre(self.CMD + " --wait=false")  # the grant is remembered for the same object
        self.assertEqual(again.output, None)
        self.assertEqual(self.events("classified")[-1]["mark"], "owner-approved")

    def test_a_failed_call_after_the_prompt_counts_too(self) -> None:
        pay = self.payload(self.CMD, call_id="toolu_failed")
        self.call("pre", pay)
        self.call("post", {**pay, "hook_event_name": "PostToolUseFailure", "tool_response": "exit 1"})
        self.assertEqual(self.events("owner-decision")[0]["decision"], "allowed")

    def test_a_call_the_hook_never_asked_about_is_not_recorded_as_approved(self) -> None:
        pay = self.payload(self.CMD, call_id="toolu_forged")
        self.call("post", {**pay, "hook_event_name": "PostToolUse", "tool_response": {}})
        self.assertEqual(self.events("owner-decision"), [])
        self.assertFalse((self.root / ".omp" / "state" / "danger-review-grants.json").exists())

    def test_an_approval_does_not_carry_over_to_another_command_with_the_same_tool_call_id(self) -> None:
        self.call("pre", self.payload(self.CMD, call_id="toolu_same"))
        self.call("post", {**self.payload("oc -n demo-app delete deployment other", call_id="toolu_same"), "hook_event_name": "PostToolUse", "tool_response": {}})
        self.assertEqual(self.events("owner-decision"), [])


class GuardTests(HookCase):
    def test_file_tools_may_not_touch_the_grants_or_state_file(self) -> None:
        for tool, key in (("Read", "file_path"), ("Edit", "file_path"), ("Write", "file_path"), ("NotebookEdit", "notebook_path")):
            for name in ("danger-review-grants.json", "danger-review-claude-asked.json"):
                out = self.call("pre", self.payload(tool=tool, tool_input={key: str(self.root / ".omp" / "state" / name)}))
                self.assertEqual(self.decision(out)[0], "deny", (tool, name))
        stream = self.call("pre", self.payload(tool="Read", tool_input={"file_path": str(self.root / ".omp/state/danger-review-grants.json::$DATA")}))
        self.assertEqual(self.decision(stream)[0], "deny")
        folder = self.call("pre", self.payload(tool="Grep", tool_input={"pattern": "x", "path": str(self.root / ".omp" / "state")}))
        self.assertEqual(self.decision(folder)[0], "deny")

    def test_the_queue_file_may_be_read_but_not_changed(self) -> None:
        path = str(self.root / ".omp" / "state" / "danger-review-queue.json")
        self.assertIsNone(self.call("pre", self.payload(tool="Read", tool_input={"file_path": path})).output)
        for tool in ("Edit", "Write"):
            self.assertEqual(self.decision(self.call("pre", self.payload(tool=tool, tool_input={"file_path": path})))[0], "deny", tool)

    def test_changing_the_settings_the_adapter_or_the_reviewer_needs_the_owner(self) -> None:
        for rel in (".claude/settings.json", ".claude/settings.local.json", ".agents/adapters/reviewing-dangerous-commands/adapter.md",
                    ".claude/skills/reviewing-dangerous-commands/scripts/claude_hook.py", ".agents/skills/reviewing-dangerous-commands/SKILL.md"):
            out = self.call("pre", self.payload(tool="Edit", tool_input={"file_path": str(self.root / rel)}))
            self.assertEqual(self.decision(out)[0], "ask", rel)
        self.assertIsNone(self.call("pre", self.payload(tool="Edit", tool_input={"file_path": str(self.root / "src" / "app.py")})).output)
        self.assertIsNone(self.call("pre", self.payload(tool="Read", tool_input={"file_path": str(self.root / ".claude" / "settings.json")})).output)

    def test_commands_that_start_claude_without_the_hook_ask_the_owner(self) -> None:
        for cmd in ("claude -p hi --bare", "claude.exe --safe-mode", "claude --settings '{\"disableAllHooks\":true}' -p x", "claude -p x --setting-sources user",
                    "claude --dangerously-skip-permissions", "claude --permission-mode bypassPermissions -p x",
                    "DANGER_REVIEW_NESTED=1 claude -p x", "CLAUDE_CODE_SIMPLE=1 claude -p x"):
            decision, reason = self.decision(self.pre(cmd))
            self.assertEqual(decision, "ask", cmd)
            self.assertIn("review", reason, cmd)

    def test_ordinary_claude_commands_and_mentions_are_left_alone(self) -> None:
        for cmd in ("claude --version", "claude -p 'summarise the diff'", "git commit -m 'document claude --bare'", "echo claude"):
            self.assertIsNone(self.pre(cmd).output, cmd)

    def test_a_command_may_not_name_the_state_or_grants_file(self) -> None:
        for cmd in ("cat .omp/state/danger-review-claude-asked.json", "type .omp\\state\\danger-review-grants.json"):
            self.assertEqual(self.decision(self.pre(cmd))[0], "deny", cmd)

    def test_the_same_reviews_apply_to_the_powershell_tool(self) -> None:
        out = self.call("pre", self.payload(ASK_CMD, tool="PowerShell"))
        self.assertEqual(self.decision(out)[0], "ask")


if __name__ == "__main__":
    unittest.main()
