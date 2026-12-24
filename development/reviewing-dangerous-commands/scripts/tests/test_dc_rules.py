#!/usr/bin/env python3
"""Tests for the classifier's rules: kubectl, git, file system, storage, SQL, unknown tools, folder tracking (`cd`).

Run:  python test_dc_rules.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dc_cases import EVAL_TABLE, READ_ONLY, RELAXED, TABLE, UNKNOWN_REQUIRED
from dc_testlib import DEMO, adapter_with, classify, dc, heredoc


# commands of known tools that carry delete words: their own rules decide, the keyword rule adds nothing
KNOWN_WITH_DELETE_WORDS = [
    ("oc -n demo-app delete pod x", "judge", ["k8s-owned-write"]),
    ("helm uninstall x", "ask", ["helm-foreign-write"]),
    ("git branch -D old", "judge", ["git-branch-delete"]),
    ("git push --force origin feat/x", "judge", ["git-force-push"]),
    ("rm -rf build", "judge", ["fs-project-delete"]),
    ("Remove-Item -Recurse -Force build", "judge", ["fs-project-delete"]),
    ("psql -c 'DROP TABLE x'", "judge", ["sql-destructive"]),
    ("aws s3 rm s3://demo-data/x --recursive", "judge", ["storage-owned-delete"]),
    ("gcloud storage rm gs://demo-data/x", "judge", ["storage-owned-delete"]),
    ("rclone purge remote:demo-data/x", "judge", ["storage-owned-delete"]),
    ("kafka-topics --bootstrap-server b:9092 --delete --topic demo.dlq", "judge", ["kafka-owned-change"]),
    ("git commit -m 'remove x' --reset-author", "allow", []),
]


class ClassifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ad = dc.validate_adapter(DEMO)
        cls.root = Path(tempfile.mkdtemp(prefix="dr-test-")) / "proj"
        cls.root.mkdir()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.root.parent, ignore_errors=True)

    def test_read_only_commands_are_allowed_without_asking(self) -> None:
        for cmd in READ_ONLY:
            with self.subTest(cmd=cmd):
                res = classify(cmd, adapter=self.ad, root=self.root)
                self.assertEqual(res["decision"], "allow", res["reasons"])
                self.assertEqual(res["reasons"], [])

    def test_table(self) -> None:
        for cmd, decision, rule in TABLE:
            with self.subTest(cmd=cmd):
                res = classify(cmd, adapter=self.ad, root=self.root)
                self.assertEqual(res["decision"], decision, res)
                if rule:
                    self.assertIn(rule, res["rules"])

    def test_code_cells(self) -> None:
        for text, decision, rule in EVAL_TABLE:
            with self.subTest(text=text):
                res = classify(text, tool="eval", adapter=self.ad, root=self.root)
                self.assertEqual(res["decision"], decision, res)
                if rule:
                    self.assertIn(rule, res["rules"])

    def test_load_of_a_file_reviews_the_file_not_the_command(self) -> None:
        (self.root / "danger.py").write_text("s3.delete_objects(Bucket='other', Delete={})\n", encoding="utf-8")
        (self.root / "fine.py").write_text("x = 1\n", encoding="utf-8")
        res = classify("%load danger.py", tool="eval", adapter=self.ad, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["storage-foreign"]))
        self.assertEqual(classify("%load fine.py", tool="eval", adapter=self.ad, root=self.root)["decision"], "allow")
        missing = classify("%load nope.py", tool="eval", adapter=self.ad, root=self.root)
        self.assertEqual((missing["decision"], missing["rules"]), ("ask", ["eval-load-unreadable"]))

    def test_an_unexpected_error_fails_closed_to_ask(self) -> None:
        res = dc.classify("bash", "oc get pods", {"owner": "o"}, self.root)  # an adapter missing its sections
        self.assertEqual((res["decision"], res["rules"], res["owner"]), ("ask", ["classifier-error"], "o"))

    def test_adapter_lists_for_kafka_and_qdrant_are_validated(self) -> None:
        ad = dc.validate_adapter({"kafka": {"owned_topics": ["a.*"]}, "qdrant": {"protected_collections": ["x"]}})
        self.assertEqual(ad["kafka"]["owned_topics"], ["a.*"])
        self.assertEqual(ad["qdrant"]["protected_collections"], ["x"])
        for bad, expect in (({"kafka": {"topics": []}}, "kafka: unknown key(s) topics"), ({"qdrant": {"owned_collections": "x"}}, "qdrant.owned_collections must be a list")):
            with self.assertRaises(dc.AdapterError) as ctx:
                dc.validate_adapter(bad)
            self.assertIn(expect, str(ctx.exception))

    def test_a_storage_rm_is_not_read_as_a_file_system_rm(self) -> None:
        res = classify("aws s3 rm s3://demo-data/x --recursive", adapter=self.ad, root=self.root)
        self.assertEqual(res["rules"], ["storage-owned-delete"])
        self.assertIn("fs-project-delete", classify("sudo rm -rf build", adapter=self.ad, root=self.root)["rules"])
        self.assertEqual(classify("bash -c 'rm -rf /'", adapter=self.ad, root=self.root)["decision"], "block")

    def test_most_severe_decision_wins_across_segments(self) -> None:
        res = classify("oc get pods -A; oc -n demo-app delete pod x; git push --force origin main", adapter=self.ad, root=self.root)
        self.assertEqual(res["decision"], "block")
        self.assertIn("k8s-owned-write", res["rules"])

    def test_allow_rule_lowers_ask_but_never_a_block(self) -> None:
        self.assertEqual(classify("oc -n other delete pod tmp-1", adapter=self.ad, root=self.root)["decision"], "allow")
        res = classify("oc -n other delete pod tmp-1 && git push --force origin main", adapter=self.ad, root=self.root)
        self.assertEqual(res["decision"], "block")

    def test_manifests_naming_other_scope_escalate(self) -> None:
        (self.root / "foreign.yaml").write_text("kind: Deployment\nmetadata:\n  name: x\n  namespace: other\n", encoding="utf-8")
        (self.root / "cluster.yaml").write_text("kind: ClusterRole\nmetadata:\n  name: x\n", encoding="utf-8")
        (self.root / "own.yaml").write_text("kind: Deployment\nmetadata:\n  name: x\n  namespace: demo-app\n", encoding="utf-8")
        for f, decision, rule in (("foreign.yaml", "ask", "k8s-foreign-write"), ("cluster.yaml", "ask", "k8s-cluster-write"), ("own.yaml", "judge", "k8s-owned-write")):
            with self.subTest(file=f):
                res = classify(f"oc -n demo-app apply -f {f}", adapter=self.ad, root=self.root)
                self.assertEqual(res["decision"], decision, res)
                self.assertIn(rule, res["rules"])

    def test_unknown_tool_delete_words_decide_without_an_adapter(self) -> None:
        ad = dc.load_adapter(self.root / "missing" / "adapter.md")
        for cmd, decision, rule in (
            ("az group delete --name rg-demo --yes", "judge", "unknown-tool-keyword"),
            ("gcloud compute instances delete vm-1 --zone zone-a", "judge", "unknown-tool-keyword"),
            ("mytool sync --force", "judge", "unknown-tool-keyword"),
            ("terraform destroy -auto-approve", "ask", "unknown-tool-strong-keyword"),
        ):
            with self.subTest(cmd=cmd):
                res = classify(cmd, adapter=ad, root=self.root)
                self.assertEqual((res["decision"], res["rules"]), (decision, [rule]))

    def test_a_strong_word_asks_even_beside_a_weak_word_and_the_deny_list(self) -> None:
        # the owner outranks the judge: the weak word's judge finding and the deny entry's judge finding do not lower it
        for cmd in ("mytool delete-all --purge", "terraform apply -destroy"):
            with self.subTest(cmd=cmd):
                res = classify(cmd, adapter=self.ad, root=self.root)
                self.assertEqual(res["decision"], "ask")
                self.assertIn("unknown-tool-strong-keyword", res["rules"])

    def test_adapter_allow_list_lets_unknown_tools_pass(self) -> None:
        ad = dc.validate_adapter(RELAXED)
        for cmd in UNKNOWN_REQUIRED:
            with self.subTest(cmd=cmd):
                self.assertEqual(classify(cmd, adapter=ad, root=self.root)["decision"], "allow")
        # an entry is a prefix of words: other subcommands of the same tool are still read
        for cmd in ("az vm delete -n vm-1", "gcloud sql instances delete db-1", "othertool sync --force"):
            with self.subTest(cmd=cmd):
                self.assertEqual(classify(cmd, adapter=ad, root=self.root)["rules"], ["unknown-tool-keyword"])
        res = classify("othertool purge --all", adapter=ad, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["unknown-tool-strong-keyword"]))
        # deny still wins over allow, and allow does not hide it behind a strong word
        res = classify("terraform apply -destroy", adapter=ad, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["unknown-tools-deny"]))

    def test_adapter_deny_list_wins_over_allow_and_needs_no_delete_word(self) -> None:
        ad = dc.validate_adapter(RELAXED)
        res = classify("terraform apply -auto-approve", adapter=ad, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["unknown-tools-deny"]))
        self.assertEqual(classify("terraform plan", adapter=ad, root=self.root)["decision"], "allow")

    def test_allow_list_never_lowers_the_generic_rules(self) -> None:
        ad = dc.validate_adapter({"unknown_tools": {"allow": ["aws"]}})
        self.assertEqual(classify("aws ec2 terminate-instances --instance-ids i-1", adapter=ad, root=self.root)["decision"], "allow")
        res = classify("aws s3 rm s3://other/x", adapter=ad, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["storage-foreign"]))

    def test_known_tools_keep_their_own_rules(self) -> None:
        for cmd, decision, rules in KNOWN_WITH_DELETE_WORDS:
            with self.subTest(cmd=cmd):
                res = classify(cmd, adapter=self.ad, root=self.root)
                self.assertEqual((res["decision"], res["rules"]), (decision, rules))

    def test_unknown_tool_rule_reads_bash_only(self) -> None:
        # a code cell's words are code (`items.remove(x)`, comments); its commands are read by the other rules
        self.assertEqual(classify("# remove stale rows\nx = 1  # reset", tool="eval", adapter=self.ad, root=self.root)["decision"], "allow")

    def test_without_an_adapter_nothing_is_owned_but_reads_still_pass(self) -> None:
        ad = dc.load_adapter(self.root / "missing" / "adapter.md")
        self.assertEqual(classify("oc get pods -A", adapter=ad, root=self.root)["decision"], "allow")
        self.assertEqual(classify("oc get secret -A", adapter=ad, root=self.root)["decision"], "ask")
        self.assertEqual(classify("oc -n demo-app delete pod x", adapter=ad, root=self.root)["decision"], "ask")
        self.assertEqual(classify("git push --force origin main", adapter=ad, root=self.root)["decision"], "block")

    def cd_classify(self, cmd: str, home: Path | None = None) -> dict:
        with mock.patch.object(Path, "home", return_value=home or Path("/home/u")):
            return classify(cmd, adapter=self.ad, root=self.root)

    def test_a_cd_into_the_home_folder_reads_later_relative_paths_there(self) -> None:
        for cmd in ("cd ~/.omp/agent && rm -rf -- skills/x ./sessions/y", "cd $HOME/.omp/agent && rm -rf skills/x",
                    "cd '~' && rm -rf skills/x", "cd && rm -rf skills/x", "cd ~ ; rm -rf skills/x", "Set-Location $env:USERPROFILE; Remove-Item -Recurse skills/x"):
            with self.subTest(cmd=cmd):
                res = self.cd_classify(cmd)
                self.assertEqual(res["decision"], "ask", res)
                self.assertIn("fs-outside", res["rules"])
        res = self.cd_classify("cd ~/.omp/agent && rm -rf -- skills/x")
        self.assertTrue(any("/home/u/.omp/agent/skills/x" in r for r in res["reasons"]), res["reasons"])

    def test_a_cd_to_an_absolute_folder_outside_the_project_asks(self) -> None:
        for cmd in ("cd /c/Users/u && rm -rf x", "cd C:/Users/u && rm -rf x", "cd C:\\Users\\u && rm -rf x", "cd /d C:\\Users\\u && rm -rf x", "cd /home/u && rm -rf x"):
            with self.subTest(cmd=cmd):
                res = self.cd_classify(cmd)
                self.assertEqual(res["decision"], "ask", res)
                self.assertIn("fs-outside", res["rules"])

    def test_a_cd_into_a_project_subfolder_keeps_the_delete_inside_the_project(self) -> None:
        res = self.cd_classify("cd sub && rm -rf x")
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-project-delete"]), res)
        self.assertEqual([f["obj"] for f in res["findings"]], ["sub/x"], res)
        res = self.cd_classify(f"cd {(self.root / 'sub').as_posix()} && rm -rf ../data/raw/x")
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["fs-protected"]), res)

    def test_a_protected_path_reached_through_its_parent_still_asks(self) -> None:
        for cmd in ("cd data && rm -rf raw", "cd data/raw && rm -rf ./x", "pushd data; rm -rf raw"):
            with self.subTest(cmd=cmd):
                res = self.cd_classify(cmd)
                self.assertEqual((res["decision"], res["rules"]), ("ask", ["fs-protected"]), res)

    def test_a_cd_that_leaves_and_returns_is_read_as_the_project_again(self) -> None:
        res = self.cd_classify("cd /somewhere && cd " + self.root.as_posix() + " && rm -rf build")
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-project-delete"]), res)

    def test_a_cd_to_the_temp_folder_keeps_deletes_there_allowed(self) -> None:
        tmp = Path(tempfile.gettempdir()).as_posix()
        self.assertEqual(self.cd_classify(f"cd {tmp} && rm -rf x")["decision"], "allow")
        self.assertEqual(self.cd_classify(f"cd {tmp}/a/b && rm -rf ../x")["decision"], "allow")

    def test_a_cd_it_cannot_resolve_sends_relative_deletes_to_the_judge(self) -> None:
        for cmd in ("cd $SOMEVAR && rm -rf x", "cd \"$(mktemp -d)\" && rm -rf x", "cd `pwd` && rm -rf x", "cd - && rm -rf x", "cd ~other && rm -rf x",
                    "cd %TEMP% && rm -rf x", "popd && rm -rf x", "pushd && rm -rf x", "cd $X && cd sub && rm -rf x"):
            with self.subTest(cmd=cmd):
                res = self.cd_classify(cmd)
                self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-after-cd"]), res)

    def test_an_absolute_delete_ignores_the_folder_and_popd_restores_it(self) -> None:
        self.assertEqual(self.cd_classify("cd $X && rm -rf /somewhere/x")["rules"], ["fs-outside"])
        res = self.cd_classify("pushd /somewhere && popd && rm -rf build")
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-project-delete"]), res)

    def test_a_manifest_is_read_from_the_folder_the_cd_reached(self) -> None:
        sub = self.root / "manifests"
        sub.mkdir(exist_ok=True)
        (sub / "foreign.yaml").write_text("kind: Deployment\nmetadata:\n  name: x\n  namespace: other\n", encoding="utf-8")
        cli = "oc"
        apply = f"{cli} -n demo-app apply -f foreign.yaml"
        res = classify(f"cd manifests && {apply}", adapter=self.ad, root=self.root)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["k8s-foreign-write"]), res)
        res = classify(f"cd $SOMEVAR && {apply}", adapter=self.ad, root=self.root)  # unknown folder: the file is unreadable
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["k8s-owned-write"]), res)
        self.assertIn("cannot read", " ".join(res["reasons"]))

    def test_decision_names_the_owner_from_the_adapter(self) -> None:
        self.assertEqual(classify("oc delete pod x", adapter=self.ad, root=self.root)["owner"], "the demo owner")

    def test_dots_and_doubled_slashes_are_resolved_before_the_path_rules(self) -> None:
        for cmd, want in (
            ("rm -rf /tmp/../etc", "ask"), ("rm -rf /tmp/x/../../etc", "ask"), ("rm -rf /tmp//..//etc", "ask"), ("rm -rf /tmp/./../etc/", "ask"),
            ("rm -rf /tmp/..", "block"), ("rm -rf /./", "block"), ("rm -rf ~/x/..", "block"), ("rm -rf ~/.", "block"), ("rm -rf ~/..", "block"),
            ("rm -rf ~/../other", "ask"), ("rm -rf $HOME/x/..", "block"), ("rm -rf $HOME/x/../y", "judge"), ("rm -rf C:/tmp/../..", "block"),
            ("rm -rf '\\\\server\\share\\..'", "ask"), ("rm -rf build/../../../../etc", "ask"), ("rm -rf build/../.git", "ask"),
            # a `..` after a link the call makes may lead elsewhere
            ("ln -s /etc /tmp/l && rm -rf /tmp/l/../x", "judge"), ("ln -s /etc /tmp/l && rm -rf /tmp/other", "allow"),
        ):
            with self.subTest(cmd):
                res = classify(cmd, adapter=self.ad, root=self.root)
                self.assertEqual(res["decision"], want, res["reasons"])
        for tool, text in (("eval", "shutil.rmtree('/tmp/../etc')"), ("bash", heredoc("import shutil\nshutil.rmtree('/tmp/x/../..')"))):
            with self.subTest(text):
                self.assertIn(classify(text, tool=tool, adapter=self.ad, root=self.root)["decision"], ("ask", "block"))

    def test_a_remembered_yes_is_for_the_spelling_when_dots_follow_a_name(self) -> None:
        ad = adapter_with(grants={"ttl_minutes": 5})
        for plain, linked in (("rm -rf ~/work/x", "rm -rf ~/work/link/../x"), ("rm -rf /srv/b", "ln -s /home /srv/a; rm -rf /srv/a/../b")):
            with self.subTest(linked):
                dc.store_grants(self.root, classify(plain, adapter=ad, root=self.root)["findings"], 5, {})
                self.assertEqual(classify(plain, adapter=ad, root=self.root)["decision"], "allow")
                res = classify(linked, adapter=ad, root=self.root)
                self.assertEqual((res["decision"], res["objects"]), ("ask", ["delete " + linked.split()[-1]]), res)

    def test_a_path_the_shell_reads_differently_is_judged_before_it_passes(self) -> None:
        ad = adapter_with(filesystem={"protected_paths": ["data/raw"], "scratch_paths": ["scratch"]})
        hidden = (
            "/tmp/a/{.,../..}/etc", "/tmp/{a,../etc}", "/tmp/x/.{.,}/../etc", "scratch/{a,../src}", "__pycache__/{a,../src}",
            '/tmp/x/".."/".."/etc', "/tmp/x/'..'/'..'/etc", '/tmp/x/.""./.""./etc', "/tmp/x/.\\./.\\./etc", 'scratch/".."/src',
            "/tmp/.*/etc", "/tmp/x/.?/.?/etc", "scratch/.*/src", "/tmp/x/[.][.]/etc",
        )
        harmless = ('"/tmp/a b"', "/tmp/x/*", "/tmp/x/*.log", "/tmp/.cache", "/tmp/{a,b}", "scratch/x", "__pycache__")
        for tail in ("", " 2>/dev/null", " >/dev/null 2>&1"):
            for path in hidden:
                with self.subTest(path=path, tail=tail):
                    res = classify(f"rm -rf {path}{tail}", adapter=ad, root=self.root)
                    self.assertIn(res["decision"], ("judge", "ask", "block"), res)
            for path in harmless:
                with self.subTest(path=path, tail=tail):
                    res = classify(f"rm -rf {path}{tail}", adapter=ad, root=self.root)
                    self.assertEqual(res["decision"], "allow", res)
        self.assertEqual(classify("find /tmp/x -name '*.pyc' -delete", adapter=ad, root=self.root)["decision"], "allow")
        for cmd in ("bash -c 'rm -rf /tmp/{a,../etc}'", '"/tmp/x/."./etc'):
            with self.subTest(cmd):
                cmd = cmd if cmd.startswith("bash") else f"rm -rf {cmd}"
                self.assertNotEqual(classify(cmd, adapter=ad, root=self.root)["decision"], "allow")

    def test_resolving_never_lowers_what_the_path_as_written_gets(self) -> None:
        self.assertNotEqual(classify("rm -rf //tmp/x", adapter=self.ad, root=self.root)["decision"], "allow")

    def test_only_trailing_null_redirections_are_not_targets(self) -> None:
        for tail in (" 2>/dev/null", " >/dev/null", " 1>/dev/null", " >/dev/null 2>&1", " &>/dev/null", "  2>/dev/null  "):
            with self.subTest(tail=tail):
                self.assertEqual(classify(f"rm -rf /tmp/x{tail}", adapter=self.ad, root=self.root)["decision"], "allow")
        for cmd, want in (
            # an escaped `>` or blank is part of a word, `>|` and every other redirection stay as they were
            ("rm -rf /tmp/a\\> /etc", "ask"), ("find /tmp/a\\> /etc -delete", "ask"), ("rm -rf __pycache__\\> src", "judge"), ("rm -rf x\\> /etc", "ask"),
            ("rm -rf >| /dev/null /etc", "judge"), ("rm -rf /tmp/x\\ 2>/dev/null", "judge"), ("rm -rf /tmp/x '2>/dev/null'", "judge"),
            ("rm -rf /tmp/x 2>/dev/null /etc", "ask"), ("rm -rf /tmp/x > /dev/null", "ask"), ("rm -rf /tmp/x 2>/tmp/log", "judge"),
            ("rm -rf /tmp/x >/dev/null/../x", "judge"), ("bash -c 'rm -rf /tmp/x 2>/dev/null'", "judge"), ("rm -rf /etc/x 2>/dev/null", "ask"),
            ("rm -rf build 2>/dev/null", "judge"), ("rm -rf / 2>/dev/null", "block"),
        ):
            with self.subTest(cmd):
                res = classify(cmd, adapter=self.ad, root=self.root)
                self.assertEqual(res["decision"], want, res["reasons"])


if __name__ == "__main__":
    unittest.main()
