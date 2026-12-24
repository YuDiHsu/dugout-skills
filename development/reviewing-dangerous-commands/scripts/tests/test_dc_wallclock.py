#!/usr/bin/env python3
"""Tests that the Claude Code hook answers within its own wall clock, whatever its model calls do: a `claude` that
leaves a child holding its pipes, an API that trickles, a hang inside the review.

Run:  python test_dc_wallclock.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

from dc_claudelib import ASK_CMD, BLOCK_CMD, JUDGE_CMD, HOOK, HookCase
from dc_testlib import DEMO, SCRIPTS, adapter_with

from dc_rules import claude as cc
from dc_rules import claude_judge


class Trickle(BaseHTTPRequestHandler):
    """Answers at one byte every half second: each socket operation succeeds well inside any timeout."""

    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("content-length", "0")))
        self.send_response(200)
        self.send_header("content-length", "40")
        self.end_headers()
        for _ in range(40):
            try:
                self.wfile.write(b" ")
                self.wfile.flush()
            except OSError:
                return
            time.sleep(0.5)

    def log_message(self, *args: Any) -> None:
        pass


class WallClockTests(HookCase):
    def orphaning_claude(self) -> dict[str, str]:
        """The environment of a run whose `claude` starts a child that keeps its pipes and exits: nothing can reach
        that child by the process tree, and reading to the end of the pipes would wait for it."""
        folder = self.root / "bin"
        folder.mkdir()
        pid_file = self.root / "orphan.pid"
        (folder / "orphan.py").write_text(
            "import subprocess, sys\n"
            "sys.stdin.read()\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], stdout=sys.stdout, stderr=sys.stderr)\n"
            f"open({str(pid_file)!r}, 'w', encoding='ascii').write(str(child.pid))\n",
            encoding="utf-8",
        )
        if os.name == "nt":
            (folder / "claude.cmd").write_text(f'@"{sys.executable}" "{folder / "orphan.py"}" %*\r\n', encoding="utf-8")
        else:
            exe = folder / "claude"
            exe.write_text(f"#!{sys.executable}\n" + (folder / "orphan.py").read_text(encoding="utf-8"), encoding="utf-8")
            exe.chmod(0o755)

        def end_orphan() -> None:
            try:
                os.kill(int(pid_file.read_text(encoding="ascii")), signal.SIGTERM)
                time.sleep(0.5)  # before the folder is removed: it was the orphan's working folder
            except (OSError, ValueError):
                pass

        self.addCleanup(end_orphan)
        return {"PATH": str(folder) + os.pathsep + os.environ["PATH"]}

    def test_a_pipe_an_orphan_holds_does_not_hold_the_call(self) -> None:
        env = {**os.environ, **self.orphaning_claude()}
        began = time.monotonic()
        with self.assertRaises(claude_judge.JudgeTimeout):
            claude_judge.explain_call(adapter_with(), "system", "prompt", "haiku", 2, env)
        self.assertLess(time.monotonic() - began, 10)

    def test_the_judge_call_of_the_hook_process_ends_at_its_timeout_and_the_process_exits(self) -> None:
        self.write_adapter({**DEMO, "judge": {"backend": "claude-cli", "timeout_seconds": 5}})
        env = self.orphaning_claude()
        began = time.monotonic()
        res = self.spawn("pre", self.payload(JUDGE_CMD), env)
        self.assertLess(time.monotonic() - began, 30)  # the orphan lives 60 seconds
        self.assertIn("the judge could not answer", json.loads(res.stdout)["systemMessage"])

    def test_an_api_that_trickles_is_left_at_the_timeout(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Trickle)
        server.daemon_threads = True
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_address[1]}"}
        began = time.monotonic()
        with self.assertRaises(claude_judge.JudgeTimeout):
            claude_judge.explain_call(adapter_with(judge={"backend": "api", "model": "m"}), "system", "prompt", "m", 2, env)
        self.assertLess(time.monotonic() - began, 6)

    def hung(self, patch: str, command: str, mode: str = "default") -> tuple[float, str]:
        """(seconds, stdout) of the hook as Claude Code starts it, its timeout set to 8 seconds and `patch` hanging."""
        wrapper = self.root / "wrap.py"
        wrapper.write_text(
            "import runpy, sys, time\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "from dc_rules import claude as cc\n"
            "cc.hook_timeout = lambda ad: 8\n"
            f"cc.{patch} = lambda *a, **k: time.sleep(60)\n"
            "sys.argv = ['claude_hook.py', 'pre']\n"
            f"runpy.run_path({str(HOOK)!r}, run_name='__main__')\n",
            encoding="utf-8",
        )
        payload = json.dumps(self.payload(command, mode=mode)).encode("utf-8")
        began = time.monotonic()
        res = subprocess.run([sys.executable, str(wrapper)], input=payload, capture_output=True, env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}, timeout=50)
        self.assertEqual(res.returncode, 0, res.stderr)
        return time.monotonic() - began, res.stdout.decode("utf-8")

    def test_a_hang_after_the_classifier_still_gives_one_answer_before_the_timeout(self) -> None:
        for patch, command, mode, want in (
            ("_explained", ASK_CMD, "default", "ask"),
            ("judge_call", JUDGE_CMD, "default", "ask"),
            ("judge_call", JUDGE_CMD, "dontAsk", "deny"),
            ("classify", ASK_CMD, "default", "ask"),
        ):
            seconds, out = self.hung(patch, command, mode)
            self.assertLess(seconds, 8, (patch, mode))
            decision = json.loads(out)["hookSpecificOutput"]  # json.loads refuses a second object
            self.assertEqual(decision["permissionDecision"], want, (patch, mode))
        # ended while the model was asked: nothing says the owner saw a prompt, so a later run records no approval
        state = self.root / cc.STATE_REL
        self.assertFalse(state.exists(), state.exists() and state.read_text(encoding="utf-8"))

    def test_the_clock_writes_one_answer_and_never_a_weaker_one(self) -> None:
        written: list[Any] = []
        ended: list[int] = []
        watch = cc.Watch(written.append, ended.append)
        watch.known = cc.unfinished("dialog", "the owner", "why")
        watch.expire()
        watch.answer(cc.NOOP)  # the review finishing late adds nothing
        self.assertEqual([o.output["hookSpecificOutput"]["permissionDecision"] for o in written], ["ask"])
        self.assertEqual(ended, [0])
        written.clear()
        watch = cc.Watch(written.append, ended.append)
        refused = cc.answer("deny", "no")
        watch.answer(refused)
        watch.expire()
        self.assertEqual(written, [refused])

    def test_an_answer_that_cannot_be_written_ends_with_exit_2(self) -> None:
        def broken(outcome: Any) -> None:
            raise OSError("closed")

        for emit in (lambda watch: watch.answer(cc.answer("deny", "no")), lambda watch: watch.expire()):
            ended: list[int] = []
            emit(cc.Watch(broken, ended.append))
            self.assertEqual(ended, [2])

    def test_time_that_runs_out_before_the_adapter_is_read_asks(self) -> None:
        outcomes: list[Any] = []
        watch = cc.Watch(outcomes.append, lambda code: None)
        adapter = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"

        def slow(path: Path) -> Any:
            watch.expire()  # the clock runs out while the adapter is read
            raise cc.AdapterError("late")

        with mock.patch.object(cc, "load_adapter", slow):
            cc.run("pre", self.payload(BLOCK_CMD), {}, self.root, adapter, SCRIPTS.parent, watch=watch)
        self.assertEqual(outcomes[0].output["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_a_block_is_known_as_soon_as_it_is_found(self) -> None:
        outcomes: list[Any] = []
        watch = cc.Watch(outcomes.append, lambda code: None)
        adapter = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        cc.run("pre", self.payload(BLOCK_CMD), {}, self.root, adapter, SCRIPTS.parent, watch=watch)
        watch.expire()
        self.assertEqual(outcomes[0].output["hookSpecificOutput"]["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
