#!/usr/bin/env python3
"""Tests for docs_impact.py and the docs-impact omp extension (Python 3.9+, standard library only).

Run:  python test_docs_impact.py            (all tests)
      python test_docs_impact.py -v         (one line per test)
Every test works in a temporary git repository and reads and writes nothing outside it. The git tests are skipped
when git is missing, the extension tests when node (with TypeScript type stripping) is missing.
Exit status 0 all passed, 1 a test failed.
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
import docs_impact as di  # noqa: E402

SCRIPT = HERE / "docs_impact.py"
EXTENSION = HERE.parent / "assets" / "omp-extension" / "docs-impact.ts"
EXAMPLE = HERE.parent / "assets" / "docs-impact.example.json"

MAP = {
    "base_branch": "main",
    "trailer": "Docs-impact",
    "rules": [
        {
            "id": "changelog",
            "when": {"paths": ["**"], "exclude": ["docs/**", "*.md", "tests/**", ".agents/**"], "types": ["feat", "fix", "perf"]},
            "require": ["CHANGELOG.md"],
            "why": "users read the changelog to learn what changed",
            "skill": "maintaining-changelog-roadmap",
        },
        {
            "id": "api-docs",
            "when": {"paths": ["api/**"]},
            "require": ["docs/api.md"],
            "why": "the API reference describes the endpoints",
            "skill": "keeping-docs-consistent",
        },
    ],
}


def clean_env() -> dict:
    """The environment without GIT_* variables, so a test run from inside a hook never touches the hook's repository."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    return env


class GlobTests(unittest.TestCase):
    def check(self, pattern: str, yes: list[str], no: list[str]) -> None:
        rx = di.compile_glob(pattern)
        for p in yes:
            self.assertTrue(rx.match(p), f"{pattern} should match {p}")
        for p in no:
            self.assertFalse(rx.match(p), f"{pattern} should not match {p}")

    def test_double_star_everything(self) -> None:
        self.check("**", ["a", "a/b/c.py"], [])

    def test_folder_prefix(self) -> None:
        self.check("docs/**", ["docs/a.md", "docs/x/y.md"], ["doc/a.md", "src/docs/a.md", "docs"])
        self.check("docs/", ["docs/a.md"], ["src/docs/a.md"])

    def test_no_slash_matches_name_at_any_depth(self) -> None:
        self.check("*.md", ["README.md", "docs/a.md", "a/b/c.md"], ["a.mdx", "a.md/b.py"])
        self.check("CHANGELOG.md", ["CHANGELOG.md", "pkg/CHANGELOG.md"], ["CHANGELOG.md.bak"])

    def test_leading_slash_anchors(self) -> None:
        self.check("/CHANGELOG.md", ["CHANGELOG.md"], ["pkg/CHANGELOG.md"])

    def test_double_star_in_the_middle(self) -> None:
        self.check("src/**/test_*.py", ["src/test_a.py", "src/x/y/test_a.py"], ["src/a.py", "lib/test_a.py"])

    def test_single_star_stays_in_a_segment(self) -> None:
        self.check("src/*.py", ["src/a.py"], ["src/x/a.py"])

    def test_question_and_classes(self) -> None:
        self.check("a?.py", ["ab.py"], ["a.py", "abc.py"])
        self.check("v[0-9].txt", ["v1.txt"], ["va.txt"])
        self.check("v[!0-9].txt", ["va.txt"], ["v1.txt"])

    def test_bad_globs(self) -> None:
        for bad in ["", " a", "a**b", "[abc", "a//b", "../x", "a\\b", "[]", "[z-a]"]:
            with self.assertRaises(ValueError, msg=bad):
                di.compile_glob(bad)


class WaiverParsingTests(unittest.TestCase):
    ids = {"changelog", "api-docs"}

    def parse(self, text: str) -> di.Waivers:
        return di.parse_waivers(text, "Docs-impact", self.ids)

    def test_forms(self) -> None:
        self.assertTrue(self.parse("feat: x\n\nDocs-impact: none (internal refactor)").all)
        self.assertEqual(self.parse("feat: x\n\ndocs-impact: changelog n/a (not user-visible)").rules, {"changelog"})

    def test_rejected_forms_leave_a_note(self) -> None:
        for text in ["Docs-impact: none (short)", "Docs-impact: none", "Docs-impact: changelog (long enough reason)", "Docs-impact: nope n/a (long enough reason)"]:
            w = self.parse(text)
            self.assertFalse(w.all or w.rules, text)
            self.assertEqual(len(w.notes), 1, text)

    def test_comment_lines_are_not_trailers(self) -> None:
        self.assertFalse(self.parse("feat: x\n# Docs-impact: none (a long enough reason)").all)

    def test_commit_type(self) -> None:
        self.assertEqual(di.commit_type("feat(api)!: x"), "feat")
        self.assertEqual(di.commit_type("Fix: x"), "fix")
        self.assertEqual(di.commit_type("Update things"), "")


