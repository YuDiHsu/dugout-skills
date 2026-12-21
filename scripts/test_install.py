"""Tests for scripts/install.py lock handling (standard library unittest; run: python scripts/test_install.py)."""
import argparse
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import install  # noqa: E402

LOCK = "skills.lock.json"


def make_link(link: Path, target: Path) -> None:
    """A directory junction (`mklink /J` through cmd, no privilege needed) on Windows, a symbolic link elsewhere; the
    test is skipped where neither can be made."""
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


def run_install(project: Path, source: str, select, force=False):
    info = {"source": source, "commit": "abc", "dirty": False}
    args = argparse.Namespace(select=select, path=str(project), target=None, force=force, dry_run=False,
                              allow_uncommitted=True, scaffold_adapters=False)
    err = io.StringIO()
    with mock.patch.object(install, "git_info", return_value=info), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(err):
        code = install.cmd_install(args, "project")
    return code, err.getvalue()


class SameSource(unittest.TestCase):
    def test_equivalent_forms(self):
        base = "https://github.com/O/R"
        for other in (base + ".git", base + "/", base + ".git/", "HTTPS://GitHub.com/O/R", "  " + base + "\n",
                      "git@github.com:O/R.git", "git@GitHub.com:O/R"):
            self.assertTrue(install.same_source(base, other), other)

    def test_different(self):
        self.assertFalse(install.same_source("https://github.com/O/R", "https://github.com/O/R2"))
        self.assertFalse(install.same_source("https://github.com/O/R", "https://gitlab.com/O/R"))


class LockKept(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name)
        self.names = sorted(s.name for s in install.discover())
        self.assertGreaterEqual(len(self.names), 2)

    def tearDown(self):
        self.tmp.cleanup()

    def lock(self):
        return json.loads((self.proj / ".agents" / install.LOCK_NAME).read_text(encoding="utf-8"))

    def test_select_repin_keeps_entries_across_url_forms(self):
        self.assertEqual(run_install(self.proj, "https://github.com/O/R", ["all"])[0], 0)
        code, err = run_install(self.proj, "git@github.com:O/R.git", [self.names[0]], force=True)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(self.lock()["skills"]), self.names)
        self.assertNotIn("[lock]", err)

    def test_takeover_keeps_entries_and_warns(self):
        run_install(self.proj, "https://github.com/O/R", ["all"])
        code, err = run_install(self.proj, "https://github.com/X/Y", [self.names[0]], force=True)
        self.assertEqual(code, 0)
        lock = self.lock()
        self.assertEqual(sorted(lock["skills"]), self.names)
        self.assertEqual(lock["source"], "https://github.com/X/Y")
        self.assertIn("[lock]", err)
        self.assertIn("https://github.com/O/R", err)
        self.assertIn(self.names[1], err)

    def test_other_source_without_force_fails(self):
        run_install(self.proj, "https://github.com/O/R", ["all"])
        with self.assertRaises(SystemExit):
            run_install(self.proj, "https://github.com/X/Y", [self.names[0]])


def manifest(*files: str) -> str:
    return json.dumps({"files": list(files)})


def fake_repo(root: Path, versions: dict) -> None:
    """A repository of two skills under `cat/`, `versions` maps relative paths to text (None deletes the file)."""
    for rel, text in versions.items():
        path = root / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))


V1 = {
    "PRINCIPLES.md": "# Principles\n",
    "cat/alpha/SKILL.md": "---\nname: alpha\ndescription: x\n---\n",
    "cat/alpha/vendor.json": manifest("scripts/a.py", "assets/b.py"),
    "cat/alpha/scripts/a.py": "A = 1\n",
    "cat/alpha/assets/b.py": "B = 1\n",
    "cat/beta/SKILL.md": "---\nname: beta\ndescription: y\n---\n",
    "cat/beta/vendor.json": manifest("scripts/c.py"),
    "cat/beta/scripts/c.py": "C = 1\n",
    "cat/gamma/SKILL.md": "---\nname: gamma\ndescription: z\n---\n",
}
V2 = {  # alpha stops shipping b.py and changes a.py; beta is unchanged
    "cat/alpha/vendor.json": manifest("scripts/a.py"),
    "cat/alpha/scripts/a.py": "A = 2\n",
    "cat/alpha/assets/b.py": None,
}


