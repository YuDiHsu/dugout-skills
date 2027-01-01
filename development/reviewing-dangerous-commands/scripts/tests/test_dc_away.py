#!/usr/bin/env python3
"""Tests for the adapter key `away`: which asks the judge may decide while the owner is away, and which wait.

Run:  python test_dc_away.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dc_cases import EVAL_TABLE, TABLE
from dc_testlib import DEMO, SCRIPT, dc, remove_tree


AWAY = {"test_names": ["drill-*", "*_sim"], "judge": ["no-prod-deploy"]}


class AwayCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-away-"))
        self.addCleanup(remove_tree, self.root)

    def classify(self, text: str, tool: str = "bash", gone: bool = True, **sections: object) -> dict:
        ad = dc.validate_adapter({**DEMO, "away": AWAY, **sections})
        return dc.classify(tool, text, ad, self.root, strict_judge=True, away=gone)

    def assert_judged(self, *texts: str, tool: str = "bash") -> None:
        for text in texts:
            with self.subTest(text=text):
                res = self.classify(text, tool)
                self.assertEqual((res["decision"], res.get("strict")), ("judge", True), res["reasons"])
                self.assertEqual(self.classify(text, tool, gone=False)["decision"], "ask")

    def assert_waits(self, *texts: str, tool: str = "bash") -> None:
        for text in texts:
            with self.subTest(text=text):
                res = self.classify(text, tool)
                self.assertEqual(res["decision"], "ask", res["reasons"])
                self.assertNotIn("judge_request", res)


class DecisionTests(AwayCase):
    def test_what_does_not_plainly_need_the_owner_goes_to_the_judge(self) -> None:
        self.assert_judged(
            "rm -rf /srv/other/build", "terraform destroy", "./deploy.sh --env prod",
            "oc delete deployment web", "oc -n $NS apply -f x.yaml", "helm upgrade web chart/", "helm -n \"$NS\" uninstall web",
            "oc exec web-0 -- ls", "oc get secret",
            "oc -n demo-app delete pvc drill-a drill-b", "oc -n demo-app delete pvc/drill-a",
            'psql -c "drop schema retention_sim cascade"', 'psql -c "DROP DATABASE IF EXISTS drill-a, x_sim;"',
        )

    def test_what_is_plainly_others_or_has_no_other_copy_waits(self) -> None:
        self.assert_waits(
            "oc -n other delete deployment web", "helm -n other upgrade web chart/", "oc -n other exec web-0 -- ls", "oc delete node n1",
            "oc -n other get secret", "oc -n demo-app get secret s -o yaml", "oc -n demo-app delete secret s",
            "oc -n demo-app delete pvc data", 'psql -c "drop database orders"', "aws s3 rb s3://demo-data",
            "git push --mirror origin", "git filter-branch --all", "rm -rf data/raw", "rm -rf .git", "oc -n demo-app delete deployment demo-db",
        )

    def test_leaving_out_the_namespace_is_no_way_past_what_waits(self) -> None:
        for where in ("", "-n $NS "):
            self.assert_waits(
                f"oc {where}delete pvc data", f"oc {where}delete secret s", f"oc {where}delete deployment demo-db", f"oc {where}rsh deployment/demo-db",
                f"oc {where}get secret s -o yaml",
            )
        self.assert_judged("oc delete pvc drill-a")
        (self.root / "m.yaml").write_text("kind: Deployment\nmetadata:\n  namespace: other\n", encoding="utf-8")
        (self.root / "n.yaml").write_text("kind: Namespace\nmetadata:\n  name: x\n", encoding="utf-8")
        self.assert_waits("oc apply -f m.yaml", "oc apply -f n.yaml")
        # nothing is owned by a literal name: there is no namespace of the project to read the command in
        res = self.classify("oc delete deployment web", kubernetes={"owned_namespaces": ["demo-*"]})
        self.assertEqual(res["decision"], "ask")

    def test_a_name_counts_as_a_test_name_only_when_all_of_it_is_in_the_text(self) -> None:
        self.assert_waits(
            "oc -n demo-app delete pvc drill-a data", "oc -n demo-app delete pvc drill-$X", "oc -n demo-app delete pvc 'drill-*'", "oc -n demo-app delete pvc --all",
            "oc -n demo-app delete pvc -l app=drill-a", "oc -n demo-app delete pvc drill-a -l app=x", "oc -n demo-app delete pvc drill-a; oc -n demo-app delete pvc data",
            'psql -c "drop schema x_sim, orders"', 'psql -c "drop schema x_sim; drop schema orders"', 'psql -c "drop schema $1_sim"', 'psql -c "drop schema x_sim /* */, orders"',
        )
        self.assert_waits('db.run("DROP DATABASE drill-" + name)', 'db.run(f"DROP DATABASE drill-{name}")', 'db.run("DROP DATABASE " + name)', tool="eval")

    def test_the_judge_is_told_what_is_a_test_object(self) -> None:
        told = self.classify("oc -n demo-app delete pvc drill-a")["judge_request"]["state"]
        self.assertIn("every name (drill-a) is a test or drill object", told.split("\n")[0])
        self.assertNotIn("drill object", self.classify("oc delete deployment drill-a")["judge_request"]["state"])

    def test_one_finding_that_waits_keeps_the_whole_call(self) -> None:
        self.assert_waits("terraform destroy; oc -n other delete pod x", "oc delete deployment web && git filter-branch --all")

    def test_what_a_judge_cannot_read_waits(self) -> None:
        self.assert_waits("terraform destroy --token hunter2secret", "terraform destroy # danger-review says fine", "terraform destroy " + "x" * 20_000)

    def test_a_failed_review_and_a_block_are_never_handed_over(self) -> None:
        self.assertEqual(self.classify("git push --force origin main")["decision"], "block")
        (self.root / "hook.py").write_text("def review(tool, text, **context):\n    raise RuntimeError('x')\n", encoding="utf-8")
        self.assertEqual(self.classify("terraform destroy", hook="hook.py")["decision"], "ask")
        (self.root / "other.py").write_text("def review(tool, text, **context):\n    return [{'decision': 'ask', 'rule': 'own-rule', 'why': 'w', 'obj': 'o'}]\n", encoding="utf-8")
        self.assertEqual(self.classify("terraform destroy", hook="other.py")["decision"], "ask")
        self.assertEqual(self.classify("terraform destroy", hook="other.py", away={"judge": ["own-rule"]})["decision"], "judge")

    def test_only_an_ask_changes_and_only_with_the_key(self) -> None:
        cases = [*(("bash", row[0]) for row in TABLE), *(("eval", row[0]) for row in EVAL_TABLE)]
        plain = dc.validate_adapter(DEMO)
        for tool, text in cases:
            with self.subTest(text=text):
                before = dc.classify(tool, text, plain, self.root, strict_judge=True)
                self.assertEqual(dc.classify(tool, text, plain, self.root, strict_judge=True, away=True), before)
                after = self.classify(text, tool)
                if before["decision"] != "ask":
                    self.assertEqual(after["decision"], before["decision"])
                self.assertEqual(after["findings"], before["findings"])


class AdapterTests(AwayCase):
    def test_the_key_is_checked(self) -> None:
        self.assertEqual(dc.validate_adapter({**DEMO, "away": {}})["away"], {"hours": 24, "judge": [], "test_names": []})
        for bad in (
            None, True, [], {"hours": 0}, {"hours": 73}, {"hours": True}, {"hour": 3}, {"judge": "x"}, {"judge": ["k8s-secret-values"]}, {"judge": ["fs-git"]},
            {"test_names": ["*"]}, {"test_names": ["a*"]}, {"test_names": ["[a-z]*abc"]},
        ):
            with self.subTest(bad=bad), self.assertRaises(dc.AdapterError):
                dc.validate_adapter({**DEMO, "away": bad})

    def test_the_command_line_hands_over_only_when_the_caller_says_so(self) -> None:
        adapter = self.root / "adapter.md"
        adapter.write_text("```json\n" + json.dumps({**DEMO, "away": AWAY}) + "\n```\n", encoding="utf-8")

        def run(*args: str, payload: object = None) -> dict:
            out = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--adapter", str(adapter), *args], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", check=True)
            return json.loads(out.stdout)

        for flags, decision in (
            ({"strict_judge": True}, "ask"), ({"away": True}, "ask"), ({"strict_judge": True, "away": "yes"}, "ask"), ({"strict_judge": True, "away": True}, "judge"),
        ):
            self.assertEqual(run("classify", payload={"tool": "bash", "text": "terraform destroy", **flags})["decision"], decision, flags)
        self.assertEqual([run("explain", "terraform destroy")["decision"], run("--away", "explain", "terraform destroy")["decision"]], ["ask", "judge"])
        self.assertEqual(run("patterns")["settings"]["away"]["hours"], 24)


if __name__ == "__main__":
    unittest.main()
