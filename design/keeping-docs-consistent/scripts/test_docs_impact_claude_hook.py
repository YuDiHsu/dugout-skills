#!/usr/bin/env python3
"""Tests for docs_impact_claude_hook.py, the Claude Code SessionStart and Stop hook (Python 3.9+, standard library).

Run:  python test_docs_impact_claude_hook.py
Every test works in a temporary git repository and a temporary state folder, and feeds the hook the event JSON the
Claude Code hooks reference documents (common fields, `source` for SessionStart, `stop_hook_active` for Stop). The git
tests are skipped when git is missing. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import docs_impact_claude_hook as hook  # noqa: E402

SCRIPT = HERE / "docs_impact_claude_hook.py"
SETTINGS = HERE.parent / "assets" / "claude-hook" / "settings.json"

MAP = {
    "rules": [
        {"id": "api-docs", "when": {"paths": ["api/**"]}, "require": ["docs/api.md"], "why": "the API reference describes the endpoints", "skill": "keeping-docs-consistent"},
    ],
}


def make_link(link: Path, target: Path) -> None:
    """A directory junction (`mklink /J` through cmd) on Windows, a symbolic link elsewhere; skip where neither works."""
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        res = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise unittest.SkipTest(f"mklink /J is not available here: {res.stdout.strip()} {res.stderr.strip()}")
        return
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        raise unittest.SkipTest(f"symbolic links cannot be created here: {exc}")


def clean_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    return env


class HookCase(unittest.TestCase):
    def setUp(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        folder = tempfile.TemporaryDirectory(prefix="di-claude-")  # its cleanup removes git's read-only objects on Windows too
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.repo, self.state = self.tmp / "repo", self.tmp / "state"
        self.repo.mkdir()
        self.env = clean_env()
        self.git("init", "-q", "-b", "main")
        self.git("config", "commit.gpgsign", "false")
        self.write(".agents/docs-impact.json", json.dumps(MAP))
        self.write("docs/api.md", "# api\n")
        self.write("api/old.py", "x = 0\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: start")

    def git(self, *args: str) -> str:
        res = subprocess.run(["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"git {args}: {res.stderr}")
        return res.stdout.strip()

    def write(self, rel: str, text: str = "x\n") -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def event(self, name: str, **extra) -> bytes:
        data = {"session_id": "abc123", "transcript_path": "/x/abc123.jsonl", "cwd": str(self.repo), "permission_mode": "default", "hook_event_name": name}
        data.update(extra)
        return json.dumps(data).encode("utf-8")

    def feed(self, payload: bytes, *extra: str, state=True):
        argv = ["--project-dir", str(self.repo), *(["--state-dir", str(self.state)] if state else []), *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = hook.main(argv, stdin=payload)
        return code, out.getvalue(), err.getvalue()

    def start(self, source: str = "startup", **kw):
        return self.feed(self.event("SessionStart", source=source, model="claude-opus-5"), **kw)

    def stop(self, active: bool = False, **kw):
        return self.feed(self.event("Stop", stop_hook_active=active, last_assistant_message="Done.", background_tasks=[], session_crons=[]), **kw)

    def states(self, folder=None):
        return sorted((folder or self.state).glob("*.json"))

    def only_state(self, folder=None):
        (path,) = self.states(folder)
        return json.loads(path.read_text(encoding="utf-8"))


class StopTests(HookCase):
    def test_a_stop_with_unmet_rules_asks_claude_to_continue_with_the_list(self):
        self.start()
        self.write("api/new.py", "y = 1\n")
        code, out, err = self.stop()
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(data["hookSpecificOutput"]["hookEventName"], "Stop")
        text = data["hookSpecificOutput"]["additionalContext"]
        self.assertIn("api-docs", text)
        self.assertIn("docs/api.md", text)
        self.assertIn("keeping-docs-consistent", text)
        self.assertNotIn("decision", data)  # feedback, never a block

    def test_the_same_list_is_sent_once_and_a_changed_one_again(self):
        self.start()
        self.write("api/new.py")
        self.assertNotEqual(self.stop()[1], "")
        self.assertEqual(self.stop(active=True)[1], "")
        self.write("api/other.py")
        self.assertIn("other.py", self.stop()[1])

    def test_a_stop_with_the_document_updated_or_nothing_changed_prints_nothing(self):
        self.start()
        self.assertEqual(self.stop()[1:], ("", ""))
        self.write("api/new.py")
        self.write("docs/api.md", "# api\nnew endpoint\n")
        self.assertEqual(self.stop()[1:], ("", ""))

    def test_changes_made_before_the_session_started_do_not_count_once_they_are_committed(self):
        self.write("api/early.py")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: before the session")
        self.start()
        self.assertEqual(self.stop()[1:], ("", ""))
        self.write("api/late.py")
        self.assertIn("late.py", self.stop()[1])

    def test_a_waiver_trailer_of_a_commit_made_during_the_session_silences_the_reminder(self):
        self.start()
        self.write("api/new.py")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: api\n\nDocs-impact: api-docs n/a (the endpoint is internal, no reader sees it)")
        self.assertEqual(self.stop()[1:], ("", ""))

    def test_without_session_start_the_check_starts_at_the_merge_base(self):
        self.write("api/new.py")
        code, out, err = self.stop()
        self.assertEqual(code, 0)
        self.assertIn("api-docs", out)

    def test_resume_keeps_the_remembered_head_and_clear_replaces_it(self):
        self.start()
        first = self.only_state()["base"]
        self.write("api/new.py")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: api")
        self.start("resume")
        self.assertEqual(self.only_state()["base"], first)
        self.assertIn("api-docs", self.stop()[1])
        self.start("clear")
        self.assertEqual(self.only_state()["base"], self.git("rev-parse", "HEAD"))

    def test_it_fails_open_and_says_why_on_stderr(self):
        self.start()
        self.write("api/new.py")
        (self.repo / ".agents" / "docs-impact.json").write_text("{not json", encoding="utf-8")
        code, out, err = self.stop()
        self.assertEqual((code, out), (0, ""))
        self.assertIn("exit status 2", err)
        code, out, err = self.feed(b"not json at all")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("not a JSON object", err)
        self.assertEqual(self.feed(self.event("Notification"))[:2], (0, ""))

    def test_two_sessions_keep_separate_state(self):
        self.start()
        self.write("api/new.py")
        self.assertNotEqual(self.stop()[1], "")
        other = json.loads(self.event("Stop", stop_hook_active=False).decode("utf-8"))
        other["session_id"] = "other/../session"
        code, out, err = self.feed(json.dumps(other).encode("utf-8"))
        self.assertIn("api-docs", out)  # not deduplicated against the first session
        self.assertEqual(len(self.states()), 2)
        self.assertEqual(sorted(p.suffix for p in self.state.iterdir()), [".json", ".json"])  # no temporary file is left behind


class SnapshotTests(HookCase):
    """Only what the session changed is listed: uncommitted work that was there at the start is not."""

    def setUp(self):
        super().setUp()
        self.write("api/old.py", "x = 1\n")  # dirty before the session starts
        self.write("api/loose.py", "l = 1\n")

    def test_a_session_that_edits_nothing_gets_no_reminder_although_the_tree_is_dirty(self):
        self.start()
        self.assertEqual(self.stop(), (0, "", ""))

    def test_a_dirty_file_edited_further_is_listed_and_the_others_are_not(self):
        self.start()
        self.write("api/old.py", "x = 2\n")
        text = json.loads(self.stop()[1])["hookSpecificOutput"]["additionalContext"]
        self.assertIn("api/old.py", text)
        self.assertNotIn("api/loose.py", text)

    def test_a_new_file_is_listed(self):
        self.start()
        self.write("api/new.py")
        text = json.loads(self.stop()[1])["hookSpecificOutput"]["additionalContext"]
        self.assertIn("api/new.py", text)
        self.assertNotIn("api/old.py", text)

    def test_earlier_work_committed_unchanged_during_the_session_is_not_listed(self):
        self.start()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: the earlier work")
        self.assertEqual(self.stop(), (0, "", ""))

    def test_resume_and_compact_keep_the_snapshot_and_startup_clear_and_fork_take_a_new_one(self):
        self.start()
        self.write("api/mine.py")
        for source in ("resume", "compact"):
            self.start(source)
            self.assertNotIn("api/mine.py", self.only_state()["snapshot"]["files"], source)
        self.assertIn("api/mine.py", self.stop()[1])
        for source in ("startup", "clear", "fork"):
            self.start(source)
            self.assertEqual(self.stop(), (0, "", ""), source)  # api/mine.py is earlier work now
            self.write("api/mine.py", f"changed by {source}\n")
            self.assertIn("api/mine.py", self.stop()[1], source)

    def test_a_state_without_a_snapshot_keeps_the_old_behaviour(self):
        self.start()
        path = self.states()[0]
        state = json.loads(path.read_text(encoding="utf-8"))
        del state["snapshot"]
        path.write_text(json.dumps(state), encoding="utf-8")
        text = json.loads(self.stop()[1])["hookSpecificOutput"]["additionalContext"]
        self.assertIn("api/old.py", text)
        self.assertIn("api/loose.py", text)

    def test_a_snapshot_that_cannot_be_taken_says_so_and_everything_is_listed(self):
        with mock.patch.object(hook, "SCRIPT", self.tmp / "missing.py"):
            code, out, err = self.start()
        self.assertEqual((code, out), (0, ""))
        self.assertIn("snapshot", err)
        self.assertNotIn("snapshot", self.only_state())
        self.assertIn("api/old.py", self.stop()[1])

    def test_a_damaged_snapshot_in_the_state_lists_everything(self):
        self.start()
        path = self.states()[0]
        state = json.loads(path.read_text(encoding="utf-8"))
        state["snapshot"] = {"version": 1, "files": {"api/old.py": 5}}
        path.write_text(json.dumps(state), encoding="utf-8")
        code, out, err = self.stop()
        self.assertEqual(code, 0)
        self.assertIn("api/old.py", out)


class StateTests(HookCase):
    def test_an_unsaveable_state_cannot_make_the_same_list_come_back_on_every_stop(self):
        blocked = self.tmp / "not-a-folder"
        blocked.write_text("a file where the state folder should be\n", encoding="utf-8")
        self.write("api/new.py")
        args = ("--state-dir", str(blocked))
        first = self.feed(self.event("Stop", stop_hook_active=False), *args, state=False)
        self.assertIn("api-docs", first[1])  # not yet continuing: the reminder is still given
        for _ in range(2):
            code, out, err = self.feed(self.event("Stop", stop_hook_active=True), *args, state=False)
            self.assertEqual((code, out), (0, ""))
            self.assertIn("state", err)

    def test_a_state_that_cannot_be_written_but_is_not_a_repeat_still_reminds_once_when_not_continuing(self):
        # a read-only target name: replacing it fails, the first Stop (not continuing) still reminds
        self.start()
        self.write("api/new.py")
        with mock.patch.object(hook.os, "replace", side_effect=OSError("denied")):
            code, out, err = self.stop()
            self.assertIn("api-docs", out)
            self.assertIn("could not save", err)
            code, out, err = self.stop(active=True)
        self.assertEqual(out, "")
        self.assertEqual([p.name for p in self.state.iterdir() if p.name.startswith(".state-")], [])  # the temporary file is removed

    def test_the_session_scratch_folder_of_the_event_holds_the_state(self):
        scratch = self.tmp / "scratch"
        scratch.mkdir()
        payload = json.loads(self.event("SessionStart", source="startup").decode("utf-8"))
        payload["scratchpad_dir"] = str(scratch)
        code, out, err = self.feed(json.dumps(payload).encode("utf-8"), state=False)
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertEqual(len(self.states(scratch / "docs-impact")), 1)
        self.assertFalse(self.state.exists())

    def test_without_a_scratch_folder_the_state_goes_to_a_per_user_folder_of_the_temporary_folder(self):
        systmp = self.tmp / "systmp"
        systmp.mkdir()
        with mock.patch.object(hook.tempfile, "gettempdir", return_value=str(systmp)):
            self.assertEqual(self.start(state=False)[1:], ("", ""))
        (folder,) = list(systmp.iterdir())
        self.assertEqual(folder.name, f"docs-impact-claude-{hook.user_id()}")
        self.assertEqual(len(self.states(folder)), 1)
        if hasattr(os, "getuid"):
            self.assertEqual(os.lstat(str(folder)).st_mode & 0o077, 0)

    def test_the_same_session_id_in_two_projects_keeps_two_states(self):
        self.start()
        other = self.tmp / "other-project"
        argv = ["--project-dir", str(other), "--state-dir", str(self.state)]
        out_, err_ = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_), contextlib.redirect_stderr(err_):
            hook.main(argv, stdin=self.event("SessionStart", source="startup"))
        self.assertEqual(len(self.states()), 2)

    def test_a_folder_of_another_owner_is_not_used(self):
        folder = self.tmp / "theirs"
        folder.mkdir()
        mine = os.lstat(str(folder)).st_uid
        with mock.patch.object(os, "getuid", lambda: mine + 1, create=True), contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(hook.private_dir(folder))
        if hasattr(os, "getuid"):
            folder.chmod(0o755)  # open to others
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(hook.private_dir(folder))
            folder.chmod(0o700)
            self.assertEqual(hook.private_dir(folder), folder)

    def test_a_linked_state_folder_is_refused(self):
        if os.name == "nt" and not hasattr(os.path, "isjunction"):
            self.skipTest("this Python (before 3.12) cannot tell a junction from a folder on Windows")
        linked = self.tmp / "linked-folder"
        make_link(linked, self.tmp / "link-target")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(hook.private_dir(linked))

    def test_a_state_file_that_is_a_link_is_ignored_and_replaced_not_followed(self):
        victim = self.tmp / "victim.txt"
        victim.write_text("keep me\n", encoding="utf-8")
        self.state.mkdir()
        path = hook.state_file(self.state, str(self.repo), "abc123")
        try:
            os.symlink(str(victim), str(path))
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symbolic links cannot be created here: {exc}")
        self.assertEqual(hook.load_state(path), {})
        self.start()
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep me\n")
        self.assertFalse(path.is_symlink())
        self.assertIn("base", self.only_state())


class CommandLineTests(HookCase):
    def test_the_script_runs_as_a_command_with_the_event_on_stdin(self):
        self.write("api/new.py")
        env = dict(self.env, CLAUDE_PROJECT_DIR=str(self.repo))
        res = subprocess.run([sys.executable, str(SCRIPT), "--state-dir", str(self.state)], input=self.event("Stop", stop_hook_active=False), capture_output=True, env=env, cwd=str(self.tmp))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("docs/api.md", json.loads(res.stdout.decode("utf-8"))["hookSpecificOutput"]["additionalContext"])

    def test_help_does_not_read_stdin(self):
        res = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        self.assertEqual(res.returncode, 0)
        self.assertIn("Stop", res.stdout)


class SettingsSnippet(unittest.TestCase):
    PREFIX = "${CLAUDE_PROJECT_DIR}/.claude/skills/keeping-docs-consistent/"

    def handlers(self, name):
        data = json.loads((SETTINGS.parent / name).read_text(encoding="utf-8"))
        return {event: data["hooks"][event][0]["hooks"] for event in ("SessionStart", "Stop")}

    def test_the_snippets_register_both_events_and_point_at_this_script_in_the_claude_skills_folder(self):
        for name, launcher, lead in (("settings.json", "python3", []), ("settings.windows.json", "py", ["-3"])):
            for event, (handler,) in self.handlers(name).items():
                self.assertEqual((handler["type"], handler["command"]), ("command", launcher), (name, event))
                self.assertEqual(handler["args"][: len(lead)], lead, (name, event))
                (arg,) = handler["args"][len(lead):]
                self.assertTrue(arg.startswith(self.PREFIX), arg)
                self.assertTrue((HERE.parent / arg[len(self.PREFIX):]).is_file(), arg)

    def test_the_windows_snippet_differs_from_the_other_only_in_the_launcher(self):
        posix, windows = self.handlers("settings.json"), self.handlers("settings.windows.json")
        for event in posix:
            a, b = dict(posix[event][0]), dict(windows[event][0])
            a.pop("command")
            b.pop("command")
            a["args"], b["args"] = a["args"], b["args"][1:]
            self.assertEqual(a, b, event)


if __name__ == "__main__":
    unittest.main()