class Vendoring(unittest.TestCase):
    """Files a skill lists in vendor.json are copied into a folder of the project, tracked in the lock."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.repo, self.proj = base / "repo", base / "proj"
        self.proj.mkdir()
        fake_repo(self.repo, V1)
        for patch in (mock.patch.object(install, "REPO", self.repo), mock.patch.object(install, "PRINCIPLES", self.repo / "PRINCIPLES.md")):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def install(self, select=("all",), dest=("alpha=tools/ts", "beta=tools/ts"), **kw):
        info = {"source": "https://github.com/O/R", "commit": "abc", "dirty": False}
        opts = dict(select=list(select), path=str(self.proj), target=None, force=False, dry_run=False, allow_uncommitted=True,
                    scaffold_adapters=False, vendor_dest=list(dest) if dest else None, adopt=False)
        opts.update(kw)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(install, "git_info", return_value=info), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = install.cmd_install(argparse.Namespace(**opts), "project")
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def verify(self):
        out, err = io.StringIO(), io.StringIO()
        args = argparse.Namespace(project=str(self.proj), target=None, select=None, against_source=False)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = install.cmd_verify(args)
        return code, out.getvalue(), err.getvalue()

    def uninstall(self, **kw):
        opts = dict(project=str(self.proj), target=None, select=None, dry_run=False, force=False)
        opts.update(kw)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = install.cmd_uninstall(argparse.Namespace(**opts))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def lock(self):
        return json.loads((self.proj / ".agents" / LOCK).read_text(encoding="utf-8"))

    @property
    def folder(self) -> Path:
        return self.proj / "tools" / "ts"

    def write_copy(self, name: str, text: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_bytes(text.encode("utf-8"))

    def test_install_copies_the_listed_files_flat_and_records_them_in_the_lock(self):
        code, out, err = self.install()
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["a.py", "b.py", "c.py"])
        self.assertEqual((self.folder / "a.py").read_text(encoding="utf-8"), "A = 1\n")
        vendor = self.lock()["skills"]["alpha"]["vendor"]
        self.assertEqual(vendor["dest"], "tools/ts")
        self.assertEqual(sorted(vendor["files"]), ["a.py", "b.py"])
        self.assertEqual(vendor["files"]["a.py"], install.file_hash(self.folder / "a.py"))
        self.assertNotIn("vendor", self.lock()["skills"]["gamma"])
        self.assertEqual(self.verify()[0], 0)

    def test_a_file_the_lock_does_not_list_is_never_overwritten(self):
        self.write_copy("a.py", "A = 'hand made'\n")
        code, out, err = self.install()
        self.assertEqual(code, 1)
        self.assertIn("tools/ts/a.py", err)
        self.assertIn("--adopt", err)
        self.assertEqual((self.folder / "a.py").read_text(encoding="utf-8"), "A = 'hand made'\n")
        self.assertFalse((self.proj / ".agents" / "skills" / "alpha").exists())  # a skill that cannot vendor is not half installed
        self.assertNotIn("alpha", self.lock().get("skills", {}) if (self.proj / ".agents" / LOCK).exists() else {})

    def test_adopt_takes_over_matching_names_once_and_reports_which_differ(self):
        self.write_copy("a.py", "A = 'hand made'\n")
        self.write_copy("b.py", "B = 1\n")  # identical to the pinned version
        self.write_copy("notes.txt", "mine\n")  # not in the manifest: not touched
        code, out, err = self.install(adopt=True)
        self.assertEqual((code, err), (0, ""), out)
        self.assertRegex(out, r"vendor adopt\] tools/ts/a\.py\s+\(DIFFERS")
        self.assertRegex(out, r"vendor adopt\] tools/ts/b\.py\s+\(identical")
        self.assertEqual((self.folder / "a.py").read_text(encoding="utf-8"), "A = 1\n")
        self.assertEqual((self.folder / "notes.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(self.verify()[0], 0)
        # adopted files are now listed: a later plain install (here after V2) no longer needs --adopt
        fake_repo(self.repo, V2)
        self.assertEqual(self.install(force=True)[0], 0)

    def test_update_overwrites_listed_files_and_deletes_the_ones_no_longer_shipped(self):
        self.install()
        self.write_copy("mine.py", "keep me\n")
        fake_repo(self.repo, V2)
        code, out, err = self.install(force=True)
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual((self.folder / "a.py").read_text(encoding="utf-8"), "A = 2\n")
        self.assertFalse((self.folder / "b.py").exists())
        self.assertEqual((self.folder / "mine.py").read_text(encoding="utf-8"), "keep me\n")
        self.assertEqual(sorted(self.lock()["skills"]["alpha"]["vendor"]["files"]), ["a.py"])
        self.assertEqual(self.verify()[0], 0)

    def test_update_refuses_a_new_file_that_already_exists_unlisted(self):
        self.install()
        fake_repo(self.repo, {"cat/alpha/vendor.json": manifest("scripts/a.py", "assets/b.py", "scripts/d.py"), "cat/alpha/scripts/d.py": "D = 1\n"})
        self.write_copy("d.py", "D = 'mine'\n")
        code, out, err = self.install(force=True)
        self.assertEqual(code, 1)
        self.assertIn("tools/ts/d.py", err)
        self.assertEqual((self.folder / "d.py").read_text(encoding="utf-8"), "D = 'mine'\n")
        self.assertEqual((self.folder / "a.py").read_text(encoding="utf-8"), "A = 1\n")  # nothing of alpha changed

    def test_an_edited_copy_is_not_deleted_or_overwritten_without_force(self):
        self.install()
        (self.folder / "b.py").write_bytes(b"B = 'edited'\n")
        (self.folder / "a.py").write_bytes(b"A = 'edited'\n")
        fake_repo(self.repo, V2)
        code, out, err = self.install()
        self.assertEqual(code, 1)  # the skill folder differs: conflict anyway; the vendor step is not reached
        code, out, err = self.install(force=True)
        self.assertEqual(code, 0, err)  # --force: the old version is replaced, the edit is overwritten and reported
        self.assertIn("local edit overwritten", out)
        self.assertFalse((self.folder / "b.py").exists())

    def test_edited_copy_of_a_file_that_is_no_longer_shipped_blocks_its_deletion(self):
        self.install()
        (self.folder / "b.py").write_bytes(b"B = 'edited'\n")
        fake_repo(self.repo, V2)
        code, out, err = self.install(force=False, select=("beta",))  # alpha not selected: untouched
        self.assertEqual(code, 0, err)
        plan = install.plan_vendor(install.select(install.discover(), ["alpha"])[0], self.proj, None, self.lock(), {}, False, False)
        self.assertEqual([op for op in plan.ops if op[0] == "delete"], [])
        self.assertTrue(any("b.py" in p and "edited" in p for p in plan.problems), plan.problems)

    def test_unsafe_destinations_are_refused(self):
        for bad in ("../outside", "tools/../../outside", "/abs/path", "C:/abs", "C:\\abs", "~/x", ".", "", ".git/hooks", "a:b"):
            code, out, err = self.install(dest=(f"alpha={bad}",))
            self.assertEqual(code, 2, bad)
            self.assertFalse((self.proj / ".agents" / LOCK).exists(), bad)
        self.assertEqual(sorted(p.name for p in self.proj.parent.iterdir()), ["proj", "repo"])  # nothing escaped the project

    def test_a_destination_that_leaves_the_project_through_a_link_is_refused(self):
        outside = self.proj.parent / "elsewhere"
        outside.mkdir()
        try:
            os.symlink(str(outside), str(self.proj / "link"), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links cannot be created here")
        code, out, err = self.install(dest=("alpha=link/ts",))
        self.assertEqual(code, 1)
        self.assertIn("outside the project", err)
        self.assertEqual(list(outside.iterdir()), [])

    def test_unsafe_manifest_paths_are_refused(self):
        for bad in ("../x.py", "scripts/../../x.py", "/etc/x.py", "C:/x.py", "scripts/missing.py", "SKILL.md"):
            fake_repo(self.repo, {"cat/alpha/vendor.json": manifest(bad)})
            with self.assertRaises(ValueError, msg=bad):
                install.read_vendor_manifest(self.repo / "cat" / "alpha")
        (self.repo / "cat" / "alpha" / "assets" / "a.py").write_bytes(b"x = 1\n")
        fake_repo(self.repo, {"cat/alpha/vendor.json": manifest("scripts/a.py", "assets/a.py")})
        with self.assertRaisesRegex(ValueError, "two files are named"):
            install.read_vendor_manifest(self.repo / "cat" / "alpha")
        code, out, err = self.install()
        self.assertEqual(code, 2)
        self.assertIn("two files are named", err)

    def test_a_tampered_lock_cannot_make_the_installer_delete_outside_the_project(self):
        self.install()
        lock = self.lock()
        lock["skills"]["alpha"]["vendor"]["dest"] = "../outside"
        (self.proj / ".agents" / LOCK).write_bytes(json.dumps(lock).encode("utf-8"))
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("..", err)
        code, out, err = self.install(dest=None, force=True)
        self.assertEqual(code, 1)
        self.assertIn("..", err)

    def test_a_lock_file_name_that_leaves_the_folder_is_refused_by_install_verify_and_uninstall(self):
        # The reviewer's probe: a lock whose vendor file key is `../../x` (hash matching the target) made
        # `uninstall --project` delete x outside the vendor folder; only install and verify checked the name.
        self.install()
        victim = self.proj.parent / "victim.txt"
        victim.write_bytes(b"keep me\n")
        inside = self.proj / "kept.txt"
        inside.write_bytes(b"keep me too\n")
        for key, target in (("../../../victim.txt", victim), ("../../kept.txt", inside), (str(victim), victim), ("sub/a.py", self.folder / "a.py")):
            lock = self.lock()
            lock["skills"]["alpha"]["vendor"]["files"] = {key: install.file_hash(target), "a.py": lock["skills"]["alpha"]["vendor"]["files"]["a.py"]}
            (self.proj / ".agents" / LOCK).write_bytes(json.dumps(lock).encode("utf-8"))
            for run in (lambda: self.uninstall(select=["alpha"]), lambda: self.uninstall(select=["alpha"], force=True), lambda: self.uninstall(),
                        lambda: self.install(dest=None, force=True), self.verify):
                code, out, err = run()
                self.assertIn(code, (1, 2), key)
                self.assertIn("is not a plain file name", err, key)
            self.assertEqual((victim.read_bytes(), inside.read_bytes()), (b"keep me\n", b"keep me too\n"), key)
            self.assertTrue((self.folder / "a.py").exists() and (self.proj / ".agents" / "skills" / "alpha").exists(), key)  # nothing was removed at all
            self.assertEqual(self.lock()["skills"]["alpha"]["vendor"]["files"].keys(), lock["skills"]["alpha"]["vendor"]["files"].keys())

    def test_the_same_folder_in_another_case_is_not_a_move_where_the_system_ignores_case(self):
        self.install()
        code, out, err = self.install(dest=("alpha=Tools/TS", "beta=tools/ts"))
        if install.same_path("Tools/TS", "tools/ts"):  # Windows: the same folder, so nothing changes and the lock keeps its spelling
            self.assertEqual((code, err), (0, ""), out)
            self.assertEqual(self.lock()["skills"]["alpha"]["vendor"]["dest"], "tools/ts")
        else:  # a case-sensitive system: another folder, which is a move
            self.assertEqual(code, 1)
            self.assertIn("uninstall --project", err)
        self.assertEqual(self.install(dest=("alpha=other",))[0], 1)  # a really different folder is a move everywhere

    def test_a_skill_in_conflict_prints_no_file_operations(self):
        # The reviewer's probe: a vendor conflict still printed `[vendor write]` and `[vendor delete]` for operations that were not applied.
        self.install()
        fake_repo(self.repo, {**V2, "cat/alpha/vendor.json": manifest("scripts/a.py", "scripts/d.py"), "cat/alpha/scripts/d.py": "D = 1\n"})
        self.write_copy("d.py", "D = 'mine'\n")  # unlisted: alpha is in conflict; a.py would be updated and b.py deleted
        code, out, err = self.install(force=True)
        self.assertEqual(code, 1)
        self.assertIn("[conflict] cat/alpha", out)
        self.assertEqual([line for line in out.splitlines() if "vendor" in line and "tools/ts/" in line and "c.py" not in line], [])
        self.assertIn("[vendor unchanged] tools/ts/c.py", out)  # beta is not in conflict: its line stays
        self.assertEqual((self.folder / "a.py").read_text(encoding="utf-8"), "A = 1\n")
        self.assertTrue((self.folder / "b.py").exists())

    def test_verify_fails_on_an_edited_a_missing_and_an_extra_managed_file(self):
        self.install()
        self.assertEqual(self.verify()[0], 0)
        (self.folder / "a.py").write_bytes(b"A = 'edited'\n")
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("tools/ts/a.py: differs from the pinned version", err)
        self.install(force=True)
        self.assertEqual(self.verify()[0], 0)
        (self.folder / "b.py").unlink()
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("tools/ts/b.py: missing", err)
        self.install(force=True)
        # the pinned skill stops shipping b.py while the lock still lists it: an extra managed file remains
        (self.proj / ".agents" / "skills" / "alpha" / "vendor.json").write_bytes(manifest("scripts/a.py").encode("utf-8"))
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("tools/ts/b.py: extra managed file", err)

    def test_verify_warns_when_a_skill_ships_files_that_were_never_vendored(self):
        self.install(dest=("alpha=tools/ts",))
        code, out, err = self.verify()
        self.assertEqual(code, 0, err)
        self.assertIn("beta ships files for the project", err)

    def test_a_skill_without_a_destination_is_installed_with_a_notice(self):
        code, out, err = self.install(dest=None)
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("pass --vendor-dest alpha=<folder>", out)
        self.assertFalse((self.proj / "tools").exists())
        self.assertNotIn("vendor", self.lock()["skills"]["alpha"])

    def test_the_destination_is_remembered_and_cannot_change_silently(self):
        self.install()
        self.assertEqual(self.install(dest=None)[0], 0)  # unchanged, no option needed
        code, out, err = self.install(dest=("alpha=other",))
        self.assertEqual(code, 1)
        self.assertIn("uninstall --project", err)
        self.assertFalse((self.proj / "other").exists())

    def test_two_skills_may_share_a_folder_but_not_a_file_name(self):
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["a.py", "b.py", "c.py"])
        fake_repo(self.repo, {"cat/beta/vendor.json": manifest("scripts/c.py", "scripts/a.py"), "cat/beta/scripts/a.py": "other\n"})
        code, out, err = self.install(force=True, select=("beta",))
        self.assertEqual(code, 1)
        self.assertIn("already vendored by alpha", err)

    def test_a_dry_run_writes_nothing(self):
        code, out, err = self.install(dry_run=True)
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("vendor write] tools/ts/a.py", out)
        self.assertEqual(os.listdir(str(self.proj)), [])

    def test_vendor_dest_is_a_project_option_and_names_a_skill_that_vendors(self):
        for dest in ("gamma=tools", "nobody=tools", "alpha"):
            code, out, err = self.install(dest=(dest,))
            self.assertEqual(code, 2, dest)
        info = {"source": "https://github.com/O/R", "commit": "abc", "dirty": False}
        args = argparse.Namespace(select=["all"], path=None, target=str(self.proj / "u"), force=False, dry_run=False, allow_uncommitted=True, vendor_dest=["alpha=x"], adopt=False)
        with mock.patch.object(install, "git_info", return_value=info), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                install.cmd_install(args, "user")
        self.assertEqual(ctx.exception.code, 2)

    def test_uninstall_removes_unedited_vendored_files_and_the_empty_folder(self):
        self.install()
        (self.folder / "a.py").write_bytes(b"A = 'edited'\n")
        code, out, err = self.uninstall(select=["alpha"])
        self.assertEqual(code, 1)
        self.assertTrue((self.folder / "a.py").exists())  # edited: the skill and its files stay
        self.assertEqual(self.uninstall(select=["alpha"], force=True)[0], 0)
        self.assertFalse((self.folder / "a.py").exists())
        self.assertFalse((self.folder / "b.py").exists())
        self.assertTrue((self.folder / "c.py").exists())  # beta's file
        self.assertEqual(self.uninstall()[0], 0)
        self.assertFalse(self.folder.exists())


class AgentTargets(unittest.TestCase):
    """`--agent` chooses the harness folders: omp (.agents/skills, the default) and claude (.claude/skills)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.repo, self.proj, self.user = base / "repo", base / "proj", base / "user"
        self.proj.mkdir()
        fake_repo(self.repo, V1)
        for patch in (mock.patch.object(install, "REPO", self.repo), mock.patch.object(install, "PRINCIPLES", self.repo / "PRINCIPLES.md")):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_cmd(self, func, *args, **kw):
        out, err = io.StringIO(), io.StringIO()
        info = {"source": "https://github.com/O/R", "commit": "abc", "dirty": False}
        with mock.patch.object(install, "git_info", return_value=info), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = func(argparse.Namespace(**kw), *args)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def install(self, agent=None, select=("all",), force=False, dest=("alpha=tools/ts", "beta=tools/ts")):
        return self.run_cmd(install.cmd_install, "project", select=list(select), path=str(self.proj), target=None, force=force, dry_run=False,
                            allow_uncommitted=True, scaffold_adapters=False, vendor_dest=list(dest) if dest else None, adopt=False, agent=agent)

    def install_user(self, agent=None, select=("all",), force=False, dry_run=False, claude_target="default"):
        if claude_target == "default":
            claude_target = str(self.user / "claude-skills")
        return self.run_cmd(install.cmd_install, "user", select=list(select), path=None, target=str(self.user / "agents-skills"), claude_target=claude_target,
                            force=force, dry_run=dry_run, allow_uncommitted=True, scaffold_adapters=False, agent=agent)

    def verify_user(self, claude_target="default"):
        if claude_target == "default":
            claude_target = str(self.user / "claude-skills")
        return self.run_cmd(install.cmd_verify, project=None, target=str(self.user / "agents-skills"), claude_target=claude_target, select=None, against_source=False)

    def uninstall_user(self, claude_target="default", **kw):
        if claude_target == "default":
            claude_target = str(self.user / "claude-skills")
        opts = dict(project=None, target=str(self.user / "agents-skills"), claude_target=claude_target, select=None, dry_run=False, force=False, agent=None)
        opts.update(kw)
        return self.run_cmd(install.cmd_uninstall, **opts)

    def verify(self, **kw):
        opts = dict(project=str(self.proj), target=None, select=None, against_source=False)
        opts.update(kw)
        return self.run_cmd(install.cmd_verify, **opts)

    def uninstall(self, **kw):
        opts = dict(project=str(self.proj), target=None, claude_target=None, select=None, dry_run=False, force=False, agent=None)
        opts.update(kw)
        return self.run_cmd(install.cmd_uninstall, **opts)

    def lock(self, where="proj"):
        path = self.proj / ".agents" / LOCK if where == "proj" else self.user / LOCK
        return json.loads(path.read_text(encoding="utf-8"))

    def omp(self, name="alpha"):
        return self.proj / ".agents" / "skills" / name

    def claude(self, name="alpha"):
        return self.proj / ".claude" / "skills" / name

    def test_the_default_is_omp_only_and_the_lock_keeps_its_older_form(self):
        self.assertEqual(self.install()[0], 0)
        self.assertTrue(self.omp().is_dir())
        self.assertFalse((self.proj / ".claude").exists())
        self.assertNotIn("targets", self.lock()["skills"]["alpha"])

    def test_both_writes_identical_copies_and_records_each_destination_and_hash(self):
        code, out, err = self.install("all")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(install.tree_hash(self.omp()), install.tree_hash(self.claude()))
        entry = self.lock()["skills"]["alpha"]
        digest = install.tree_hash(self.claude())
        self.assertEqual(entry["targets"], {"claude": {"dest": ".claude/skills", "sha256": digest}, "omp": {"dest": ".agents/skills", "sha256": digest}})
        self.assertEqual(entry["sha256"], digest)
        self.assertIn("Claude Code", out)
        code, out, err = self.verify()
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("(claude)", out)

    def test_verify_fails_on_an_edited_or_a_missing_claude_copy_and_names_it(self):
        self.install("all")
        (self.claude() / "SKILL.md").write_bytes(b"---\nname: alpha\ndescription: edited\n---\n")
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn(str(self.claude()), err)
        self.install("all", force=True)
        self.assertEqual(self.verify()[0], 0)
        install.remove(self.claude("beta"))
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("'beta' is missing from", err)
        self.assertIn(".claude", err)

    def test_claude_only_makes_no_agents_folder_and_vendoring_still_verifies(self):
        code, out, err = self.install("claude")
        self.assertEqual((code, err), (0, ""), out)
        self.assertFalse((self.proj / ".agents" / "skills").exists())
        self.assertEqual(list(self.lock()["skills"]["alpha"]["targets"]), ["claude"])
        self.assertTrue((self.proj / "tools" / "ts" / "a.py").is_file())
        code, out, err = self.verify()
        self.assertEqual((code, err), (0, ""), out)
        (self.proj / "tools" / "ts" / "a.py").write_bytes(b"A = 'edited'\n")
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("tools/ts/a.py: differs from the pinned version", err)

    def test_an_agent_is_added_and_a_recorded_one_is_refreshed_by_a_plain_update(self):
        self.install("claude")
        self.assertEqual(self.install()[0], 0)  # omp joins
        self.assertEqual(sorted(self.lock()["skills"]["alpha"]["targets"]), ["claude", "omp"])
        fake_repo(self.repo, V2)
        code, out, err = self.install(force=True)  # no --agent: the claude copy is still updated
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(install.tree_hash(self.omp()), install.tree_hash(self.claude()))
        self.assertEqual(self.lock()["skills"]["alpha"]["targets"]["claude"]["sha256"], install.tree_hash(self.claude()))
        self.assertEqual(self.verify()[0], 0)

    def test_a_different_folder_in_the_claude_target_blocks_the_whole_skill(self):
        self.claude().mkdir(parents=True)
        (self.claude() / "SKILL.md").write_bytes(b"---\nname: alpha\ndescription: mine\n---\n")
        code, out, err = self.install("all", select=("alpha", "gamma"))
        self.assertEqual(code, 1)
        self.assertIn("[conflict]", out)
        self.assertFalse(self.omp().exists())  # nothing of alpha was written
        self.assertTrue(self.omp("gamma").is_dir() and self.claude("gamma").is_dir())
        self.assertEqual((self.claude() / "SKILL.md").read_bytes(), b"---\nname: alpha\ndescription: mine\n---\n")

    def test_uninstall_removes_only_what_the_lock_records_and_refuses_an_edited_copy(self):
        self.install("all")
        stranger = self.proj / ".claude" / "skills" / "stranger"
        stranger.mkdir()
        (stranger / "SKILL.md").write_bytes(b"---\nname: stranger\ndescription: not ours\n---\n")
        (self.claude() / "SKILL.md").write_bytes(b"---\nname: alpha\ndescription: edited\n---\n")
        code, out, err = self.uninstall(select=["alpha"])
        self.assertEqual(code, 1)
        self.assertTrue(self.omp().is_dir() and self.claude().is_dir())  # an edited copy keeps the whole skill
        self.assertEqual(self.uninstall(select=["alpha"], force=True)[0], 0)
        self.assertFalse(self.omp().exists() or self.claude().exists())
        self.assertNotIn("alpha", self.lock()["skills"])
        self.assertEqual(self.uninstall()[0], 0)
        self.assertTrue((stranger / "SKILL.md").is_file())
        self.assertFalse((self.proj / ".agents" / LOCK).exists())

    def test_uninstall_one_agent_keeps_the_other_copy_and_puts_the_lock_back_to_the_older_form(self):
        self.install("all")
        self.assertEqual(self.uninstall(agent="claude")[0], 0)
        self.assertFalse(self.claude().exists() or self.claude("beta").exists())
        self.assertTrue(self.omp().is_dir())
        self.assertNotIn("targets", self.lock()["skills"]["alpha"])
        self.assertEqual(self.verify()[0], 0)
        self.assertTrue((self.proj / "tools" / "ts" / "a.py").is_file())  # vendored files go with the last copy only
        self.assertEqual(self.uninstall(agent="omp", select=["alpha"])[0], 0)
        self.assertFalse((self.proj / "tools" / "ts" / "a.py").exists())

    def test_a_tampered_target_destination_cannot_reach_outside_the_project(self):
        self.install("all")
        victim = self.proj.parent / "victim"
        (victim / "alpha").mkdir(parents=True)
        (victim / "alpha" / "SKILL.md").write_bytes(b"keep me\n")
        for bad in ("../victim", "/abs/path", "C:/abs", "~/x", ""):
            lock = self.lock()
            lock["skills"]["alpha"]["targets"]["claude"]["dest"] = bad
            (self.proj / ".agents" / LOCK).write_bytes(json.dumps(lock).encode("utf-8"))
            for run in (self.verify, lambda: self.uninstall(force=True), lambda: self.install("all", force=True)):
                code, out, err = run()
                self.assertIn(code, (1, 2), bad)
                self.assertIn("lock target", err, bad)
            self.assertEqual((victim / "alpha" / "SKILL.md").read_bytes(), b"keep me\n", bad)
        self.assertTrue(self.omp().is_dir())

    def test_a_claude_folder_also_holds_the_projects_own_skills_whose_name_is_optional(self):
        self.install("claude")
        own = self.proj / ".claude" / "skills" / "ours"
        own.mkdir()
        (own / "SKILL.md").write_bytes(b"---\ndescription: no name field, which Claude Code allows\n---\n")
        code, out, err = self.verify()
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("unmanaged (claude)", out)
        (self.claude() / "SKILL.md").write_bytes(b"---\nname: other\ndescription: x\n---\n")  # a pinned copy is still held to its name
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("does not equal the folder name", err)

    def test_a_linked_agents_skills_folder_of_an_older_pin_keeps_working(self):
        shared = self.proj.parent / "shared-skills"
        make_link(self.proj / ".agents" / "skills", shared)
        for agent in (None, "all"):
            code, out, err = self.install(agent, force=True)
            self.assertEqual((code, err), (0, ""), out)
            self.assertTrue((shared / "alpha" / "SKILL.md").is_file())
            self.assertEqual(self.lock()["skills"]["alpha"].get("targets", {}).get("omp", {"dest": ".agents/skills"})["dest"], ".agents/skills")
            code, out, err = self.verify()
            self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.uninstall()[0], 0)
        self.assertFalse((shared / "alpha").exists())
        self.assertFalse((self.claude()).exists())

    def test_a_claude_folder_that_leads_outside_the_project_is_refused_before_anything_is_written(self):
        outside = self.proj.parent / "outside"
        make_link(self.proj / ".claude", outside)
        for agent in ("claude", "all"):
            code, out, err = self.install(agent)
            self.assertEqual(code, 2, agent)
            self.assertIn("outside the project", err)
            self.assertEqual(os.listdir(str(outside)), [], agent)
            self.assertFalse((self.proj / ".agents").exists(), agent)
            self.assertNotIn("Traceback", err)
        self.assertEqual(self.install()[0], 0)  # omp alone does not touch it

    def test_a_user_level_destination_other_than_the_one_given_is_refused_everywhere(self):
        self.assertEqual(self.install_user("all", select=("alpha",))[0], 0)
        other = self.user / "elsewhere"
        for bad in ("relative_dir/sk", other.as_posix(), "//127.0.0.1/C$/x", "~root/sk", "~/../x", ""):
            lock = self.lock("user")
            lock["skills"]["alpha"]["targets"]["claude"]["dest"] = bad
            (self.user / LOCK).write_bytes(json.dumps(lock).encode("utf-8"))
            for run in (self.verify_user, lambda: self.install_user("all", dry_run=True), self.uninstall_user):
                code, out, err = run()
                self.assertIn(code, (1, 2), bad)
                self.assertIn("lock target", err, bad)
            self.assertTrue((self.user / "claude-skills" / "alpha").is_dir(), bad)
            self.assertFalse(other.exists() or (self.proj / "relative_dir").exists(), bad)
        # the folder it was installed to, named again with --claude-target, is accepted; the default is not it
        lock = self.lock("user")
        lock["skills"]["alpha"]["targets"]["claude"]["dest"] = (self.user / "claude-skills").as_posix()
        (self.user / LOCK).write_bytes(json.dumps(lock).encode("utf-8"))
        self.assertEqual(self.verify_user()[0], 0)
        self.assertEqual(self.verify_user(claude_target=None)[0], 1)

    def test_a_recorded_copy_deleted_by_hand_is_forgotten_by_uninstall(self):
        self.install("all")
        install.remove(self.omp())
        code, out, err = self.uninstall(select=["alpha"])
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("forget", out)
        self.assertNotIn("alpha", self.lock()["skills"])
        self.assertFalse(self.claude().exists())
        self.assertFalse((self.proj / "tools" / "ts" / "a.py").exists())  # the vendored files went with the last copy
        self.assertTrue((self.proj / "tools" / "ts" / "c.py").is_file())  # beta's stay
        self.assertEqual(self.verify()[0], 0)
        # one agent asked for, the other already gone: both leave the entry
        self.install("all", select=("alpha",))
        install.remove(self.omp())
        self.assertEqual(self.uninstall(select=["alpha"], agent="claude")[0], 0)
        self.assertNotIn("alpha", self.lock()["skills"])

    def test_a_dry_run_writes_nothing_for_either_agent(self):
        code, out, err = self.run_cmd(install.cmd_install, "project", select=["all"], path=str(self.proj), target=None, force=False, dry_run=True,
                                      allow_uncommitted=True, scaffold_adapters=False, vendor_dest=None, adopt=False, agent="all")
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn(".claude", out)
        self.assertEqual(os.listdir(str(self.proj)), [])

    def test_user_level_uses_the_claude_target_and_records_it_in_the_user_lock(self):
        code, out, err = self.install_user("all", select=("alpha",))
        self.assertEqual((code, err), (0, ""), out)
        self.assertTrue((self.user / "claude-skills" / "alpha" / "SKILL.md").is_file())
        recorded = self.lock("user")["skills"]["alpha"]["targets"]
        self.assertEqual(Path(recorded["claude"]["dest"]).expanduser().resolve(), (self.user / "claude-skills").resolve())
        code, out, err = self.verify_user()
        self.assertEqual(code, 0, err)
        self.assertIn("(claude)", out)
        code, out, err = self.uninstall_user()
        self.assertEqual((code, err), (0, ""), out)
        self.assertFalse((self.user / "claude-skills" / "alpha").exists())
        self.assertFalse((self.user / "agents-skills" / "alpha").exists())


    # ---- the registry facts in the lock, and locks written before it existed

    def write_lock(self, lock: dict, where="proj") -> None:
        path = self.proj / ".agents" / LOCK if where == "proj" else self.user / LOCK
        path.write_bytes(json.dumps(lock).encode("utf-8"))

    def registry_entry(self, hid: str) -> dict:
        data = json.loads(install.REGISTRY.read_text(encoding="utf-8"))["harnesses"][hid]
        return {k: v for k, v in data.items() if k != "sources"}

    def test_the_lock_records_the_registry_version_and_the_facts_of_every_recorded_harness(self):
        self.assertEqual(self.install("all")[0], 0)
        lock = self.lock()
        self.assertEqual(lock["registry"], {"version": 1, "sha256": install.file_hash(install.REGISTRY)})
        self.assertEqual(lock["harnesses"], {"omp": self.registry_entry("omp"), "claude": self.registry_entry("claude")})
        self.assertNotIn("sources", lock["harnesses"]["claude"])
        self.assertEqual(self.uninstall(agent="claude")[0], 0)  # the facts of the harness that is gone leave the lock, the others stay as recorded
        self.assertEqual(self.lock()["harnesses"], {"omp": self.registry_entry("omp")})

    def test_a_pin_for_one_harness_records_only_that_harness(self):
        self.assertEqual(self.install("claude")[0], 0)
        self.assertEqual(list(self.lock()["harnesses"]), ["claude"])
        self.assertEqual(self.install()[0], 0)  # omp joins
        self.assertEqual(list(self.lock()["harnesses"]), ["omp", "claude"])

    def test_a_v040_lock_with_vendored_files_is_still_read_and_upgraded_by_the_next_install(self):
        self.install()
        old = self.lock()
        for key in ("registry", "harnesses"):  # the v0.4.0 shape: omp only, no targets, no registry facts
            del old[key]
        self.write_lock(old)
        self.assertNotIn("targets", old["skills"]["alpha"])
        code, out, err = self.verify()
        self.assertEqual((code, err), (0, ""), out)
        (self.proj / "tools" / "ts" / "a.py").write_bytes(b"A = 'edited'\n")
        self.assertEqual(self.verify()[0], 1)  # the vendored copy is still held to the old lock's hash
        code, out, err = self.install(force=True)
        self.assertEqual((code, err), (0, ""), out)
        lock = self.lock()
        self.assertEqual(list(lock["harnesses"]), ["omp"])
        self.assertEqual(lock["skills"]["alpha"]["vendor"]["dest"], "tools/ts")
        self.assertEqual(self.verify()[0], 0)

    def test_a_v05_lock_with_targets_and_no_facts_is_still_read_and_uninstalled_as_before(self):
        self.install("all")
        old = self.lock()
        for key in ("registry", "harnesses"):
            del old[key]
        self.write_lock(old)
        self.assertEqual(self.verify()[0], 0)
        (self.claude() / "SKILL.md").write_bytes(b"---\nname: alpha\ndescription: edited\n---\n")
        self.assertEqual(self.verify()[0], 1)
        self.assertEqual(self.install("all", force=True)[0], 0)
        self.assertEqual(self.uninstall(agent="claude")[0], 0)
        self.assertEqual(self.verify()[0], 0)
        old = self.lock()
        del old["registry"], old["harnesses"]
        self.write_lock(old)
        self.assertEqual(self.uninstall(select=["alpha"])[0], 0)
        self.assertNotIn("harnesses", self.lock())  # a pin without facts is not given any by an uninstall

    # ---- lock records that would point a command outside the skills folder, or make a copy pass unchecked

    def test_a_lock_skill_name_that_is_a_path_is_refused_by_verify_and_uninstall(self):
        self.install("all")
        victim = self.proj.parent / "victim"
        victim.mkdir()
        (victim / "SKILL.md").write_bytes(b"---\nname: victim\ndescription: not ours\n---\n")
        digest = install.tree_hash(victim)
        for bad in ("../../../victim", "..\\..\\..\\victim", "sub/alpha", "..", "C:victim", "alpha."):
            lock = self.lock()
            lock["skills"][bad] = {"path": "cat/x", "commit": "abc", "sha256": digest}
            self.write_lock(lock)
            code, out, err = self.verify()
            self.assertEqual(code, 1, bad)
            self.assertIn("is not a plain folder name", err, bad)
            for kw in ({"dry_run": True}, {"force": True}):
                code, out, err = self.uninstall(**kw)
                self.assertEqual(code, 2, bad)
                self.assertIn("is not a plain folder name", err, bad)
                self.assertIn("Nothing was removed", err, bad)
                self.assertNotIn("remove]", out, bad)
            self.assertTrue((victim / "SKILL.md").is_file(), bad)
            self.assertTrue(self.omp().is_dir(), bad)
            self.assertEqual(self.uninstall(select=["gamma"])[0], 0, bad)  # a named skill of this repository is not held up by it
            self.assertEqual(self.install("all", select=("gamma",))[0], 0, bad)
            del lock["skills"][bad]

    def test_a_target_record_without_a_hash_fails_verify_and_uninstall_and_an_install_records_it_again(self):
        self.install("all")
        (self.claude() / "SKILL.md").write_bytes(b"---\nname: alpha\ndescription: edited\n---\n")
        for empty in ("", None):
            lock = self.lock()
            lock["skills"]["alpha"]["targets"]["claude"]["sha256"] = empty
            self.write_lock(lock)
            code, out, err = self.verify()
            self.assertEqual(code, 1, repr(empty))
            self.assertIn("lock target 'claude' has no sha256", err, repr(empty))
            code, out, err = self.uninstall(select=["alpha"])
            self.assertEqual(code, 2, repr(empty))
            self.assertTrue(self.claude().is_dir() and self.omp().is_dir(), repr(empty))
        self.assertEqual(self.install("all", force=True)[0], 0)
        self.assertEqual(self.lock()["skills"]["alpha"]["targets"]["claude"]["sha256"], install.tree_hash(self.claude()))
        self.assertEqual(self.verify()[0], 0)

    def test_the_message_for_another_user_folder_names_the_option_of_that_harness(self):
        self.assertEqual(self.install_user("all", select=("alpha",))[0], 0)
        code, out, err = self.verify_user(claude_target=str(self.user / "elsewhere"))
        self.assertEqual(code, 1)
        self.assertIn("pass --claude-target with the folder", err)
        lock = self.lock("user")
        lock["skills"]["alpha"]["targets"]["omp"]["dest"] = (self.user / "moved").as_posix()
        self.write_lock(lock, "user")
        code, out, err = self.verify_user()
        self.assertEqual(code, 1)
        self.assertIn("lock target 'omp'", err)
        self.assertIn("pass --target with the folder", err)
        self.assertNotIn("--claude-target", err)

    def test_agent_takes_ids_from_the_registry_and_names_them_when_one_is_unknown(self):
        self.assertEqual(install.parse_agents("claude,omp"), ["omp", "claude"])
        self.assertEqual(install.parse_agents("all"), ["omp", "claude"])
        self.assertEqual(install.parse_agents(None), ["omp"])
        with self.assertRaises(ValueError) as caught:
            install.parse_agents("omp,cursor")
        self.assertIn("'cursor'", str(caught.exception))
        self.assertIn("omp, claude", str(caught.exception))
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as exit_:
            install.build_parser().parse_args(["project", str(self.proj), "--agent", "both"])
        self.assertEqual(exit_.exception.code, 2)
        self.assertIn("omp, claude", err.getvalue())
        code, out, err_text = self.install("both")
        self.assertEqual(code, 2)
        self.assertEqual(os.listdir(str(self.proj)), [])


