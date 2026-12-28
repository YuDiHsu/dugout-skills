"""Acceptance tests of `install.py --agent codex`, a harness that shares omp's skills folder (standard library
unittest; run: python scripts/test_install_codex.py).

Every test starts the real installer, with the shipped registry, on a small repository of skills in temporary folders.
"""
from __future__ import annotations

import json
import unittest

from test_harness_registry import HERE, TARGETS, Tools, write  # the script's own folder is on the path


class Codex(Tools):
    def setUp(self) -> None:
        super().setUp()
        self.save_registry()
        self.omp_skills = self.proj / ".agents" / "skills"

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def verify(self):
        return self.install("verify", "--project", str(self.proj))

    def check_targets(self):
        return self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home))

    def targets(self, name: str = "alpha") -> set:
        return set(self.lock()["skills"][name].get("targets", {}))

    def change_alpha(self) -> None:
        write(self.repo / "cat" / "alpha" / "scripts" / "tool.py", "NAME = 'alpha v2'\n")

    def test_codex_alone_installs_into_the_agents_folder_and_passes_both_checks(self) -> None:
        self.ok(self.pin("--agent", "codex"))
        self.assertEqual(self.listing(self.omp_skills), ["alpha", "beta"])
        self.assertEqual(self.targets(), {"codex"})
        self.assertEqual(list(self.lock()["harnesses"]), ["codex"])
        self.ok(self.verify())
        self.ok(self.check_targets())
        self.ok(self.install("uninstall", "--project", str(self.proj)))
        self.assertEqual(self.listing(self.omp_skills), [])

    def test_omp_and_codex_get_one_copy_recorded_twice_and_removing_one_keeps_the_files(self) -> None:
        r = self.ok(self.pin("--agent", "omp,codex"))
        self.assertEqual(r.stdout.count("[install]"), 2)  # one per skill, not one per harness
        self.assertEqual(r.stdout.count("[shared]"), 2)
        self.assertEqual(self.targets(), {"omp", "codex"})
        for gone, kept in (("codex", "omp"), ("omp", "codex")):
            self.ok(self.pin("--agent", "omp,codex"))
            self.ok(self.install("uninstall", "--project", str(self.proj), "--agent", gone))
            self.assertEqual(self.listing(self.omp_skills), ["alpha", "beta"], gone)
            self.assertEqual(list(self.lock()["harnesses"]), [kept])
            self.ok(self.verify())
        self.ok(self.pin("--agent", "omp,codex"))
        self.ok(self.install("uninstall", "--project", str(self.proj)))
        self.assertEqual(self.listing(self.omp_skills), [])

    def test_re_pinning_either_harness_refreshes_the_shared_copy_and_both_records(self) -> None:
        self.ok(self.pin("--agent", "omp,codex"))
        self.change_alpha()
        r = self.pin("--agent", "codex")
        self.assertEqual(r.returncode, 1, r.stdout)  # a differing copy still needs --force
        self.ok(self.pin("--agent", "codex", "--force"))
        entry = self.lock()["skills"]["alpha"]
        self.assertEqual({t["sha256"] for t in entry["targets"].values()}, {entry["sha256"]})
        self.assertEqual(self.targets(), {"omp", "codex"})
        self.ok(self.verify())
        self.ok(self.check_targets())
        write(self.omp_skills / "alpha" / "scripts" / "tool.py", "NAME = 'edited'\n")
        verify = self.verify()
        self.assertEqual(verify.returncode, 1)
        self.assertEqual(verify.stderr.count("differs from the lock"), 1)
        checked = self.check_targets()
        self.assertEqual(checked.returncode, 1)
        self.assertEqual(checked.stdout.count("content differs"), 1)

    def test_an_omp_only_pin_stays_omp_only_until_codex_is_asked_for(self) -> None:
        self.ok(self.pin())
        lock = self.lock()  # the form v0.9.0 writes: omp facts only, no `targets`
        self.assertNotIn("targets", lock["skills"]["alpha"])
        self.ok(self.verify())
        self.change_alpha()
        self.ok(self.pin("--force"))
        self.assertEqual(self.targets(), set())
        self.assertEqual(self.lock()["harnesses"], lock["harnesses"])
        r = self.ok(self.pin("--agent", "codex"))
        self.assertIn("[unchanged]", r.stdout)
        self.assertEqual(self.targets(), {"omp", "codex"})

    def test_codex_with_claude_and_all(self) -> None:
        self.ok(self.pin("--agent", "claude,codex"))
        self.assertEqual(self.targets(), {"claude", "codex"})
        self.ok(self.pin("--agent", "all"))
        self.assertEqual(self.targets(), {"omp", "claude", "codex"})
        self.assertEqual(self.listing(self.proj / ".claude" / "skills"), ["alpha", "beta"])
        self.ok(self.verify())
        self.ok(self.install("uninstall", "--project", str(self.proj), "--agent", "codex"))
        self.assertEqual(self.targets(), {"omp", "claude"})
        self.assertEqual(self.listing(self.omp_skills), ["alpha", "beta"])

    def test_dry_runs_write_and_remove_nothing(self) -> None:
        r = self.ok(self.pin("--agent", "all", "--dry-run"))
        self.assertIn("(codex reads this same copy)", r.stdout)
        self.assertEqual(self.listing(self.proj), [])
        self.ok(self.pin("--agent", "all"))
        before = self.lock()
        r = self.ok(self.install("uninstall", "--project", str(self.proj), "--agent", "codex", "--dry-run"))
        self.assertIn("[dry-run release]", r.stdout)
        self.assertNotIn("[dry-run remove]", r.stdout)
        self.assertEqual(self.lock(), before)

    def test_user_level_codex_follows_the_target_option(self) -> None:
        target, claude = self.home / "agents-skills", self.home / "claude-skills"
        folders = ("--target", str(target), "--claude-target", str(claude))
        self.ok(self.install("user", "--agent", "all", "--allow-uncommitted", *folders))
        self.assertEqual(self.listing(target), ["alpha", "beta"])
        self.ok(self.install("verify", *folders))
        self.ok(self.install("uninstall", "--agent", "codex", *folders))
        self.assertEqual(self.listing(target), ["alpha", "beta"])

    def test_a_shared_folder_must_be_declared_and_match_exactly(self) -> None:
        for change, expect in (({"shared_with": "claude"}, "shared_with"), ({"project": ".codex/skills"}, "shared_with"), ({"shared_with": None}, "shared_with")):
            with self.subTest(change):
                self.registry = json.loads((HERE / "harnesses.json").read_text(encoding="utf-8"))
                self.registry["harnesses"]["codex"]["skills"].update(change)
                self.save_registry()
                r = self.pin("--dry-run")
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn(expect, r.stderr)


if __name__ == "__main__":
    unittest.main()
