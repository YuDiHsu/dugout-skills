#!/usr/bin/env python3
"""Tests for docs_impact_codex_hook.py, the Codex SessionStart and Stop hook (Python 3.9+, standard library).

Run:  python test_docs_impact_codex_hook.py
Every test works in a temporary git repository and a temporary state folder, and feeds the hook the event JSON of the
Codex hooks reference (`source` for SessionStart, `stop_hook_active` for Stop). The registered commands of
`assets/codex-hook/hooks.json` are run through the shell Codex uses (sh; PowerShell on Windows). Git tests are skipped
when git is missing. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import docs_impact_codex_hook as hook  # noqa: E402
from test_docs_impact_claude_hook import HookCase  # noqa: E402

HOOKS = HERE.parent / "assets" / "codex-hook" / "hooks.json"
INSTALLED = ".agents/skills/keeping-docs-consistent/scripts"


class CodexCase(HookCase):
    def event(self, name: str, **extra) -> bytes:
        data = {"session_id": "0199-codex", "transcript_path": None, "cwd": str(self.repo), "model": "m", "permission_mode": "default", "hook_event_name": name}
        data.update(extra)
        return json.dumps(data).encode("utf-8")

    def feed(self, payload: bytes, *extra: str, state=True):
        argv = [*(["--state-dir", str(self.state)] if state else []), *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = hook.main(argv, stdin=payload)
        return code, out.getvalue(), err.getvalue()

    def start(self, source: str = "startup", **extra):
        return self.feed(self.event("SessionStart", source=source, **extra))

    def stop(self, active: bool = False, **extra):
        return self.feed(self.event("Stop", turn_id="t1", stop_hook_active=active, last_assistant_message="Done.", **extra))


class OutputTests(CodexCase):
    def test_a_stop_with_unmet_rules_blocks_with_the_list_as_the_reason(self):
        self.assertEqual(self.start(), (0, "", ""))
        self.write("api/new.py")
        code, out, err = self.stop()
        self.assertEqual((code, err), (0, ""))
        data = json.loads(out)
        self.assertEqual(sorted(data), ["decision", "reason"])  # Codex's Stop has no hookSpecificOutput
        self.assertEqual(data["decision"], "block")
        for part in ("api-docs", "docs/api.md", "keeping-docs-consistent", "approves nothing"):
            self.assertIn(part, data["reason"])

    def test_a_session_that_changes_nothing_gets_nothing(self):
        self.assertEqual(self.start(), (0, "", ""))
        self.assertEqual(self.stop(), (0, "", ""))

    def test_the_continuation_is_never_blocked_again_and_the_same_list_is_sent_once(self):
        self.start()
        self.write("api/new.py")
        self.assertIn("block", self.stop()[1])
        self.assertEqual(self.stop(active=True), (0, "", ""))
        self.write("api/other.py")  # a changed list must not restart the loop on a continuation
        self.assertEqual(self.stop(active=True), (0, "", ""))
        self.assertIn("other.py", self.stop()[1])  # the next turn
        self.assertEqual(self.stop(), (0, "", ""))

    def test_resume_and_compact_keep_the_start_of_the_session_and_fork_does_not(self):
        self.write("api/early.py")
        self.start()
        self.write("api/mine.py")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "feat: api")
        for source in ("compact", "resume"):
            self.assertEqual(self.start(source), (0, "", ""), source)
        reason = json.loads(self.stop()[1])["reason"]
        self.assertIn("api/mine.py", reason)
        self.assertNotIn("api/early.py", reason)
        self.start("fork")
        self.assertEqual(self.stop(), (0, "", ""))

    def test_a_session_started_in_a_subfolder_reads_the_map_of_the_root_and_one_state(self):
        below = str(self.repo / "api")
        self.write("api/early.py")
        self.start(cwd=below)
        self.write("api/new.py")
        reason = json.loads(self.stop(cwd=below)[1])["reason"]
        self.assertIn("api/new.py", reason)
        self.assertNotIn("api/early.py", reason)
        self.assertEqual(len(self.states()), 1)
        self.assertEqual(self.stop(), (0, "", ""))  # from the root: the same state, the list already sent

    def test_without_a_state_dir_option_the_state_goes_to_a_codex_folder_of_the_temporary_folder(self):
        systmp = self.tmp / "systmp"
        systmp.mkdir()
        with mock.patch.object(hook.tempfile, "gettempdir", return_value=str(systmp)):
            self.assertEqual(self.feed(self.event("SessionStart", source="startup"), state=False), (0, "", ""))
        (folder,) = list(systmp.iterdir())
        self.assertEqual(folder.name, f"docs-impact-codex-{hook.shared.user_id()}")
        self.assertEqual(len(self.states(folder)), 1)


class FailureTests(CodexCase):
    def assert_silent(self, result):
        code, out, err = result
        self.assertEqual((code, out), (0, ""), err)

    def test_a_bad_map_a_bad_event_a_bad_option_and_a_bug_print_nothing_and_exit_0(self):
        self.start()
        self.write("api/new.py")
        self.assert_silent(self.feed(b"not json"))
        self.assert_silent(self.feed(b"[1]"))
        self.assert_silent(self.feed(self.event("Stop"), "--no-such-option"))
        with mock.patch.object(hook.shared, "handle", side_effect=RuntimeError("boom")):
            result = self.stop()
        self.assert_silent(result)
        self.assertIn("boom", result[2])
        (self.repo / ".agents" / "docs-impact.json").write_text("{not json", encoding="utf-8")
        self.assert_silent(self.stop())

    def test_a_folder_that_is_no_repository_prints_nothing(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.tmp)}):
            self.assert_silent(self.start(cwd=str(plain)))
            self.assert_silent(self.stop(cwd=str(plain)))


class RegisteredCommandTests(CodexCase):
    """The commands of the shipped hooks.json, run as Codex runs them, from a subfolder of an installed project whose
    path is not ASCII (PowerShell must read git's UTF-8 answer)."""

    def setUp(self) -> None:
        super().setUp()
        if os.name == "nt":
            self.shell = shutil.which("pwsh") or shutil.which("powershell")
            self.key, self.flags = "commandWindows", ["-NoProfile", "-Command"]
        else:
            self.shell, self.key, self.flags = shutil.which("sh"), "command", ["-c"]
        if not self.shell:
            self.skipTest("no shell to run the registered command")
        self.repo = self.repo.rename(self.tmp / "專案 資料夾")
        target = self.repo / INSTALLED
        target.mkdir(parents=True)
        for name in ("docs_impact.py", "docs_impact_claude_hook.py", "docs_impact_codex_hook.py"):
            shutil.copy(HERE / name, target / name)
        systmp = self.tmp / "systmp"
        systmp.mkdir()
        self.env.update(TMPDIR=str(systmp), TMP=str(systmp), TEMP=str(systmp))
        self.hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]

    def command(self, name: str, **extra):
        (entry,) = self.hooks[name][0]["hooks"]
        assert self.shell is not None  # setUp skips without the shell
        res = subprocess.run([self.shell, *self.flags, entry[self.key]], input=self.event(name, cwd=str(self.repo / "api"), **extra), cwd=self.repo / "api", env=self.env, capture_output=True, timeout=60)
        return res.returncode, res.stdout.decode("utf-8").strip()

    def test_the_commands_remind_once_and_add_no_file_to_the_project(self):
        self.assertEqual(self.command("SessionStart", source="startup"), (0, ""))
        self.write("api/new.py")
        code, out = self.command("Stop", stop_hook_active=False)
        self.assertEqual((code, json.loads(out)["decision"]), (0, "block"))
        self.assertEqual(self.command("Stop", stop_hook_active=True), (0, ""))
        self.assertEqual(list((self.repo / INSTALLED).glob("__pycache__")), [])

    def test_a_missing_script_exits_0_and_never_the_2_that_continues_a_turn(self):
        shutil.rmtree(self.repo / INSTALLED)
        for name in ("SessionStart", "Stop"):
            self.assertEqual(self.command(name, stop_hook_active=False), (0, ""), name)


if __name__ == "__main__":
    unittest.main()
