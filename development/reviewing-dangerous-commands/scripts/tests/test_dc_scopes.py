"""Tests for the wider approval the owner may give in the dialog: a scope (rule, action, one named place) of one
session for grants.ttl_minutes.

Run:  python test_dc_scopes.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from dc_testlib import DEMO, SCRIPT, adapter_with, dc
from dc_rules import claude as cc
from dc_rules import grants as dc_grants

HOME = "C:/Users/dr-test-owner" if os.name == "nt" else "/home/dr-test-owner"  # not below a temp folder
APPLY = "oc -n other apply -f app.yaml"
TTL = 120

# (command, what the dialog and the log call the scope)
ELIGIBLE = [
    (APPLY, ["apply in namespace other"]),
    ("kubectl delete pod web-1 -n other", ["delete in namespace other"]),
    ("oc -n other rollout restart deployment/web", ["rollout restart in namespace other"]),
    ("helm upgrade web ./chart -n other", ["helm upgrade in namespace other"]),
    ("aws s3 rm s3://elsewhere/logs/a", ["delete in bucket elsewhere"]),
    ("aws s3 cp report.csv s3://elsewhere/in/report.csv", ["write in bucket elsewhere"]),
    ("kafka-topics.sh --bootstrap-server h:9092 --delete --topic team.events", ["delete on topic team.events (--bootstrap-server=h:9092)"]),
    (f"rm -rf {HOME}/scratch/run-1", [f"delete in folder {HOME}/scratch"]),
    ("oc --context prod -n other delete pod web-1", ["delete in namespace other (--context=prod)"]),
    ("helm upgrade web ./chart -n other --kube-context prod", ["helm upgrade in namespace other (--kube-context=prod)"]),
    ("aws s3 rm s3://elsewhere/x --endpoint-url http://h", ["delete in bucket elsewhere (--endpoint-url=http://h)"]),
    (f"{APPLY} && oc -n other delete pod web-1", ["apply in namespace other", "delete in namespace other"]),
]

# calls the wider answer is never offered for
NEVER = [
    "oc -n other delete secret db", "oc -n other apply -f secret.yaml", "oc -n other delete pvc data", "oc delete ns other",
    "oc delete pv old", "oc -n other exec web-1 -- ls", "oc debug node/worker-1", "oc apply -f app.yaml", "oc -n $NS delete pod x",
    "oc -n openshift-config apply -f app.yaml", "oc -n demo-app delete deployment demo-db", "oc --context $C -n other delete pod x",
    "oc -n other create token builder", "oc -n other create rolebinding x --clusterrole=admin --user=u", "oc -n other apply -f missing.yaml",
    "oc -n other apply -k overlays/x", "oc -n other delete cluster main", "helm uninstall web", "helm upgrade web ./c -n other --post-renderer ./p",
    "oc --token abc -n other delete pod x", "oc project other && oc -n other delete pod x", "kubectl config use-context prod; kubectl -n other delete pod x",
    "source prod.env && oc -n other delete pod x", "aws configure set region x && aws s3 rm s3://elsewhere/a",
    "aws s3 rm s3://shared-backups/x", "aws s3 rb s3://elsewhere", "aws s3 rm s3://$B/x", "AWS_ACCESS_KEY_ID=x aws s3 rm s3://elsewhere/x",
    "mc rm alias/elsewhere/x", "aws s3 rm s3://elsewhere/backup/x",
    "kafka-topics.sh --bootstrap-server h:9092 --delete --topic shared-events", "psql -c 'DROP DATABASE reports'",
    "git push --mirror", "git push --force", "git filter-branch --all",
    f"rm -rf {HOME}/notes", f"rm -rf {HOME}/.ssh/old", f"rm -rf {HOME}/.config/app/cache", "rm -rf /etc/app/cache", "rm -rf /opt/x/y",
    "rm -rf data/raw", "rm -rf .", "rm -rf $D/x", f"rm -rf {HOME}/scratch/..", f"rm -rf {HOME}/scratch/.git",
    "redis-cli FLUSHALL", "mytool db drop", "aws ec2 terminate-instances --instance-ids i-1", "ssh host app purge",
    "terraform destroy", "mytool cache purge", "mytool run wipe", "deploy.sh --env prod", f"{APPLY}; git push --mirror",
    f"{APPLY}  # reads the password",
]


class ScopeCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-scope-"))
        (self.root / "app.yaml").write_text("kind: Deployment\nmetadata:\n  name: web\n", encoding="utf-8")
        (self.root / "secret.yaml").write_text("kind: Secret\nmetadata:\n  name: db\n", encoding="utf-8")
        patch = mock.patch.dict(os.environ, {"HOME": HOME, "USERPROFILE": HOME})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.root, True)
        self.ad = adapter_with(grants={"ttl_minutes": TTL})

    def classify(self, cmd: str, session: str | None = "s1", ad: dict | None = None) -> dict:
        return dc.classify("bash", cmd, ad or self.ad, self.root, session=session)

    def approve(self, cmd: str, session: str = "s1", ad: dict | None = None) -> list[str]:
        res = self.classify(cmd, session, ad)
        self.assertTrue(res.get("scope_offer"), (cmd, res))
        return dc.store_scopes(self.root, res["scopes"], TTL, {"session": session})


class ScopeTests(ScopeCase):
    def test_an_eligible_call_is_offered_its_scope(self) -> None:
        for cmd, phrases in ELIGIBLE:
            with self.subTest(cmd):
                res = self.classify(cmd)
                self.assertEqual((res["decision"], res.get("scope_offer")), ("ask", True), res["reasons"])
                self.assertEqual([dc_grants.scope_phrase(i) for i in res["scopes"]], phrases)
                self.assertEqual(res["dialog"]["scope"]["row"], "\n".join(f"Same scope: {p}" for p in phrases))
                self.assertEqual(res["dialog"]["scope"]["answer"], f"Yes, and do not ask about this scope for {TTL} minutes")

    def test_never_eligible_calls_get_no_wider_answer(self) -> None:
        for cmd in NEVER:
            with self.subTest(cmd):
                res = self.classify(cmd)
                self.assertFalse(res.get("scope_offer"), res)
                self.assertNotIn("scope", res.get("dialog", {}))

    def test_without_a_session_or_a_ttl_nothing_is_offered(self) -> None:
        for res in (self.classify(APPLY, None), self.classify(APPLY, ad=adapter_with())):
            self.assertNotIn("scopes", res)
            self.assertNotIn("scope", res["dialog"])

    def test_the_labels_follow_the_owners_language(self) -> None:
        ad = adapter_with(grants={"ttl_minutes": TTL}, owner_dialog={"language": "zh-TW"})
        scope = self.classify(APPLY, ad=ad)["dialog"]["scope"]
        self.assertEqual(scope, {"row": "同類範圍：apply in namespace other", "answer": f"執行，{TTL} 分鐘內同類不再問"})

    def test_an_approved_scope_covers_the_same_action_in_the_same_place_only(self) -> None:
        self.assertEqual(self.approve(APPLY), ["k8s-foreign-write: apply in namespace other"])
        again = self.classify("oc -n other apply -f app.yaml --server-side")
        self.assertEqual((again["decision"], again["mark"], again["granted"]), ("allow", "owner-approved", ["scope k8s-foreign-write: apply in namespace other"]))
        for cmd in (
            "oc -n other delete pod web-1", "oc -n another apply -f app.yaml", "helm upgrade web ./c -n other", "oc -n other apply -f secret.yaml",
            f"{APPLY} && oc -n other delete pod web-1", f"{APPLY} && rm -rf build", f"{APPLY} && git push --mirror",
        ):
            with self.subTest(cmd):
                self.assertEqual(self.classify(cmd)["decision"], "ask")
        for session in ("s2", None):
            with self.subTest(session=session):
                self.assertEqual(self.classify(APPLY, session)["decision"], "ask")

    def test_a_granted_folder_covers_what_is_inside_it(self) -> None:
        self.approve(f"rm -rf {HOME}/scratch/run-1")
        for cmd in (f"rm -rf {HOME}/scratch/run-2", f"rm -rf {HOME}/scratch/a/b"):
            with self.subTest(cmd):
                self.assertEqual(self.classify(cmd)["decision"], "allow")
        for cmd in (f"rm -rf {HOME}/scratch", f"rm -rf {HOME}/other/x", f"rm -rf {HOME}/scratch/.git", f"rm -rf {HOME}/scratch/a/../../x"):
            with self.subTest(cmd):
                self.assertEqual(self.classify(cmd)["decision"], "ask")

    def test_a_no_ends_the_scopes_that_cover_the_call(self) -> None:
        self.approve(APPLY)
        self.approve("oc -n another delete pod x")
        both = self.classify(f"{APPLY} && oc -n other delete pod web-1")
        self.assertEqual(both["decision"], "ask")
        self.assertEqual(dc.revoke_scopes(self.root, both["scopes"], "s2"), [])
        self.assertEqual(dc.revoke_scopes(self.root, both["scopes"], "s1"), ["k8s-foreign-write: apply in namespace other"])
        self.assertEqual(self.classify(APPLY)["decision"], "ask")
        self.assertEqual(self.classify("oc -n another delete pod y")["decision"], "allow")

    def test_a_scope_holds_the_cluster_account_and_brokers_it_was_given_for(self) -> None:
        topic = "kafka-topics.sh --bootstrap-server {} --delete --topic team.events".format
        for granted, same, others in (
            (APPLY, [f"{APPLY} --server-side"], [f"{APPLY} --context prod", f"{APPLY} --kubeconfig /x/cfg", f"KUBECONFIG=/x/cfg {APPLY}", f"{APPLY} --as admin", f"{APPLY} -s https://h:6443"]),
            (f"{APPLY} --context prod", [f"{APPLY} --context=prod"], [APPLY, f"{APPLY} --context test", f"bash -c '{APPLY} --context test'"]),
            ("aws s3 rm s3://elsewhere/a --profile ops", ["aws s3 rm s3://elsewhere/b --profile=ops"],
             ["aws s3 rm s3://elsewhere/b", "AWS_PROFILE=dev aws s3 rm s3://elsewhere/b --profile ops", "aws s3 rm s3://elsewhere/b --profile ops --endpoint-url http://h"]),
            (topic("h:9092"), [topic("h:9092")], [topic("other:9092")]),
        ):
            with self.subTest(granted):
                self.approve(granted)
                for cmd in same:
                    self.assertEqual(self.classify(cmd)["decision"], "allow", cmd)
                for cmd in others:
                    self.assertEqual(self.classify(cmd)["decision"], "ask", cmd)
                (self.root / dc.GRANTS_REL).unlink()

    def test_switching_the_default_target_ends_the_scopes_of_those_tools(self) -> None:
        bucket = "aws s3 rm s3://elsewhere/a"
        topic = "kafka-topics.sh --bootstrap-server h:9092 --delete --topic team.events"
        for switch, ended in (
            ("oc project other", APPLY), ("oc -n x login https://h", APPLY), ("kubectl config use-context prod", APPLY), ("oc config use-cluster c", APPLY),
            ("export KUBECONFIG=/x/cfg", APPLY), ("unset KUBECONFIG", APPLY), ("aws eks update-kubeconfig --name c", APPLY),
            ("aws configure set profile.x.region y", bucket), ("export AWS_PROFILE=dev", bucket),
        ):
            with self.subTest(switch):
                for cmd in (APPLY, bucket, topic):
                    self.approve(cmd)
                res = self.classify(switch)
                for cmd in (APPLY, bucket, topic):
                    self.assertEqual(self.classify(cmd)["decision"], "ask" if cmd == ended else "allow", (switch, cmd, res))
                (self.root / dc.GRANTS_REL).unlink()
        self.approve(APPLY)
        for read in ("oc get projects", "kubectl config view", "kubectl config current-context", "git config set user.name x", "echo $KUBECONFIG"):
            self.classify(read)
            self.assertEqual(self.classify(APPLY)["decision"], "allow", read)

    def test_an_export_that_every_call_repeats_keeps_its_scope(self) -> None:
        cmd = f"export KUBECONFIG=$HOME/.kube/prod; {APPLY}"
        self.approve(cmd)
        self.assertEqual(self.classify(cmd)["decision"], "allow")
        self.assertEqual(self.classify(APPLY)["decision"], "ask")

    def test_code_cells_get_no_cluster_scope(self) -> None:
        cell = f"import subprocess\nsubprocess.run('{APPLY}', shell=True)"
        self.approve(APPLY)
        res = dc.classify("eval", cell, self.ad, self.root, session="s1")
        self.assertEqual(res["decision"], "ask", res)
        self.assertFalse(res.get("scope_offer"), res)

    def test_a_scope_expires(self) -> None:
        self.approve(APPLY)
        later = dc_grants._now() + timedelta(minutes=TTL + 1)
        with mock.patch.object(dc_grants, "_now", lambda: later):
            self.assertEqual(self.classify(APPLY)["decision"], "ask")

    def test_exact_grants_stay_and_combine_with_scopes(self) -> None:
        cmd = f"{APPLY} && oc -n demo-app patch deployment demo-db -p x"
        res = self.classify(cmd)
        self.assertEqual(dc.store_grants(self.root, res["findings"], TTL, {"session": "s1"}), ["k8s-protected patch deployment/demo-db"])
        self.assertEqual(self.classify(cmd)["decision"], "ask")
        self.approve(APPLY)
        self.assertEqual(self.classify(cmd)["granted"], ["k8s-protected patch deployment/demo-db", "scope k8s-foreign-write: apply in namespace other"])
        entries = json.loads((self.root / dc.GRANTS_REL).read_text(encoding="utf-8"))
        self.assertEqual((len(entries["grants"]), len(entries["scopes"])), (1, 1))

    def test_nothing_is_stored_without_a_session_and_an_unlisted_rule_is_refused(self) -> None:
        items = self.classify(APPLY)["scopes"]
        self.assertEqual(dc.store_scopes(self.root, items, TTL, {}), [])
        forged = [{"rule": "k8s-secret-write", "action": "delete", "place": "namespace other"}, {"rule": "fs-outside", "action": "delete", "place": "the current namespace"}]
        self.assertEqual(dc.store_scopes(self.root, forged, TTL, {"session": "s1"}), [])
        self.assertFalse((self.root / dc.GRANTS_REL).exists())

    def test_the_grant_command_is_refused_to_an_agent(self) -> None:
        script = ".agents/skills/reviewing-dangerous-commands/scripts/danger_classify.py"
        for cmd in (f"python {script} grant", f"echo '{{}}' | py -3 {script} --root . grant"):
            res = self.classify(cmd, None)
            self.assertEqual((res["decision"], res["rules"]), ("block", ["grants-file"]), cmd)
        self.assertEqual(self.classify(f"python {script} explain 'ls grant'", None)["decision"], "allow")

    def test_the_grant_command_stores_revokes_and_logs(self) -> None:
        adapter = self.root / "adapter.md"
        adapter.write_text("```json\n" + json.dumps({**DEMO, "grants": {"ttl_minutes": TTL}}) + "\n```\n", encoding="utf-8")

        def run(*words: str, payload: dict | None = None) -> str:
            res = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--adapter", str(adapter), *words],
                                 input=json.dumps(payload or {}), capture_output=True, text=True, encoding="utf-8", check=True)
            return res.stdout

        call = {"tool": "bash", "text": APPLY, "session": "s1", "agent": "main:x", "scoped": True}
        first = json.loads(run("classify", payload=call))
        self.assertNotIn("scopes", json.loads(run("classify", payload={**call, "scoped": False})))
        stored = json.loads(run("grant", payload={"scopes": first["scopes"], "findings": first["findings"], "session": "s1"}))
        self.assertEqual(stored["stored"], ["scope k8s-foreign-write: apply in namespace other"])
        self.assertEqual(json.loads(run("classify", payload=call))["decision"], "allow")
        shown = run("log", "granted")
        self.assertIn("grant  scope k8s-foreign-write: apply in namespace other", shown)
        self.assertIn(f"ran  scope k8s-foreign-write: apply in namespace other  {APPLY}", shown)
        revoked = json.loads(run("grant", payload={"revoke": first["scopes"], "session": "s1"}))
        self.assertEqual(revoked["revoked"], ["k8s-foreign-write: apply in namespace other"])
        self.assertIn("grant-revoked", run("log", "granted"))
        self.assertEqual(json.loads(run("classify", payload=call))["decision"], "ask")


class ProjectScopeTests(ScopeCase):
    def test_a_project_rule_is_eligible_only_when_it_says_so(self) -> None:
        rule = {"id": "deploy", "pattern": r"deploy\.sh", "decision": "ask", "why": "deploys need the owner"}
        self.assertFalse(self.classify("deploy.sh staging", ad=adapter_with(grants={"ttl_minutes": TTL}, rules=[rule])).get("scope_offer"))
        ad = adapter_with(grants={"ttl_minutes": TTL}, rules=[{**rule, "scope_grant": True}])
        self.assertEqual(self.approve("deploy.sh staging", ad=ad), ["deploy: deploy: deploy.sh staging"])
        self.assertEqual(self.classify("deploy.sh staging --verbose", ad=ad)["decision"], "allow")
        self.assertEqual(self.classify("deploy.sh staging --purge-cache", ad=ad)["decision"], "ask")  # a finding outside the scope
        self.assertEqual(self.classify("deploy.sh prod", ad=ad)["decision"], "ask")
        self.assertFalse(self.classify("deploy.sh staging && git push --mirror", ad=ad).get("scope_offer"))

    def test_scope_grant_is_validated(self) -> None:
        rule = {"id": "x", "pattern": "x", "why": "y"}
        for bad, needle in (({"decision": "block", "scope_grant": True}, "not 'block'"), ({"decision": "ask", "scope_grant": "yes"}, "true or false")):
            with self.assertRaises(dc.AdapterError) as caught:
                adapter_with(rules=[{**rule, **bad}])
            self.assertIn(needle, str(caught.exception))

    def test_a_hook_finding_says_for_itself(self) -> None:
        hook = self.root / "hook.py"

        def review(finding: dict) -> dict:
            hook.write_text(f"def review(tool, text, **context):\n    return [{finding!r}] if 'jobctl' in text else []\n", encoding="utf-8")
            os.utime(hook, (os.path.getatime(hook), os.path.getmtime(hook) + len(repr(finding))))
            return self.classify("jobctl stop", ad=adapter_with(grants={"ttl_minutes": TTL}, hook="hook.py"))

        base = {"decision": "ask", "rule": "live-job", "why": "a job is running", "obj": "job nightly"}
        self.assertFalse(review(base).get("scope_offer"))
        self.assertEqual([dc_grants.scope_phrase(i) for i in review({**base, "scope_grant": True})["scopes"]], ["live-job: job nightly"])
        self.assertEqual(review({**base, "decision": "block", "scope_grant": True})["rules"], ["project-hook-error"])


class ExplainDefaultTests(unittest.TestCase):
    def test_the_claude_hook_gives_the_cli_backend_longer(self) -> None:
        for judge, wanted in (({"backend": "claude-cli"}, 15), ({"backend": "api", "model": "m"}, 8), ({"backend": "off"}, 8)):
            ad = adapter_with(owner_dialog={"language": "zh-TW"}, judge=judge)
            self.assertEqual(cc.explain_seconds(ad, 0.0), wanted, judge)
        self.assertEqual(cc.explain_seconds(adapter_with(owner_dialog={"explain": {"timeout_seconds": 4}}), 0.0), 4)
        asked = dc.classify("bash", "terraform destroy", adapter_with(owner_dialog={"language": "zh-TW"}), Path(tempfile.gettempdir()))
        self.assertEqual(asked["dialog"]["explain"]["timeout_seconds"], 8)  # what omp's extension waits


if __name__ == "__main__":
    unittest.main()
