"""Acceptance tests of the harness registry (standard library unittest; run: python scripts/test_harness_registry.py).

A harness added to a copy of `scripts/harnesses.json` gets its skill copies from `install.py project --dry-run`, its
hashes checked by `verify --project`, its instruction file from `compile_claude_md.py` and its targets checked by
`check_targets.py`, with no change to any script. Every test starts the real command-line tools on a small repository
of skills and a project in temporary folders.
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
ROOT = HERE.parent
COMPILE = ROOT / "development" / "writing-agents-md" / "scripts" / "compile_claude_md.py"
SIZE = ROOT / "development" / "writing-agents-md" / "scripts" / "check_instructions_size.py"
TARGETS = ROOT / "development" / "guarding-repository" / "scripts" / "check_targets.py"

FAKE = {
    "name": "Fake Agent",
    "min_version": None,
    "skills": {"project": ".fake/skills", "user": "~/.fake/skills", "link_allowed": False},
    "instructions": {
        "file": "FAKE.md",
        "generate": "import-only",
        "import": {"syntax": "&{path}", "max_depth": 3},
        "agents_md": {"native": False, "since": None},
    },
    "always_loaded": {"file": "FAKE.md", "max_lines": 40, "max_bytes": None},
    "rules": None,
    "sources": [{"claim": "a test double", "source": "house convention (PRINCIPLES §2.5)", "checked": "2026-12-19"}],
}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


class Tools(unittest.TestCase):
    """A skill repository with its own copy of install.py and the registry, and an empty project."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.repo, self.proj, self.home = base / "repo", base / "proj", base / "home"
        self.proj.mkdir()
        self.home.mkdir()
        write(self.repo / "PRINCIPLES.md", "# Principles\n")
        for name in ("alpha", "beta"):
            write(self.repo / "cat" / name / "SKILL.md", f"---\nname: {name}\ndescription: {name} skill\n---\n")
            write(self.repo / "cat" / name / "scripts" / "tool.py", f"NAME = {name!r}\n")
        (self.repo / "scripts").mkdir()
        shutil.copyfile(HERE / "install.py", self.repo / "scripts" / "install.py")
        shutil.copytree(HERE / "installer", self.repo / "scripts" / "installer", ignore=shutil.ignore_patterns("__pycache__"))
        self.registry = json.loads((HERE / "harnesses.json").read_text(encoding="utf-8"))

    def save_registry(self) -> None:
        (self.repo / "scripts" / "harnesses.json").write_bytes((json.dumps(self.registry, indent=2) + "\n").encode("utf-8"))

    def run_tool(self, script: Path, *args: str):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, encoding="utf-8", env=env)

    def install(self, *args: str):
        return self.run_tool(self.repo / "scripts" / "install.py", *args)

    def pin(self, *args: str):
        return self.install("project", str(self.proj), "--allow-uncommitted", *args)

    def lock(self) -> dict:
        return json.loads((self.proj / ".agents" / "skills.lock.json").read_text(encoding="utf-8"))

    def listing(self, folder: Path) -> list:
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class FakeHarness(Tools):
    def setUp(self) -> None:
        super().setUp()
        self.registry["harnesses"]["fake"] = FAKE
        self.save_registry()

    def test_a_harness_added_to_the_registry_is_planned_installed_verified_and_removed_with_no_script_change(self) -> None:
        r = self.pin("--agent", "fake", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"[dry-run install] cat/alpha -> {self.proj / '.fake' / 'skills' / 'alpha'}", r.stdout)
        self.assertIn(f"[dry-run install] cat/beta -> {self.proj / '.fake' / 'skills' / 'beta'}", r.stdout)
        self.assertEqual(os.listdir(str(self.proj)), [])  # a dry run writes nothing

        r = self.pin("--agent", "omp,fake")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.listing(self.proj / ".fake" / "skills"), ["alpha", "beta"])
        self.assertEqual(self.listing(self.proj / ".agents" / "skills"), ["alpha", "beta"])
        lock = self.lock()
        self.assertEqual(list(lock["harnesses"]), ["omp", "fake"])
        self.assertEqual(lock["harnesses"]["fake"], {k: v for k, v in FAKE.items() if k != "sources"})
        targets = lock["skills"]["alpha"]["targets"]
        self.assertEqual(targets["fake"], {"dest": ".fake/skills", "sha256": targets["omp"]["sha256"]})

        verify = self.install("verify", "--project", str(self.proj))
        self.assertEqual(verify.returncode, 0, verify.stderr)
        self.assertIn("(fake)", verify.stdout)
        write(self.proj / ".fake" / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\ndescription: edited\n---\n")
        verify = self.install("verify", "--project", str(self.proj))
        self.assertEqual(verify.returncode, 1)
        self.assertIn(str(self.proj / ".fake" / "skills" / "alpha"), verify.stderr)
        self.assertIn("differs from the lock", verify.stderr)

        self.assertEqual(self.pin("--agent", "fake", "--force").returncode, 0)  # restored from the pinned skill
        self.assertEqual(self.install("verify", "--project", str(self.proj)).returncode, 0)
        r = self.install("uninstall", "--project", str(self.proj), "--agent", "fake")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.listing(self.proj / ".fake" / "skills"), [])
        self.assertEqual(list(self.lock()["harnesses"]), ["omp"])

    def test_the_agent_option_and_the_user_level_folder_option_come_from_the_registry(self) -> None:
        r = self.install("project", "--help")
        self.assertIn("omp, claude, codex, fake", " ".join(r.stdout.split()))
        r = self.install("user", "--help")
        self.assertIn("--fake-target", r.stdout)
        r = self.pin("--agent", "cursor")
        self.assertEqual(r.returncode, 2)
        self.assertIn("omp, claude, codex, fake", r.stderr)
        target, fake_target = self.home / "agents-skills", self.home / "fake-skills"
        r = self.install("user", "--agent", "fake", "--target", str(target), "--fake-target", str(fake_target), "--allow-uncommitted")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.listing(fake_target), ["alpha", "beta"])
        self.assertEqual(self.listing(target), [])
        r = self.install("verify", "--target", str(target), "--fake-target", str(fake_target))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.install("verify", "--target", str(target), "--fake-target", str(self.home / "elsewhere"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("lock target 'fake'", r.stderr)
        self.assertIn("pass --fake-target with the folder", r.stderr)

    def test_the_instruction_file_and_the_checks_follow_the_facts_in_the_lock(self) -> None:
        self.assertEqual(self.pin("--agent", "all").returncode, 0)
        write(self.proj / "AGENTS.md", "- rule\n")
        write(self.proj / "api" / "AGENTS.md", "- api rule\n")
        r = self.run_tool(COMPILE, "build", "--harness", "fake", str(self.proj))
        self.assertEqual(r.returncode, 0, r.stderr)
        banner = "<!-- generated by compile_claude_md.py from AGENTS.md; do not edit -->"
        for rel in ("FAKE.md", "api/FAKE.md"):
            self.assertEqual((self.proj / rel).read_bytes(), (banner + "\n&AGENTS.md\n").encode("utf-8"))
        r = self.run_tool(COMPILE, "build", "--harness", "claude", str(self.proj))
        self.assertEqual(r.returncode, 0, r.stderr)
        check = self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home), "--registry", str(self.repo / "scripts" / "harnesses.json"))
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn("4 harness(es), 4 instruction file(s)", check.stdout)
        # the cap of the fake harness is 40 lines, Claude Code's 200: the smaller one is the default of the size check
        write(self.proj / "AGENTS.md", "".join(f"- rule {i}\n" for i in range(41)))
        size = self.run_tool(SIZE, "--root", str(self.proj))
        self.assertEqual(size.returncode, 1, size.stdout)
        self.assertIn("lines 41/40", size.stdout)
        check = self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home))
        self.assertEqual(check.returncode, 1)
        self.assertIn("FAKE.md with 1 imported file(s): 41 lines, over the 40 fake allows", check.stdout)
        # the two checks count the same lines: what passes one at the cap passes the other
        write(self.proj / "AGENTS.md", "".join(f"- rule {i}\n" for i in range(40)))
        self.assertEqual(self.run_tool(SIZE, "--root", str(self.proj)).returncode, 0)
        self.assertEqual(self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home)).returncode, 0)
        # folders the build skips, at any depth, are not asked for a file by the check either
        write(self.proj / "svc" / ".fake" / "skills" / "x" / "AGENTS.md", "- nested pinned skill\n")
        write(self.proj / "pkg" / ".claude" / "AGENTS.md", "- harness folder\n")
        for harness in ("fake", "claude"):
            self.assertEqual(self.run_tool(COMPILE, "build", "--harness", harness, str(self.proj)).returncode, 0)
        self.assertEqual(sorted(p.relative_to(self.proj).as_posix() for p in self.proj.rglob("FAKE.md")), ["FAKE.md", "api/FAKE.md"])
        check = self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home))
        self.assertEqual(check.returncode, 0, check.stdout)
        write(self.proj / "AGENTS.md", "- rule\n")
        write(self.proj / "FAKE.md", "&AGENTS.md\nedited\n")
        check = self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home))
        self.assertEqual(check.returncode, 0, check.stdout)  # a hand-written file that imports is the project's own
        write(self.proj / "FAKE.md", "<!-- generated by compile_claude_md.py from AGENTS.md; do not edit -->\n&AGENTS.md\nedited\n")
        check = self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home))
        self.assertEqual(check.returncode, 1)
        self.assertIn("FAKE.md: edited", check.stdout)


