#!/usr/bin/env python3
"""Tests for the owner's away mode in the omp extension (`/away`): only the owner's pick starts it, nothing waits for a
dialog while it is on, and what was held is offered when it ends.

Run:  python test_dc_extension_away.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import unittest

from dc_extlib import ExtensionCase
from dc_testlib import dc


DESTROY = "terraform destroy"  # the judge may decide it while the owner is away
FOREIGN = "oc -n other delete pod x"  # waits
JUDGED = "az group delete --name x"  # always the judge rule's
START = {"away": "", "pick": True}
OFF = {"away": "off"}


def call(call_id: str, command: str, judge: object = "pass", **how: object) -> dict:
    return {"id": call_id, "tool": "bash", "input": {"command": command}, "judge": judge, **how}


def runs(command: str, line: str = dc.REVIEWED) -> dict:
    return {"input": {"command": f"# {line}\n{command}"}}


class AwayTests(ExtensionCase):
    def setUp(self) -> None:
        super().setUp()
        self.use({"away": {"hours": 10}})

    def test_only_the_owners_pick_starts_it(self) -> None:
        for step in ({"away": ""}, {"away": "", "pick": False}, {**START, "ui": False}, {"away": "0", "pick": True}, {"away": "73", "pick": True}, {"away": "x", "pick": True}, {"away": "status", "pick": True}):
            with self.subTest(step=step):
                out = self.run_ext([step, call("1", DESTROY, answer="none")])
                self.assert_pending(out[1])
                self.assertEqual(self.judged, [])
        self.use({})
        self.run_ext([START, call("1", DESTROY, answer="none")])
        self.assertEqual(self.judged, [])
        self.assertIn("no `away` key", self.notices[0])

    def test_the_judge_decides_what_it_may_and_the_rest_waits_without_a_dialog(self) -> None:
        out = self.run_ext([START, call("1", DESTROY), call("2", DESTROY, child=True), call("3", FOREIGN), call("4", DESTROY + " x", {"data-loss": 1}), call("5", "pulumi destroy", "throw")])
        self.assertEqual([out[1], out[2]], [runs(DESTROY), runs(DESTROY)])  # a subagent of this omp process too
        for held in out[3:]:
            self.assert_pending(held)
            self.assertIn("is away until", held["reason"])
        self.assertEqual([d["options"] for d in self.dialogs], [["Cancel", "Start away mode"]])
        self.assertEqual([j["id"] for j in self.judged], ["1", "2", "4"])
        self.assertEqual([e["detail"].split(",")[0] for e in self.log_events("away")], ["10 hour(s)"])

    def test_a_refusal_holds_the_same_target_and_not_every_command_without_a_namespace(self) -> None:
        self.use({"away": {}, "kubernetes": {"owned_namespaces": ["demo-app"]}})
        out = self.run_ext([START, call("1", "oc delete deployment web", {"service-outage": 1}), call("2", "oc delete  deployment web --wait=false"), call("3", "oc apply -f x.yaml")])
        for held in out[1:3]:
            self.assert_pending(held)
        self.assertEqual(out[3], runs("oc apply -f x.yaml"))
        self.assertEqual([j["id"] for j in self.judged], ["1", "3"])  # other words for the refused command get no second try

    def test_a_prompt_while_away_opens_nothing_and_off_offers_what_waits(self) -> None:
        out = self.run_ext([START, call("1", DESTROY), call("2", FOREIGN), {"event": "input", "id": "p", "batch": "all"}, {**OFF, "id": "off"}, {"event": "input", "id": "q", "batch": "all"}, call("3", FOREIGN), call("4", DESTROY, answer="none")])
        self.assertEqual([d["id"] for d in self.dialogs if d["batch"]], ["off", "q"])  # not at the prompt another agent may have sent
        self.assertEqual(out[6], runs(FOREIGN, dc.APPROVED))
        self.assert_pending(out[7])  # over: the owner is asked again
        self.assertTrue(any("let 1 call(s) run" in n and "1 call(s) wait" in n for n in self.notices), self.notices)
        self.assertIsNone(self.status[-1])

    def test_it_ends_by_itself_and_what_waits_is_still_offered(self) -> None:
        out = self.run_ext([{"away": "2", "pick": True}, call("1", FOREIGN), {"clock": 1.9}, call("2", DESTROY), {"clock": 0.2}, call("3", DESTROY, answer="none"), {"clock": 20}, {"event": "input", "id": "p", "batch": "all"}, call("4", FOREIGN)])
        self.assertEqual(out[3], runs(DESTROY))
        self.assert_pending(out[5])
        self.assertEqual([j["id"] for j in self.judged], ["2"])
        self.assertEqual(out[8], runs(FOREIGN, dc.APPROVED))

    def test_what_the_judge_rule_refused_waits_in_the_list_too(self) -> None:
        out = self.run_ext([START, call("1", JUDGED), call("2", JUDGED), {**OFF, "id": "off"}, {"event": "input", "id": "p", "batch": "all"}, call("3", JUDGED)])
        self.assertIn("danger-review: context: ", out[1]["input"]["command"])
        self.assert_pending(out[2])  # it came back: the judge rule refused it
        self.assertEqual(out[5], runs(JUDGED, dc.APPROVED))

    def test_a_block_stays_a_block_and_no_explanation_is_asked(self) -> None:
        self.use({"away": {}, "owner_dialog": {"language": "zh-TW"}})
        out = self.run_ext([START, call("1", "git push --force origin main"), call("2", FOREIGN)])
        self.assertIn("refused", out[1]["reason"])
        self.assert_pending(out[2])
        self.assertEqual(self.asked, [])
        self.assertEqual(self.dialogs[0]["options"], [self.labels()["away_cancel"], self.labels()["away_start"]])


if __name__ == "__main__":
    unittest.main()
