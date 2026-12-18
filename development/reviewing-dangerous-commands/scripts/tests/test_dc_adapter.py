#!/usr/bin/env python3
"""Tests for adapter loading and validation, and the adapter's scratch paths.

Run:  python test_dc_adapter.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dc_testlib import DEMO, EXAMPLE, SCRIPT, TEMPLATE, adapter_with, classify, dc


class AdapterTests(unittest.TestCase):
    def md(self, data: object, prose: str = "# Adapter\n\nSome prose first.\n\n") -> str:
        return f"{prose}```json\n{json.dumps(data, indent=2)}\n```\n\nMore prose after.\n"

    def test_loads_the_first_json_block_among_prose(self) -> None:
        ad = dc.parse_adapter(self.md(DEMO))
        self.assertEqual(ad["kubernetes"]["owned_namespaces"], ["demo-app", "demo-app-*"])
        self.assertEqual(ad["kubernetes"]["protected"][0]["kind"], "deployment")
        self.assertEqual(ad["kubernetes"]["cluster_scoped_kinds"], ["consoleplugin"])
        self.assertEqual(ad["rules"][0]["id"], "no-prod-deploy")

    def test_unset_sections_take_generic_defaults(self) -> None:
        ad = dc.parse_adapter(self.md({"owner": "me"}))
        self.assertEqual(ad["owner"], "me")
        self.assertEqual(ad["kubernetes"]["owned_namespaces"], [])
        self.assertEqual(ad["git"]["protected_branches"], ["main", "master"])

    def test_missing_file_gives_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ad = dc.load_adapter(Path(tmp) / "nope.md")
        self.assertEqual(ad["owner"], "the user")
        self.assertEqual(ad["storage"]["owned_buckets"], [])

    def test_shipped_example_adapter_loads(self) -> None:
        ad = dc.parse_adapter(EXAMPLE.read_text(encoding="utf-8"), str(EXAMPLE))
        self.assertTrue(ad["kubernetes"]["owned_namespaces"])
        self.assertEqual((ad["hook"], ad["grants"]["ttl_minutes"]), ("scripts/hooks/demo_danger_hook.py", 10))
        ad["hook"] = None  # the example names a hook file that only exists in the invented project
        self.assertEqual(classify("oc get pods -A", adapter=ad)["decision"], "allow")

    def test_unfilled_template_is_rejected_naming_the_placeholder(self) -> None:
        with self.assertRaises(dc.AdapterError) as ctx:
            dc.parse_adapter(TEMPLATE.read_text(encoding="utf-8"), "template")
        self.assertIn("placeholder", str(ctx.exception))

    def bad(self, text: str, expect: str) -> None:
        with self.assertRaises(dc.AdapterError) as ctx:
            dc.parse_adapter(text, "adapter.md")
        self.assertIn(expect, str(ctx.exception))

    def test_problems_are_reported_with_a_fix(self) -> None:
        self.bad("# no block here\n", "no ```json block")
        self.bad("```json\n{\n  \"owner\": \n}\n```\n", "adapter.md:4: invalid JSON")
        self.bad(self.md([1]), "must be an object")
        self.bad(self.md({"namespaces": []}), "unknown key(s) namespaces")
        self.bad(self.md({"kubernetes": {"owned": []}}), "kubernetes: unknown key(s) owned")
        self.bad(self.md({"kubernetes": {"owned_namespaces": "demo"}}), "kubernetes.owned_namespaces must be a list")
        self.bad(self.md({"kubernetes": {"protected": [{"kind": "secret"}]}}), "needs string fields kind, name, why")
        self.bad(self.md({"owner": ""}), "owner must be a non-empty string")
        self.bad(self.md({"rules": [{"id": "x", "pattern": "a", "decision": "maybe", "why": "w"}]}), "is not one of allow, judge, ask, block")
        self.bad(self.md({"rules": [{"id": "x", "pattern": "(", "decision": "ask", "why": "w"}]}), "does not compile")
        self.bad(self.md({"rules": [{"id": "x", "pattern": "(?i)abc", "decision": "ask", "why": "w"}]}), "portable")
        self.bad(self.md({"rules": [{"id": "x", "pattern": "a", "decision": "ask", "why": "w"}] * 2}), "duplicate id 'x'")
        self.bad(self.md({"git": {"protected_branches": ["<branch>"]}}), "unfilled placeholder(s) at git.protected_branches[0]")

    def test_unknown_tools_lists_take_plain_command_words(self) -> None:
        ad = dc.parse_adapter(self.md({"unknown_tools": {"allow": ["terraform"], "deny": ["docker compose down"]}}))
        self.assertEqual(ad["unknown_tools"], {"allow": ["terraform"], "deny": ["docker compose down"]})
        self.assertEqual(dc.parse_adapter(self.md({}))["unknown_tools"], {"allow": [], "deny": []})
        self.bad(self.md({"unknown_tools": {"ignore": []}}), "unknown_tools: unknown key(s) ignore")
        self.bad(self.md({"unknown_tools": {"allow": "terraform"}}), "unknown_tools.allow must be a list")
        self.bad(self.md({"unknown_tools": {"deny": ["terraform.*"]}}), "unknown_tools.deny[0]: 'terraform.*' must be plain command words")
        self.bad(self.md({"unknown_tools": {"deny": ["rm -rf $DIR"]}}), "must be plain command words")
        self.bad(self.md({"unknown_tools": {"allow": ["kubectl"]}}), "unknown_tools.allow[0]: kubectl is reviewed by its own rules")
        self.bad(self.md({"unknown_tools": {"deny": ["sudo terraform"]}}), "unknown_tools.deny[0]: sudo is never the reviewed tool")

    def test_every_problem_is_listed_at_once(self) -> None:
        with self.assertRaises(dc.AdapterError) as ctx:
            dc.validate_adapter({"owner": "", "bogus": 1})
        self.assertIn("owner must", str(ctx.exception))
        self.assertIn("bogus", str(ctx.exception))


class ScratchPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(tempfile.mkdtemp(prefix="dr-scratch-")) / "proj"
        cls.root.mkdir()
        cls.ad = adapter_with(filesystem={"protected_paths": ["data/raw"], "scratch_paths": ["tmp", "build/scratch/"]})
        cls.protected_ad = adapter_with(filesystem={"protected_paths": ["data/raw", "tmp/keep"], "scratch_paths": ["tmp", "build/scratch/"]})

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.root.parent, ignore_errors=True)

    def c(self, cmd: str, ad: dict | None = None) -> dict:
        return classify(cmd, adapter=ad or self.ad, root=self.root)

    def test_deletes_in_a_scratch_folder_are_allowed(self) -> None:
        abs_inside = (self.root / "tmp" / "x").as_posix()
        for cmd in ("rm -rf tmp", "rm -rf tmp/", "rm -rf tmp/a/b", "rm -rf ./tmp/x", "rm -rf tmp/*", "rm -rf build/scratch/x", "rm -rf build/scratch",
                    f"rm -rf {abs_inside}", "cd tmp && rm -rf x", "cd tmp/a && rm -rf ../b", "Remove-Item -Recurse -Force tmp/x", "find tmp -delete"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "allow", self.c(cmd))

    def test_without_the_key_the_same_delete_is_judged(self) -> None:
        res = self.c("rm -rf tmp/x", ad=adapter_with())
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-project-delete"]))

    def test_an_escape_from_the_scratch_folder_is_not_scratch(self) -> None:
        for cmd in ("rm -rf tmp/../src", "rm -rf tmp/a/../../src", "cd tmp && rm -rf ../src", "cd tmp && rm -rf ../tmp2",
                    "rm -rf tmpfoo", "rm -rf tmp2/x", "rm -rf build", "rm -rf build/scratch/../x", "rm -rf build/other"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-project-delete"]), res)

    def test_protected_paths_win_over_scratch(self) -> None:
        for cmd in ("rm -rf tmp/keep", "rm -rf tmp/keep/x", "rm -rf tmp/../data/raw/x", "cd tmp && rm -rf keep"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd, ad=self.protected_ad)
                self.assertEqual((res["decision"], res["rules"]), ("ask", ["fs-protected"]), res)
        self.assertEqual(self.c("rm -rf tmp/x", ad=self.protected_ad)["decision"], "allow")  # a protected sibling does not spoil the rest

    def test_variables_and_unknown_folders_stay_judged(self) -> None:
        res = self.c("rm -rf tmp/$X")
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-variable"]), res)
        res = self.c("cd $X && rm -rf tmp")
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["fs-after-cd"]), res)

    def test_the_project_the_git_folder_and_other_places_are_never_scratch(self) -> None:
        self.assertEqual(self.c("rm -rf .")["rules"], ["fs-project"])
        self.assertEqual(self.c("rm -rf tmp/../.git")["rules"], ["fs-git"])
        self.assertEqual(self.c("rm -rf /elsewhere/tmp/x")["rules"], ["fs-outside"])

    def test_a_python_rmtree_in_a_scratch_folder_is_allowed(self) -> None:
        res = classify("import shutil\nshutil.rmtree('tmp/x')", tool="eval", adapter=self.ad, root=self.root)
        self.assertEqual(res["decision"], "allow", res)
        res = classify("import shutil\nshutil.rmtree('src')", tool="eval", adapter=self.ad, root=self.root)
        self.assertEqual(res["decision"], "judge", res)

    def test_the_key_is_validated_and_cleaned(self) -> None:
        ad = dc.validate_adapter({"filesystem": {"scratch_paths": ["tmp/", ".\\work\\scratch", "a//b"]}})
        self.assertEqual(ad["filesystem"]["scratch_paths"], ["tmp", "work/scratch", "a/b"])
        self.assertEqual(dc.validate_adapter({})["filesystem"]["scratch_paths"], [])
        for bad, expect in (("/tmp", "must be relative"), ("C:/tmp", "must be relative"), ("~/tmp", "must be relative"), ("../x", "must not contain `..`"),
                            ("tmp/../x", "must not contain `..`"), (".", "must name a folder below the project root"), ("./", "must name a folder below the project root"),
                            ("tmp/*", "must be a plain folder path"), ("$T/x", "must be a plain folder path")):
            with self.subTest(bad=bad), self.assertRaises(dc.AdapterError) as ctx:
                dc.validate_adapter({"filesystem": {"scratch_paths": [bad]}})
            self.assertIn(f"filesystem.scratch_paths[0] {bad!r} {expect}", str(ctx.exception))
        for bad in ("tmp", [""], [1], [["tmp"]]):
            with self.subTest(bad=bad), self.assertRaises(dc.AdapterError) as ctx:
                dc.validate_adapter({"filesystem": {"scratch_paths": bad}})
            self.assertIn("filesystem.scratch_paths must be a list of non-empty strings", str(ctx.exception))

    def test_check_adapter_reports_the_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adapter = Path(tmp) / "adapter.md"

            def check() -> subprocess.CompletedProcess:
                return subprocess.run([sys.executable, str(SCRIPT), "--root", tmp, "--adapter", str(adapter), "check-adapter"], capture_output=True, text=True, encoding="utf-8")

            adapter.write_text("```json\n" + json.dumps({"filesystem": {"scratch_paths": ["tmp", "build"]}}) + "\n```\n", encoding="utf-8")
            res = check()
            self.assertEqual(res.returncode, 0, res.stdout)
            self.assertIn("2 scratch path(s)", res.stdout)
            adapter.write_text("```json\n" + json.dumps({"filesystem": {"scratch_paths": ["../tmp"]}}) + "\n```\n", encoding="utf-8")
            res = check()
            self.assertEqual(res.returncode, 1)
            self.assertIn("filesystem.scratch_paths[0] '../tmp' must not contain `..`", res.stdout)


if __name__ == "__main__":
    unittest.main()