class ShippedRegistry(Tools):
    """The two harnesses the registry ships, through the same tools."""

    def setUp(self) -> None:
        super().setUp()
        self.save_registry()

    def test_both_harnesses_pin_compile_and_pass_the_target_check_and_each_failure_kind_is_caught(self) -> None:
        self.assertEqual(self.pin("--agent", "all").returncode, 0)
        write(self.proj / "AGENTS.md", "- rule\n")
        self.assertEqual(self.run_tool(COMPILE, "build", str(self.proj)).returncode, 0)
        registry = str(self.repo / "scripts" / "harnesses.json")

        def check(*extra: str):
            return self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home), "--registry", registry, *extra)

        ok = check()
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertIn("registry compared", ok.stdout)
        # the lock's facts are the registry's: a hand edit of the lock is caught, and so is a registry file that is neither
        # the one the lock was written from nor equal to its facts (only a clone at the lock's commit could tell which moved)
        lock_path = self.proj / ".agents" / "skills.lock.json"
        lock = self.lock()
        lock["harnesses"]["claude"]["always_loaded"]["max_lines"] = 9999
        lock_path.write_bytes(json.dumps(lock).encode("utf-8"))
        self.assertIn("hand edit?", check().stdout)
        self.assertEqual(self.pin("--agent", "all", "--force").returncode, 0)
        self.registry["harnesses"]["claude"]["always_loaded"]["max_lines"] = 150
        self.save_registry()
        newer = check()
        self.assertEqual(newer.returncode, 1, newer.stdout)
        self.assertIn("give --registry a clone", newer.stdout)
        self.assertEqual(self.pin("--agent", "all", "--force").returncode, 0)  # a re-pin takes the new facts
        self.assertEqual(check().returncode, 0)
        # a stale target, an edited copy, an edited instruction file
        write(self.proj / ".claude" / "skills" / "alpha" / "scripts" / "tool.py", "NAME = 'edited'\n")
        self.assertIn("alpha: content differs from the lock in .claude/skills", check().stdout)
        self.assertEqual(self.pin("--agent", "all", "--force").returncode, 0)
        write(self.proj / "CLAUDE.md", "<!-- generated by compile_claude_md.py from AGENTS.md; do not edit -->\n@AGENTS.md\nnote\n")
        self.assertIn("CLAUDE.md: edited", check().stdout)

    def test_a_lock_written_before_the_registry_is_checked_for_its_copies_and_says_so(self) -> None:
        self.assertEqual(self.pin("--agent", "all").returncode, 0)
        lock = self.lock()
        for key in ("registry", "harnesses"):
            del lock[key]
        (self.proj / ".agents" / "skills.lock.json").write_bytes(json.dumps(lock).encode("utf-8"))
        r = self.run_tool(TARGETS, "--project", str(self.proj), "--home", str(self.home))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("a pin older than v0.6.0", r.stdout)
        write(self.proj / "AGENTS.md", "- rule\n")
        r = self.run_tool(COMPILE, "build", str(self.proj))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("built-in Claude Code facts", r.stdout)
        self.assertTrue((self.proj / "CLAUDE.md").is_file())


if __name__ == "__main__":
    unittest.main()
