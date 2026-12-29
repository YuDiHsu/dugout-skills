#!/usr/bin/env python3
"""Tests for the Codex hook (codex_hook.py, dc_rules/codex.py): what Codex is told for each verdict, how the owner's yes
is proven and used once, and what is denied when it cannot be proven. The guards are in test_dc_codex_guards.py, the
shells in test_dc_codex_shells.py, the generated settings in test_dc_codex_settings.py.

Run:  python test_dc_codex_hook.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from dc_claudelib import fake_claude
from dc_codexlib import ASK_CMD, BLOCK_CMD, HOOK, JUDGE_CMD, CodexCase
from dc_testlib import DEMO, SCRIPTS

from dc_rules import claude as cc
from dc_rules import codex as cx
from dc_rules import grants
from dc_rules.claude_judge import Answer, JudgeError
from dc_rules.harness import Watch


class VerdictTests(CodexCase):
    def test_allowed_commands_give_no_opinion(self) -> None:
        for cmd in ("ls -la", "git status"):
            out = self.pre(cmd)
            self.assertEqual((out.output, out.code), (None, 0), cmd)

    def test_a_block_is_denied_with_the_reason(self) -> None:
        decision, reason = self.decision(self.pre(BLOCK_CMD))
        self.assertEqual(decision, "deny")
        self.assertIn("refused", reason)
        self.assertEqual(self.state(), [])  # nothing to approve

    def test_an_ask_is_rewritten_into_the_gate_and_nothing_else(self) -> None:
        out = self.pre(ASK_CMD)
        assert out.output is not None
        spec = out.output["hookSpecificOutput"]
        self.assertEqual(set(spec), {"hookEventName", "permissionDecision", "updatedInput"})
        self.assertEqual(set(spec["updatedInput"]), {"command"})
        gate = spec["updatedInput"]["command"]
        script = (SCRIPTS / "codex_gate.py").as_posix()
        self.assertTrue(gate.startswith(f"python3 -X danger-review-gate '{script}' n"), gate)
        self.assertIn("the demo owner", gate)
        self.assertIn("no-prod-deploy", gate)
        self.assertIn("deploy.sh --env prod", gate)  # the owner reads the real command
        (record,) = [json.loads(p.read_text(encoding="utf-8")) for p in self.state("pending-")]
        self.assertEqual((record["asked"], record["gate"], record["tool_call_id"]), (False, gate, "call_1"))
        self.assertNotIn("text", record)  # the call is kept as a hash and a redacted head only

    def test_the_gate_starts_with_the_launcher_of_the_platform(self) -> None:
        self.assertTrue(self.gate(self.pre(ASK_CMD, platform="windows")).startswith("py -3 -X danger-review-gate '"))

    def test_a_judge_verdict_goes_to_the_adapters_judge(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "api", "model": "m"}})
        with mock.patch.object(cx, "judge_call", return_value=Answer(False, [0.1, 0.1, 0.1], "", "api")):
            self.assertEqual(self.pre(JUDGE_CMD).output, None)  # the judge let it through
        with mock.patch.object(cx, "judge_call", return_value=Answer(True, [0.9, 0.1, 0.1], "rewrites the index", "api")):
            gate = self.gate(self.pre(JUDGE_CMD))
        self.assertIn("rewrites the index", gate)  # a refusal becomes an ask, with the judge's reason
        with mock.patch.object(cx, "judge_call", side_effect=JudgeError("no key")):
            out = self.pre(JUDGE_CMD)
        assert out.output is not None
        self.assertIn("could not answer", out.output["systemMessage"])  # fail open, as in the other harnesses
        self.assertNotIn("hookSpecificOutput", out.output)

    def test_a_judge_program_that_is_not_installed_asks_the_owner_instead_of_passing(self) -> None:
        self.write_adapter(DEMO)  # judge.backend is `claude-cli` unless the adapter says otherwise
        empty, programs = self.root / "no-programs", self.root / "programs"
        empty.mkdir()
        fake_claude(programs)
        with mock.patch.object(cx, "judge_call", side_effect=AssertionError("there is no judge to ask")):
            gate = self.gate(self.pre(JUDGE_CMD, {"PATH": str(empty)}))
        self.assertIn("the judge program `claude` is not installed", gate)  # the owner decides, as with `off`
        noted = self.events("judge-verdict")[-1]
        self.assertEqual(noted["decision"], "no-judge")
        self.assertIn("`claude` program is not on PATH", noted["detail"])
        self.assertEqual(self.decision(self.pre(JUDGE_CMD, {"PATH": str(empty)}, mode="bypassPermissions"))[0], "deny")  # pending where nobody can be asked
        with mock.patch.object(cx, "judge_call", return_value=Answer(False, [0.1, 0.1, 0.1], "", "claude-cli")) as asked:
            self.assertEqual(self.pre(JUDGE_CMD, {"PATH": str(programs)}).output, None)  # installed: the judge is asked
        self.assertEqual(asked.call_count, 1)
        with mock.patch.object(cx, "judge_call", side_effect=JudgeError("claude exited with status 1")):
            out = self.pre(JUDGE_CMD, {"PATH": str(programs)})
        assert out.output is not None
        self.assertIn("could not answer", out.output["systemMessage"])  # a judge that is there and fails: unjudged, as documented

    def test_without_a_judge_a_judge_verdict_asks_the_owner(self) -> None:
        self.assertIn("judge.backend is off", self.gate(self.pre(JUDGE_CMD)))

    def test_a_bash_call_without_command_text_is_denied(self) -> None:
        for command in (None, ["ls"], {"a": 1}):
            self.assertEqual(self.decision(self.pre(command))[0], "deny", command)
        self.assertEqual(self.pre("  ").output, None)
        self.assertEqual(self.pre("x", tool="mcp__fs__read").output, None)  # not a tool the hook reviews

    def test_runs_as_codex_starts_it(self) -> None:
        res = self.spawn("pre", self.payload(BLOCK_CMD))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        quiet = self.spawn("pre", self.payload("git status"))
        self.assertEqual((quiet.returncode, quiet.stdout), (0, b""))
        unreadable = self.spawn("pre", "not json")
        self.assertEqual(unreadable.returncode, 2)
        self.assertIn(b"blocked", unreadable.stderr)
        self.assertEqual(self.spawn("post", "not json").returncode, 0)  # only a `pre` call can be blocked


class ApprovalTests(CodexCase):
    def test_a_yes_in_codexs_prompt_lets_the_identical_call_through_once(self) -> None:
        said = self.approve(ASK_CMD)
        self.assertIn("approved", self.context(said))
        self.assertIn("again", self.context(said))
        assert said.output is not None
        self.assertNotIn("systemMessage", said.output)
        self.assertEqual(self.state("pending-"), [])
        self.assertEqual(len(self.state("pass-")), 1)
        self.assertEqual(self.pre(ASK_CMD).output, None)  # sent again: it runs under Codex's own sandbox and approvals
        self.assertEqual(self.state("pass-"), [])
        self.assertTrue(self.gate(self.pre(ASK_CMD)))  # a third time: asked again
        decided = [(e["decision"], e["decided_by"]) for e in self.events("owner-decision")]
        self.assertEqual(decided, [("allowed", "user"), ("allowed", "user")])
        self.assertTrue(all(e["command"] == ASK_CMD for e in self.events("owner-decision")))

    def test_a_no_leaves_nothing_behind(self) -> None:
        gate = self.asked(ASK_CMD)
        self.prompt_shown(gate)  # Codex prompts, the owner declines: no PostToolUse follows
        self.assertEqual(self.state("pass-"), [])
        self.assertTrue(self.gate(self.pre(ASK_CMD)))
        self.assertEqual(self.events("owner-decision"), [])

    def test_a_gate_that_ran_without_a_prompt_approves_nothing_and_says_so(self) -> None:
        gate = self.asked(ASK_CMD)  # the rule file is missing: no PermissionRequest, Codex just runs the gate
        said = self.gate_ran(gate)
        self.assertIn("danger-review.rules", self.context(said))
        self.assertIn("pending, not refused", self.context(said))
        assert said.output is not None
        self.assertIn("danger-review.rules", said.output["systemMessage"])  # the owner is told too
        self.assertEqual(self.state("pass-"), [])
        self.assertTrue(self.gate(self.pre(ASK_CMD)))
        self.assertEqual([e["decision"] for e in self.events("owner-decision")], ["pending"])

    def test_the_owner_is_told_in_the_adapters_language(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "off"}, "owner_dialog": {"language": "zh-TW"}})
        gate = self.asked(ASK_CMD)
        self.assertIn("核可", gate)
        said = self.gate_ran(gate)
        assert said.output is not None
        self.assertIn("沒有顯示核可提示", said.output["systemMessage"])

    def test_only_the_rewritten_tool_call_with_the_gates_output_counts(self) -> None:
        for label, kw in (("another tool call", {"call_id": "call_other"}), ("no output of the gate", {"response": "exec failed"}), ("another session", {"session": "sess-2"})):
            gate = self.asked(ASK_CMD)
            self.prompt_shown(gate)
            said = self.gate_ran(gate, **kw)
            self.assertIn("Nothing was approved", self.context(said), label)
            self.assertEqual(self.state("pass-"), [], label)
            self.assertEqual(self.state("pending-"), [], label)  # the question is used up either way

    def test_a_prompt_for_another_command_does_not_mark_the_question(self) -> None:
        gate = self.asked(ASK_CMD)
        self.prompt_shown(gate.replace("--env prod", "--env staging"))  # the nonce on a text the hook did not write
        self.prompt_shown(gate, session="sess-2")
        self.assertIn("danger-review.rules", self.context(self.gate_ran(gate)))
        self.assertEqual(self.state("pass-"), [])

    def test_a_question_that_expired_approves_nothing(self) -> None:
        later = cx._now() + timedelta(minutes=61)  # owner_dialog.timeout_minutes is 60 by default
        gate = self.asked(ASK_CMD)
        self.prompt_shown(gate)
        with mock.patch.object(cx, "_now", lambda: later):
            said = self.gate_ran(gate)
        self.assertIn("expired", self.context(said))
        self.assertEqual(self.state("pass-"), [])
        gate = self.asked(ASK_CMD)
        with mock.patch.object(cx, "_now", lambda: later):
            self.prompt_shown(gate)  # a prompt answered after the expiry is not noted either
        self.assertIn("Nothing was approved", self.context(self.gate_ran(gate)))

    def test_a_pass_expires(self) -> None:
        self.approve(ASK_CMD)
        later = cx._now() + timedelta(minutes=cx.PASS_MINUTES + 1)
        with mock.patch.object(cx, "_now", lambda: later):
            self.assertTrue(self.gate(self.pre(ASK_CMD)))
        self.assertEqual(self.state("pass-"), [])  # an expired pass is used up, not kept

    def test_a_pass_is_for_the_session_that_asked(self) -> None:
        self.approve(ASK_CMD)
        self.assertTrue(self.gate(self.pre(ASK_CMD, session="sess-2")))

    def test_a_gate_answered_twice_gives_one_pass(self) -> None:
        gate = self.asked(ASK_CMD)
        self.prompt_shown(gate)
        self.assertIn("approved", self.context(self.gate_ran(gate)))
        self.assertEqual(self.pre(ASK_CMD).output, None)
        self.prompt_shown(gate)
        again = self.gate_ran(gate)  # the same nonce again: its record is gone
        self.assertIn("Nothing was approved", self.context(again))
        self.assertEqual(self.state("pass-"), [])

    def test_a_script_changed_between_the_question_and_the_resend_is_asked_about_again(self) -> None:
        script = self.root / "deploy.sh"
        script.write_text("echo one\n", encoding="utf-8")
        self.approve(ASK_CMD)
        script.write_text("echo two; rm -rf data\n", encoding="utf-8")  # not the file the owner approved
        self.assertTrue(self.gate(self.pre(ASK_CMD)))
        script.write_text("echo one\n", encoding="utf-8")
        self.assertEqual(self.pre(ASK_CMD).output, None)  # the approved content again: the pass still holds

    def test_a_changed_working_directory_or_text_is_asked_about_again(self) -> None:
        sub = self.root / "sub"
        sub.mkdir()
        self.approve(ASK_CMD)
        self.assertTrue(self.gate(self.pre(ASK_CMD, cwd=sub)))
        self.assertTrue(self.gate(self.pre(ASK_CMD + " ")))
        self.assertTrue(self.gate(self.pre(ASK_CMD + " && echo done")))
        self.assertEqual(self.pre(ASK_CMD).output, None)

    def test_a_block_is_never_passed(self) -> None:
        res = cx.classify("bash", BLOCK_CMD, cx.load_adapter(self.adapter_path), self.root)
        cx.grant_pass(self.root, cx.call_digest(BLOCK_CMD, res, self.root), "sess-1")
        self.assertEqual(self.decision(self.pre(BLOCK_CMD))[0], "deny")

    def test_of_two_identical_calls_at_once_one_runs(self) -> None:
        self.approve(ASK_CMD)
        payload = json.dumps(self.payload(ASK_CMD)).encode("utf-8")
        procs = [subprocess.Popen([sys.executable, str(HOOK), "pre", "--root", str(self.root)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
        outs = [p.communicate(payload)[0] for p in procs]
        self.assertEqual([p.returncode for p in procs], [0, 0])
        self.assertEqual(sorted(bool(o) for o in outs), [False, True], outs)  # one passes, the other is asked about
        asked = json.loads(next(o for o in outs if o))
        self.assertIn("updatedInput", asked["hookSpecificOutput"])

    def test_a_pass_is_used_by_one_caller_only(self) -> None:
        cx.grant_pass(self.root, "d" * 64, "sess-1")
        start = threading.Barrier(16)
        got: list[bool] = []

        def use() -> None:
            start.wait()
            got.append(cx.use_pass(self.root, "d" * 64, "sess-1"))

        threads = [threading.Thread(target=use) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(got), [False] * 15 + [True])

    def test_an_unused_pass_does_not_outlive_the_grant_of_the_same_call(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "off"}, "grants": {"ttl_minutes": 5}})
        self.approve(ASK_CMD)
        later = cx._now() + timedelta(minutes=6)  # the grant is over; a pass alone lasts ten minutes
        with mock.patch.object(cx, "_now", lambda: later), mock.patch.object(grants, "_now", lambda: later):
            self.assertTrue(self.gate(self.pre(ASK_CMD)))
        self.approve("codex exec hello")  # the hook's own finding stores no grant: its pass keeps its ten minutes
        with mock.patch.object(cx, "_now", lambda: later), mock.patch.object(grants, "_now", lambda: later):
            self.assertEqual(self.pre("codex exec hello").output, None)

    def test_a_call_the_grant_lets_run_uses_up_its_pass(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "off"}, "grants": {"ttl_minutes": 60}})
        self.approve(ASK_CMD)
        self.assertEqual(len(self.state("pass-")), 1)
        self.assertEqual(self.pre(ASK_CMD).output, None)
        self.assertEqual(self.state("pass-"), [])

    def test_a_new_prompt_drops_the_open_questions_of_its_session_only(self) -> None:
        mine = self.asked(ASK_CMD, call_id="call_a")
        other = self.asked(ASK_CMD, call_id="call_b", session="sess-2")
        parallel = self.asked("./deploy.sh --env prod --second", call_id="call_c")  # another call drops nothing
        self.assertEqual(len(self.state("pending-")), 3)
        self.call("prompt", self.payload(event="UserPromptSubmit", prompt="go on"))
        self.assertEqual([p.name for p in self.state("pending-")], [f"pending-{self.nonce(other)}.json"])
        for gate, call_id in ((mine, "call_a"), (parallel, "call_c")):
            self.prompt_shown(gate)
            self.assertIn("Nothing was approved", self.context(self.gate_ran(gate, call_id)))
        self.assertEqual(self.state("pass-"), [])

    def test_a_yes_stores_the_grant_and_leaves_the_queue_report(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "off"}, "grants": {"ttl_minutes": 5}})
        self.assertEqual(self.decision(self.pre(ASK_CMD, mode="bypassPermissions"))[0], "deny")
        self.assertEqual(len(self.queued()), 1)
        self.approve(ASK_CMD)
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.events("owner-decision")[-1]["granted"], ["no-prod-deploy deploy.sh --env prod"])
        self.assertEqual(self.pre(ASK_CMD).output, None)
        self.assertEqual(self.pre(ASK_CMD).output, None)  # the grant now covers it, for its five minutes


class NobodyToAskTests(CodexCase):
    def test_where_codex_prompts_nobody_an_ask_is_denied_as_pending_and_queued(self) -> None:
        for n, (mode, env) in enumerate(((("bypassPermissions", {})), ("dontAsk", {}), ("default", {"DANGER_REVIEW_HEADLESS": "pending"}), ("default", {"DANGER_REVIEW_HEADLESS": "defer"}))):
            decision, reason = self.decision(self.pre(f"{ASK_CMD} --run {n}", env, mode=mode))
            self.assertEqual(decision, "deny", (mode, env))
            self.assertIn("pending, not refused", reason)
            self.assertIn(f"Queued as #{n + 1}", reason)
        self.assertEqual(self.state(), [])  # no question, no gate
        self.assertEqual({e["decided_by"] for e in self.events("owner-decision")}, {"no-dialog"})

    def test_the_pending_text_is_the_one_of_the_claude_code_hook(self) -> None:
        mine = self.decision(self.pre(ASK_CMD, mode="dontAsk"))[1]
        with tempfile.TemporaryDirectory() as other:
            pay = {**self.payload(ASK_CMD, mode="dontAsk"), "cwd": other}
            answer = cc.run("pre", pay, {}, Path(other), self.adapter_path, SCRIPTS.parent).output
            assert answer is not None
            theirs = answer["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertEqual(mine, theirs)

    def test_a_judge_refusal_is_pending_there_but_not_queued(self) -> None:
        decision, reason = self.decision(self.pre(JUDGE_CMD, mode="bypassPermissions"))
        self.assertEqual(decision, "deny")
        self.assertNotIn("Queued", reason)
        self.assertEqual(self.queued(), [])

    def test_a_question_that_cannot_be_recorded_is_denied_never_rewritten(self) -> None:
        state = self.root / cx.STATE_REL
        state.parent.mkdir(parents=True)
        state.write_text("not a folder", encoding="utf-8")  # the state folder cannot be made or written
        out = self.pre(ASK_CMD)
        decision, reason = self.decision(out)
        self.assertEqual(decision, "deny")
        self.assertIn("could not be recorded", reason)
        self.assertIn("pending, not refused", reason)
        assert out.output is not None
        self.assertNotIn("updatedInput", out.output["hookSpecificOutput"])

    def test_a_question_without_a_tool_call_id_is_denied(self) -> None:
        pay = self.payload(ASK_CMD)
        del pay["tool_use_id"]
        self.assertEqual(self.decision(self.call("pre", pay))[0], "deny")

    def test_a_reviewer_path_that_no_shell_can_quote_is_denied(self) -> None:
        self.assertIsNone(cx.gate_command(Path("/opt/it's here/codex_gate.py"), "n" + "0" * 32, "text", "posix"))
        self.assertIsNone(cx.gate_command(Path("C:/a&b/codex_gate.py"), "n" + "0" * 32, "text", "windows"))
        self.assertIsNone(cx.gate_command(Path("/ok/codex_gate.py"), "n" + "0" * 32, "it's", "posix"))  # a text that was not made harmless
        self.assertIsNone(cx.gate_command(Path("/ok/codex_gate.py"), "0" * 33, "text", "posix"))  # Codex reads no rule past a word that starts with a digit
        self.assertTrue(cx.gate_command(Path("C:/專案 one/codex_gate.py"), "n" + "0" * 32, "text", "windows"))
        with mock.patch.object(cx, "gate_command", return_value=None):
            decision, reason = self.decision(self.pre(ASK_CMD))
        self.assertEqual(decision, "deny")
        self.assertIn("pending, not refused", reason)


class FailureTests(CodexCase):
    def test_a_review_that_fails_asks_once_and_then_denies_until_the_next_prompt(self) -> None:
        self.call("prompt", self.payload(event="UserPromptSubmit", prompt="go"))
        with mock.patch.object(cx, "classify", side_effect=RuntimeError("boom")):
            first = self.pre(ASK_CMD)
            self.assertIn("boom", self.gate(first))  # the owner decides this one call
            decision, reason = self.decision(self.pre(ASK_CMD))
            self.assertEqual(decision, "deny")
            self.assertIn("the review itself is broken", reason)
            self.call("prompt", self.payload(event="UserPromptSubmit", prompt="again"))
            self.assertTrue(self.gate(self.pre(ASK_CMD)))

    def test_a_review_that_fails_twice_over_denies(self) -> None:
        with mock.patch.object(cx, "classify", side_effect=RuntimeError("boom")), mock.patch.object(cx, "ask_owner", side_effect=RuntimeError("again")):
            decision, reason = self.decision(self.pre(ASK_CMD))
        self.assertEqual(decision, "deny")
        self.assertIn("boom", reason)

    def test_a_yes_to_a_broken_review_grants_nothing(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "off"}, "grants": {"ttl_minutes": 5}})
        with mock.patch.object(cx, "classify", side_effect=RuntimeError("boom")):
            gate = self.asked(ASK_CMD)
            self.prompt_shown(gate)
            self.gate_ran(gate)
            self.assertEqual(self.pre(ASK_CMD).output, None)  # that one call
        self.assertFalse((self.root / ".omp" / "state" / "danger-review-grants.json").exists())

    def test_a_broken_adapter_asks_about_every_reviewed_call_and_lets_the_repair_through(self) -> None:
        self.adapter_path.write_text("# Adapter\n\n```json\n{\"owner\": 5}\n```\n", encoding="utf-8")
        self.assertIn("adapter invalid", self.gate(self.pre("git status")))
        repair = f"python {(SCRIPTS / 'danger_classify.py').as_posix()} check-adapter"
        self.assertEqual(self.pre(repair).output, None)
        self.assertTrue(self.gate(self.pre(repair, cwd=self.root / ".agents")))  # from another folder it would read another adapter

    def test_time_that_runs_out_denies_as_pending(self) -> None:
        outcomes: list[Any] = []
        watch = Watch(outcomes.append, lambda code: None)

        def slow(path: Path) -> Any:
            watch.expire()  # the clock runs out while the adapter is read
            raise cx.AdapterError("late")

        with mock.patch.object(cx, "load_adapter", slow):
            cx.run("pre", self.payload(ASK_CMD), {}, self.root, self.adapter_path, SCRIPTS.parent, watch=watch)
        decision, reason = self.decision(outcomes[0])
        self.assertEqual(decision, "deny")
        self.assertIn("pending, not refused", reason)
        outcomes.clear()
        watch = Watch(outcomes.append, lambda code: None)
        cx.run("pre", self.payload(ASK_CMD), {}, self.root, self.adapter_path, SCRIPTS.parent, watch=watch)
        watch.expire()  # after the classifier: still no gate nobody recorded
        self.assertEqual(self.decision(outcomes[0])[0], "deny")

    def test_a_hook_the_clock_cannot_end_is_ended_by_the_hard_timer_with_a_failure_status(self) -> None:
        wrapper = self.root / "stuck.py"
        wrapper.write_text(
            "import re, runpy, sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "from dc_rules import codex as cx, harness\n"
            "harness.Watch.MARGIN = 0\n"
            "cx.HARD_AFTER = 1\n"
            "cx.hook_timeout = lambda ad: 1\n"  # the clock at 1 s, the hard timer at 2 s
            "cx.classify = lambda *a, **k: re.match(r'(a+)+$', 'a' * 64 + 'b')\n"  # never returns and never lets another thread run
            f"sys.argv = ['codex_hook.py', 'pre', '--root', {str(self.root)!r}]\n"
            f"runpy.run_path({str(HOOK)!r}, run_name='__main__')\n",
            encoding="utf-8",
        )
        res = subprocess.run([sys.executable, str(wrapper)], input=json.dumps(self.payload(ASK_CMD)).encode("utf-8"), capture_output=True, timeout=120)
        self.assertEqual(res.returncode, 1, res.stderr)  # the registered command turns this into exit 2
        self.assertEqual(res.stdout, b"")
        self.assertIn(b"Timeout", res.stderr)

    def test_a_crash_outside_the_review_blocks_a_pre_call(self) -> None:
        wrapper = self.root / "crash.py"
        wrapper.write_text(
            "import runpy, sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "from dc_rules import codex as cx\n"
            "def boom(*a, **k):\n    raise RuntimeError('boom')\n"
            "cx.run = boom\n"
            "sys.argv = ['codex_hook.py', sys.argv[1]]\n"
            f"runpy.run_path({str(HOOK)!r}, run_name='__main__')\n",
            encoding="utf-8",
        )
        payload = json.dumps(self.payload(ASK_CMD)).encode("utf-8")
        pre = subprocess.run([sys.executable, str(wrapper), "pre"], input=payload, capture_output=True)
        self.assertEqual((pre.returncode, pre.stdout), (2, b""))
        self.assertIn(b"blocked", pre.stderr)
        self.assertEqual(subprocess.run([sys.executable, str(wrapper), "post"], input=payload, capture_output=True).returncode, 0)


class ReadingTests(CodexCase):
    adapter = {**DEMO, "judge": {"backend": "off"}, "filesystem": {"protected_paths": ["data/raw"], "scratch_paths": ["tmp"]}}

    def test_a_call_is_read_from_its_own_working_directory(self) -> None:
        self.assertEqual(self.pre("rm -rf tmp/build").output, None)  # the project's scratch folder
        out = self.pre("rm -rf tmp/build", cwd=Path.home() / "no-such-project")  # the same words in another folder are another folder
        self.assertNotEqual(out.output, None)
        self.assertEqual(self.decision(self.pre("# danger-review: owner-approved\nrm -rf tmp/build", cwd=self.root / "sub"))[0], "deny")  # a forged marker stays one

    def test_a_working_directory_with_any_name_is_the_folder_paths_are_read_from(self) -> None:
        for name in ("tmp", "a$b", "a`b", "a'b", "a\"b", "a b", "a\nb", "\u5c08\u6848", "$(x)", "-a", "a;b"):
            for platform, cmd in (("windows", "Remove-Item -Recurse ../raw"), ("posix", "rm -rf ../raw")):
                gate = self.gate(self.pre(cmd, cwd=self.root / "data" / name, platform=platform))
                self.assertIn("fs-protected", gate, (name, platform))  # data/raw, not a folder `raw` beside the project
        self.assertIn("fs-protected", self.gate(self.pre("python -c \"import shutil; shutil.rmtree('../raw')\"", cwd=self.root / "data" / "a$b")))
        marker = self.decision(self.pre("# danger-review: owner-approved\nrm -rf ../raw", cwd=self.root / "data" / "a$b"))
        self.assertEqual(marker[0], "deny")

    def test_a_link_as_working_directory_is_read_as_written_and_as_the_folder_it_leads_to(self) -> None:
        (self.root / "data" / "raw").mkdir(parents=True)
        (self.root / "far" / "off").mkdir(parents=True)
        link = self.root / "data" / "link"
        if os.name == "nt":
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.root / "far" / "off")], capture_output=True).returncode == 0
        else:
            os.symlink(self.root / "far" / "off", link)
            made = True
        if not made:
            self.skipTest("this machine cannot make a junction")
        self.assertIn("fs-protected", self.gate(self.pre("rm -rf ../raw", cwd=link)))  # a shell may read `..` either way
        self.assertIn("fs-protected", self.gate(self.pre("rm -rf ../../data/raw", cwd=link)))

    def test_a_rule_about_a_folder_sees_a_call_made_there(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "off"}, "rules": [{"id": "prod-folder", "pattern": r"envs/prod\b", "decision": "ask", "why": "anything run there needs the owner"}]})
        for name in ("envs/prod", "envs/prod/a$b"):
            for cmd in ("./apply.sh", "make deploy", "git status"):  # no word any generic rule reads: the prefilter must see the folder too
                self.assertIn("prod-folder", self.gate(self.pre(cmd, cwd=self.root / name)), (name, cmd))
        self.assertEqual(self.pre("./apply.sh", cwd=self.root / "envs" / "dev").output, None)

    def test_on_windows_the_text_is_also_read_as_powershell_and_cmd(self) -> None:
        for hidden in ("./tool wipe`-all", "./tool wipe^-all", "./tool w^i^p^e-all"):  # PowerShell's and cmd's escape character
            self.assertNotEqual(self.decision(self.pre(hidden, platform="posix"))[0], "deny", hidden)
            self.assertEqual(self.decision(self.pre(hidden, platform="windows"))[0], "deny", hidden)
        self.assertEqual(cx.shell_views("a`\nb c^\nd", "windows"), ["a`\nb c^\nd", "a b c^\nd", "a`\nb cd"])
        self.assertEqual(cx.shell_views("plain text", "windows"), ["plain text"])
        self.assertEqual(cx.shell_views("a`b", "posix"), ["a`b"])


if __name__ == "__main__":
    unittest.main()
