"""Fixtures of the live Codex test: a stand-in for the model's API, a driver of `codex app-server`, and a temporary
project with the skill installed and registered the way `codex-settings` says.

No login and no model: Codex is pointed at a local server that answers each request with the next tool call of a script,
and the driver answers Codex's approval requests as the owner would. Everything else is the real Codex: its hooks, its
rule files, its approval prompt and its shell.

Importing this file also imports dc_testlib, which puts the scripts folder on sys.path."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from dc_testlib import DEMO, SCRIPT, SCRIPTS, remove_tree

from dc_rules import codex as cx
from dc_rules.claude_judge import _end_tree

SKILL = "reviewing-dangerous-commands"
SKILL_REL = f".agents/skills/{SKILL}"
# The demo adapter plus one `ask` and one `block` rule on words that harm nothing when the command runs.
ADAPTER = {
    **DEMO, "owner": "the live owner", "judge": {"backend": "off"},
    "rules": [
        {"id": "live-ask", "pattern": "needs-the-owner", "decision": "ask", "why": "the live test asks about this word"},
        {"id": "live-block", "pattern": "never-run-this", "decision": "block", "why": "the live test refuses this word"},
    ],
}
ALLOW_CMD = "echo plain >> ran-allow.txt"
ASK_CMD = "echo needs-the-owner >> ran-ask.txt"
BLOCK_CMD = "echo never-run-this >> ran-block.txt"


def codex_command() -> tuple[list[str] | None, str]:
    """(the words that start the Codex CLI, "") or (None, why there is none): $CODEX_BIN (a program, or its `codex.js`,
    which node runs), else `codex` on PATH."""
    named = os.environ.get("CODEX_BIN", "").strip()
    path = named or shutil.which("codex")
    if not path:
        return None, "no Codex CLI: set CODEX_BIN to the `codex` program (or its bin/codex.js) or put `codex` on PATH"
    if named and not Path(named).is_file():
        return None, f"CODEX_BIN names {named}, which is not a file"
    if path.lower().endswith(".js"):
        node = shutil.which("node")
        return ([node, path], "") if node else (None, f"{path} needs node, which is not on PATH")
    return [path], ""


class Model:
    """A local stand-in for the Responses API. `script` is what the model does, in order: a command text (a shell tool
    call), a dict of tool arguments (`cmd`/`command` is filled in), or None (a final message, which ends the turn). A
    request gets the item after those its input already shows as done, so a repeated request gets the same answer."""

    def __init__(self, script: list[Any]) -> None:
        self.script, self.requests = script, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, body: bytes, kind: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                self._send(b'{"models": [], "data": []}', "application/json")

            def do_POST(self) -> None:  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    request = json.loads(raw)
                except ValueError:
                    request = {}
                outer.requests.append(request)
                self._send(outer.reply(request).encode("utf-8"), "text/event-stream")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @staticmethod
    def results(request: dict[str, Any]) -> list[str]:
        """What the model was shown as the result of each tool call so far, as text."""
        items = request.get("input")
        if not isinstance(items, list):
            items = []
        return [json.dumps(i.get("output"), ensure_ascii=False) for i in items if isinstance(i, dict) and str(i.get("type", "")).endswith("call_output")]

    def reply(self, request: dict[str, Any]) -> str:
        items = [i for i in (request.get("input") or []) if isinstance(i, dict)]
        done = len(self.results(request)) + sum(1 for i in items if i.get("type") == "message" and i.get("role") == "assistant")
        step = self.script[done] if done < len(self.script) else None
        tools = [t.get("name") or t.get("type") for t in request.get("tools", []) if isinstance(t, dict)]
        tool, key = next(((n, k) for n, k in (("shell_command", "command"), ("exec_command", "cmd")) if n in tools), (None, ""))
        if step is None or tool is None:
            item = {"type": "message", "role": "assistant", "id": f"msg_{done}", "content": [{"type": "output_text", "text": "done"}]}
        else:
            args = {key: step} if isinstance(step, str) else {key: step["command"], **{k: v for k, v in step.items() if k != "command"}}
            item = {"type": "function_call", "id": f"fc_{done}", "call_id": f"call_{done}", "name": tool, "arguments": json.dumps(args)}
        usage = {"input_tokens": 1, "input_tokens_details": None, "output_tokens": 1, "output_tokens_details": None, "total_tokens": 2}
        events = [
            {"type": "response.created", "response": {"id": f"r{done}"}},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {"id": f"r{done}", "usage": usage}},
        ]
        return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def make_project(folder: Path, adapter: dict[str, Any] = ADAPTER, rules: bool = True) -> Path:
    """A project with the skill's scripts where Codex's installer puts them, the adapter, and what `codex-settings`
    prints: the hooks block in `.codex/hooks.json` and (unless `rules` is false) the rule file."""
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.which("git"):
        subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    else:
        (folder / ".git").mkdir()  # Codex takes the folder that holds `.git` as the project
    shutil.copytree(SCRIPTS, folder / SKILL_REL / "scripts", ignore=shutil.ignore_patterns("tests", "__pycache__", "test_*.py"))
    path = folder / ".agents" / "adapters" / SKILL / "adapter.md"
    path.parent.mkdir(parents=True)
    path.write_text("# Adapter\n\n```json\n" + json.dumps(adapter) + "\n```\n", encoding="utf-8")
    ad = cx.load_adapter(path)
    (folder / ".codex" / "rules").mkdir(parents=True)
    (folder / ".codex" / "hooks.json").write_text(cx.settings_text(cx.settings_block(ad, SKILL_REL)), encoding="utf-8")
    if rules:
        (folder / cx.RULES_REL).write_text(cx.rules_text(ad), encoding="utf-8")
    return folder


def check_settings(project: Path, home: Path) -> subprocess.CompletedProcess:
    """`danger_classify.py --check .codex codex-settings` for the project, with the user's Codex config in `home`."""
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(project), "--check", str(project / ".codex"), "codex-settings"],
                          capture_output=True, text=True, encoding="utf-8", env={**os.environ, "CODEX_HOME": str(home)})


