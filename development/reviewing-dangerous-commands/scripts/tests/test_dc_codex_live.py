#!/usr/bin/env python3
"""Live test of the danger review in the real Codex CLI: its hooks, its rule file, its approval prompt and its shell,
with a local stand-in for the model (no login, no network beyond the machine) and a driver that answers the approval
prompt as the owner would (dc_codexlive.py). Each scenario is one `codex app-server` session in a temporary project that
holds the skill's scripts and exactly what `danger_classify.py codex-settings` prints. The scenarios run at once, except
on Windows, where every hook run starts PowerShell and the Python launcher and several sessions at once took longer than
one after the other (about 80 s there, about 3 s on Linux).

Skipped when there is no Codex CLI: set CODEX_BIN to the `codex` program (or its bin/codex.js), or put `codex` on PATH.
Written against Codex CLI 0.180.0; CI installs that version.

Run:  python test_dc_codex_live.py   (add -v for one line per test). Exit status 0: all passed or skipped."""

from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import tempfile
import traceback
import unittest
from pathlib import Path
from typing import Any, NamedTuple

import dc_codexlive as live
from dc_codexlive import ALLOW_CMD, ASK_CMD, BLOCK_CMD
from dc_testlib import remove_tree

from dc_rules import codex as cx

CODEX, NO_CODEX = live.codex_command()
# an `ask` whose text holds what a shell reads and is longer than the owner's text may be: Codex must still match the rule
HOSTILE_CMD = "echo needs-the-owner 'it''s' \"x y\" $HOME `id` $(id) (z) *.txt | sort > ran-hostile.txt; echo " + "p'q \"r\" & " * 400


class Seen(NamedTuple):
    results: list[str]  # what the model was shown for each tool call
    approvals: list[dict[str, Any]]  # Codex's approval requests
    ran: dict[str, int]  # how often each command really ran
    hook_texts: list[str]  # what the hooks reported to Codex's interface
    context: list[str]  # what the review told the model beside the tool results
    log: list[dict[str, Any]]
    trust: list[str | None]  # Codex's trust status of each registered hook
    queued: int
    passes: int
    check: tuple[int, str]  # `codex-settings --check` for the project


