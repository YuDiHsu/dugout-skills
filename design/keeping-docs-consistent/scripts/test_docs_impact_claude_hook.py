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


def clean_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    return env


class HookCase(unittest.TestCase):
    def setUp(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        self.tmp = Path(tempfile.mkdtemp(prefix="di-claude-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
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

    def feed(self, payload: bytes, *extra: str):
        argv = ["--project-dir", str(self.repo), "--state-dir", str(self.state), *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = hook.main(argv, stdin=payload)
        return code, out.getvalue(), err.getvalue()

    def start(self, source: str = "startup"):
        return self.feed(self.event("SessionStart", source=source, model="claude-opus-5"))

    def stop(self, active: bool = False):
        return self.feed(self.event("Stop", stop_hook_active=active, last_assistant_message="Done.", background_tasks=[], session_crons=[]))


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
        first = json.loads((self.state / "abc123.json").read_text(encoding="utf-8"))["base"]
        self.write("api/new.py")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: api")
        self.start("resume")
        self.assertEqual(json.loads((self.state / "abc123.json").read_text(encoding="utf-8"))["base"], first)
        self.assertIn("api-docs", self.stop()[1])
        self.start("clear")
        self.assertEqual(json.loads((self.state / "abc123.json").read_text(encoding="utf-8"))["base"], self.git("rev-parse", "HEAD"))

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
        self.assertEqual(sorted(p.suffix for p in self.state.iterdir()), [".json", ".json"])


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
    def test_the_snippet_registers_both_events_and_points_at_this_script(self):
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        for event in ("SessionStart", "Stop"):
            (handler,) = data["hooks"][event][0]["hooks"]
            self.assertEqual(handler["type"], "command")
            (arg,) = handler["args"]
            prefix = "${CLAUDE_PROJECT_DIR}/.agents/skills/keeping-docs-consistent/"
            self.assertTrue(arg.startswith(prefix), arg)
            self.assertTrue((HERE.parent / arg[len(prefix):]).is_file(), arg)


if __name__ == "__main__":
    unittest.main()
