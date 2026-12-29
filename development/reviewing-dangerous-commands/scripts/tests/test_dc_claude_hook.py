#!/usr/bin/env python3
"""Tests for the Claude Code hook (claude_hook.py, dc_rules/claude.py): what Claude Code is told for each verdict, where no
owner prompt can be shown, and what an owner's yes leaves behind. The guards are in test_dc_claude_guards.py.

Run:  python test_dc_claude_hook.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from dc_claudelib import ASK_CMD, BLOCK_CMD, JUDGE_CMD, HookCase
from dc_testlib import DEMO

from dc_rules import claude as cc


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

    def test_what_the_project_hook_or_its_child_prints_does_not_spoil_the_answer(self) -> None:
        hook = self.root / "scripts" / "hooks" / "noisy.py"
        hook.parent.mkdir(parents=True)
        hook.write_text(
            "import subprocess, sys\n\n"
            "def review(tool, text, **context):\n"
            "    print('review_hook: saw a call')\n"
            "    subprocess.run([sys.executable, '-c', 'print(\"child of the hook\")'], check=False)\n"
            "    return []\n",
            encoding="utf-8",
        )
        self.write_adapter({**DEMO, "hook": "scripts/hooks/noisy.py"})
        res = self.spawn("pre", self.payload(ASK_CMD))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")  # stdout is the one JSON object
        self.assertIn(b"review_hook: saw a call", res.stderr)
        self.assertIn(b"child of the hook", res.stderr)

    def test_the_judges_variable_exempts_nothing_but_the_judge_call(self) -> None:
        env = {"DANGER_REVIEW_NESTED": "1"}
        res = self.spawn("pre", self.payload(BLOCK_CMD), env)
        self.assertEqual(json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        edit = self.spawn("pre", self.payload(tool="Write", tool_input={"file_path": str(self.root / ".claude" / "settings.json"), "content": "{}"}), env)
        self.assertEqual(json.loads(edit.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")
        with mock.patch.object(cc, "judge_call", side_effect=AssertionError("the judge must not be asked in its own session")):
            decision, reason = self.decision(self.pre(JUDGE_CMD, env))
        self.assertEqual(decision, "ask")
        self.assertIn("no judge is asked", reason)

    def test_a_broken_adapter_asks_about_every_command(self) -> None:
        (self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md").write_text("```json\n{ nope }\n```\n", encoding="utf-8")
        decision, reason = self.decision(self.pre("ls"))
        self.assertEqual(decision, "ask")
        self.assertIn("adapter invalid", reason)

    def test_a_failure_inside_the_review_asks_instead_of_letting_the_call_through(self) -> None:
        with mock.patch.object(cc, "classify", side_effect=RuntimeError("boom")):
            decision, reason = self.decision(self.pre(ASK_CMD))
            self.assertEqual(decision, "ask")
            self.assertIn("RuntimeError", reason)
            for kw in ({"mode": "bypassPermissions"}, {"mode": "dontAsk"}, {"env": {"DANGER_REVIEW_HEADLESS": "pending"}}):
                env, mode = kw.get("env"), kw.get("mode", "default")
                assert not isinstance(env, str) and isinstance(mode, str)
                decision, reason = self.decision(self.pre(ASK_CMD, env, mode=mode))
                self.assertEqual(decision, "deny", kw)  # nobody can be asked there
                self.assertIn("pending, not refused", reason)

    def test_other_tools_are_not_reviewed(self) -> None:
        out = self.call("pre", self.payload(tool="WebFetch", tool_input={"url": "https://example.com"}))
        self.assertEqual(out.output, None)

    def test_a_skills_injected_command_is_reviewed_and_an_ask_is_a_pending_deny(self) -> None:
        decision, reason = self.decision(self.pre(ASK_CMD, event="PreSkillShellCommand", command_name="deploy", invoked_by="claude"))
        self.assertEqual(decision, "deny")  # Claude Code gives `ask` no prompt on this event
        self.assertIn("pending, not refused", reason)
        self.assertEqual(self.decision(self.pre(BLOCK_CMD, event="PreSkillShellCommand"))[0], "deny")
        self.assertIsNone(self.pre("oc get pods -A", event="PreSkillShellCommand").output)


class NoDialogTests(HookCase):
    def test_bypass_and_dont_ask_modes_deny_as_pending_and_queue_the_call(self) -> None:
        for mode in ("bypassPermissions", "dontAsk"):
            decision, reason = self.decision(self.pre(ASK_CMD, mode=mode))
            self.assertEqual(decision, "deny", mode)
            self.assertIn("pending, not refused", reason)
            self.assertIn("Do not route around it", reason)
            self.assertIn("Queued as #1", reason)
        self.assertEqual([e["id"] for e in self.queued()], [1])  # the same call keeps its number
        self.assertEqual([e["decision"] for e in self.events("owner-decision")], ["pending", "pending"])

    def test_the_adapter_can_say_that_ask_prompts_in_bypass_mode(self) -> None:
        self.write_adapter({**DEMO, "claude_code": {"ask_in_bypass": True}})
        self.assertEqual(self.decision(self.pre(ASK_CMD, mode="bypassPermissions"))[0], "ask")

    def test_file_tool_asks_are_pending_denials_where_nobody_can_be_asked(self) -> None:
        adapter = ".agents/adapters/reviewing-dangerous-commands/adapter.md"
        for tool, rel in (("Write", ".claude/settings.json"), ("Edit", adapter)):
            for kw in ({"mode": "bypassPermissions"}, {"mode": "dontAsk"}, {"env": {"DANGER_REVIEW_HEADLESS": "pending"}}, {"env": {"DANGER_REVIEW_HEADLESS": "defer"}}):
                env, mode = kw.get("env"), kw.get("mode", "default")
                assert not isinstance(env, str) and isinstance(mode, str)
                pay = self.payload(tool=tool, mode=mode, tool_input={"file_path": str(self.root / rel)})
                decision, reason = self.decision(self.call("pre", pay, env))
                self.assertEqual(decision, "deny", (tool, kw))
                self.assertIn("pending, not refused", reason)

    def test_headless_runs_are_pending_or_deferred(self) -> None:
        self.assertEqual(self.decision(self.pre(ASK_CMD, {"DANGER_REVIEW_HEADLESS": "pending"}))[0], "deny")
        decision, reason = self.decision(self.pre(ASK_CMD, {"DANGER_REVIEW_HEADLESS": "defer"}))
        self.assertEqual(decision, "defer")
        self.assertIn("can be resumed", reason)
        self.assertEqual(len(self.queued()), 1)

    def test_a_deferral_in_bypass_mode_is_a_pending_deny(self) -> None:
        # an interactive session sends `defer` through its normal flow, which in this mode would run the call
        for adapter in (DEMO, {**DEMO, "claude_code": {"ask_in_bypass": True}}):
            self.write_adapter(adapter)
            decision, reason = self.decision(self.pre(ASK_CMD, {"DANGER_REVIEW_HEADLESS": "defer"}, mode="bypassPermissions"))
            self.assertEqual(decision, "deny")
            self.assertIn("pending, not refused", reason)

    def test_the_owner_approves_a_call_for_a_run_by_the_hash_the_report_shows(self) -> None:
        defer = {"DANGER_REVIEW_HEADLESS": "defer"}
        self.assertEqual(self.decision(self.pre(ASK_CMD, defer))[0], "defer")
        (line,) = self.queued()
        env = {**defer, "DANGER_REVIEW_APPROVE": line["hash"][:12]}
        self.assertEqual(self.decision(self.pre(ASK_CMD, env))[0], "allow")
        self.assertEqual(self.decision(self.pre("oc -n other delete pod y", env))[0], "defer")  # another call is not covered
        self.assertEqual(self.decision(self.pre(ASK_CMD, {**defer, "DANGER_REVIEW_APPROVE": line["hash"][:11]}))[0], "defer")  # too short a prefix
        self.assertEqual(self.events("owner-decision")[1]["decided_by"], "user")

    def test_an_approval_is_bound_to_the_tool_and_to_the_files_the_call_names(self) -> None:
        script = self.root / "deploy.sh"
        script.write_text("echo one\n", encoding="utf-8")
        cmd = "./deploy.sh --env prod"  # the adapter's `no-prod-deploy` rule: ask
        pending = {"DANGER_REVIEW_HEADLESS": "pending"}
        self.assertEqual(self.decision(self.pre(cmd, pending))[0], "deny")
        env = {**pending, "DANGER_REVIEW_APPROVE": self.queued()[0]["hash"]}
        self.assertEqual(self.decision(self.call("pre", self.payload(cmd, tool="PowerShell"), env))[0], "deny")  # the owner saw a Bash call
        self.assertEqual(self.decision(self.pre(cmd, env))[0], "allow")
        script.write_text("echo two; rm -rf data\n", encoding="utf-8")  # the file the owner approved has changed
        self.assertEqual(self.decision(self.pre(cmd, env))[0], "deny")

    def test_a_block_is_never_approved(self) -> None:
        ad = cc.load_adapter(self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md")
        digest = cc.approval_hash("bash", BLOCK_CMD, cc.classify("bash", BLOCK_CMD, ad, self.root), self.root)
        self.assertEqual(self.decision(self.pre(BLOCK_CMD, {"DANGER_REVIEW_APPROVE": digest}))[0], "deny")

    def test_a_subagents_ask_is_reported_and_leaves_the_report_when_it_ran(self) -> None:
        pay = self.payload(ASK_CMD, agent_id="a1", agent_type="Explore", call_id="toolu_sub")
        self.assertEqual(self.decision(self.call("pre", pay))[0], "ask")
        self.assertEqual(len(self.queued()), 1)
        self.call("post", {**pay, "hook_event_name": "PostToolUse", "tool_response": {}})
        self.assertEqual(self.queued(), [])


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

    def test_an_approval_does_not_carry_over_to_another_command_or_tool_with_the_same_tool_call_id(self) -> None:
        self.call("pre", self.payload(self.CMD, call_id="toolu_same"))
        self.call("post", {**self.payload("oc -n demo-app delete deployment other", call_id="toolu_same"), "hook_event_name": "PostToolUse", "tool_response": {}})
        self.call("pre", self.payload(self.CMD, call_id="toolu_tool"))
        self.call("post", {**self.payload(self.CMD, tool="PowerShell", call_id="toolu_tool"), "hook_event_name": "PostToolUse", "tool_response": {}})
        self.assertEqual(self.events("owner-decision"), [])

    def test_a_hook_finding_is_never_remembered_as_a_grant(self) -> None:
        pay = self.payload("claude -p hi --bare", call_id="toolu_bare")
        self.assertEqual(self.decision(self.call("pre", pay))[0], "ask")
        self.call("post", {**pay, "hook_event_name": "PostToolUse", "tool_response": {}})
        self.assertNotIn("granted", self.events("owner-decision")[0])
        self.assertEqual(self.decision(self.pre("claude -p hi --bare"))[0], "ask")


if __name__ == "__main__":
    unittest.main()