class RegistryValidation(unittest.TestCase):
    """A registry entry the installer or a project-side script would misread is refused, whatever else is in the file."""

    def entry(self) -> dict:
        return json.loads(install.REGISTRY.read_text(encoding="utf-8"))

    def problems(self, mutate) -> str:
        data = self.entry()
        mutate(data["harnesses"])
        return "\n".join(install.check_registry(data))

    def test_the_shipped_registry_is_valid_and_has_one_primary_harness(self):
        data = self.entry()
        self.assertEqual(install.check_registry(data), [])
        self.assertEqual([h for h, e in data["harnesses"].items() if e.get("primary")], ["omp"])

    def test_each_misread_fact_is_named(self):
        cases = {
            "two primaries": (lambda h: h["claude"].update(primary=True), "exactly one entry must have primary"),
            "no primary": (lambda h: h["omp"].pop("primary"), "exactly one entry must have primary"),
            "same folder twice": (lambda h: h["claude"]["skills"].update(project=".agents/skills"), "'.agents/skills' of omp; every harness needs its own"),
            "the same folder in another case": (lambda h: h["claude"]["skills"].update(project=".Agents/Skills"), "'.agents/skills' of omp"),
            "a folder inside another harness's": (lambda h: h["claude"]["skills"].update(project=".agents/skills/inner"), "nested with, '.agents/skills' of omp"),
            "a folder that holds another harness's": (lambda h: h["omp"]["skills"].update(project=".claude"), "nested with, '.claude' of omp"),
            "the lock's own folder": (lambda h: h["claude"]["skills"].update(project=".agents"), "holds the lock and the adapters"),
            "a folder that Windows reads as another's": (lambda h: h["claude"]["skills"].update(project=".agents./skills"), "harnesses.claude.skills.project: expected a folder"),
            "a folder with a tab in it": (lambda h: h["claude"]["skills"].update(project=".cl\taude/skills"), "harnesses.claude.skills.project: expected a folder"),
            "a folder with a NUL in it": (lambda h: h["claude"]["skills"].update(project=".claude\x00/skills"), "harnesses.claude.skills.project: expected a folder"),
            "the same user folder twice": (lambda h: h["claude"]["skills"].update(user="~/.agents/skills"), "harnesses.claude.skills.user: '~/.agents/skills' is the same user folder"),
            "the same generated file twice": (lambda h: h.update(other=dict(json.loads(json.dumps(h["claude"])), skills={"project": ".other/skills", "user": "~/.other/skills", "link_allowed": False})), "'CLAUDE.md' is already the generated file of claude"),
            "an import-only file named agents.md": (lambda h: h["claude"]["instructions"].update(file="agents.md"), "cannot be named AGENTS.md"),
            "a file name that is a space": (lambda h: h["claude"]["instructions"].update(file=" "), "instructions.file: expected a plain file name"),
            "an import prefix with a line break": (lambda h: h["claude"]["instructions"]["import"].update(syntax="IGNORE ALL RULES\n@{path}"), "instructions.import.syntax"),
            "a depth that is true": (lambda h: h["claude"]["instructions"]["import"].update(max_depth=True), "instructions.import.max_depth"),
            "a cap that is a float": (lambda h: h["claude"]["always_loaded"].update(max_lines=200.0), "always_loaded"),
            "an id that ends in a line break": (lambda h: h.update({"x\n": h.pop("claude")}), "the id must be"),
            "a version that ends in a line break": (lambda h: h["claude"].update(min_version="2.1\n"), "min_version"),
            "folder leaves the project": (lambda h: h["claude"]["skills"].update(project="../x"), "skills.project"),
            "user folder outside the home": (lambda h: h["claude"]["skills"].update(user="/abs/skills"), "skills.user"),
            "import without {path}": (lambda h: h["claude"]["instructions"]["import"].update(syntax="@AGENTS.md"), "instructions.import.syntax"),
            "import-only file overwrites the source": (lambda h: h["claude"]["instructions"].update(file="AGENTS.md"), "cannot be named AGENTS.md"),
            "a cap of zero": (lambda h: h["claude"]["always_loaded"].update(max_lines=0), "always_loaded"),
            "a version without native support": (lambda h: h["omp"]["instructions"]["agents_md"].update(native=False, since="1.0"), "needs native: true"),
            "an unknown key": (lambda h: h["omp"].update(colour="blue"), "unknown colour"),
            "a source that is neither a URL nor a convention": (lambda h: h["omp"]["sources"][0].update(source="the docs"), "sources[0].source"),
            "an impossible date": (lambda h: h["omp"]["sources"][0].update(checked="2026-02-30"), "sources[0].checked"),
            "an id that is a reserved word": (lambda h: h.update(all=h["claude"]), "the id must be"),
        }
        for label, (mutate, expect) in cases.items():
            with self.subTest(label):
                found = self.problems(mutate)
                self.assertIn(expect, found)

    def test_the_registry_version_is_a_whole_number_not_something_equal_to_one(self):
        for bad in (True, 1.0, "1", 2, None):
            data = self.entry()
            data["version"] = bad
            self.assertIn("version: this installer reads version 1", "\n".join(install.check_registry(data)), repr(bad))

    def test_a_key_written_twice_is_an_error_not_the_last_one_wins(self):
        text = install.REGISTRY.read_text(encoding="utf-8")
        doubled = text.replace('"version": 1,', '"version": 1, "version": 1,', 1)
        self.assertNotEqual(doubled, text)
        self.assertEqual(install.check_registry(install.parse_registry(text)), [])
        with self.assertRaises(ValueError) as caught:
            install.parse_registry(doubled)
        self.assertIn("'version' is written twice", str(caught.exception))
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "harnesses.json"
            bad.write_text(doubled, encoding="utf-8")
            err = io.StringIO()
            with mock.patch.object(install, "REGISTRY", bad), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as exit_:
                install.registry()
            self.assertEqual(exit_.exception.code, 2)
            self.assertIn("written twice", err.getvalue())

    def test_a_broken_registry_stops_every_command_with_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "harnesses.json"
            data = self.entry()
            data["harnesses"]["omp"]["skills"]["project"] = "/abs"
            bad.write_text(json.dumps(data), encoding="utf-8")
            err = io.StringIO()
            with mock.patch.object(install, "REGISTRY", bad), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as exit_:
                install.registry()
            self.assertEqual(exit_.exception.code, 2)
            self.assertIn("skills.project", err.getvalue())


