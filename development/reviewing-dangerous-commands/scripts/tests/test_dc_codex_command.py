#!/usr/bin/env python3
"""Tests for the commands `codex-settings` registers in hooks.json, started as Codex starts them: the PowerShell form
(`commandWindows`) in PowerShell and the POSIX form (`command`) in sh, with a stub in the hook script's place. Codex runs
a call when a hook fails, so the `pre` command must turn every failure into exit 2; the session may start in a subfolder,
and the project folder may have a name that is not ASCII.

Run:  python test_dc_codex_command.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Callable

from dc_testlib import DEMO, dc, remove_tree

from dc_rules import codex as cx

SKILL_REL = ".agents/skills/reviewing-dangerous-commands"
STUB = '''import json, os, sys
mode = os.environ.get("STUB_MODE", "ok")
data = sys.stdin.buffer.read().decode("utf-8")
if mode == "crash":
    raise RuntimeError("boom")
if mode == "refuse":
    sys.stderr.write("stub: refused\\n")
    sys.exit(2)
if mode == "odd":
    sys.exit(3)
print(json.dumps({"event": sys.argv[1], "root": sys.argv[sys.argv.index("--root") + 1], "stdin": json.loads(data)}))
'''
EVENT = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "echo \u524a\u9664 'x' \"y\""}}
BLOCKED = "danger-review: the review hook did not run or failed"


def real_sh() -> str | None:
    """A POSIX sh of this machine; on Windows not the launcher of the Linux subsystem, which is another machine."""
    path = shutil.which("sh")
    return None if path and os.name == "nt" and ("windowsapps" in path.lower() or "system32" in path.lower()) else path


class CommandCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="dr-codex-cmd-")).resolve()
        self.addCleanup(remove_tree, self.tmp)
        self.project = self.tmp / "\u5c08\u6848 caf\u00e9"  # a folder name with Chinese, a space and an accent
        self.sub = self.project / "src" / "deep"
        self.sub.mkdir(parents=True)
        self.hook = self.project / SKILL_REL / "scripts" / "codex_hook.py"
        self.hook.parent.mkdir(parents=True)
        self.hook.write_text(STUB, encoding="utf-8")
        (self.project / ".codex").mkdir()
        (self.project / ".codex" / "hooks.json").write_text("{}", encoding="utf-8")
        block = cx.settings_block(dc.validate_adapter(DEMO), SKILL_REL)["hooks"]
        self.handlers = {event: block[name][0]["hooks"][0] for event, name in (("pre", "PreToolUse"), ("permission", "PermissionRequest"), ("post", "PostToolUse"), ("prompt", "UserPromptSubmit"))}

    def check_all(self, start: Callable[..., subprocess.CompletedProcess]) -> None:
        """`start(event, mode, cwd, path)` runs one registered command; the same expectations hold in every shell."""
        ok = start("pre", "ok", self.sub)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        said = json.loads(ok.stdout)  # one JSON object and nothing else
        self.assertEqual((said["event"], said["stdin"]), ("pre", EVENT))  # the event reached the script unchanged
        self.assertEqual(Path(said["root"]), self.project)  # found from a subfolder, with its name intact
        copy = self.sub / SKILL_REL / "scripts" / "codex_hook.py"  # a stray copy of the script nearer to the session is not run
        copy.parent.mkdir(parents=True)
        copy.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
        self.assertEqual(Path(json.loads(start("pre", "ok", self.sub).stdout)["root"]), self.project)
        copy.write_text(STUB, encoding="utf-8")
        (self.sub / ".codex").mkdir()
        (self.sub / ".codex" / "hooks.json").write_text("{}", encoding="utf-8")  # a project inside the project: its own hook and adapter
        self.assertEqual(Path(json.loads(start("pre", "ok", self.sub).stdout)["root"]), self.sub)
        refused = start("pre", "refuse", self.project)
        self.assertEqual((refused.returncode, refused.stdout), (2, b""))
        self.assertIn(b"stub: refused", refused.stderr)
        self.assertNotIn(BLOCKED.encode(), refused.stderr)  # the script's own exit 2 passes as it is
        for mode in ("crash", "odd"):
            failed = start("pre", mode, self.sub)
            self.assertEqual(failed.returncode, 2, (mode, failed.stderr))  # exit 1 and exit 3 would let the call run
            self.assertIn(BLOCKED.encode(), failed.stderr, mode)
        lost = start("pre", "ok", self.tmp)  # no hook script in this folder or above it
        self.assertEqual((lost.returncode, lost.stdout), (2, b""))
        self.assertIn(BLOCKED.encode(), lost.stderr)
        for event in ("permission", "post", "prompt"):
            done = start(event, "ok", self.sub)
            self.assertEqual((done.returncode, json.loads(done.stdout)["event"]), (0, event))
        self.assertNotEqual(start("post", "crash", self.sub).returncode, 2)  # the other events block nothing
        self.assertEqual(start("post", "ok", self.tmp).stdout, b"")


@unittest.skipUnless(os.name == "nt", "the PowerShell form is the Windows command")
class PowerShellTests(CommandCase):
    def start(self, shell: str, event: str, mode: str, cwd: Path, path: str | None = None) -> subprocess.CompletedProcess:
        env = {**os.environ, "STUB_MODE": mode, **({"PATH": path} if path is not None else {})}
        return subprocess.run([shell, "-NoProfile", "-Command", self.handlers[event]["commandWindows"]], input=json.dumps(EVENT).encode("utf-8"), capture_output=True, cwd=cwd, env=env, timeout=120)

    def test_powershell_7_runs_the_commands_as_registered(self) -> None:
        shell = shutil.which("pwsh")
        if not shell:
            self.skipTest("PowerShell 7 (pwsh), which Codex starts hooks with on Windows, is not installed")
        self.check_all(lambda event, mode, cwd: self.start(shell, event, mode, cwd))
        empty = self.tmp / "empty-path"
        empty.mkdir()
        gone = self.start(shell, "pre", "ok", self.sub, str(empty))  # no `py` launcher to start
        self.assertEqual((gone.returncode, gone.stdout), (2, b""))
        self.assertIn(BLOCKED.encode(), gone.stderr)

    def test_windows_powershell_reads_the_same_text(self) -> None:
        shell = shutil.which("powershell")
        if not shell:
            self.skipTest("Windows PowerShell is not installed")
        ok = self.start(shell, "pre", "ok", self.sub)
        self.assertEqual((ok.returncode, Path(json.loads(ok.stdout)["root"])), (0, self.project), ok.stderr)
        self.assertEqual(self.start(shell, "pre", "crash", self.sub).returncode, 2)


class PosixTests(CommandCase):
    def test_sh_runs_the_commands_as_registered(self) -> None:
        sh = real_sh()
        if not sh:
            self.skipTest("no POSIX sh on this machine")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        if os.name == "nt":  # no `python3` on Windows: give the command one that starts this interpreter
            launcher = bin_dir / "python3"
            launcher.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
            path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        else:
            path = os.environ["PATH"]

        def start(event: str, mode: str, cwd: Path, path: str = path) -> subprocess.CompletedProcess:
            env = {**os.environ, "STUB_MODE": mode, "PATH": path}
            env.pop("MSYS_NO_PATHCONV", None)  # Git's sh turns /tmp/... into a Windows path for Python unless this is set
            return subprocess.run([sh, "-c", self.handlers[event]["command"]], input=json.dumps(EVENT).encode("utf-8"), capture_output=True, cwd=cwd, env=env, timeout=120)

        self.check_all(start)
        if os.name != "nt":
            os.symlink(sh, bin_dir / "sh")  # a PATH that holds sh and no python3
            gone = start("pre", "ok", self.sub, str(bin_dir))
            self.assertEqual((gone.returncode, gone.stdout), (2, b""))
            self.assertIn(BLOCKED.encode(), gone.stderr)

    def test_a_skill_path_that_cannot_be_written_in_a_command_is_refused(self) -> None:
        for bad in ("a'b", "a\"b", "a$b", "a`b", "a;b", "a\\b"):
            with self.assertRaises(ValueError, msg=bad):
                cx.hook_commands("pre", bad)
        self.assertTrue(cx.hook_commands("pre", "tools/my skills/reviewing-dangerous-commands"))


if __name__ == "__main__":
    unittest.main()
