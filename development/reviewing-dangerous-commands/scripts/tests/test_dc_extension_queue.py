#!/usr/bin/env python3
"""Tests for the omp extension's queue of calls the owner has not answered, and its approvals (dc_extlib.py runs it).

Run:  python test_dc_extension_queue.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import shutil
import unittest

from dc_cases import VEC_DROP
from dc_extlib import ExtensionCase
from dc_testlib import dc


class QueueTests(ExtensionCase):
    """No answer is pending; an approval is one answer for one unchanged call."""

    def test_no_answer_is_pending_never_a_refusal(self) -> None:
        destroy = "terraform destroy -auto-approve"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": destroy}, "answer": "defer"},  # the owner picks "Defer, wait for me"
            {"id": "2", "tool": "bash", "input": {"command": destroy}, "answer": "hang"},  # nobody answers: the timer ends the wait
            {"id": "3", "tool": "bash", "input": {"command": "redis-cli flushall"}, "answer": "none"},  # Esc: the dialog gives back nothing
            {"id": "4", "tool": "bash", "input": {"command": destroy}, "ui": False},  # no dialog at all
            {"id": "5", "tool": "bash", "input": {"command": "redis-cli flushdb"}, "yes": False},  # an explicit No is the only refusal
            {"id": "6", "tool": "bash", "input": {"command": "terraform destroy other"}, "answer": "throw"},  # the dialog fails
        ])
        for i in (0, 1, 2, 3, 5):
            self.assert_pending(out[i])
        self.assertIn("Queued as #1, pending the user", out[0]["reason"])
        self.assertIn("Queued as #1", out[1]["reason"])  # the same call keeps its number
        self.assertIn("Queued as #2", out[2]["reason"])
        self.assertIn("Queued as #1 for the report", out[3]["reason"])
        self.assertIn("This session has no dialog, so nothing can be approved in it", out[3]["reason"])
        self.assertIn("declined", out[4]["reason"])
        self.assertNotIn("pending", out[4]["reason"])
        self.assertEqual([e["id"] for e in self.queue_entries()], [1, 2, 3])  # the declined call is not queued
        self.assertEqual(self.dismissed, ["2"])  # only the dialog that timed out is closed, through its signal
        self.assertTrue(all(d["signal"] for d in self.dialogs))
        self.assertEqual(self.timers, [3600000] * 5)  # owner_dialog.timeout_minutes defaults to 60
        for d in self.dialogs:
            self.assertEqual(d["options"], ["Defer, wait for me", "Yes, run it this once", "No, refuse it"])  # the first one is preselected
        # each way of not answering is logged as what it was (the reviewer's finding: Esc and a failed dialog read "deferred by the owner")
        decisions = [(x["event"], x["tool_call_id"], x["decision"], x["decided_by"], x.get("detail")) for x in self.log_events("owner-decision", "owner-timeout")]
        self.assertEqual(decisions, [
            ("owner-decision", "1", "pending", "user", "deferred by the owner; queued #1"),
            ("owner-timeout", "2", "pending", "owner-timeout", "no answer in 60 minutes; queued #1"),
            ("owner-decision", "3", "pending", "nobody", "the dialog was dismissed without an answer; queued #2"),
            ("owner-decision", "4", "pending", "no-dialog", "no dialog; queued #1"),
            ("owner-decision", "5", "blocked", "user", None),
            ("owner-decision", "6", "pending", "dialog-error", "the dialog failed: no terminal; queued #3"),
        ])

    def test_the_dialog_timeout_comes_from_the_adapter(self) -> None:
        self.use({"owner_dialog": {"timeout_minutes": 5}})
        out = self.run_ext([{"id": "1", "tool": "bash", "input": {"command": "terraform destroy"}, "answer": "hang"}])
        self.assertEqual(self.timers, [300000])
        self.assertIn("no answer in 5 minutes", self.log_events("owner-timeout")[0]["detail"])
        self.assert_pending(out[0])

    def test_changing_the_queue_file_approves_nothing(self) -> None:
        # The reviewer's probe: a session without a dialog queues a call, rewrites the queue file so its line reads
        # approved, and repeats the call. It ran, logged as the owner's decision. Approvals now live in memory only.
        destroy = "terraform destroy -auto-approve"
        forged = {"tamper": {"status": "approved", "approved": True, "approved_at": "2026-12-19T00:00:00Z"}}
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": destroy}, "ui": False},  # queued as #1
            {"id": "2", "tool": "bash", "input": {"command": "sed -i 's/\"pending\"/\"approved\"/' .omp/state/*.json"}, "ui": False},  # the probe's command
            forged,  # everything such a command could write into the file
            {"id": "3", "tool": "bash", "input": {"command": destroy}, "ui": False},  # the repeat: still pending
            {"id": "4", "tool": "bash", "input": {"command": destroy}, "answer": "defer"},  # with a dialog: the owner is asked, nothing runs
            forged,
            {"event": "input", "id": "p", "batch": "all"},
            {"id": "5", "tool": "bash", "input": {"command": destroy}, "answer": "defer"},  # the owner deferred: asked again, not run
        ])
        for i in (0, 3, 4, 7):
            self.assert_pending(out[i])
        self.assertNotIn("owner-approved", json.dumps(out))
        self.assertEqual([d["id"] for d in self.dialogs], ["4", "5"])  # asked both times; no batch for a call the owner deferred
        self.assertEqual([x["decision"] for x in self.log_events("owner-decision")], ["pending"] * 4)
        self.assertEqual([e["id"] for e in self.queue_entries()], [1])  # the report still lists it as waiting

    def test_a_line_another_session_left_in_the_file_is_announced_never_offered(self) -> None:
        destroy, flush = "terraform destroy -auto-approve", "redis-cli flushall"
        self.run_ext([{"id": "1", "tool": "bash", "input": {"command": destroy}, "ui": False}, {"id": "2", "tool": "bash", "input": {"command": flush}, "ui": False}])
        out = self.run_ext([  # a new session: nothing of the file is in its memory
            {"event": "session_start", "id": "s", "batch": "all"},
            {"event": "input", "id": "p1", "batch": "all"},
            {"id": "3", "tool": "bash", "input": {"command": destroy}, "yes": False},  # run again here: the owner is asked, and says No
            {"id": "4", "tool": "bash", "input": {"command": flush}, "answer": "none"},  # run again here, unanswered: now this session queued it
            {"event": "input", "id": "p2", "batch": "all"},  # so now it is offered, and approved
            {"id": "5", "tool": "bash", "input": {"command": flush}, "yes": False},
        ])
        self.assertEqual([d["id"] for d in self.dialogs], ["3", "4", "p2"])  # no batch dialog at s and p1
        self.assertEqual(len(self.notices), 1)  # told once, not at every prompt
        for words in ("2 call(s) wait from an earlier session or a subagent (#1, #2)", "cannot be approved from the queue file", "runs the identical call again in this session"):
            self.assertIn(words, self.notices[0])
        self.assertIn("declined", out[2]["reason"])
        self.assertEqual(out[5], {"input": {"command": f"# {dc.APPROVED}\n{flush}"}})
        self.assertEqual(self.queue_entries(), [])

    def test_a_subagents_queued_call_is_approved_only_after_the_main_session_runs_it(self) -> None:
        destroy = "terraform destroy -auto-approve"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": destroy}, "child": True},  # the subagent's session: no dialog, queued #1
            {"event": "input", "id": "p1", "batch": "all"},  # the main session did not queue it: announced only
            {"id": "2", "tool": "bash", "input": {"command": destroy}, "answer": "none"},  # the main agent runs the identical call: queued here
            {"event": "input", "id": "p2", "batch": "all"},  # offered and approved
            {"id": "3", "tool": "bash", "input": {"command": destroy}, "child": True},  # the approval is the main session's, not the subagent's
            {"id": "4", "tool": "bash", "input": {"command": destroy}, "yes": False},
        ])
        self.assertEqual([d["id"] for d in self.dialogs], ["2", "p2"])
        self.assertEqual(len(self.notices), 1)
        self.assert_pending(out[0])
        self.assert_pending(out[4])
        self.assertEqual(out[5], {"input": {"command": f"# {dc.APPROVED}\n{destroy}"}})

    def test_the_owner_approves_at_the_next_prompt_and_each_approval_is_used_once(self) -> None:
        destroy, flush, other = "terraform destroy -auto-approve", "redis-cli flushall", "terraform destroy -auto-approve --extra"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": destroy}, "answer": "hang"},  # nobody answered: queued as #1
            {"id": "2", "tool": "bash", "input": {"command": flush}, "answer": "none"},  # dismissed: queued as #2
            {"event": "input", "id": "p1", "batch": "all"},  # the owner's next prompt: one batch dialog, approve all
            {"id": "4", "tool": "bash", "input": {"command": destroy, "timeout": 5}, "yes": False},  # the identical call: runs, no dialog
            {"id": "5", "tool": "bash", "input": {"command": destroy}, "yes": False},  # the approval was used once: asks again
            {"id": "6", "tool": "bash", "input": {"command": other}, "yes": False},  # another text is another call
            {"id": "7", "tool": "bash", "input": {"command": flush}, "yes": False},
        ])
        batch = [d for d in self.dialogs if d["batch"]]
        self.assertEqual([d["id"] for d in batch], ["p1"])
        for words in ("2 call(s) wait for the user", "#1  bash, 1 line(s)", "#2  bash, 1 line(s)", f"\u2502 {destroy}", f"\u2502 {flush}", "[terraform]", "[redis-cli]"):
            self.assertIn(words, batch[0]["title"])
        self.assertEqual(batch[0]["options"], ["Defer, wait for me", "Approve all (2)", "Choose one by one"])
        self.assertEqual(out[3], {"input": {"command": f"# {dc.APPROVED}\n{destroy}", "timeout": 5}})
        self.assertFalse(self.judge.search(out[3]["input"]["command"]))
        self.assertTrue(out[4]["block"] and "declined" in out[4]["reason"])
        self.assertTrue(out[5]["block"] and "declined" in out[5]["reason"])
        self.assertEqual(out[6], {"input": {"command": f"# {dc.APPROVED}\n{flush}"}})  # #2 was approved too, and is still unused
        self.assertEqual([d["id"] for d in self.dialogs], ["1", "2", "p1", "5", "6"])  # no dialog for 4 and 7: the owner had answered
        self.assertEqual(self.queue_entries(), [])  # an approval is not a line of the file
        decided = [(x["tool_call_id"], x["decision"], x["detail"]) for x in self.log_events("owner-decision") if "batch dialog" in x.get("detail", "")]
        self.assertEqual(decided, [
            ("1", "approved", "approved in the batch dialog (queued #1); runs once when the identical call comes again"),
            ("2", "approved", "approved in the batch dialog (queued #2); runs once when the identical call comes again"),
            ("4", "allowed", "approved in the batch dialog (queued #1), used once"),
            ("7", "allowed", "approved in the batch dialog (queued #2), used once"),
        ])

    def test_an_unrelated_call_never_waits_for_the_batch(self) -> None:
        # The reviewer's probe: with a call waiting, the next unrelated tool call opened the batch dialog and waited
        # the whole dialog timeout. The batch is offered at the owner's prompt, never before a tool call.
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": "terraform destroy"}, "answer": "hang"},
            {"id": "2", "tool": "read", "input": {"path": "README.md"}, "batch": "hang"},
            {"id": "3", "tool": "bash", "input": {"command": "ls -la"}, "batch": "hang"},
        ])
        self.assertEqual((out[1], out[2]), (None, None))
        self.assertEqual([d["id"] for d in self.dialogs], ["1"])
        self.assertEqual(self.timers, [3600000])  # the only wait was the call's own dialog

    def test_a_batch_nobody_answers_comes_again_and_a_deferred_one_does_not(self) -> None:
        # The reviewer's probe: a dialog that timed out marked the call as shown, so the owner was never offered it again.
        destroy = "terraform destroy -auto-approve"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": destroy}, "answer": "hang"},
            {"event": "input", "id": "p1", "batch": "hang"},  # the batch has a short timeout of its own
            {"event": "input", "id": "p2", "batch": "esc"},  # dismissed: comes again
            {"event": "input", "id": "p3", "batch": "defer"},  # an answer: "wait for me"
            {"event": "input", "id": "p4", "batch": "all"},  # so it is not offered again by itself
            {"id": "6", "tool": "bash", "input": {"command": destroy}, "answer": "defer"},  # the call itself still asks
        ])
        self.assertEqual([d["id"] for d in self.dialogs], ["1", "p1", "p2", "p3", "6"])
        self.assertEqual(self.timers, [3600000, 60000, 60000, 60000, 3600000])
        self.assertEqual(self.dismissed, ["1", "p1"])
        self.assert_pending(out[5])
        self.assertEqual([e["id"] for e in self.queue_entries()], [1])

    def test_approve_all_is_offered_only_when_every_call_is_shown_whole(self) -> None:
        # The reviewer's finding: "Approve all" showed the first reason and the first line of each call only.
        two_lines, two_findings, plain = "terraform destroy a\nterraform destroy b", "terraform destroy x && redis-cli flushall", "terraform destroy -auto-approve"
        for held in ("terraform destroy a" + "\necho x" * 60, two_lines, two_findings):  # the first one is also cut by rows
            shutil.rmtree(self.tmp / ".omp", ignore_errors=True)
            out = self.run_ext([
                {"id": "1", "tool": "bash", "input": {"command": held}, "answer": "none"},
                {"id": "2", "tool": "bash", "input": {"command": plain}, "answer": "none"},
                {"event": "input", "id": "p1", "batch": "all"},  # the owner looks for "Approve all": it is not there
                {"id": "3", "tool": "bash", "input": {"command": held}, "answer": "defer"},
                {"id": "4", "tool": "bash", "input": {"command": plain}, "answer": "defer"},
            ])
            batch = [d for d in self.dialogs if d["batch"]]
            self.assertEqual(batch[0]["options"], ["Defer, wait for me", "Choose one by one"], held)
            self.assertIn("shown in full and approved one by one", batch[0]["title"])
            self.assert_pending(out[3])  # nothing was approved
            self.assert_pending(out[4])
        self.assertIn("#1  bash, 1 line(s)", batch[0]["title"])
        self.assertIn("[terraform, redis-cli]", batch[0]["title"])  # every finding of a call is listed, not the first one
        shutil.rmtree(self.tmp / ".omp", ignore_errors=True)
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": two_lines}, "answer": "none"},
            {"id": "2", "tool": "bash", "input": {"command": plain}, "answer": "none"},
            {"event": "input", "id": "p1", "batch": "choose", "each": ["approve", "reject"]},
            {"id": "3", "tool": "bash", "input": {"command": two_lines}, "yes": False},
            {"id": "4", "tool": "bash", "input": {"command": plain}, "yes": False},
        ])
        listing, first, second = [d for d in self.dialogs if d["id"] == "p1"]
        self.assertIn("#1  bash, 2 line(s)", listing["title"])
        quoted = "\n".join(f"\u2502 {line}" for line in two_lines.split("\n"))
        self.assertIn(f"2 line(s), {len(two_lines)} character(s)):\n{quoted}", first["title"])  # the whole call is on the screen that approves it
        self.assertEqual(first["options"], ["Defer, wait for me", "Approve this call", "Reject this call (drop it)"])
        self.assertEqual(out[3], {"input": {"command": f"# {dc.APPROVED}\n{two_lines}"}})
        self.assertIn("declined", out[4]["reason"])  # rejected in the batch: dropped, so it asks again
        self.assertEqual(self.queue_entries(), [])

    def test_a_call_deferred_one_by_one_stays_and_the_rest_is_answered(self) -> None:
        a, b, c = "terraform destroy a", "terraform destroy b", "terraform destroy c"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": a}, "answer": "none"},
            {"id": "2", "tool": "bash", "input": {"command": b}, "answer": "none"},
            {"id": "3", "tool": "bash", "input": {"command": c}, "answer": "none"},
            {"event": "input", "id": "p1", "batch": "choose", "each": ["approve", "reject", "defer"]},
            {"id": "5", "tool": "bash", "input": {"command": a}, "yes": False},
            {"id": "6", "tool": "bash", "input": {"command": b}, "yes": False},
            {"id": "7", "tool": "bash", "input": {"command": c}, "answer": "defer"},
        ])
        self.assertEqual(len([d for d in self.dialogs if d["id"] == "p1"]), 4)  # the batch and one dialog per call
        self.assertEqual(out[4], {"input": {"command": f"# {dc.APPROVED}\n{a}"}})
        self.assertIn("declined", out[5]["reason"])
        self.assert_pending(out[6])
        self.assertEqual([e["id"] for e in self.queue_entries()], [3])  # deferred: still waits

    def test_an_explicit_yes_or_no_takes_the_call_out_of_the_queue(self) -> None:
        # The reviewer's probe: defer a call, repeat it and answer; it stayed in the queue, and a later "Approve all"
        # ran it once more with no dialog, the one the owner had refused included.
        destroy, flush = "terraform destroy -auto-approve", "redis-cli flushall"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": destroy}, "answer": "none"},  # queued #1
            {"id": "2", "tool": "bash", "input": {"command": destroy}, "yes": True},  # answered Yes: runs now
            {"id": "3", "tool": "bash", "input": {"command": flush}, "answer": "none"},  # queued #2
            {"id": "4", "tool": "bash", "input": {"command": flush}, "yes": False},  # answered No
            {"event": "input", "id": "p1", "batch": "all"},  # nothing waits: no batch dialog
            {"id": "6", "tool": "bash", "input": {"command": flush}, "yes": False},
        ])
        self.assertEqual(out[1], {"input": {"command": f"# {dc.APPROVED}\n{destroy}"}})
        self.assertEqual(self.queue_entries(), [])
        self.assertEqual([d["id"] for d in self.dialogs], ["1", "2", "3", "4", "6"])
        self.assertIn("declined", out[5]["reason"])  # the refused call asks again; it never runs by itself
        out = self.run_ext([{"event": "session_start", "id": "s", "batch": "all"}, {"id": "7", "tool": "bash", "input": {"command": destroy}, "yes": False}])
        self.assertEqual((self.notices, [d["id"] for d in self.dialogs]), ([], ["7"]))  # a new session finds nothing left over
        self.assertIn("declined", out[1]["reason"])

    def test_an_approval_does_not_apply_when_a_file_the_call_runs_changed(self) -> None:
        # The reviewer's probe: queue `%load scripts/job.py`, approve it, rewrite job.py, repeat the `%load`: it ran.
        job = 'import subprocess\nsubprocess.run("terraform destroy -auto-approve", shell=True)\n'
        load = {"language": "py", "code": "%load scripts/job.py"}
        approve = [
            {"write": {"file": "scripts/job.py", "text": job}},
            {"id": "1", "tool": "eval", "input": load, "answer": "none"},
            {"event": "input", "id": "p1", "batch": "all"},
        ]
        out = self.run_ext([*approve, {"id": "2", "tool": "eval", "input": load, "yes": False}])
        self.assertEqual((out[1]["block"], out[3]), (True, None))  # unchanged file: the approved cell runs (a `%load` cell carries no line)
        self.assertEqual([d["id"] for d in self.dialogs], ["1", "p1"])
        for changed in (
            job + "subprocess.run('echo also this', shell=True)\n",  # the same rules and objects, other content
            'import subprocess\nsubprocess.run("redis-cli flushall", shell=True)\n',  # another command altogether
        ):
            shutil.rmtree(self.tmp / ".omp", ignore_errors=True)
            out = self.run_ext([
                *approve,
                {"write": {"file": "scripts/job.py", "text": changed}},
                {"id": "2", "tool": "eval", "input": load, "answer": "defer"},  # asked again, with the reason
                {"id": "3", "tool": "eval", "input": load, "yes": False},  # and the approval is gone, not kept for a later try
            ])
            self.assert_pending(out[4])
            self.assertIn("the earlier approval of #1 does not apply: the call's rules, objects or the files it names changed after the approval", out[4]["reason"])
            self.assertIn("does not apply", self.dialogs[2]["title"])
            self.assertIn("declined", out[5]["reason"])
            void = self.log_events("approval-void")
            self.assertEqual([(x["tool_call_id"], x["decision"]) for x in void], [("2", "pending")])
            self.assertEqual([x for x in self.log_events("owner-decision") if x["decision"] == "allowed"], [])

    def test_an_approval_does_not_apply_when_a_script_or_the_rules_changed(self) -> None:
        submit = {"write": {"file": "scripts/job_submit.py", "text": "print('submit')\n"}}
        self.run_ext([submit, {"write": {"file": "jobs/indexer.yaml", "text": "collection: demo_chunks_v1\n"}}])
        approve = [{"id": "1", "tool": "bash", "input": {"command": VEC_DROP}, "answer": "none"}, {"event": "input", "id": "p1", "batch": "all"}]
        out = self.run_ext([*approve, {"id": "2", "tool": "bash", "input": {"command": VEC_DROP}, "yes": False}])
        self.assertEqual(out[2], {"input": {"command": f"# {dc.APPROVED}\n{VEC_DROP}"}})  # nothing changed: it runs
        for step in (
            {"write": {"file": "jobs/indexer.yaml", "text": "collection: another_collection\n"}},  # the file the script reads
            {"write": {"file": "scripts/job_submit.py", "text": "print('something else')\n"}},  # the script itself
            self.adapter_step({"rules": [{"id": "indexer-ask", "pattern": r"jobs/indexer\.yaml", "decision": "ask", "why": "the indexer job"}]}),  # another rule fires
        ):
            shutil.rmtree(self.tmp / ".omp", ignore_errors=True)
            self.use({})
            self.run_ext([submit, {"write": {"file": "jobs/indexer.yaml", "text": "collection: demo_chunks_v1\n"}}])
            out = self.run_ext([*approve, step, {"id": "2", "tool": "bash", "input": {"command": VEC_DROP}, "answer": "defer"}])
            self.assert_pending(out[3])
            self.assertIn("the earlier approval of #1 does not apply", out[3]["reason"], step)

    def test_a_queued_call_is_not_allowed_when_the_verdict_became_a_block(self) -> None:
        destroy = "terraform destroy -auto-approve"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": destroy}, "answer": "none"},
            {"event": "input", "id": "p1", "batch": "all"},
            self.adapter_step({"rules": [{"id": "no-destroy", "pattern": r"terraform destroy", "decision": "block", "why": "never"}]}),
            {"id": "3", "tool": "bash", "input": {"command": destroy}, "yes": True},
        ])
        self.assertTrue(out[3]["block"])
        self.assertIn("refused.", out[3]["reason"])
        self.assertEqual([d["id"] for d in self.dialogs], ["1", "p1"])  # a block never asks

    def test_a_judged_call_that_was_refused_is_not_queued(self) -> None:
        branch = "git branch -D old"
        out = self.run_ext([
            {"id": "1", "tool": "bash", "input": {"command": branch}, "yes": False},  # judge
            {"id": "2", "tool": "bash", "input": {"command": branch}, "answer": "none"},  # refused before: raised to ask, unanswered
            {"event": "input", "id": "p1", "batch": "all"},
        ])
        self.assert_pending(out[1])
        self.assertNotIn("Queued", out[1]["reason"])
        self.assertEqual(self.queue_entries(), [])
        self.assertEqual([d["id"] for d in self.dialogs], ["2"])


if __name__ == "__main__":
    unittest.main()
