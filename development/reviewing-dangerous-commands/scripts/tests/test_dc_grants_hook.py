#!/usr/bin/env python3
"""Tests for the owner's remembered Yes (grants) and the project hook.

Run:  python test_dc_grants_hook.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from dc_testlib import DEMO, SCRIPT, classify, dc
from dc_rules import grants as dc_grants


class GrantTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-grant-"))
        self.ad = dc.validate_adapter({**DEMO, "grants": {"ttl_minutes": 5}})
        self.cmd = "oc -n demo-app delete deployment demo-db"  # a protected object: its finding names deployment/demo-db

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def classify(self, text: str, adapter: dict | None = None) -> dict:
        return classify(text, adapter=adapter or self.ad, root=self.root)

    def test_a_grant_round_trip_allows_the_same_object_as_owner_approved(self) -> None:
        res = self.classify(self.cmd)
        self.assertEqual((res["decision"], res["granted"]), ("ask", []))
        self.assertEqual(dc.store_grants(self.root, res["findings"], 5, {"session": "s1"}), ["k8s-protected delete deployment/demo-db"])
        again = self.classify("oc -n demo-app delete deployment demo-db --wait=false")
        self.assertEqual((again["decision"], again["mark"], again["granted"]), ("allow", "owner-approved", ["k8s-protected delete deployment/demo-db"]))
        self.assertEqual(self.classify("oc -n other2 delete pod x")["decision"], "ask")
        self.assertEqual(self.classify(f"{self.cmd} && oc -n other2 delete pod x")["decision"], "ask")  # every ask must be covered

    def test_a_yes_for_a_scope_is_not_stored_and_a_rule_match_or_kind_name_is(self) -> None:
        for cmd in ("oc -n other apply -f x.yaml", "oc delete pv x", "oc delete pv,node x", "aws s3 cp x s3://$B/x"):
            res = self.classify(cmd)
            self.assertEqual(res["decision"], "ask", cmd)
            self.assertEqual(dc.store_grants(self.root, res["findings"], 5, {}), [], cmd)
            self.assertEqual(self.classify(cmd)["decision"], "ask", cmd)
        self.assertFalse((self.root / dc.GRANTS_REL).exists())
        res = self.classify("./deploy.sh --env prod")
        self.assertEqual((res["rules"], res["objects"]), (["no-prod-deploy"], ["deploy.sh --env prod"]))
        self.assertEqual(dc.store_grants(self.root, res["findings"], 5, {}), ["no-prod-deploy deploy.sh --env prod"])
        self.assertEqual(self.classify("./deploy.sh --env prod")["decision"], "allow")
        self.assertEqual(self.classify("oc -n other apply -f x.yaml")["decision"], "ask")  # still: the namespace was not granted

    def test_a_call_cannot_store_a_grant_or_feed_a_hook_an_event_itself(self) -> None:
        scripts = ".agents/skills/reviewing-dangerous-commands/scripts"
        prefilter = re.compile(dc.prefilter_pattern(self.ad), re.I)
        for cmd in (
            f"python {scripts}/danger_classify.py grant < findings.json",
            f"echo '{{}}' | py -3 {scripts}\\danger_classify.py --root . --no-log grant",
            f"uv run --no-project python '{scripts}/danger_classify.py' grant <<< '{{}}'",
            f"python {scripts}/claude_hook.py post < event.json",  # a made-up PostToolUse would be a yes nobody gave
            f"python3 {scripts}/claude_hook.py <event.json pre",
            f"cat event.json | python3 '{scripts}/codex_hook.py' --root . post",
            f"py -3 {scripts}/codex_hook.py --log x.jsonl --root=. permission",
            f"node {scripts}/run.js; bun x {scripts}/codex_hook.py prompt",  # whatever starts it
            f"python {scripts}/danger_classify.py check-adapter && python {scripts}/danger_classify.py \\\n grant",
        ):
            res = self.classify(cmd)
            self.assertEqual((res["decision"], res["rules"]), ("block", ["approval-forgery"]), cmd)
            self.assertTrue(prefilter.search(cmd), cmd)  # the harness sends it to the classifier
        code = classify(f"subprocess.run([sys.executable, '{scripts}/danger_classify.py', '--root', '.', 'grant'], input=b'{{}}')", tool="eval", adapter=self.ad, root=self.root)
        self.assertEqual(code["rules"], ["approval-forgery"])
        for cmd in (
            f"python {scripts}/danger_classify.py check-adapter", f"python {scripts}/danger_classify.py explain 'git status'", f"python {scripts}/danger_classify.py queue list",
            f"python {scripts}/danger_classify.py --log grant.jsonl check-adapter", f"python {scripts}/claude_hook.py --help", f"cat {scripts}/claude_hook.py",
            f"ls {scripts}/codex_hook.py post.txt", f"python {scripts}/tests/test_dc_claude_hook.py", "git commit -m 'run claude_hook.py post by hand'",
            "git log --grep grant -- danger_classify.py", "grep -rn 'store_grants' scripts/",
        ):
            self.assertNotIn("approval-forgery", self.classify(cmd)["rules"], cmd)

    def test_a_grant_is_per_verb_and_object(self) -> None:
        patch = "oc -n demo-app patch deployment demo-db -p x"
        res = self.classify(patch)
        self.assertEqual((res["decision"], res["objects"]), ("ask", ["patch deployment/demo-db"]))
        self.assertEqual(dc.store_grants(self.root, res["findings"], 5, {}), ["k8s-protected patch deployment/demo-db"])
        self.assertEqual(self.classify(patch)["decision"], "allow")
        self.assertEqual(self.classify(self.cmd)["decision"], "ask")  # delete of the same object: asks again
        self.assertEqual(self.classify("oc -n demo-app scale deployment demo-db --replicas=0")["decision"], "ask")
        self.assertEqual(self.classify("oc -n demo-app rollout restart deployment/demo-db")["objects"], ["rollout restart deployment/demo-db"])

    def test_every_grantable_finding_leads_its_object_with_the_verb(self) -> None:
        for cmd, obj in (
            ("rm -rf data/raw", "delete data/raw"),
            ("aws s3 rm s3://shared-backups/x", "delete shared-backups"),
            ("aws s3 cp x.bin s3://shared-backups/x.bin", "write shared-backups"),
            ("kafka-topics --bootstrap-server b:9092 --delete --topic shared-events", "delete shared-events"),
            ("echo x | kafka-console-producer --bootstrap-server b:9092 --topic shared-events", "produce shared-events"),
            ("curl -X DELETE http://vec:6333/collections/shared_index", "delete collection shared_index"),
            ("curl -X PUT http://vec:6333/collections/shared_index/points -d @x.json", "write shared_index"),
        ):
            res = self.classify(cmd)
            self.assertEqual(res["decision"], "ask", cmd)
            self.assertIn(obj, res["objects"], cmd)
            self.assertTrue(dc.grantable("rule", obj), obj)
        for cmd in ("oc -n other apply -f x.yaml", "oc delete pv x"):  # a scope or a kind: still not grantable
            for obj in self.classify(cmd)["objects"]:
                self.assertFalse(dc.grantable("rule", obj), obj)

    def test_grantable_objects(self) -> None:
        for obj in ("namespace other", "namespace", "the current namespace (no -n)", "every namespace", "the project folder", "persistentvolume,node", "persistentvolume", "apply", "terraform"):
            self.assertFalse(dc.grantable("rule", obj), obj)
        for obj in ("cluster/demo-x", "deployment/demo-db", "coll_a_001", "vec-drop", "shared-backups", "deploy.sh --env prod", "s3://demo/x", "data/raw", "a.b"):
            self.assertTrue(dc.grantable("rule", obj), obj)

    def test_an_expired_grant_asks_again(self) -> None:
        dc.store_grants(self.root, self.classify(self.cmd)["findings"], 5, {})
        later = dc_grants._now() + timedelta(minutes=6)
        with mock.patch.object(dc_grants, "_now", lambda: later):
            self.assertEqual(self.classify(self.cmd)["decision"], "ask")
            dc.store_grants(self.root, self.classify("aws s3 rm s3://shared-backups/x")["findings"], 5, {})
            entries = json.loads((self.root / dc.GRANTS_REL).read_text(encoding="utf-8"))["grants"]
        self.assertEqual([e["obj"] for e in entries], ["delete shared-backups"])  # the expired one was dropped

    def test_objects_with_variables_globs_or_placeholders_are_never_granted(self) -> None:
        res = self.classify("oc -n $NS delete pod x")
        self.assertEqual(res["decision"], "ask")
        self.assertEqual(dc.store_grants(self.root, res["findings"], 5, {}), [])
        self.assertFalse((self.root / dc.GRANTS_REL).exists())
        self.assertEqual(self.classify("oc -n $NS delete pod x")["decision"], "ask")
        for obj in ("", "a*b", "$X", "$VALUE", "VALUE", "x VALUE"):
            self.assertFalse(dc.grantable("rule", obj), obj)
        self.assertFalse(dc.grantable("rule", "namespace other"))

    def test_ttl_zero_stores_nothing_and_never_allows(self) -> None:
        off = dc.validate_adapter(DEMO)
        findings = self.classify(self.cmd, off)["findings"]
        self.assertEqual(dc.store_grants(self.root, findings, 0, {}), [])
        self.assertFalse((self.root / dc.GRANTS_REL).exists())
        dc.store_grants(self.root, findings, 5, {})  # a file from an earlier setting does not count when grants are off
        self.assertEqual(self.classify(self.cmd, off)["decision"], "ask")

    def test_only_ask_findings_are_stored_and_a_block_is_never_covered(self) -> None:
        judge = self.classify("oc -n demo-app delete pod x")
        self.assertEqual(dc.store_grants(self.root, judge["findings"], 5, {}), [])
        dc.store_grants(self.root, self.classify(self.cmd)["findings"], 5, {})
        res = self.classify(f"{self.cmd}; git push --force origin main")
        self.assertEqual((res["decision"], res["granted"]), ("block", []))

    def test_the_grant_command_stores_and_logs(self) -> None:
        project = self.root / "proj"
        adapter = project / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("```json\n" + json.dumps({**DEMO, "grants": {"ttl_minutes": 5}}) + "\n```\n", encoding="utf-8")

        def cli(*args: str, stdin: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, str(SCRIPT), "--root", str(project), *args], input=stdin, capture_output=True, text=True, encoding="utf-8")

        verdict = json.loads(cli("classify", stdin=json.dumps({"tool": "bash", "text": self.cmd, "language": None})).stdout)
        self.assertEqual(verdict["decision"], "ask")
        res = cli("grant", stdin=json.dumps({"findings": verdict["findings"], "session": "s1", "agent": "main:x", "tool_call_id": "c1"}))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), {"stored": ["k8s-protected delete deployment/demo-db"], "ttl_minutes": 5})
        again = json.loads(cli("classify", stdin=json.dumps({"tool": "bash", "text": self.cmd})).stdout)
        self.assertEqual((again["decision"], again["mark"]), ("allow", "owner-approved"))
        lines = [json.loads(x) for x in (project / ".omp" / "logs" / "danger-review.jsonl").read_text(encoding="utf-8").splitlines()]
        grant = [x for x in lines if x["event"] == "grant"]
        self.assertEqual(len(grant), 1)
        self.assertEqual((grant[0]["granted"], grant[0]["session"], grant[0]["tool_call_id"]), (["k8s-protected delete deployment/demo-db"], "s1", "c1"))
        self.assertEqual(cli("classify", stdin=json.dumps({"tool": "bash", "text": "ls", "language": 5})).returncode, 2)


class HookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-hook-"))
        (self.root / "hooks").mkdir()
        self.n = 0

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def hook(self, source: str) -> dict:
        self.n += 1
        (self.root / "hooks" / f"h{self.n}.py").write_text(source, encoding="utf-8")
        return dc.validate_adapter({**DEMO, "hook": f"hooks/h{self.n}.py"})

    def test_a_hook_adds_findings_with_the_injected_context(self) -> None:
        ad = self.hook("def review(tool, text, **ctx):\n    if 'terraform' in text:\n        return [{'decision': 'ask', 'rule': 'hook-rule', 'why': 'hook says ask', 'obj': str(ctx['minute'])}, {'decision': 'allow', 'rule': 'ignored', 'why': 'x'}]\n    return []\n")
        res = classify("terraform plan", adapter=ad, root=self.root, hook_context={"minute": 7})
        self.assertEqual((res["decision"], res["rules"], res["objects"]), ("ask", ["hook-rule"], ["7"]))
        self.assertEqual(classify("ls", adapter=ad, root=self.root, hook_context={"minute": 7})["decision"], "allow")

    def test_a_hook_can_raise_a_decision_but_never_lower_it(self) -> None:
        raising = self.hook("def review(tool, text, **ctx):\n    return [{'decision': 'ask', 'rule': 'hook-rule', 'why': 'w', 'obj': 'o'}]\n")
        res = classify("oc -n demo-app delete pod x", adapter=raising, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["hook-rule", "k8s-owned-write"]))
        lowering = self.hook("def review(tool, text, **ctx):\n    return [{'decision': 'allow', 'rule': 'r', 'why': 'w'}]\n")
        self.assertEqual(classify("oc -n other delete pod x", adapter=lowering, root=self.root)["decision"], "ask")
        self.assertEqual(classify("oc -n demo-app delete pod x", adapter=lowering, root=self.root)["decision"], "judge")

    def test_a_hook_that_fails_or_answers_in_the_wrong_shape_asks(self) -> None:
        bad = {
            "raises": "def review(tool, text, **ctx):\n    raise RuntimeError('boom')\n",
            "number": "def review(tool, text, **ctx):\n    return 5\n",
            "string items": "def review(tool, text, **ctx):\n    return ['x']\n",
            "bad decision": "def review(tool, text, **ctx):\n    return [{'decision': 'maybe', 'rule': 'r', 'why': 'w'}]\n",
            "no rule": "def review(tool, text, **ctx):\n    return [{'decision': 'ask', 'why': 'w'}]\n",
            "no review": "x = 1\n",
            "import error": "import no_such_module_anywhere\n",
            "exits": "raise SystemExit(3)\n",
        }
        for name, source in bad.items():
            with self.subTest(name=name):
                res = classify("ls", adapter=self.hook(source), root=self.root)
                self.assertEqual((res["decision"], res["rules"]), ("ask", ["project-hook-error"]))
        self.assertIn("RuntimeError: boom", classify("ls", adapter=self.hook(bad["raises"]), root=self.root)["reasons"][0])
        missing = dc.validate_adapter({**DEMO, "hook": "hooks/absent.py"})
        res = classify("ls", adapter=missing, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["project-hook-error"]))

    def test_the_hook_is_not_asked_about_a_block(self) -> None:
        calls = self.root / "calls.txt"
        ad = self.hook(f"def review(tool, text, **ctx):\n    with open({str(calls)!r}, 'a') as f:\n        f.write('x')\n    return []\n")
        self.assertEqual(classify("git push --force origin main", adapter=ad, root=self.root)["decision"], "block")
        self.assertFalse(calls.exists())
        classify("ls", adapter=ad, root=self.root)
        self.assertTrue(calls.exists())

    def test_load_hook_caches_by_resolved_path(self) -> None:
        ad = self.hook("def review(tool, text, **ctx):\n    return []\n")
        path = self.root / ad["hook"]
        self.assertIs(dc.load_hook(path), dc.load_hook(self.root / "hooks" / ".." / ad["hook"]))

    def test_the_hook_key_is_validated_and_checked_by_check_adapter(self) -> None:
        for bad in (5, "", "/abs/h.py", "C:/h.py", "../h.py", "~/h.py"):
            with self.subTest(hook=bad):
                with self.assertRaises(dc.AdapterError):
                    dc.validate_adapter({"hook": bad})
        self.assertEqual(dc.validate_adapter({"hook": "hooks\\h.py"})["hook"], "hooks/h.py")
        self.assertIsNone(dc.validate_adapter({})["hook"])
        adapter = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("```json\n" + json.dumps({"hook": "hooks/absent.py"}) + "\n```\n", encoding="utf-8")
        run = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "check-adapter"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 1)
        self.assertIn("hooks/absent.py", run.stdout)
        (self.root / "hooks" / "absent.py").write_text("def review(tool, text, **ctx):\n    return []\n", encoding="utf-8")
        run = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "check-adapter"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stdout)

    def test_the_grants_key_is_validated(self) -> None:
        self.assertEqual(dc.validate_adapter({})["grants"], {"ttl_minutes": 0})
        self.assertEqual(dc.validate_adapter({"grants": {"ttl_minutes": 15}})["grants"], {"ttl_minutes": 15})
        for bad in ({"ttl_minutes": -1}, {"ttl_minutes": "5"}, {"ttl_minutes": True}, {"ttl_minutes": 1.5}, {"minutes": 5}, 5):
            with self.subTest(grants=bad):
                with self.assertRaises(dc.AdapterError):
                    dc.validate_adapter({"grants": bad})


if __name__ == "__main__":
    unittest.main()