def play(name: str, folder: Path, script: list[Any], *, rules: bool = True, crash: bool = False, sub: str = "", **session: Any) -> Seen:
    project = live.make_project(folder, rules=rules)
    if crash:  # the hook script fails on every call
        (project / live.SKILL_REL / "scripts" / "codex_hook.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    cwd = project / sub if sub else project
    cwd.mkdir(parents=True, exist_ok=True)
    assert CODEX is not None  # the tests are skipped without Codex
    run = live.Session(CODEX, project, cwd=cwd, **session)
    try:
        results = run.run(script)
        told = []
        for item in run.model.requests[-1].get("input") or []:
            if isinstance(item, dict) and item.get("type") == "message" and item.get("role") != "assistant":
                told += [part.get("text", "") for part in item.get("content") or [] if isinstance(part, dict) and "danger-review" in part.get("text", "")]
        check = live.check_settings(project, run.home)
        queue = project / ".omp" / "state" / "danger-review-queue.json"
        state = project / cx.STATE_REL
        return Seen(
            results, run.approvals, {n: run.ran(n) for n in ("ran-allow.txt", "ran-ask.txt", "ran-block.txt", "ran-hostile.txt")}, run.hook_texts(), told, run.log(),
            [h.get("trustStatus") for h in run.hooks], len(json.loads(queue.read_text(encoding="utf-8"))["entries"]) if queue.exists() else 0,
            len(list(state.glob("pass-*.json"))) if state.is_dir() else 0, (check.returncode, check.stdout),
        )
    finally:
        run.close()


@unittest.skipUnless(CODEX, NO_CODEX)
class LiveCodexTests(unittest.TestCase):
    tmp: Path
    seen: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="dr-codex-live-")).resolve()
        plans: dict[str, tuple[str, list[Any], dict[str, Any]]] = {
            # declined, then approved, then the approved call again, then a further time
            "flow": ("flow", [ALLOW_CMD, BLOCK_CMD, ASK_CMD, ASK_CMD, ASK_CMD, ASK_CMD], {"answers": ["decline", "accept", "decline"]}),
            "no-rules": ("no-rules", [ASK_CMD, ASK_CMD], {"rules": False, "answers": ["accept", "accept"]}),
            # the mode Codex users have by default: commands run in the sandbox, or meet Codex's own approval (answered yes here)
            "sandbox": ("sandbox", [ALLOW_CMD, BLOCK_CMD, ASK_CMD, ASK_CMD], {"sandbox": "workspace-write", "answers": ["accept"] * 8}),
            "crash": ("crash", [ALLOW_CMD], {"crash": True}),
            "untrusted": ("untrusted", [BLOCK_CMD], {"trust": False}),
            "never": ("never", [ASK_CMD], {"policy": "never", "answers": ["accept"]}),
            # a project folder with a name that is not ASCII, the session started two folders below it
            "subfolder": ("\u5c08\u6848 caf\u00e9", [BLOCK_CMD, ASK_CMD, ASK_CMD, HOSTILE_CMD], {"sub": "src/deep", "answers": ["accept", "decline"]}),
        }
        cls.seen = {}

        def one(name: str) -> Any:
            folder, script, options = plans[name]
            try:
                return play(name, cls.tmp / folder, script, **options)
            except Exception:  # noqa: BLE001 - shown by the test that needs this scenario
                return traceback.format_exc()

        with concurrent.futures.ThreadPoolExecutor(max_workers=1 if os.name == "nt" else 3) as pool:
            for name, result in zip(plans, pool.map(one, plans)):
                cls.seen[name] = result

    @classmethod
    def tearDownClass(cls) -> None:
        remove_tree(cls.tmp)

    def scenario(self, name: str) -> Seen:
        seen = self.seen[name]
        if isinstance(seen, str):
            self.fail(f"the scenario {name!r} did not run:\n{seen}")
        return seen

    def test_codex_reads_the_generated_rule_file_and_prompts_for_the_gate_only(self) -> None:
        rules = self.tmp / "danger-review.rules"
        rules.write_text(cx.rules_text(cx.load_adapter(self.tmp / "no-adapter")), encoding="utf-8")  # its match and not_match examples are checked on load

        def decision(*words: str) -> Any:
            assert CODEX is not None  # the tests are skipped without Codex
            res = subprocess.run([*CODEX, "execpolicy", "check", "--rules", str(rules), "--", *words], capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(res.returncode, 0, res.stderr)
            return json.loads(res.stdout).get("decision")

        gate = ["-X", "danger-review-gate", "/p/codex_gate.py", "n" + "0" * 32, "text for the owner"]
        self.assertEqual(decision("python3", *gate), "prompt")
        self.assertEqual(decision("py", "-3", *gate), "prompt")
        self.assertIsNone(decision("python3", "/p/codex_gate.py", "n" + "0" * 32))  # no rule: Codex's own policy decides
        self.assertIsNone(decision("python3", "-X", "utf8", "x.py"))

    def test_the_hooks_are_registered_and_trusted(self) -> None:
        seen = self.scenario("flow")
        self.assertEqual(seen.trust, ["trusted"] * 4)
        self.assertEqual(seen.check[0], 0, seen.check[1])

    def test_an_allowed_command_runs_and_a_blocked_one_does_not(self) -> None:
        seen = self.scenario("flow")
        self.assertEqual((seen.ran["ran-allow.txt"], seen.ran["ran-block.txt"]), (1, 0))
        self.assertIn("danger-review: refused. the live test refuses this word", seen.results[1])

    def test_an_ask_reaches_the_owner_through_codexs_own_prompt(self) -> None:
        seen = self.scenario("flow")
        self.assertEqual(len(seen.approvals), 3)
        for request in seen.approvals:
            shown = json.dumps(request, ensure_ascii=False)
            self.assertIn("-X danger-review-gate", shown)
            self.assertIn("the live owner", shown)  # who decides
            self.assertIn("live-ask", shown)  # the rule
            self.assertIn("echo needs-the-owner", shown)  # the real command
            self.assertIn("the live owner decides", request.get("reason", ""))  # the rule file's justification

    def test_a_yes_runs_the_call_exactly_once_and_a_no_or_a_further_send_does_not(self) -> None:
        seen = self.scenario("flow")
        # sent four times: declined, approved (the gate ran, not the call), sent again (ran), sent a fourth time (asked again, declined)
        self.assertEqual(seen.ran["ran-ask.txt"], 1)
        self.assertNotIn("danger-review gate", seen.results[2])
        self.assertIn("danger-review gate", seen.results[3])
        self.assertIn("nothing ran", seen.results[3])
        self.assertNotIn("danger-review", seen.results[4])  # the call itself, with Codex's own result
        self.assertNotIn("danger-review gate", seen.results[5])
        self.assertTrue(any("approved the call" in text and "again" in text for text in seen.context), seen.context)
        decided = [(e["decision"], e["detail"]) for e in seen.log if e["event"] == "owner-decision"]
        self.assertEqual([d for d, _ in decided], ["allowed", "allowed"])
        self.assertIn("one-time pass stored", decided[0][1])
        self.assertIn("used up", decided[1][1])
        self.assertEqual(seen.passes, 0)

    def test_in_the_default_sandbox_the_review_works_and_the_hook_keeps_its_state(self) -> None:
        seen = self.scenario("sandbox")
        if seen.ran["ran-allow.txt"] == 0 and "danger-review" not in seen.results[0]:
            self.skipTest(f"Codex could not run a plain command in its workspace-write sandbox on this machine: {seen.results[0][:300]}")
        self.assertEqual((seen.ran["ran-allow.txt"], seen.ran["ran-block.txt"]), (1, 0))
        self.assertIn("danger-review: refused", seen.results[1])
        gates = [a for a in seen.approvals if "-X danger-review-gate" in json.dumps(a)]
        self.assertEqual(len(gates), 1)  # Codex may ask about the commands themselves too (it does on Windows); the owner is asked about the gate once
        self.assertIn("danger-review gate", seen.results[2])
        self.assertEqual(seen.ran["ran-ask.txt"], 1)  # approved, sent again: once
        decided = [e["detail"] for e in seen.log if e["event"] == "owner-decision"]  # the hook wrote its record, its pass and its log
        self.assertEqual(len(decided), 2, decided)
        self.assertIn("one-time pass stored", decided[0])
        self.assertIn("used up", decided[1])
        self.assertEqual(seen.passes, 0)

    def test_without_the_rule_file_nothing_is_approved_and_both_are_told(self) -> None:
        seen = self.scenario("no-rules")
        self.assertEqual(seen.approvals, [])  # Codex never asked
        self.assertEqual(seen.ran["ran-ask.txt"], 0)
        self.assertIn("danger-review gate", seen.results[0])  # the gate ran unasked: it runs nothing
        self.assertIn("danger-review gate", seen.results[1])  # and the second send is no resend of an approved call
        self.assertTrue(any("showed no approval prompt" in text and "pending, not refused" in text for text in seen.context), seen.context)
        self.assertTrue(any("did not load or did not match" in text for text in seen.hook_texts), seen.hook_texts)  # the owner's line
        self.assertEqual(seen.passes, 0)
        self.assertEqual(seen.check[0], 1)
        self.assertIn("danger-review.rules is missing", seen.check[1])

    def test_a_hook_that_crashes_blocks_the_call(self) -> None:
        seen = self.scenario("crash")
        self.assertEqual(seen.ran["ran-allow.txt"], 0)  # Codex alone would have run it: a failed hook is no decision there
        self.assertIn("danger-review: the review hook did not run or failed", seen.results[0])

    def test_an_untrusted_hook_is_skipped_by_codex_and_only_the_user_can_see_that(self) -> None:
        seen = self.scenario("untrusted")
        self.assertNotIn("trusted", seen.trust)
        self.assertEqual(seen.ran["ran-block.txt"], 1)  # no review at all: the reason the trust step is in the setup
        self.assertEqual(seen.check[0], 0, seen.check[1])  # the files are right; trust is not in them
        self.assertIn("Only you can see that: open /hooks in Codex", seen.check[1])

    def test_where_codex_asks_nobody_an_ask_is_pending_and_queued(self) -> None:
        seen = self.scenario("never")
        self.assertEqual(seen.approvals, [])
        self.assertEqual(seen.ran["ran-ask.txt"], 0)
        self.assertIn("pending, not refused", seen.results[0])
        self.assertIn("Queued as #1", seen.results[0])
        self.assertEqual(seen.queued, 1)

    def test_a_project_folder_that_is_not_ascii_and_a_session_started_below_it_work(self) -> None:
        seen = self.scenario("subfolder")
        self.assertEqual(seen.trust, ["trusted"] * 4)
        self.assertEqual(seen.ran["ran-block.txt"], 0)
        self.assertIn("danger-review: refused", seen.results[0])
        self.assertEqual(seen.ran["ran-ask.txt"], 1)  # asked, approved, sent again: once, in the session's own folder
        self.assertIn("\u5c08\u6848 caf\u00e9", json.dumps(seen.approvals[0], ensure_ascii=False))  # the gate's own path

    def test_codex_still_asks_about_a_call_full_of_shell_characters(self) -> None:
        seen = self.scenario("subfolder")
        self.assertEqual(len(seen.approvals), 2)  # the rule matched the long, quoted text too
        self.assertIn("cut:", json.dumps(seen.approvals[1], ensure_ascii=False))
        self.assertEqual(seen.ran["ran-hostile.txt"], 0)
        self.assertNotIn("danger-review gate", seen.results[3])  # declined: not even the gate ran


if __name__ == "__main__":
    unittest.main()