class Session:
    """One `codex app-server` with one thread. `run(script)` plays the script as one turn and returns what happened."""

    def __init__(self, codex: list[str], project: Path, cwd: Path | None = None, policy: str = "on-request", sandbox: str = "danger-full-access", trust: bool = True,
                 answers: list[str] | None = None, timeout: float = 300.0) -> None:
        self.project, self.cwd, self.timeout = project, cwd or project, timeout
        self.answers = list(answers or [])  # the owner's answers to Codex's approval requests, in order; then `decline`
        self.approvals: list[dict[str, Any]] = []
        self.hook_runs: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.model = Model([])
        self.home = Path(tempfile.mkdtemp(prefix="dr-codex-home-"))
        key = str(project).replace("\\", "\\\\")
        (self.home / "config.toml").write_text(
            f'model = "mock-model"\nmodel_provider = "mock"\n[model_providers.mock]\nname = "mock"\nbase_url = "{self.model.url}"\nwire_api = "responses"\n'
            f'[projects."{key}"]\ntrust_level = "trusted"\n', encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI", "CODEX", "DANGER_REVIEW"))}
        env["CODEX_HOME"] = str(self.home)
        # its own process group: the npm package starts the program through node, and both must end with the session
        group: dict[str, Any] = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        self.proc = subprocess.Popen([*codex, "app-server"], cwd=self.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace", **group)
        self.lines: queue.Queue[str] = queue.Queue()
        self.stderr: list[str] = []
        stdout, stderr = self.proc.stdout, self.proc.stderr
        assert stdout is not None and stderr is not None
        self.readers = [
            threading.Thread(target=lambda: [self.lines.put(line) for line in stdout], daemon=True),
            threading.Thread(target=lambda: self.stderr.extend(stderr), daemon=True),
        ]
        for reader in self.readers:
            reader.start()
        self.ids = 0
        self.call("initialize", {"clientInfo": {"name": "danger-review-live-test", "version": "0"}})
        self.send({"method": "initialized"})
        self.hooks = self.list_hooks()
        if trust:  # what the owner does in `/hooks`: Codex stores the hash of each hook definition it may run
            with (self.home / "config.toml").open("a", encoding="utf-8") as config:
                for hook in self.hooks:
                    config.write(f"[hooks.state.'{hook['key']}']\ntrusted_hash = \"{hook['currentHash']}\"\n")
            self.hooks = self.list_hooks()
        started = self.call("thread/start", {"cwd": str(self.cwd), "approvalPolicy": policy, "sandbox": sandbox})
        self.thread = started["thread"]["id"]

    def send(self, message: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def until(self, wanted: Any) -> dict[str, Any]:
        """Read Codex's messages until `wanted(message)`; answer approval requests and note hook runs on the way."""
        end = time.monotonic() + self.timeout
        while time.monotonic() < end:
            try:
                message = json.loads(self.lines.get(timeout=0.5))
            except queue.Empty:
                if self.proc.poll() is not None:
                    break
                continue
            except ValueError:
                continue
            method = message.get("method", "")
            if method.endswith("requestApproval"):
                self.approvals.append(message["params"])
                self.send({"id": message["id"], "result": {"decision": self.answers.pop(0) if self.answers else "decline"}})
            elif method == "hook/completed":
                self.hook_runs.append(message["params"]["run"])
            elif "warning" in method.lower() or method == "error":
                self.warnings.append(json.dumps(message.get("params"), ensure_ascii=False))
            if wanted(message):
                return message
        raise TimeoutError(f"Codex did not answer in {self.timeout:g} s; its last error output: {''.join(self.stderr)[-800:]}")

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.ids += 1
        mine = self.ids
        self.send({"id": mine, "method": method, "params": params})
        answer = self.until(lambda m: m.get("id") == mine and "method" not in m)
        if "result" not in answer:
            raise RuntimeError(f"{method} failed: {json.dumps(answer)[:500]}")
        return answer["result"]

    def list_hooks(self) -> list[dict[str, Any]]:
        return self.call("hooks/list", {"cwds": [str(self.cwd)]})["data"][0]["hooks"]

    def run(self, script: list[Any]) -> list[str]:
        """Play `script` (see Model) as one turn; the results the model was shown for its tool calls, in order."""
        self.model.script = [*script, None]
        self.ids += 1
        self.send({"id": self.ids, "method": "turn/start", "params": {"threadId": self.thread, "input": [{"type": "text", "text": "go"}]}})
        self.until(lambda m: m.get("method") == "turn/completed")
        return self.model.results(self.model.requests[-1])

    def hook_texts(self) -> list[str]:
        """Every text a hook run reported to Codex's interface (a failure, a system message, a block reason)."""
        return [str(entry.get("text", "")) for run in self.hook_runs for entry in run.get("entries") or []]

    def ran(self, name: str) -> int:
        """How often a command that appends its word to the file `name` ran in the session's folder."""
        path = self.cwd / name
        return len(path.read_bytes().replace(b"\x00", b"").splitlines()) if path.exists() else 0

    def log(self) -> list[dict[str, Any]]:
        path = self.project / ".omp" / "logs" / "danger-review.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def close(self) -> None:
        _end_tree(self.proc)
        try:
            self.proc.wait(timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
        for reader in self.readers:  # they end when the last process that holds the pipes has ended
            reader.join(timeout=10)
        streams = [self.proc.stdin, *((self.proc.stdout, self.proc.stderr) if not any(r.is_alive() for r in self.readers) else ())]
        for stream in streams:  # a pipe a reader still waits on is left open: closing it would wait too
            assert stream is not None
            try:
                stream.close()
            except OSError:
                pass
        self.model.close()
        remove_tree(self.home)