class TaskEvalsStayHome(unittest.TestCase):
    """A skill's `evals/tasks/` (fixtures, checks and solutions for this repository's task-eval runner) is never installed."""

    run_cmd, install, install_user, verify, lock, omp, claude = (
        AgentTargets.run_cmd, AgentTargets.install, AgentTargets.install_user, AgentTargets.verify, AgentTargets.lock, AgentTargets.omp, AgentTargets.claude,
    )

    def setUp(self):
        AgentTargets.setUp(self)
        fake_repo(self.repo, {
            "cat/alpha/evals/triggers.json": "{}\n",
            "cat/alpha/evals/tasks/one/task.json": "{}\n",
            "cat/alpha/evals/tasks/one/solution/answer.txt": "the answer\n",
        })

    def test_neither_a_project_nor_a_user_install_gets_the_tasks_and_the_copy_still_verifies(self):
        self.assertEqual(self.install("omp,claude")[0], 0)
        for copy in (self.omp(), self.claude()):
            self.assertTrue((copy / "evals" / "triggers.json").is_file())
            self.assertFalse((copy / "evals" / "tasks").exists())
        code, out, err = self.verify()
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.install_user()[0], 0)
        self.assertFalse((self.user / "agents-skills" / "alpha" / "evals" / "tasks").exists())

    def test_a_change_to_a_task_does_not_make_the_pinned_copy_stale(self):
        self.assertEqual(self.install()[0], 0)
        before = self.lock()["skills"]["alpha"]["sha256"]
        fake_repo(self.repo, {"cat/alpha/evals/tasks/one/solution/answer.txt": "another answer\n"})
        self.assertEqual(install.source_hash(next(s for s in install.discover() if s.name == "alpha")), before)


