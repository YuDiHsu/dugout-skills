#!/usr/bin/env python3
"""Tests for the judge in the owner's place in the omp extension (adapter key `judge_instead_of_ask`): a call runs only
on a full answer below the threshold or on the owner's Yes.

Run:  python test_dc_extension_judge.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import unittest

from dc_extlib import ExtensionCase
from dc_testlib import dc


OUTSIDE = "/bin/rm -rf /srv/other/build"  # nothing is there, and a plain `rm` of nothing passes
RUNS = {"input": {"command": f"# {dc.REVIEWED}\n{OUTSIDE}"}}
APPROVED = {"input": {"command": f"# {dc.APPROVED}\n{OUTSIDE}"}}


def call(call_id: str, judge: object, command: str = OUTSIDE, **how: object) -> dict:
    return {"id": call_id, "tool": "bash", "input": {"command": command}, "judge": judge, **how}


class JudgeInTheOwnersPlaceTests(ExtensionCase):
    def setUp(self) -> None:
        super().setUp()
        self.use({"judge_instead_of_ask": ["fs-outside"]})

    def test_a_pass_runs_the_call_marked_for_the_judge_rule_and_logged(self) -> None:
        out = self.run_ext([call("1", {"data-loss": 0.69}), call("2", "pass", ui=False)])
        self.assertEqual(out, [RUNS, RUNS])  # a session without dialogs too
        self.assertIsNone(self.judge.search(RUNS["input"]["command"]))  # the interceptor does not ask again
        self.assertEqual(self.dialogs, [])
        self.assertEqual(self.queue_entries(), [])
        line = self.log_events("judge-verdict")[0]
        self.assertEqual((line["decision"], line["decided_by"], line["model"]), ("allowed", "judge", "fake/judge"))
        self.assertEqual(line["probabilities"]["data-loss"], 0.69)
        self.assertIsInstance(line["ms"], int)
        request = self.judged[0]["request"]
        self.assertTrue(request["state"].startswith("# danger-review: context: fs-outside: "), request["state"])
        self.assertTrue(request["state"].endswith("\n" + OUTSIDE))

    def test_a_refusal_at_the_threshold_is_the_owners_question(self) -> None:
        self.use({"judge_instead_of_ask": ["fs-outside"], "owner_dialog": {"language": "zh-TW", "explain": False}})
        out = self.run_ext([call("1", {"other-files": 0.7}, yes=True), call("2", {"other-files": 0.7}, yes=False), call("3", {"history": 0.9}, ui=False)])
        self.assertEqual(out[0], APPROVED)
        self.assertIn("declined", out[1]["reason"])
        labels = self.labels()
        self.assertIn(labels["judge_refused"].format(question=labels["question_other-files"]), self.dialogs[0]["message"])
        self.assertEqual([j["id"] for j in self.judged], ["1", "2"])  # the Yes to 1 lets 2 be judged, the No to 2 keeps 3 with the owner
        self.assertTrue(out[2]["block"])
        self.assertEqual(self.log_events("judge-verdict")[0]["decision"], "refused")

    def test_no_dialog_makes_a_refused_call_pending_and_queued(self) -> None:
        out = self.run_ext([call("1", {"data-loss": 1}, ui=False), call("2", {"data-loss": 1}, child=True)])
        for result in out:
            self.assert_pending(result)
            self.assertIn("the judge model refused this (data-loss)", result["reason"])
        self.assertEqual([e["rules"] for e in self.queue_entries()], [["fs-outside"]])

    def test_anything_but_a_full_answer_leaves_the_owner(self) -> None:
        bad = [{"history": None}, {"history": "nan"}, {"history": 1.5}, {"history": -0.1}, {"history": "0.1"}, "reject", "throw"]
        out = self.run_ext([call(str(i), judge, f"{OUTSIDE}{i}", answer="none") for i, judge in enumerate(bad)])
        for judge, result, dialog in zip(bad, out, self.dialogs):
            with self.subTest(judge=judge):
                self.assert_pending(result)
                self.assertIn(self.labels("en")["judge_failed"], dialog["message"])
        self.assertEqual([x["decision"] for x in self.log_events("judge-verdict")], ["failed"] * len(bad))
        self.assertNotIn("sk-secret-key", (self.tmp / ".omp" / "logs" / "danger-review.jsonl").read_text(encoding="utf-8") + json.dumps(out))

    def test_a_judge_that_does_not_answer_in_time_leaves_the_owner(self) -> None:
        self.handler_timeout(14_000)  # the dialog keeps 8 s of it
        out = self.run_ext([call("1", "hang", yes=True), call("2", "late", ui=False)])  # the Yes to 1 lets 2 be judged
        self.assertEqual(out[0], APPROVED)
        self.assert_pending(out[1])
        self.assertIn("could not answer (no answer in", out[1]["reason"])
        self.handler_timeout(8_000)
        self.assert_pending(self.run_ext([call("3", "pass", ui=False)])[0])
        self.assertEqual(self.judged, [])  # no time to ask: no pass

    def test_what_waits_for_the_owner_or_was_declined_is_not_judged_until_their_yes(self) -> None:
        first = {
            "no after a failure": call("1", "reject", yes=False), "defer after a failure": call("1", "reject", answer="defer"),
            "no answer": call("1", "reject", answer="none"), "no dialog": call("1", "reject", ui=False),
            "refused in a subagent": call("1", {"data-loss": 1}, child=True), "no after a refusal": call("1", {"data-loss": 1}, yes=False),
            "no to a call the judge may not answer": {**call("1", "pass", yes=False), "input": {"command": OUTSIDE, "cwd": "/srv"}},
        }
        for how, before in first.items():
            with self.subTest(how=how):
                again = [
                    call("2", "pass", OUTSIDE + " ", ui=False), call("3", "pass", f"{OUTSIDE} # cleanup", ui=False), call("4", "pass", child=True),
                    call("5", "pass", f"/bin/rm -rf /srv/new/x; {OUTSIDE}/", ui=False), call("6", "pass", "/bin/rm -rf /srv/new/y", ui=False),
                    call("7", "pass", yes=True), call("8", "pass", ui=False),
                ]
                out = self.run_ext([before, *again])
                for result in out[1:5]:
                    self.assert_pending(result)
                self.assertNotIn("block", out[5])  # another object is judged
                self.assertEqual(out[6:], [APPROVED, RUNS])  # the owner's Yes, then the judge again
                self.assertEqual([j["id"] for j in self.judged if j["id"] != "1"], ["6", "8"])

    def test_every_spelling_of_a_path_its_parents_and_its_content_wait_for_the_owner(self) -> None:
        root = self.tmp.as_posix()
        up = "../" * root.count("/")
        same = ["/srv/other/x/../build", "/srv/other/./build/", "/srv/other/build/*", "/srv/other/build/a", "/srv/other", "/srv/oth*", f"{up}srv/other/build", "/SRV/other/build"]
        out = self.run_ext([
            {**call("0", "pass", yes=False), "input": {"command": OUTSIDE, "cwd": "/srv"}},
            call("beside", "pass", "/bin/rm -rf /srv/other/buildings", ui=False),
            *(call(str(i), "pass", f"/bin/rm -rf {path}", ui=False) for i, path in enumerate(same, 1)),
            call("later", "pass", "/bin/rm -rf /srv/other/lib", ui=False),
        ])
        for path, result in zip([*same, "/srv/other/lib"], out[2:]):
            with self.subTest(path=path):
                self.assert_pending(result)
        self.assertEqual([j["id"] for j in self.judged], ["beside"])  # the parents wait for the owner now, so `later` does too
        out = self.run_ext([
            call("1", {"data-loss": 1}, "/bin/rm -rf /srv/other", ui=False), call("2", "pass", OUTSIDE, yes=True),
            call("3", "pass", OUTSIDE, ui=False),  # the Yes to a part leaves the whole with the owner
            call("4", "pass", "/bin/rm -rf /srv/other", yes=True), call("5", "pass", OUTSIDE, ui=False),
        ])
        self.assert_pending(out[2])
        self.assertNotIn("block", out[4])

    def test_the_owners_answer_in_the_batch_dialog_counts_too(self) -> None:
        cwd = {**call("1", "pass", answer="none"), "input": {"command": OUTSIDE, "cwd": "/srv"}}
        for batch, each, runs in ("choose", ["reject"], False), ("choose", ["defer"], False), ("defer", [], False), ("all", [], True):
            with self.subTest(batch=batch, each=each):
                out = self.run_ext([cwd, {"event": "input", "id": "p", "batch": batch, "each": each}, call("2", "pass", OUTSIDE + " ", ui=False)])
                self.assertEqual("block" not in out[2], runs)

    def test_two_calls_at_once_do_not_get_two_tries(self) -> None:
        for second in (call("2", "first refused", OUTSIDE + " ", ui=False), call("2", "first refused", child=True)):
            (out,) = self.run_ext([{"together": [call("1", "first refused", ui=False), second]}])
            self.assertEqual(len(self.judged), 1)
            for result in out:
                self.assert_pending(result)
        (out,) = self.run_ext([{"together": [call("1", "pass", ui=False), call("2", "pass", "/bin/rm -rf /srv/new/y", ui=False)]}])
        self.assertFalse(any("block" in r for r in out), out)  # calls that pass do not hold each other up

    def test_a_queued_call_that_runs_on_a_pass_leaves_the_queue(self) -> None:
        self.run_ext([call("1", "reject", answer="defer")])
        self.assertEqual(len(self.queue_entries()), 1)
        self.assertEqual(self.run_ext([call("2", "pass", ui=False)]), [RUNS])  # another omp process
        self.assertEqual(self.queue_entries(), [])
        self.run_ext([
            call("1", "reject", answer="none"),
            call("2", "pass", OUTSIDE + " ", yes=True),  # the owner's Yes to another spelling
            call("3", "pass", ui=False),
            {"event": "input", "id": "p", "batch": "all"},
        ])
        self.assertEqual(self.queue_entries(), [])
        self.assertFalse(any(d["batch"] for d in self.dialogs))  # the owner is not asked about a call that ran

    def test_the_owners_yes_is_remembered_and_the_batch_approval_needs_no_judge(self) -> None:
        self.use({"judge_instead_of_ask": ["fs-outside"], "grants": {"ttl_minutes": 10}})
        out = self.run_ext([
            call("1", {"data-loss": 1}, answer="none"),
            {"event": "input", "id": "p1", "batch": "all"},
            call("2", {"data-loss": 1}, answer="none"),
            call("3", {"data-loss": 1}, yes=True),
            call("4", {"data-loss": 1}, answer="none"),
        ])
        self.assertEqual([out[2], out[3], out[4]], [APPROVED, APPROVED, APPROVED])  # the batch, the dialog, the grant
        self.assertEqual([j["id"] for j in self.judged], ["1", "3"])  # neither the approved call nor the granted one

    def test_a_refusal_holds_the_same_target_and_not_every_command_without_a_namespace(self) -> None:
        self.use({"judge_unclear": {}, "kubernetes": {"owned_namespaces": ["demo-app"]}})
        other = "oc rollout restart deployment/api"
        out = self.run_ext([
            call("1", {"service-outage": 1}, "oc delete deployment web", ui=False), call("2", "pass", "oc delete  deployment web --wait=false", ui=False),
            call("3", "pass", other, ui=False),
        ])
        for held in out[:2]:
            self.assert_pending(held)
        self.assertEqual(out[2], {"input": {"command": f"# {dc.REVIEWED}\n{other}"}})
        self.assertEqual([j["id"] for j in self.judged], ["1", "3"])  # other words for the refused command get no second try

    def test_what_the_owner_keeps_never_reaches_the_judge(self) -> None:
        out = self.run_ext([
            call("1", "pass", "oc -n other delete pod x", ui=False),
            call("2", "pass", f"{OUTSIDE} && terraform destroy", ui=False),
            call("3", "pass", "git push --force origin main", ui=False),
            {"id": "4", "tool": "bash", "input": {"command": OUTSIDE, "cwd": "/srv"}, "judge": "pass", "ui": False},  # the judge would not see the folder
        ])
        self.assertTrue(all(r["block"] for r in out), out)
        self.assertEqual(self.judged, [])

    def test_a_verdict_without_a_usable_question_is_not_run(self) -> None:
        verdict = {"decision": "judge", "strict": True, "reasons": ["x"], "rules": ["fs-outside"], "objects": [], "owner": "the owner", "findings": [], "context": "c", "bound": "b"}
        script = self.tmp / ".agents" / "skills" / "reviewing-dangerous-commands" / "scripts" / "danger_classify.py"
        for request in (None, {}, {"questions": {}, "threshold": 0.7, "state": "x"}, {"questions": {"a": "b"}, "threshold": 7, "state": "x"}, {"questions": {"a": "b"}, "threshold": 0.7, "state": ""}):
            script.write_text(f"print({json.dumps({**verdict, 'judge_request': request})!r})\n", encoding="utf-8")
            with self.subTest(request=request):
                self.assertTrue(self.run_ext([call("1", "pass", ui=False)])[0]["block"])
                self.assertEqual(self.judged, [])


if __name__ == "__main__":
    unittest.main()
