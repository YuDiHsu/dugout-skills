#!/usr/bin/env python3
"""Tests for check_skills_lock.py (Python 3.9+, standard library only).

Run:  python test_check_skills_lock.py [-v]
Every test builds a project with pinned skills in a temporary folder. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_skills_lock as csl  # noqa: E402

SCRIPT = HERE / "check_skills_lock.py"


def make_link(link: Path, target: Path) -> None:
    """A directory junction (`mklink /J` through cmd) on Windows, a symbolic link elsewhere; skip where neither works."""
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        res = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise unittest.SkipTest(f"mklink /J is not available here: {res.stdout.strip()} {res.stderr.strip()}")
        return
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        raise unittest.SkipTest(f"symbolic links cannot be created here: {exc}")


class SkillsLockTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.skills = self.root / ".agents" / "skills"
        self.lock = self.root / ".agents" / "skills.lock.json"

    def skill(self, name: str, text: str = "# skill\n") -> Path:
        folder = self.skills / name
        (folder / "scripts").mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_bytes(text.encode("utf-8"))
        (folder / "scripts" / "tool.py").write_bytes("print(1)\n".encode("utf-8"))
        return folder

    def write_lock(self, **hashes) -> None:
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(json.dumps({"skills": {n: {"sha256": h} for n, h in hashes.items()}}), encoding="utf-8")

    def pinned(self, *names: str) -> None:
        self.write_lock(**{n: csl.tree_hash(self.skills / n) for n in names})

    def run_check(self, *extra: str):
        return subprocess.run([sys.executable, str(SCRIPT), "--project", str(self.root), *extra], capture_output=True, text=True, encoding="utf-8")

    def test_help(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--allow-unlocked", r.stdout)

    def test_matching_lock_passes(self) -> None:
        self.skill("alpha")
        self.skill("beta")
        self.pinned("alpha", "beta")
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("2 skill(s)", r.stdout)

    def test_hand_edit_fails(self) -> None:
        folder = self.skill("alpha")
        self.pinned("alpha")
        (folder / "scripts" / "tool.py").write_text("print(2)\n", encoding="utf-8")
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL alpha: content differs from the lock", r.stdout)

    def test_added_file_fails(self) -> None:
        folder = self.skill("alpha")
        self.pinned("alpha")
        (folder / "extra.md").write_text("x\n", encoding="utf-8")
        self.assertEqual(self.run_check().returncode, 1)

    def test_crlf_and_cache_files_do_not_change_hash(self) -> None:
        folder = self.skill("alpha")
        self.pinned("alpha")
        (folder / "SKILL.md").write_bytes(b"# skill\r\n")
        (folder / "__pycache__").mkdir()
        (folder / "__pycache__" / "x.pyc").write_bytes(b"\0\1")
        (folder / "scripts" / "tool.pyc").write_bytes(b"\0")
        (folder / ".DS_Store").write_bytes(b"junk")
        self.assertEqual(self.run_check().returncode, 0)

    def test_locked_but_missing_fails(self) -> None:
        self.skill("alpha")
        self.write_lock(alpha=csl.tree_hash(self.skills / "alpha"), ghost="0" * 64)
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("ghost: locked but missing", r.stdout)

    def test_unlocked_skill_fails_unless_allowed(self) -> None:
        self.skill("alpha")
        self.skill("beta")
        self.pinned("alpha")
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("beta: present but not in the lock", r.stdout)
        self.assertEqual(self.run_check("--allow-unlocked").returncode, 0)

    def test_folder_without_skill_md_is_not_a_skill(self) -> None:
        self.skill("alpha")
        (self.skills / "notes").mkdir()
        self.pinned("alpha")
        self.assertEqual(self.run_check().returncode, 0)

    def test_missing_lock_exits_2(self) -> None:
        r = self.run_check()
        self.assertEqual(r.returncode, 2)
        self.assertIn("not found", r.stderr)

    def test_unreadable_lock_exits_2(self) -> None:
        self.lock.parent.mkdir(parents=True)
        self.lock.write_text("{not json", encoding="utf-8")
        r = self.run_check()
        self.assertEqual(r.returncode, 2)
        self.assertIn("cannot read", r.stderr)

    def claude_copy(self, name: str, text: str = "# skill\n") -> Path:
        folder = self.root / ".claude" / "skills" / name
        (folder / "scripts").mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_bytes(text.encode("utf-8"))
        (folder / "scripts" / "tool.py").write_bytes("print(1)\n".encode("utf-8"))
        return folder

    def write_targets(self, name: str, agents: dict) -> None:
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        entry = {"sha256": "unused", "targets": agents}
        self.lock.write_text(json.dumps({"skills": {name: entry}}), encoding="utf-8")

    def test_every_recorded_copy_is_checked(self) -> None:
        omp, claude = self.skill("alpha"), self.claude_copy("alpha")
        digest = csl.tree_hash(omp)
        self.write_targets("alpha", {"omp": {"dest": ".agents/skills", "sha256": digest}, "claude": {"dest": ".claude/skills", "sha256": digest}})
        self.assertEqual(self.run_check().returncode, 0)
        (claude / "scripts" / "tool.py").write_text("print(2)\n", encoding="utf-8")
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("alpha: content differs from the lock in .claude/skills", r.stdout)

    def test_a_claude_only_pin_needs_no_agents_folder(self) -> None:
        claude = self.claude_copy("alpha")
        self.write_targets("alpha", {"claude": {"dest": ".claude/skills", "sha256": csl.tree_hash(claude)}})
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(self.skills.exists())

    def test_a_missing_claude_copy_and_an_unsafe_destination_fail(self) -> None:
        self.write_targets("alpha", {"claude": {"dest": ".claude/skills", "sha256": "0" * 64}})
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("alpha: locked but missing", r.stdout)
        for bad in ("../outside", "/abs", "C:/abs", "~/x", ""):
            self.write_targets("alpha", {"claude": {"dest": bad, "sha256": "0" * 64}})
            r = self.run_check()
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("unsafe destination", r.stdout, bad)

    def test_an_unsafe_destination_is_a_failure_whichever_way_it_is_written(self) -> None:
        outside = self.root.parent / (self.root.name + "-outside")
        (outside / "sk" / "alpha").mkdir(parents=True)
        (outside / "sk" / "alpha" / "SKILL.md").write_bytes(b"# outside\n")
        self.addCleanup(shutil.rmtree, str(outside), True)
        for bad in ("\\Users\\x\\outside\\sk", "\\\\127.0.0.1\\C$\\x\\sk", "//127.0.0.1/C$/x/sk", "/abs/sk", "..\\sk", "~\\sk", "C:\\abs\\sk", ".claude\\..\\..\\sk"):
            self.write_targets("alpha", {"claude": {"dest": bad, "sha256": "0" * 64}})
            r = self.run_check()
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("unsafe destination", r.stdout, bad)

    def test_a_destination_that_resolves_outside_through_a_link_is_a_failure(self) -> None:
        outside = self.root.parent / (self.root.name + "-linked")
        self.addCleanup(shutil.rmtree, str(outside), True)
        (outside / "skills" / "alpha").mkdir(parents=True)
        (outside / "skills" / "alpha" / "SKILL.md").write_bytes(b"# outside\n")
        make_link(self.root / ".claude", outside)
        self.write_targets("alpha", {"claude": {"dest": ".claude/skills", "sha256": csl.tree_hash(outside / "skills" / "alpha")}})
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("unsafe destination", r.stdout)

    def test_a_linked_agents_skills_folder_of_an_older_pin_still_passes(self) -> None:
        shared = self.root.parent / (self.root.name + "-shared")
        self.addCleanup(shutil.rmtree, str(shared), True)
        make_link(self.skills, shared)
        (shared / "alpha").mkdir()
        (shared / "alpha" / "SKILL.md").write_bytes(b"# skill\n")
        self.write_lock(alpha=csl.tree_hash(shared / "alpha"))
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_the_projects_own_claude_skill_is_not_silently_unguarded(self) -> None:
        claude = self.claude_copy("alpha")
        self.claude_copy("ours")
        self.write_targets("alpha", {"claude": {"dest": ".claude/skills", "sha256": csl.tree_hash(claude)}})
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn(".claude/skills/ours: present but not in the lock", r.stdout)
        self.assertIn("--allow-unlocked .claude/skills", r.stdout)
        self.assertEqual(self.run_check("--allow-unlocked", ".claude/skills").returncode, 0)
        self.assertEqual(self.run_check("--allow-unlocked", ".claude\\skills").returncode, 0)
        self.assertEqual(self.run_check("--allow-unlocked", ".agents/skills").returncode, 1)  # another folder: still checked
        self.assertEqual(self.run_check("--allow-unlocked").returncode, 0)  # no folder named: all of them

    def test_list_pinned_names_exactly_the_pinned_folders_for_the_scanner_excludes(self) -> None:
        omp, claude = self.skill("alpha"), self.claude_copy("alpha")
        self.skill("beta")
        digest = csl.tree_hash(omp)
        self.write_lock(beta=csl.tree_hash(self.skills / "beta"))
        lock = json.loads(self.lock.read_text(encoding="utf-8"))
        lock["skills"]["alpha"] = {"sha256": digest, "targets": {"omp": {"dest": ".agents/skills", "sha256": digest}, "claude": {"dest": ".claude/skills", "sha256": csl.tree_hash(claude)}}}
        self.lock.write_text(json.dumps(lock), encoding="utf-8")
        self.claude_copy("ours")
        r = self.run_check("--list-pinned")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout.split(), [".agents/skills/alpha", ".agents/skills/beta", ".claude/skills/alpha"])

    # ---- harness facts come from the lock, with the built-in omp folder only for a pin that has none

    def fake_facts(self, folder: str, link_allowed: bool = False, primary: bool = True) -> dict:
        return {"fake": {"name": "Fake", "primary": primary, "skills": {"project": folder, "user": "~/.fake/skills", "link_allowed": link_allowed}}}

    def write_with_facts(self, harnesses: dict, skills: dict) -> None:
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(json.dumps({"harnesses": harnesses, "skills": skills}), encoding="utf-8")

    def test_the_folder_of_an_entry_without_targets_is_the_primary_harnesses_folder_from_the_lock(self) -> None:
        copy = self.root / ".fake" / "skills" / "alpha"
        copy.mkdir(parents=True)
        (copy / "SKILL.md").write_bytes(b"# skill\n")
        self.write_with_facts(self.fake_facts(".fake/skills"), {"alpha": {"sha256": csl.tree_hash(copy)}})
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("older than v0.6.0", r.stdout)
        (copy / "SKILL.md").write_bytes(b"# edited\n")
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("alpha: content differs from the lock in .fake/skills", r.stdout)
        self.assertEqual(self.run_check("--list-pinned").stdout.split(), [".fake/skills/alpha"])

    def test_a_pin_older_than_the_facts_uses_the_built_in_folder_and_says_so(self) -> None:
        self.skill("alpha")
        self.pinned("alpha")
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("a pin older than v0.6.0", r.stdout)
        listed = self.run_check("--list-pinned")
        self.assertEqual(listed.stdout.split(), [".agents/skills/alpha"])  # the note does not pollute the exclude list
        self.assertIn("a pin older than v0.6.0", listed.stderr)

    def test_an_entry_without_targets_and_no_primary_harness_in_the_lock_is_a_failure_not_a_guess(self) -> None:
        self.write_with_facts(self.fake_facts(".fake/skills", primary=False), {"alpha": {"sha256": "0" * 64}})
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("no primary harness", r.stdout)

    def test_only_a_folder_the_facts_allow_to_be_a_link_may_be_one(self) -> None:
        shared = self.root.parent / (self.root.name + "-shared-facts")
        self.addCleanup(shutil.rmtree, str(shared), True)
        make_link(self.skills, shared)
        (shared / "alpha").mkdir()
        (shared / "alpha" / "SKILL.md").write_bytes(b"# skill\n")
        entry = {"sha256": csl.tree_hash(shared / "alpha"), "targets": {"fake": {"dest": ".agents/skills", "sha256": csl.tree_hash(shared / "alpha")}}}
        facts = self.fake_facts(".agents/skills", link_allowed=True)
        self.write_with_facts(facts, {"alpha": entry})
        self.assertEqual(self.run_check().returncode, 0)
        facts["fake"]["skills"]["link_allowed"] = False
        self.write_with_facts(facts, {"alpha": entry})
        r = self.run_check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("unsafe destination", r.stdout)

    # ---- a lock edited by hand cannot move the check away from the real copies

    def omp_facts(self, folder: str = ".agents/skills") -> dict:
        return {"omp": {"name": "omp", "primary": True, "skills": {"project": folder, "user": "~/.agents/skills", "link_allowed": True}}}

    def test_a_primary_folder_from_the_lock_that_leaves_the_project_is_a_failure(self) -> None:
        self.skill("alpha", "# edited after the pin\n")
        outside = self.root.parent / (self.root.name + "-moved")
        self.addCleanup(shutil.rmtree, str(outside), True)
        pristine = outside / "skills" / "alpha"
        pristine.mkdir(parents=True)
        (pristine / "SKILL.md").write_bytes(b"# skill\n")
        entry = {"alpha": {"sha256": csl.tree_hash(pristine)}}
        for bad in (f"../{outside.name}/skills", (outside / "skills").as_posix(), "~/skills", "C:/abs/skills"):
            self.write_with_facts(self.omp_facts(bad), entry)
            r = self.run_check()
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("unsafe skills folder", r.stdout, bad)
            listed = self.run_check("--list-pinned")
            self.assertEqual((listed.returncode, listed.stdout), (1, ""), bad)  # nothing outside the project reaches the scanner excludes

    def test_a_primary_folder_moved_inside_the_project_does_not_hide_the_copies_in_the_shared_folder(self) -> None:
        self.skill("alpha", "# edited after the pin\n")
        backup = self.root / "backup" / "alpha"
        backup.mkdir(parents=True)
        (backup / "SKILL.md").write_bytes(b"# skill\n")
        self.write_with_facts(self.omp_facts("backup"), {"alpha": {"sha256": csl.tree_hash(backup)}})
        r = self.run_check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(".agents/skills/alpha: present but not in the lock", r.stdout)

    def test_the_lock_cannot_make_another_folder_a_link_to_copies_outside(self) -> None:
        outside = self.root.parent / (self.root.name + "-lnk")
        self.addCleanup(shutil.rmtree, str(outside), True)
        (outside / "alpha").mkdir(parents=True)
        (outside / "alpha" / "SKILL.md").write_bytes(b"# skill\n")
        make_link(self.root / "lnk", outside)
        self.claude_copy("alpha", "# edited after the pin\n")
        digest = csl.tree_hash(outside / "alpha")
        facts = {"claude": {"name": "Claude Code", "primary": True, "skills": {"project": "lnk", "user": "~/.claude/skills", "link_allowed": True}}}
        self.write_with_facts(facts, {"alpha": {"sha256": digest, "targets": {"claude": {"dest": "lnk", "sha256": digest}}}})
        r = self.run_check()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("unsafe destination", r.stdout)

    def test_a_registry_record_without_usable_harness_facts_is_a_failure_not_an_older_pin(self) -> None:
        self.skill("alpha")
        digest = csl.tree_hash(self.skills / "alpha")
        for harnesses in (None, {}, {"omp": 1}, []):
            lock = {"registry": {"version": 1, "sha256": "0" * 64}, "skills": {"alpha": {"sha256": digest}}}
            if harnesses is not None:
                lock["harnesses"] = harnesses
            self.lock.write_text(json.dumps(lock), encoding="utf-8")
            r = self.run_check()
            self.assertEqual(r.returncode, 1, harnesses)
            self.assertNotIn("older than v0.6.0", r.stdout, harnesses)
            self.assertIn("re-pin with install.py project --force", r.stdout, harnesses)

    def test_a_skill_name_that_is_a_path_is_refused_and_never_listed(self) -> None:
        self.skill("alpha")
        victim = self.root.parent / (self.root.name + "-victim")
        self.addCleanup(shutil.rmtree, str(victim), True)
        victim.mkdir()
        (victim / "SKILL.md").write_bytes(b"# not ours\n")
        for bad in (f"../../../{victim.name}", "sub/alpha", "C:alpha", "..", "alpha."):
            lock = {"skills": {"alpha": {"sha256": csl.tree_hash(self.skills / "alpha")}, bad: {"sha256": csl.tree_hash(victim)}}}
            self.lock.write_text(json.dumps(lock), encoding="utf-8")
            r = self.run_check()
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("is not a plain folder name", r.stdout, bad)
            listed = self.run_check("--list-pinned")
            self.assertEqual(listed.returncode, 1, bad)
            self.assertEqual(listed.stdout.split(), [".agents/skills/alpha"], bad)
            self.assertIn("is not a plain folder name", listed.stderr, bad)

    def test_a_target_without_a_hash_is_a_failure_not_a_copy_that_always_matches(self) -> None:
        self.claude_copy("alpha", "# anything at all\n")
        for empty in ("", None, "   "):
            self.write_targets("alpha", {"claude": {"dest": ".claude/skills", "sha256": empty}})
            r = self.run_check()
            self.assertEqual(r.returncode, 1, repr(empty))
            self.assertIn("lock target 'claude' has no sha256", r.stdout, repr(empty))

    def test_default_project_is_cwd(self) -> None:
        self.skill("alpha")
        self.pinned("alpha")
        r = subprocess.run([sys.executable, str(SCRIPT)], cwd=self.root, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