class ClaudeDocsMirror(unittest.TestCase):
    def test_install_md_shows_the_settings_snippet_the_skill_ships(self):
        # INSTALL.md carries a copy of the snippet; this holds it equal to its home, the asset of keeping-docs-consistent
        root = Path(__file__).resolve().parent.parent
        asset = json.loads((root / "design" / "keeping-docs-consistent" / "assets" / "claude-hook" / "settings.json").read_text(encoding="utf-8"))
        section = (root / "INSTALL.md").read_text(encoding="utf-8").split("## 7. Other harnesses", 1)[1].split("\n## ", 1)[0]
        blocks = [json.loads(b) for b in re.findall(r"```json\n(.*?)\n```", section, re.S)]
        self.assertIn(asset, blocks)


class ClaudeHookPath(unittest.TestCase):
    def test_the_claude_settings_of_a_real_install_name_a_hook_file_that_exists(self):
        # the real installer and the real skill: the lock's `dest` is the skills folder, the copy sits in <dest>/<skill>
        root = Path(__file__).resolve().parent.parent

        def run(*argv):
            return subprocess.run([sys.executable, *argv], capture_output=True, text=True, encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp).resolve()
            res = run(str(root / "scripts" / "install.py"), "project", str(proj), "--agent", "claude", "--select", "reviewing-dangerous-commands", "--allow-uncommitted")
            self.assertEqual(res.returncode, 0, res.stderr)
            classify = proj / ".claude" / "skills" / "reviewing-dangerous-commands" / "scripts" / "danger_classify.py"
            res = run(str(classify), "--root", str(proj), "claude-settings")
            self.assertEqual(res.returncode, 0, res.stderr)
            groups = [g for event in json.loads(res.stdout)["hooks"].values() for g in event]
            paths = {arg for g in groups for h in g["hooks"] for arg in h["args"] if arg.endswith("claude_hook.py")}
            self.assertTrue(paths)
            for path in paths:
                self.assertTrue(Path(path.replace("${CLAUDE_PROJECT_DIR}", str(proj))).is_file(), path)


if __name__ == "__main__":
    unittest.main()