@unittest.skipUnless(shutil.which("git"), "git is not on PATH")
class GitCase(unittest.TestCase):
    """A temporary repository with one initial commit and the map saved outside it."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="di-test-")  # its cleanup removes git's read-only objects on Windows too
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.env = clean_env()
        self.git("init", "-q", "-b", "main")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.map_path = self.tmp / "map.json"
        self.use_map(MAP)
        self.write("README.md", "# demo\n")
        self.write("CHANGELOG.md", "# Changelog\n")
        self.base = self.commit("chore: start")

    def use_map(self, data: object) -> None:
        self.map_path.write_text(json.dumps(data), encoding="utf-8")

    def git(self, *args: str) -> str:
        res = subprocess.run(["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"git {args}: {res.stderr}")
        return res.stdout.strip()

    def write(self, rel: str, text: str = "x\n") -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def stage(self, *rels: str) -> None:
        self.git("add", "--", *rels)

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def run_tool(self, *args: str, cwd: "Path | None" = None, map_path: "Path | None" = None) -> subprocess.CompletedProcess:
        cmd = [sys.executable, str(SCRIPT), "--map", str(map_path or self.map_path), *args]
        return subprocess.run(cmd, cwd=cwd or self.repo, env=self.env, capture_output=True, text=True, encoding="utf-8")

    def message_check(self, message: str) -> subprocess.CompletedProcess:
        msg = self.tmp / "COMMIT_EDITMSG"
        msg.write_text(message, encoding="utf-8")
        return self.run_tool("commit-msg", str(msg))


class CommitMsgTests(GitCase):
    def test_feat_without_changelog_fails_with_rule_skill_and_trailer(self) -> None:
        self.write("src/app.py")
        self.stage("src/app.py")
        res = self.message_check("feat: add the thing\n")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("[changelog]", res.stdout)
        self.assertIn("src/app.py", res.stdout)
        self.assertIn("CHANGELOG.md", res.stdout)
        self.assertIn("users read the changelog", res.stdout)
        self.assertIn("maintaining-changelog-roadmap", res.stdout)
        self.assertIn("Docs-impact: <rule-id> n/a (<reason>)", res.stdout)
        self.assertIn("Docs-impact: none (<reason>)", res.stdout)
        self.assertNotIn("[api-docs]", res.stdout)

    def test_feat_with_changelog_passes(self) -> None:
        self.write("src/app.py")
        self.write("CHANGELOG.md", "# Changelog\n- app\n")
        self.stage("src/app.py", "CHANGELOG.md")
        self.assertEqual(self.message_check("feat: add the thing\n").returncode, 0)

    def test_docs_only_change_passes(self) -> None:
        self.write("docs/guide.md")
        self.write("README.md", "# demo 2\n")
        self.write("tests/test_a.py")
        self.stage("docs/guide.md", "README.md", "tests/test_a.py")
        self.assertEqual(self.message_check("feat: describe it\n").returncode, 0)

    def test_type_filter(self) -> None:
        self.write("src/app.py")
        self.stage("src/app.py")
        self.assertEqual(self.message_check("chore: tidy\n").returncode, 0)
        self.assertEqual(self.message_check("Tidy up\n").returncode, 0)
        self.assertEqual(self.message_check("fix(core)!: repair\n").returncode, 1)

    def test_a_rule_without_types_applies_to_every_type(self) -> None:
        self.write("api/v1.py")
        self.stage("api/v1.py")
        res = self.message_check("refactor: move things\n")
        self.assertEqual(res.returncode, 1)
        self.assertIn("[api-docs]", res.stdout)
        self.assertNotIn("[changelog]", res.stdout)

    def test_waive_all_with_a_reason(self) -> None:
        self.write("src/app.py")
        self.stage("src/app.py")
        res = self.message_check("feat: add the thing\n\nDocs-impact: none (internal helper, nobody sees it)\n")
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_a_short_reason_does_not_waive(self) -> None:
        self.write("src/app.py")
        self.stage("src/app.py")
        res = self.message_check("feat: add the thing\n\nDocs-impact: none (too short)\n")
        self.assertEqual(res.returncode, 1)
        self.assertIn("at least 10 characters", res.stdout)

    def test_a_trailer_in_a_git_comment_line_does_not_waive(self) -> None:
        self.write("src/app.py")
        self.stage("src/app.py")
        res = self.message_check("feat: add the thing\n\n# Docs-impact: none (a long enough reason)\n")
        self.assertEqual(res.returncode, 1)

    def test_per_rule_waiver_leaves_the_other_rule(self) -> None:
        self.write("api/v1.py")
        self.stage("api/v1.py")
        res = self.message_check("feat: new endpoint\n\nDocs-impact: changelog n/a (released together with the next one)\n")
        self.assertEqual(res.returncode, 1)
        self.assertIn("[api-docs]", res.stdout)
        self.assertNotIn("[changelog]", res.stdout)
        both = self.message_check(
            "feat: new endpoint\n\nDocs-impact: changelog n/a (released together with the next one)\n"
            "Docs-impact: api-docs n/a (the endpoint is private for now)\n"
        )
        self.assertEqual(both.returncode, 0, both.stdout)

    def test_a_rename_counts_both_sides(self) -> None:
        self.write("src/old.py")
        self.commit("chore: add old")
        (self.repo / "docs").mkdir()
        self.git("mv", "src/old.py", "docs/old.py")  # the new side is excluded, the old side is code
        res = self.message_check("feat: move it\n")
        self.assertEqual(res.returncode, 1)
        self.assertIn("src/old.py", res.stdout)
        self.assertNotIn("docs/old.py", res.stdout)

    def test_a_delete_counts(self) -> None:
        self.write("src/old.py")
        self.commit("chore: add old")
        self.git("rm", "-q", "src/old.py")
        self.assertEqual(self.message_check("fix: drop it\n").returncode, 1)

    def test_fixup_and_merge_are_skipped(self) -> None:
        self.write("src/app.py")
        self.stage("src/app.py")
        self.assertEqual(self.message_check("fixup! feat: add the thing\n").returncode, 0)
        self.assertEqual(self.message_check("squash! feat: add the thing\n").returncode, 0)
        (self.repo / ".git" / "MERGE_HEAD").write_text(self.base + "\n", encoding="utf-8")
        self.assertEqual(self.message_check("feat: Merge branch 'x'\n").returncode, 0)

    def test_works_from_a_subfolder(self) -> None:
        self.write("src/app.py")
        self.stage("src/app.py")
        msg = self.tmp / "m.txt"
        msg.write_text("feat: x\n", encoding="utf-8")
        res = self.run_tool("commit-msg", str(msg), cwd=self.repo / "src")
        self.assertEqual(res.returncode, 1)
        self.assertIn("src/app.py", res.stdout)

    def test_many_paths_are_abbreviated(self) -> None:
        for i in range(8):
            self.write(f"src/f{i}.py")
        self.stage("src")
        res = self.message_check("feat: many\n")
        self.assertIn("(+3 more)", res.stdout)


class RangeTests(GitCase):
    def test_every_commit_uses_its_own_message(self) -> None:
        self.write("src/a.py")
        bad = self.commit("feat: a without changelog")
        self.write("src/b.py")
        self.write("CHANGELOG.md", "# Changelog\n- b\n")
        self.commit("feat: b with changelog")
        res = self.run_tool("range", f"{self.base}..HEAD")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn(bad[:9], res.stdout)
        self.assertIn("src/a.py", res.stdout)
        self.assertNotIn("src/b.py", res.stdout)
        self.assertIn("1 of 2 commit(s)", res.stdout)

    def test_clean_range_and_waived_commit_pass(self) -> None:
        self.write("src/a.py")
        self.commit("feat: a\n\nDocs-impact: none (generated file, see the generator)")
        self.write("docs/x.md")
        self.commit("docs: x")
        self.assertEqual(self.run_tool("range", f"{self.base}..HEAD").returncode, 0)

    def test_merge_commits_are_skipped(self) -> None:
        self.git("checkout", "-q", "-b", "side")
        self.write("docs/s.md")
        self.commit("docs: side")
        self.git("checkout", "-q", "main")
        self.write("docs/m.md")
        self.commit("docs: main")
        self.git("merge", "-q", "--no-ff", "-m", "feat: merge side", "side")
        self.assertEqual(self.run_tool("range", f"{self.base}..HEAD").returncode, 0)

    def test_a_bad_range_is_a_usage_error(self) -> None:
        res = self.run_tool("range", "nope..HEAD")
        self.assertEqual(res.returncode, 2)
        self.assertIn("docs-impact:", res.stderr)


class SessionTests(GitCase):
    def test_sees_uncommitted_staged_and_untracked(self) -> None:
        self.write("README.md", "# edited\n")  # tracked, modified, excluded from the rule
        self.write("src/staged.py")
        self.stage("src/staged.py")
        self.write("src/untracked.py")
        res = self.run_tool("session", "--base", self.base)
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("[changelog]", res.stdout)
        self.assertIn("src/staged.py", res.stdout)
        self.assertIn("src/untracked.py", res.stdout)
        self.assertIn("maintaining-changelog-roadmap", res.stdout)
        self.assertNotIn("README.md", res.stdout)

    def test_sees_a_modified_tracked_file(self) -> None:
        self.write("src/app.py")
        base = self.commit("chore: app")
        self.write("src/app.py", "changed\n")
        self.assertEqual(self.run_tool("session", "--base", base).returncode, 1)

    def test_sees_commits_since_the_base_and_ignores_types(self) -> None:
        self.write("src/a.py")
        self.commit("chore: a")  # the type filter does not apply in session mode
        res = self.run_tool("session", "--base", self.base)
        self.assertEqual(res.returncode, 1)
        self.assertIn("src/a.py", res.stdout)

    def test_ignored_files_do_not_count(self) -> None:
        self.write(".gitignore", "build/\n")
        base = self.commit("chore: ignore build")
        self.write("build/out.py")
        self.assertEqual(self.run_tool("session", "--base", base).returncode, 0)

    def test_clean_session_and_satisfied_rule_pass(self) -> None:
        self.assertEqual(self.run_tool("session", "--base", self.base).returncode, 0)
        self.write("src/a.py")
        self.write("CHANGELOG.md", "# Changelog\n- a\n")  # untracked or modified, either counts
        self.assertEqual(self.run_tool("session", "--base", self.base).returncode, 0)

    def test_a_trailer_in_a_session_commit_waives(self) -> None:
        self.write("src/a.py")
        self.commit("feat: a\n\nDocs-impact: none (generated by the build, nothing to say)")
        self.write("src/b.py")
        self.assertEqual(self.run_tool("session", "--base", self.base).returncode, 0)

    def test_default_base_is_the_merge_base_with_the_base_branch(self) -> None:
        self.git("checkout", "-q", "-b", "work")
        self.write("src/a.py")
        self.commit("feat: a")
        res = self.run_tool("session")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("src/a.py", res.stdout)

    def test_an_unknown_base_is_a_usage_error(self) -> None:
        res = self.run_tool("session", "--base", "0" * 40)
        self.assertEqual(res.returncode, 2)
        self.assertIn("not a commit", res.stderr)

    def test_outside_a_repository(self) -> None:
        outside = self.tmp / "plain"
        outside.mkdir()
        self.assertEqual(self.run_tool("session", "--base", self.base, cwd=outside).returncode, 2)


class SnapshotTests(GitCase):
    """`session --snapshot`: only what changed after the snapshot counts."""

    def setUp(self) -> None:
        super().setUp()
        self.write("src/tracked.py", "v1\n")
        self.write("src/gone.py", "v1\n")
        self.base = self.commit("chore: tracked files")
        self.write("src/tracked.py", "v2\n")  # dirty before the session starts
        self.write("src/untracked.py", "u1\n")
        self.stage("src/untracked.py")
        self.write("src/loose.py", "l1\n")
        (self.repo / "src" / "gone.py").unlink()
        self.snap = self.tmp / "snapshot.json"
        res = self.run_tool("snapshot")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.snap.write_text(res.stdout, encoding="utf-8")

    def session(self, *extra: str) -> subprocess.CompletedProcess:
        return self.run_tool("session", "--base", self.base, "--snapshot", str(self.snap), *extra)

    def test_the_snapshot_lists_every_uncommitted_path_once_with_an_identity(self) -> None:
        self.write(".gitignore", "build/\n")
        self.write("build/out.py")
        data = json.loads(self.run_tool("snapshot").stdout)
        self.assertEqual(sorted(data["files"]), [".gitignore", "src/gone.py", "src/loose.py", "src/tracked.py", "src/untracked.py"])
        self.assertEqual(data["files"]["src/gone.py"], "deleted")
        self.assertEqual(data["files"]["src/tracked.py"], self.git("hash-object", "src/tracked.py"))

    def test_a_session_that_changed_nothing_is_not_reminded_of_earlier_work(self) -> None:
        res = self.session()
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))

    def test_the_same_tree_without_the_snapshot_still_reports_everything(self) -> None:
        res = self.run_tool("session", "--base", self.base)
        self.assertEqual(res.returncode, 1)
        for name in ("src/tracked.py", "src/untracked.py", "src/loose.py", "src/gone.py"):
            self.assertIn(name, res.stdout)

    def test_a_dirty_file_edited_further_is_reported(self) -> None:
        self.write("src/tracked.py", "v3\n")
        res = self.session()
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("src/tracked.py", res.stdout)
        self.assertNotIn("src/loose.py", res.stdout)

    def test_a_new_file_is_reported_and_earlier_ones_are_not(self) -> None:
        self.write("src/new.py")
        res = self.session()
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("src/new.py", res.stdout)
        self.assertNotIn("src/tracked.py", res.stdout)
        self.assertNotIn("src/untracked.py", res.stdout)

    def test_a_file_deleted_since_the_start_is_reported(self) -> None:
        (self.repo / "src" / "tracked.py").unlink()  # tracked, and dirty at the start
        res = self.session()
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("src/tracked.py", res.stdout)
        self.assertNotIn("src/gone.py", res.stdout)  # deleted at the start already

    def test_earlier_work_committed_unchanged_during_the_session_is_not_reported(self) -> None:
        self.commit("feat: the work that was already there")
        res = self.session()
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))

    def test_earlier_work_committed_and_edited_further_is_reported(self) -> None:
        self.write("src/tracked.py", "v3\n")
        self.commit("feat: more")
        res = self.session()
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("src/tracked.py", res.stdout)
        self.assertNotIn("src/loose.py", res.stdout)

    def test_the_snapshot_can_come_from_stdin(self) -> None:
        cmd = [sys.executable, str(SCRIPT), "--map", str(self.map_path), "session", "--base", self.base, "--snapshot", "-"]
        quiet = subprocess.run(cmd, cwd=self.repo, env=self.env, input=self.snap.read_text(encoding="utf-8"), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((quiet.returncode, quiet.stdout), (0, ""))
        self.write("src/new.py")
        loud = subprocess.run(cmd, cwd=self.repo, env=self.env, input=self.snap.read_text(encoding="utf-8"), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(loud.returncode, 1)
        self.assertIn("src/new.py", loud.stdout)

    def test_an_unusable_snapshot_falls_back_to_everything_and_says_so(self) -> None:
        good = self.run_tool("session", "--base", self.base)
        for bad in ("{nope", '{"version": 2, "files": {}}', '{"version": 1, "files": {"src/tracked.py": 5}}', "[]"):
            with self.subTest(bad=bad):
                self.snap.write_text(bad, encoding="utf-8")
                res = self.session()
                self.assertEqual((res.returncode, res.stdout), (good.returncode, good.stdout))
                self.assertIn("snapshot cannot be used", res.stderr)
        self.snap.unlink()
        res = self.session()
        self.assertEqual((res.returncode, res.stdout), (good.returncode, good.stdout))
        self.assertIn("snapshot cannot be used", res.stderr)

    def test_a_snapshot_outside_a_repository_is_a_usage_error(self) -> None:
        outside = self.tmp / "plain"
        outside.mkdir()
        self.assertEqual(self.run_tool("snapshot", cwd=outside).returncode, 2)


DOC_MAP = dict(MAP, documents={"records": ["docs/decisions/**"], "acknowledged": {"docs/ack.md": "a record of its time"}})


class NewDocumentTests(GitCase):
    def setUp(self) -> None:
        super().setUp()
        self.use_map(DOC_MAP)
        self.write("src/engine.py", "print('engine')\n" * 3)
        self.write("tools/a/util.py")
        self.write("tools/b/util.py")
        self.base = self.commit("chore: code")

    def session(self) -> subprocess.CompletedProcess:
        return self.run_tool("session", "--base", self.base)

    def asked(self, rel: str, text: str) -> bool:
        """Whether a session that adds this document is asked about it."""
        self.write(rel, text)
        res = self.session()
        self.assertIn(res.returncode, (0, 1), res.stderr)
        (self.repo / rel).unlink()
        self.assertEqual(res.returncode == 1, f"new document {rel} " in res.stdout, res.stdout)
        return res.returncode == 1

    def test_each_way_of_naming_code_is_asked(self) -> None:
        for text in ["see `src/engine.py`", "[the engine](../src/engine.py#main)", "執行engine.py即可", "run ./src/engine.py:12."]:
            self.assertTrue(self.asked("docs/guide.md", text), text)

    def test_each_condition_alone_silences_the_question(self) -> None:
        text = "see `src/engine.py`"
        self.assertTrue(self.asked("docs/guide.md", text))
        self.assertFalse(self.asked("docs/decisions/0001.md", text), "record folder")
        self.assertFalse(self.asked("docs/ack.md", text), "acknowledged")
        self.assertFalse(self.asked("docs/api.md", text), "a rule requires it")
        self.assertFalse(self.asked("docs/guide.txt", text), "not a document")
        for text in ["no code here", "see README.md", "see util.py", "see src/gone.py", "see https://example.com/engine.py"]:
            self.assertFalse(self.asked("docs/guide.md", text), text)

    def test_a_require_all_rule_also_covers(self) -> None:
        rule = {"id": "g", "when": {"paths": ["src/**"]}, "require_all": ["docs/guide.md"], "why": "because"}
        self.use_map(dict(DOC_MAP, rules=[rule]))
        self.assertFalse(self.asked("docs/guide.md", "see src/engine.py"))

    def test_old_documents_and_renames_are_not_new(self) -> None:
        self.write("docs/old.md", "see src/engine.py\n")
        self.base = self.commit("docs: old")
        self.write("docs/old.md", "see src/engine.py again\n")
        self.assertEqual(self.session().returncode, 0)
        os.rename(self.repo / "docs/old.md", self.repo / "docs/moved-by-hand.md")
        self.write("docs/moved-by-hand.md", "see src/engine.py\n")
        self.assertEqual(self.session().returncode, 0, "a plain move")
        self.git("add", "-A")
        self.assertEqual(self.session().returncode, 0, "a staged rename")
        self.assertNotIn("question", self.message_check("docs: move\n").stderr)

    def test_no_documents_key_means_no_question(self) -> None:
        self.use_map(MAP)
        self.write("docs/guide.md", "see src/engine.py\n")
        self.assertEqual(self.session().returncode, 0)
        self.stage("docs/guide.md")
        res = self.message_check("docs: guide\n")
        self.assertEqual((res.returncode, res.stderr), (0, ""))

    def test_commit_msg_and_range_ask_without_changing_the_status(self) -> None:
        self.write("docs/guide.md", "see src/engine.py\n")
        self.stage("docs/guide.md")
        res = self.message_check("docs: guide\n")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("docs/guide.md cites src/engine.py", res.stderr)
        self.write("src/more.py")
        self.stage("src/more.py")
        res = self.message_check("feat: more\n")
        self.assertEqual(res.returncode, 1)
        self.assertIn("docs/guide.md", res.stderr)
        self.commit("docs: guide")
        res = self.run_tool("range", f"{self.base}..HEAD")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("docs/guide.md cites src/engine.py", res.stderr)

    def test_session_lists_at_most_five_files_and_a_snapshot_hides_old_documents(self) -> None:
        names = [f"src/f{i}.py" for i in range(7)]
        for n in names:
            self.write(n)
        self.base = self.commit("chore: files")
        self.write("docs/before.md", "see src/engine.py\n")
        snap = self.tmp / "snap.json"
        snap.write_text(self.run_tool("snapshot").stdout, encoding="utf-8")
        self.write("docs/guide.md", " ".join(names))
        res = self.run_tool("session", "--base", self.base, "--snapshot", str(snap))
        self.assertEqual(res.returncode, 1)
        self.assertIn("src/f4.py (+2 more)", res.stdout)
        self.assertNotIn("src/f5.py", res.stdout)
        self.assertNotIn("docs/before.md", res.stdout)

    def test_documents_key_is_validated(self) -> None:
        for bad, needle in [
            ([], "documents: must be an object"),
            ({"record": []}, "unknown key 'record'"),
            ({"include": []}, "documents.include"),
            ({"records": ["a**b"]}, "documents.records"),
            ({"acknowledged": ["a.md"]}, "must be an object"),
            ({"acknowledged": {"a.md": "short"}}, "at least 10"),
            ({"acknowledged": {"/a.md": "long enough reason"}}, "from the repository root"),
        ]:
            self.use_map(dict(MAP, documents=bad))
            res = self.run_tool("check-map")
            self.assertEqual(res.returncode, 2, bad)
            self.assertIn(needle, res.stderr)


class AuditTests(GitCase):
    RULES = [
        {"id": "pair", "when": {"paths": ["src/**"]}, "require": ["docs/a.md", "docs/b.md"], "why": "w"},
        {"id": "dead", "when": {"paths": ["gone/**"]}, "require": ["docs/a.md"], "why": "w"},
    ]

    def setUp(self) -> None:
        super().setUp()
        self.use_map({"rules": self.RULES, "documents": {"records": ["records/**"], "acknowledged": {"docs/no-such.md": "was removed"}}})
        for rel in ("src/app.py", "lib/core.py", "docs/a.md", "docs/b.md"):
            self.write(rel)
        self.write("docs/free.md", "see src/app.py and lib/core.py\n")
        self.write("docs/loose.md", "see lib/core.py\n")
        self.write("records/r1.md", "see lib/core.py\n")
        self.commit("chore: files")
        for i in range(5):
            # src changes with only a.md following; lib/core.py and free.md always change together
            self.write("src/app.py", f"{i}\n")
            self.write("docs/a.md", f"{i}\n")
            self.commit(f"chore: app {i}")
            self.write("lib/core.py", f"{i}\n")
            self.write("docs/free.md", f"see src/app.py and lib/core.py {i}\n")
            self.commit(f"chore: core {i}")
        for i in range(3):
            self.write("src/app.py", f"w{i}\n")
            self.commit(f"chore: waived {i}\n\nDocs-impact: pair n/a (nothing to document)")
        for i in range(60):  # enough other commits that free.md is not a document that changes with everything
            self.git("commit", "-q", "--allow-empty", "-m", f"chore: filler {i}")

    def audit(self, *args: str) -> dict:
        res = self.run_tool("audit", "--json", *args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)["findings"]

    def test_each_finding(self) -> None:
        found = self.audit()
        self.assertEqual({(f["key"], f["glob"]) for f in found["dead_globs"]["items"]},
                         {("when.paths", "gone/**"), ("documents.acknowledged", "docs/no-such.md")})
        self.assertEqual([(f["document"], f["citations"]) for f in found["uncovered_documents"]["items"]],
                         [("docs/free.md", 2), ("docs/loose.md", 1)])
        self.assertEqual([(f["rule"], f["document"], f["fired"]) for f in found["unchanged_any_of"]["items"]],
                         [("pair", "docs/b.md", 5)])
        self.assertEqual(found["often_waived"]["items"], [{"rule": "pair", "waived": 3, "fired": 9}])
        self.assertEqual([(f["document"], f["file"], f["together"]) for f in found["unlinked_pairs"]["items"]],
                         [("docs/free.md", "lib/core.py", 6)])

    def test_thresholds_limit_and_commit_count(self) -> None:
        found = self.audit("--min-count", "7", "--min-waived", "4", "--limit", "1")
        self.assertEqual(found["unchanged_any_of"]["total"], 0)
        self.assertEqual(found["often_waived"]["total"], 0)
        self.assertEqual((found["uncovered_documents"]["total"], found["uncovered_documents"]["omitted"]), (2, 1))
        self.assertEqual(self.audit("--commits", "10")["often_waived"]["total"], 0)

    def test_text_output_and_errors(self) -> None:
        res = self.run_tool("audit", "--limit", "1")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("(+1 more", res.stdout)
        self.assertEqual(self.run_tool("audit", "--commits", "0").returncode, 2)
        self.use_map({"rules": "x"})
        self.assertEqual(self.run_tool("audit").returncode, 2)


class MapTests(GitCase):
    def bad(self, data: object, *needles: str) -> None:
        self.use_map(data)
        res = self.run_tool("check-map")
        self.assertEqual(res.returncode, 2, res.stdout)
        for n in needles:
            self.assertIn(n, res.stderr)

    def rule(self, **over: object) -> dict:
        r = {"id": "r", "when": {"paths": ["src/**"]}, "require": ["CHANGELOG.md"], "why": "because"}
        r.update(over)
        return r

    def test_valid_maps(self) -> None:
        self.assertEqual(self.run_tool("check-map").returncode, 0)
        only_all = self.rule(require_all=["a.md", "b.md"])
        del only_all["require"]
        self.use_map({"rules": [only_all]})
        self.assertEqual(self.run_tool("check-map").returncode, 0)
        self.bad({"rules": [self.rule(require=None)]}, "require: must be a list")

    def test_unknown_keys(self) -> None:
        self.bad({"rules": [self.rule()], "extra": 1}, "unknown key 'extra'")
        self.bad({"rules": [self.rule(colour="red")]}, "unknown key 'colour'")
        self.bad({"rules": [self.rule(when={"paths": ["a"], "path": ["b"]})]}, "unknown key 'path'")

    def test_missing_fields(self) -> None:
        r = self.rule()
        del r["why"]
        self.bad({"rules": [r]}, "why is required")
        r = self.rule()
        del r["id"]
        self.bad({"rules": [r]}, "id must be")
        r = self.rule()
        del r["require"]
        self.bad({"rules": [r]}, "needs require or require_all")
        r = self.rule()
        del r["when"]
        self.bad({"rules": [r]}, "when is required")
        self.bad({"rules": []}, "rules: must be a non-empty list")

    def test_bad_globs_are_named(self) -> None:
        self.bad({"rules": [self.rule(when={"paths": ["a**b"]})]}, "rules[0] (r).when.paths", "'**' must be a whole path segment")
        self.bad({"rules": [self.rule(require=["[abc"])]}, "unclosed '['")
        self.bad({"rules": [self.rule(when={"paths": ["a"], "exclude": ["x\\y"]})]}, "backslash")

    def test_ids_and_types(self) -> None:
        self.bad({"rules": [self.rule(), self.rule()]}, "duplicate id")
        self.bad({"rules": [self.rule(id="none")]}, "id must be")
        self.bad({"rules": [self.rule(when={"paths": ["a"], "types": ["Feat"]})]}, "when.types")
        self.bad({"trailer": "no good", "rules": [self.rule()]}, "trailer")

    def test_not_json_and_missing_file(self) -> None:
        self.map_path.write_text("{nope", encoding="utf-8")
        res = self.run_tool("check-map")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not valid JSON", res.stderr)
        res = self.run_tool("check-map", map_path=self.tmp / "missing.json")
        self.assertEqual(res.returncode, 2)
        self.assertIn("cannot read the map", res.stderr)

    def test_a_bad_map_blocks_every_mode(self) -> None:
        self.use_map({"rules": "x"})
        msg = self.tmp / "m.txt"
        msg.write_text("feat: x\n", encoding="utf-8")
        for args in (["commit-msg", str(msg)], ["range", "HEAD..HEAD"], ["session", "--base", self.base]):
            self.assertEqual(self.run_tool(*args).returncode, 2, args)

    def test_a_custom_trailer_name(self) -> None:
        self.use_map({"trailer": "Docs-skip", "rules": [self.rule()]})
        self.write("src/a.py")
        self.stage("src/a.py")
        self.assertEqual(self.message_check("feat: x\n\nDocs-impact: none (a long enough reason)\n").returncode, 1)
        self.assertEqual(self.message_check("feat: x\n\nDocs-skip: none (a long enough reason)\n").returncode, 0)

    def test_the_shipped_example_is_valid(self) -> None:
        res = self.run_tool("check-map", map_path=EXAMPLE)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_help_documents_the_modes(self) -> None:
        res = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0)
        for word in ("commit-msg", "range", "session", "audit", "check-map", "Docs-impact"):
            self.assertIn(word, res.stdout)


def node_supports_typescript(node: str) -> bool:
    res = subprocess.run([node, "-e", "process.exit(process.features.typescript ? 0 : 1)"], capture_output=True)
    return res.returncode == 0


class ExtensionTests(GitCase):
    """Runs assets/omp-extension/docs-impact.ts in node (type stripping) with fake omp events against a real
    repository holding the map and a copy of the script where the extension looks for them."""

    def setUp(self) -> None:
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("node is not installed")
        if not node_supports_typescript(self.node):
            self.skipTest("this node cannot run TypeScript files")
        if " " in sys.executable:
            self.skipTest("DOCS_IMPACT_PYTHON cannot name a Python path with spaces")
        super().setUp()
        self.script = self.repo / ".agents" / "skills" / "keeping-docs-consistent" / "scripts" / "docs_impact.py"
        self.script.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, self.script)
        shutil.copy(self.map_path, self.repo / ".agents" / "docs-impact.json")
        self.commit("chore: install docs-impact")
        self.ext = self.tmp / "docs-impact.mts"
        shutil.copy(EXTENSION, self.ext)

    def drive(self, steps: list, root: "Path | None" = None) -> dict:
        js = (
            "import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'; import { pathToFileURL } from 'node:url';"
            "import { join, dirname } from 'node:path'; import { execFileSync } from 'node:child_process';"
            "const { default: ext } = await import(pathToFileURL(process.env.DI_EXT).href);"
            "const h = {}; const logs = [];"
            "ext({ setLabel() {}, on(n, f) { h[n] = f; }, logger: { warn: (m) => logs.push(m) } });"
            "const ctx = { cwd: process.env.DI_ROOT }; const out = [];"
            "for (const s of JSON.parse(readFileSync(0, 'utf8'))) {"
            "  if (s.do === 'start') await h.session_start({ type: 'session_start' }, ctx);"
            "  else if (s.do === 'switch') await h.session_switch({ type: 'session_switch' }, ctx);"
            "  else if (s.do === 'write') { const p = join(ctx.cwd, s.path); mkdirSync(dirname(p), { recursive: true }); writeFileSync(p, s.text); }"
            "  else if (s.do === 'git') execFileSync('git', s.args, { cwd: ctx.cwd, stdio: 'ignore' });"
            "  else if (s.do === 'stop') out.push((await h.session_stop({ type: 'session_stop' }, ctx)) ?? null);"
            "}"
            "console.log(JSON.stringify({ out, logs }));"
        )
        env = {**self.env, "DI_EXT": str(self.ext), "DI_ROOT": str(root or self.repo), "DOCS_IMPACT_PYTHON": sys.executable}
        assert self.node is not None  # setUp skips without node
        res = subprocess.run([self.node, "--input-type=module", "-e", js], input=json.dumps(steps), capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_unmet_rules_continue_the_agent_with_the_list(self) -> None:
        r = self.drive([{"do": "start"}, {"do": "write", "path": "src/app.py", "text": "x\n"}, {"do": "stop"}])
        self.assertEqual(r["logs"], [])
        reply = r["out"][0]
        self.assertTrue(reply["continue"])
        text = reply["additionalContext"]
        self.assertIn("[changelog]", text)
        self.assertIn("src/app.py", text)
        self.assertIn("maintaining-changelog-roadmap", text)
        self.assertIn("Update these documents with the named skill, or explain in the final reply why a rule does not apply.", text)
        self.assertNotIn("decision", reply)  # never blocks

    def test_a_session_with_nothing_changed_returns_nothing(self) -> None:
        r = self.drive([{"do": "start"}, {"do": "stop"}])
        self.assertEqual((r["out"], r["logs"]), ([None], []))

    def test_changes_that_need_no_document_return_nothing(self) -> None:
        r = self.drive([{"do": "start"}, {"do": "write", "path": "docs/a.md", "text": "x\n"}, {"do": "stop"}])
        self.assertEqual((r["out"], r["logs"]), ([None], []))

    def test_work_committed_before_the_session_is_not_counted(self) -> None:
        self.write("src/old.py")
        self.commit("feat: before the session")
        r = self.drive([{"do": "start"}, {"do": "stop"}])
        self.assertEqual(r["out"], [None])

    def test_uncommitted_work_that_predates_the_session_is_not_counted(self) -> None:
        self.write("src/old.py", "v1\n")
        self.write("src/older.py", "v1\n")
        self.commit("chore: tracked")
        self.write("src/old.py", "v2\n")  # dirty when the session starts
        self.write("src/loose.py")
        r = self.drive([{"do": "start"}, {"do": "stop"}])
        self.assertEqual((r["out"], r["logs"]), ([None], []))

    def test_only_what_the_session_changed_is_listed(self) -> None:
        self.write("src/old.py", "v1\n")
        self.commit("chore: tracked")
        self.write("src/old.py", "v2\n")
        self.write("src/loose.py")
        r = self.drive([
            {"do": "start"},
            {"do": "write", "path": "src/old.py", "text": "v3\n"},  # a dirty file edited further
            {"do": "write", "path": "src/new.py", "text": "x\n"},  # a new file
            {"do": "stop"},
        ])
        text = r["out"][0]["additionalContext"]
        self.assertIn("src/old.py", text)
        self.assertIn("src/new.py", text)
        self.assertNotIn("src/loose.py", text)

    def test_earlier_work_committed_unchanged_during_the_session_is_not_counted(self) -> None:
        self.write("src/loose.py")
        r = self.drive([{"do": "start"}, {"do": "git", "args": ["add", "-A"]}, {"do": "git", "args": ["commit", "-q", "-m", "feat: earlier work"]}, {"do": "stop"}])
        self.assertEqual((r["out"], r["logs"]), ([None], []))

    def test_an_old_script_without_the_snapshot_mode_keeps_the_old_behaviour_and_logs_once(self) -> None:
        text = self.script.read_text(encoding="utf-8")
        self.script.write_text(text.replace('sub.add_parser("snapshot"', 'sub.add_parser("no-snapshot"'), encoding="utf-8")
        self.commit("chore: old script")
        self.write("src/loose.py")
        r = self.drive([{"do": "start"}, {"do": "stop"}, {"do": "stop"}])
        self.assertTrue(r["out"][0]["continue"])
        self.assertIn("src/loose.py", r["out"][0]["additionalContext"])
        self.assertEqual(len(r["logs"]), 1)
        self.assertIn("snapshot", r["logs"][0])

    def test_the_same_list_is_not_sent_twice_a_changed_list_is(self) -> None:
        r = self.drive([
            {"do": "start"},
            {"do": "write", "path": "src/app.py", "text": "x\n"},
            {"do": "stop"},
            {"do": "stop"},
            {"do": "write", "path": "api/v1.py", "text": "x\n"},
            {"do": "stop"},
            {"do": "stop"},
            {"do": "write", "path": "CHANGELOG.md", "text": "# Changelog\n- x\n"},
            {"do": "write", "path": "docs/api.md", "text": "x\n"},
            {"do": "stop"},
        ])
        out = r["out"]
        self.assertTrue(out[0]["continue"])
        self.assertIsNone(out[1])
        self.assertTrue(out[2]["continue"])
        self.assertIn("[api-docs]", out[2]["additionalContext"])
        self.assertIsNone(out[3])
        self.assertIsNone(out[4])  # everything is documented now

    def test_a_new_session_starts_from_the_work_as_it_is_then(self) -> None:
        r = self.drive([
            {"do": "start"},
            {"do": "write", "path": "src/app.py", "text": "x\n"},
            {"do": "stop"},
            {"do": "stop"},
            {"do": "switch"},  # /new: the uncommitted work of the first session predates this one
            {"do": "stop"},
            {"do": "write", "path": "src/more.py", "text": "x\n"},
            {"do": "stop"},
        ])
        self.assertTrue(r["out"][0]["continue"])
        self.assertIsNone(r["out"][1])
        self.assertIsNone(r["out"][2])
        self.assertIn("src/more.py", r["out"][3]["additionalContext"])
        self.assertNotIn("src/app.py", r["out"][3]["additionalContext"])

    def test_a_missing_script_returns_nothing_and_logs_once(self) -> None:
        self.script.unlink()
        r = self.drive([{"do": "start"}, {"do": "write", "path": "src/app.py", "text": "x\n"}, {"do": "stop"}, {"do": "stop"}])
        self.assertEqual(r["out"], [None, None])
        self.assertEqual(len(r["logs"]), 1)
        self.assertIn("docs-impact", r["logs"][0])

    def test_a_bad_map_returns_nothing_and_logs_once(self) -> None:
        (self.repo / ".agents" / "docs-impact.json").write_text("{nope", encoding="utf-8")
        r = self.drive([{"do": "start"}, {"do": "write", "path": "src/app.py", "text": "x\n"}, {"do": "stop"}, {"do": "stop"}])
        self.assertEqual(r["out"], [None, None])
        self.assertEqual(len(r["logs"]), 1)

    def test_no_git_repository_returns_nothing_and_logs_once(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        r = self.drive([{"do": "start"}, {"do": "stop"}, {"do": "stop"}], root=plain)
        self.assertEqual(r["out"], [None, None])
        self.assertEqual(len(r["logs"]), 1)


if __name__ == "__main__":
    unittest.main()
