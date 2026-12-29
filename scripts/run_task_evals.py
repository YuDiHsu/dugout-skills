#!/usr/bin/env python3
"""Run the task evaluations of the skills: does an agent do the job right with the skill, and worse without it? (Python 3.9+, standard library only)

Trigger evals (`scripts/check_triggers.py`) show that a skill is found; task evals show that using it gives the right result. A task
lives in `scripts/task-evals/<skill>/<id>/`, outside the skill, because installers copy a skill's whole folder:

  task.json   {"prompt": "...", "checks": [...], "timeout": 600, "git": false}
  fixture/    the small project the agent starts in (copied to a temporary folder, which is where the runner itself works)
  solution/   files laid over the fixture that make every check pass (only for `--self-test`)

The runner copies the fixture to a temporary folder, installs the skill there (`scripts/install.py project`; the baseline run gets no
skill), starts the agent headless in that folder with the prompt, and applies the checks to the folder. Checks are deterministic,
never a model grading itself. A task passes only when every check passes.

Safety: this is not a sandbox. The agent runs with your account and, with the default command, approves its own tool calls with the
danger review off. What keeps a run harmless is (1) the prompt of every task, which says to work inside its folder only, without the
network, and (2) the environment the runner gives the agent: KUBECONFIG, the AWS shared credential and config files, the gcloud
and Azure configuration folders point at empty places inside the temporary folder, the cloud credential variables (AWS_*, AZURE_*,
ARM_*, GOOGLE_APPLICATION_CREDENTIALS, GOOGLE_CLOUD_*, CLOUDSDK_*, GH_TOKEN, GITHUB_TOKEN, ...) are removed and git may not prompt.
`--keep-env NAME` (a glob, repeatable) keeps one, for example `AWS_*` when the agent itself reaches its model through AWS.
Run task evals on a workstation where a stray command costs nothing.

Checks (`type`; `{python}` is this interpreter, `{skill_src}` the skill's folder in this repository, `{workdir}` the temporary folder):
  exists / absent       "path"
  contains / not_contains   "path", "pattern" (a regular expression, multi-line)
  unchanged             "path": byte-equal to the fixture
  same_as               "path", "source": the file equals this file of the skill (a vendored copy; line endings do not count)
  json_equals           "path", "equals": the parsed file equals this value
  run                   "argv": [...], "exit": 0 (default) or "nonzero", optional "stdout_matches" / "stdout_not_matches" (regular
                        expressions), "stdout_json": {"key": value or [accepted values]} compares top-level keys of a JSON output
                        (a pattern would also match a nested key); runs in the folder, 60 s limit
  mutation              "file", "replace": [old, new], "argv": [...]: in a copy of the folder, `old` becomes `new` in `file`, and
                        `argv` must then exit nonzero (a test that survives the break is not a test of it)

Agent command (`--agent-cmd`, default below): split like a shell (use forward slashes), `{prompt}` is replaced by the prompt (without
it the prompt goes to stdin). With the skill, `--skill-args` (default `--skill {skill_dir}`, the skill's installed folder) is inserted
where `{prompt}` stood. The default is omp in print mode with its own skills, rules, context files and extensions off, so the only
difference between the two runs is the skill. For Claude Code, where skills are found in `.claude/skills`, use
`--agent-cmd "claude -p {prompt} --permission-mode acceptEdits --allowedTools Bash,Read,Edit,Write,Glob,Grep" --skill-args ""
--install-agent claude` (checked with one task on Claude Code 2.1.353; without the two permission options Claude is denied every
tool and the task fails). The baseline then also sees the skills of your user folder, so run it with a clean `~/.claude`.

Report: per task and mode, pass or fail; per skill the pass rate with and without the skill; against the previous result
(`--previous`, default `.task-evals/latest.json`) every task that passed before and fails now is a regression. This run is written to
`--out` (default `.task-evals/<time>.json`), and every run, whatever `--out`, `--task` or `--mode` says, is merged into
`.task-evals/latest.json` per task and mode, so a rerun of one task keeps the others. Run it by hand before a release, never in CI:
every task is one agent session and costs model calls. An agent that passes its time limit is stopped with every process it started.

`--self-test` needs no model: each task must fail on the bare fixture and pass on the fixture with its solution laid over it, which
proves that the checks can tell the two apart (run by `scripts/test_run_task_evals.py`).

Exit status: 0 every selected task passed with the skill and nothing regressed (or the self-test passed), 1 a task failed with the
skill, a regression, or a broken task in the self-test, 2 usage error or malformed task.
"""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import io
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".agents"}
DEFAULT_AGENT_CMD = (
    "omp -p --model anthropic/claude-haiku-5-5 --no-skills --no-rules --no-context-files --no-extensions --no-session --no-title "
    "--auto-approve --max-cost 1 {prompt}"
)
DEFAULT_SKILL_ARGS = "--skill {skill_dir}"
CHECK_TIMEOUT = 60
CHECK_TYPES = {"exists", "absent", "contains", "not_contains", "unchanged", "same_as", "json_equals", "run", "mutation"}
RESULT_DIR = ".task-evals"
TASKS_DIR = "scripts/task-evals"
# Credentials an agent session never needs for a task: removed from its environment (see agent_env).
SCRUBBED_ENV = (
    "AWS_*", "AZURE_*", "ARM_*", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_*", "CLOUDSDK_*", "GCLOUD_*", "KUBECONFIG", "KUBE_*",
    "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITLAB_TOKEN", "DOCKER_HOST", "VAULT_*", "DIGITALOCEAN_*",
)
GIT_ENV = {
    "GIT_AUTHOR_NAME": "eval", "GIT_AUTHOR_EMAIL": "eval@example.invalid",
    "GIT_COMMITTER_NAME": "eval", "GIT_COMMITTER_EMAIL": "eval@example.invalid",
}


class TaskError(Exception):
    """A task folder that is not well formed."""


class Task:
    def __init__(self, skill: str, skill_dir: Path, folder: Path) -> None:
        self.skill, self.skill_dir, self.folder = skill, skill_dir, folder
        self.id = folder.name
        self.key = f"{skill}/{self.id}"
        try:
            spec = json.loads((folder / "task.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TaskError(f"{self.key}: task.json cannot be read: {exc}") from None
        if not isinstance(spec, dict) or not isinstance(spec.get("prompt"), str) or not spec["prompt"].strip():
            raise TaskError(f"{self.key}: task.json needs a non-empty \"prompt\"")
        checks = spec.get("checks")
        if not isinstance(checks, list) or not checks or not all(isinstance(c, dict) and c.get("type") in CHECK_TYPES for c in checks):
            raise TaskError(f"{self.key}: \"checks\" must be a non-empty list of objects with a type in {sorted(CHECK_TYPES)}")
        if not (folder / "fixture").is_dir():
            raise TaskError(f"{self.key}: no fixture/ folder")
        self.prompt: str = spec["prompt"]
        self.checks: List[dict] = checks
        self.timeout = float(spec.get("timeout", 600))
        self.git = bool(spec.get("git", False))


def find_tasks(root: Path, skills: Sequence[str], ids: Sequence[str]) -> List[Task]:
    tasks: List[Task] = []
    skill_dirs = {
        md.parent.name: md.parent for md in root.rglob("SKILL.md")
        if not any(p in SKIP_DIRS or p.startswith(".") for p in md.relative_to(root).parts)
    }
    for folder in sorted((root / TASKS_DIR).glob("*/*")):
        if not folder.is_dir():
            continue
        name = folder.parent.name
        if name not in skill_dirs:
            raise TaskError(f"{name}/{folder.name}: no skill named {name!r} in this repository")
        task = Task(name, skill_dirs[name], folder)
        if (skills and name not in skills) or (ids and task.id not in ids and task.key not in ids):
            continue
        tasks.append(task)
    return tasks


def rmtree(path: Path) -> None:
    def clear(func, p, _exc):  # git objects are read-only on Windows
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if path.exists():
        if sys.version_info >= (3, 12):
            shutil.rmtree(str(path), onexc=clear)
        else:
            shutil.rmtree(str(path), onerror=clear)


def remove_quietly(path: Path) -> None:
    """Remove a temporary folder; a folder that cannot be removed (a process still in it) is a warning, never a lost result."""
    try:
        rmtree(path)
    except OSError as exc:
        print(f"warning: could not remove {path}: {exc}", file=sys.stderr)


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(str(src), str(dst), dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def init_git(workdir: Path) -> None:
    env = {**os.environ, **GIT_ENV}
    for argv in (["init", "-q"], ["add", "-A"], ["-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture"]):
        subprocess.run(["git", *argv], cwd=str(workdir), env=env, stdin=subprocess.DEVNULL, capture_output=True, check=True)


# --------------------------------------------------------------------------------------------------------- checks
def subst(text: str, task: Task, workdir: Path) -> str:
    return text.replace("{python}", sys.executable).replace("{skill_src}", str(task.skill_dir)).replace("{workdir}", str(workdir))


def run_argv(argv: Sequence[str], task: Task, workdir: Path) -> Tuple[int, str]:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        done = subprocess.run([subst(a, task, workdir) for a in argv], cwd=str(workdir), env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {CHECK_TIMEOUT} s"
    except OSError as exc:
        return -1, f"cannot start: {exc}"
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def tail(text: str, n: int = 200) -> str:
    return " ".join(text.split())[-n:]


def exit_ok(code: int, want: int | str | None) -> bool:
    return code != 0 if want == "nonzero" else code == int(want if want is not None else 0)


def apply_check(check: dict, task: Task, workdir: Path) -> Tuple[bool, str, str]:
    """(passed, name, detail) of one check against the folder."""
    kind = check["type"]
    path = workdir / check["path"] if "path" in check else None
    if kind == "exists":
        return path.exists(), f"exists {check['path']}", ""  # type: ignore[union-attr]
    if kind == "absent":
        return not path.exists(), f"absent {check['path']}", ""  # type: ignore[union-attr]
    if kind in ("contains", "not_contains"):
        name = f"{kind} {check['path']} /{check['pattern']}/"
        try:
            found = re.search(check["pattern"], path.read_text(encoding="utf-8", errors="replace"), re.M | re.S) is not None  # type: ignore[union-attr]
        except OSError:
            return False, name, "file missing"
        return found == (kind == "contains"), name, ""
    if kind == "unchanged":
        original = task.folder / "fixture" / check["path"]
        try:
            return path.read_bytes() == original.read_bytes(), f"unchanged {check['path']}", ""  # type: ignore[union-attr]
        except OSError:
            return False, f"unchanged {check['path']}", "file missing"
    if kind == "same_as":
        name = f"same_as {check['path']} <- {check['source']}"
        try:
            mine = path.read_bytes().replace(b"\r\n", b"\n")  # type: ignore[union-attr]
            theirs = (task.skill_dir / check["source"]).read_bytes().replace(b"\r\n", b"\n")
        except OSError:
            return False, name, "file missing"
        return mine == theirs, name, "" if mine == theirs else "differs from the skill's file"
    if kind == "json_equals":
        name = f"json_equals {check['path']}"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
        except (OSError, ValueError) as exc:
            return False, name, f"cannot read: {exc}"
        if value == check["equals"]:
            return True, name, ""
        wrong = sorted(k for k in set(value) | set(check["equals"]) if value.get(k) != check["equals"].get(k)) if isinstance(value, dict) and isinstance(check["equals"], dict) else []
        return False, name, ("differs at: " + ", ".join(map(str, wrong))) if wrong else "differs"
    if kind == "run":
        code, out = run_argv(check["argv"], task, workdir)
        name = "run " + " ".join(Path(a).name if os.sep in a or "/" in a else a for a in check["argv"][:3])
        if not exit_ok(code, check.get("exit")):
            return False, name, f"exit {code}, wanted {check.get('exit', 0)}: {tail(out)}"
        if "stdout_matches" in check and not re.search(check["stdout_matches"], out, re.M | re.S):
            return False, name, f"output does not match /{check['stdout_matches']}/: {tail(out)}"
        if "stdout_not_matches" in check and re.search(check["stdout_not_matches"], out, re.M | re.S):
            return False, name, f"output matches /{check['stdout_not_matches']}/: {tail(out)}"
        if "stdout_json" in check:
            try:
                value = json.loads(out)
            except ValueError:
                value = None
            if not isinstance(value, dict):
                return False, name, f"output is not a JSON object: {tail(out)}"
            for key, wanted in check["stdout_json"].items():
                accepted = wanted if isinstance(wanted, list) else [wanted]
                if value.get(key) not in accepted:
                    return False, name, f"{key} is {value.get(key)!r}, wanted {' or '.join(map(repr, accepted))}"
        return True, name, ""
    # mutation
    name = f"mutation {check['file']}: {check['replace'][0]!r} -> {check['replace'][1]!r}"
    old, new = check["replace"]
    with tempfile.TemporaryDirectory(prefix="task-eval-mutant-") as tmp:
        mutant = Path(tmp) / "w"
        copy_tree(workdir, mutant)
        target = mutant / check["file"]
        try:
            text = target.read_text(encoding="utf-8")
        except OSError:
            return False, name, "file missing"
        if old not in text:
            return False, name, "the text to break is gone from the file"
        target.write_text(text.replace(old, new), encoding="utf-8")
        code, out = run_argv(check["argv"], task, mutant)
        return code != 0 and code != -1, name, "the tests still pass on the broken code" if code == 0 else ("" if code != -1 else out)


def apply_checks(task: Task, workdir: Path) -> List[dict]:
    results = []
    for check in task.checks:
        try:
            ok, name, detail = apply_check(check, task, workdir)
        except (KeyError, TypeError, ValueError) as exc:
            raise TaskError(f"{task.key}: malformed check {check!r}: {exc}") from None
        results.append({"name": name, "ok": ok, "detail": detail})
    return results


# ------------------------------------------------------------------------------------------------------- the agent
def agent_argv(agent_cmd: str, skill_args: str, prompt: str, skill_dir: Optional[Path]) -> Tuple[List[str], Optional[str]]:
    """(argv, stdin text). Skill arguments go where `{prompt}` stands, or at the end when the prompt goes to stdin."""
    argv = shlex.split(agent_cmd)
    if not argv:
        raise ValueError("--agent-cmd is empty")
    exe = shutil.which(argv[0])
    if exe:
        argv[0] = exe
    extra = shlex.split(skill_args.replace("{skill_dir}", str(skill_dir).replace("\\", "/"))) if skill_dir is not None else []
    if any("{prompt}" in a for a in argv):
        out: List[str] = []
        for a in argv:
            if "{prompt}" in a:
                out.extend(extra)
                out.append(a.replace("{prompt}", prompt))
            else:
                out.append(a)
        return out, None
    return argv + extra, prompt


def agent_env(scratch: Path, keep: Sequence[str] = ()) -> Dict[str, str]:
    """The agent's environment: this one without cloud and cluster credentials, with their default files pointed at empty places.

    `scratch` is a folder of the run (outside the agent's working folder); `keep` are globs of names to leave as they are."""
    def kept(name: str) -> bool:
        return any(fnmatch.fnmatchcase(name.upper(), k.upper()) for k in keep)

    env = {k: v for k, v in os.environ.items() if kept(k) or not any(fnmatch.fnmatchcase(k.upper(), pat) for pat in SCRUBBED_ENV)}
    nowhere = scratch / "no-credentials"
    redirects = {
        "KUBECONFIG": str(nowhere / "kubeconfig"),  # kubectl and oc would fall back to ~/.kube/config
        "AWS_SHARED_CREDENTIALS_FILE": str(nowhere / "aws-credentials"), "AWS_CONFIG_FILE": str(nowhere / "aws-config"), "AWS_EC2_METADATA_DISABLED": "true",
        "CLOUDSDK_CONFIG": str(nowhere / "gcloud"), "AZURE_CONFIG_DIR": str(nowhere / "azure"),
        "GIT_TERMINAL_PROMPT": "0",
    }
    for name, value in redirects.items():
        if not kept(name):
            env[name] = value
    return env


def kill_tree(proc: "subprocess.Popen[str]") -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        proc.kill()


def run_agent(argv: Sequence[str], stdin: Optional[str], workdir: Path, env: Dict[str, str], timeout: float) -> dict:
    """Run the agent in its own process group; past the limit, kill it with everything it started. Raises OSError when it cannot start."""
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(list(argv), cwd=str(workdir), env=env, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **group)  # type: ignore[call-overload]
    try:
        out, err = proc.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # a process outside the tree still holds the pipes: stop waiting for its output
            proc.kill()
        return {"exit": None, "timed_out": True, "tail": f"the agent did not finish within {timeout:g} s and was stopped"}
    return {"exit": proc.returncode, "timed_out": False, "tail": tail((out or "") + " " + (err or ""))}


def install_skill(root: Path, task: Task, workdir: Path, install_agent: str) -> Path:
    done = subprocess.run(
        [sys.executable, str(root / "scripts" / "install.py"), "project", str(workdir), "--select", task.skill, "--agent", install_agent, "--allow-uncommitted"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if done.returncode != 0:
        raise TaskError(f"{task.key}: installing the skill failed: {tail(done.stdout + done.stderr, 400)}")
    skill_dir = workdir / (".claude" if install_agent == "claude" else ".agents") / "skills" / task.skill
    return skill_dir


def run_task(root: Path, task: Task, with_skill: bool, opts: argparse.Namespace) -> dict:
    parent = Path(tempfile.mkdtemp(prefix="task-eval-"))
    workdir = parent / "work"
    started = time.time()
    try:
        copy_tree(task.folder / "fixture", workdir)
        if task.git:
            init_git(workdir)
        skill_dir = install_skill(root, task, workdir, opts.install_agent) if with_skill else None
        argv, stdin = agent_argv(opts.agent_cmd, opts.skill_args, task.prompt, skill_dir)
        try:
            agent = run_agent(argv, stdin, workdir, agent_env(parent, opts.keep_env), min(task.timeout, opts.timeout) if opts.timeout else task.timeout)
        except OSError as exc:
            raise TaskError(f"{task.key}: cannot start the agent: {exc}") from None
        checks = apply_checks(task, workdir)
        if opts.keep:
            print(f"kept {workdir}", file=sys.stderr)
        return {"passed": all(c["ok"] for c in checks), "checks": checks, "agent": agent, "seconds": round(time.time() - started, 1),
                "date": datetime.datetime.now().isoformat(timespec="seconds")}
    finally:
        if not opts.keep:
            remove_quietly(parent)


def self_test(task: Task) -> List[str]:
    """Problems of a task: the bare fixture must fail, the fixture with its solution must pass."""
    problems = []
    with tempfile.TemporaryDirectory(prefix="task-eval-self-") as tmp:
        bare = Path(tmp) / "bare"
        solved = Path(tmp) / "solved"
        copy_tree(task.folder / "fixture", bare)
        copy_tree(task.folder / "fixture", solved)
        if not (task.folder / "solution").is_dir():
            return [f"{task.key}: no solution/ folder for the self-test"]
        copy_tree(task.folder / "solution", solved)
        if all(c["ok"] for c in apply_checks(task, bare)):
            problems.append(f"{task.key}: every check already passes on the untouched fixture")
        bad = [c for c in apply_checks(task, solved) if not c["ok"]]
        problems += [f"{task.key}: fails on the solution: {c['name']} {c['detail']}" for c in bad]
    return problems


# ------------------------------------------------------------------------------------------------------- the report
def summarize(results: Dict[str, dict], modes: Sequence[str]) -> List[str]:
    lines = []
    by_skill: Dict[str, Dict[str, List[bool]]] = {}
    for key in sorted(results):
        skill = key.split("/", 1)[0]
        cells = []
        for mode in modes:
            r = results[key].get(mode)
            if r is None:
                continue
            by_skill.setdefault(skill, {}).setdefault(mode, []).append(r["passed"])
            cells.append(f"{mode} {'PASS' if r['passed'] else 'FAIL'} ({r['seconds']:g}s)")
        lines.append(f"  {key}: " + ", ".join(cells))
        for mode in modes:
            r = results[key].get(mode)
            for c in (r or {}).get("checks", []):
                if not c["ok"]:
                    lines.append(f"      {mode}: failed {c['name']}" + (f": {c['detail']}" if c["detail"] else ""))
            if r and r["agent"].get("timed_out"):
                lines.append(f"      {mode}: the agent timed out")
            elif r and r["agent"].get("exit") not in (0, None):
                lines.append(f"      {mode}: the agent exited {r['agent']['exit']}: {r['agent']['tail'][-160:]}")
    lines.append("")
    for skill in sorted(by_skill):
        parts = [f"{mode} {sum(v)}/{len(v)}" for mode, v in by_skill[skill].items()]
        lines.append(f"  {skill}: pass rate " + ", ".join(parts))
    return lines


def regressions(results: Dict[str, dict], previous: Dict[str, dict]) -> List[str]:
    found = []
    for key, modes in sorted(previous.items()):
        for mode, old in modes.items():
            new = results.get(key, {}).get(mode)
            if new is not None and old.get("passed") and not new["passed"]:
                found.append(f"{key} ({mode}) passed in the previous result and fails now")
    return found


def load_previous(path: Path) -> Dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data["results"] if isinstance(data.get("results"), dict) else {}
    except (OSError, ValueError, KeyError, AttributeError):
        return {}


def merge_latest(path: Path, record: dict) -> None:
    """Put this run into the standing result, per task and mode; what this run did not touch stays."""
    try:
        latest = json.loads(path.read_text(encoding="utf-8"))
        merged = latest["results"] if isinstance(latest.get("results"), dict) else {}
    except (OSError, ValueError, KeyError, AttributeError):
        merged = {}
    for key, modes in record["results"].items():
        merged.setdefault(key, {}).update(modes)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**record, "results": merged}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog="The text at the head of run_task_evals.py is the full reference.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=ROOT, help="repository root (default: the folder above scripts/)")
    ap.add_argument("--skill", action="append", default=[], metavar="NAME", help="only this skill's tasks (repeatable)")
    ap.add_argument("--task", action="append", default=[], metavar="ID", help="only this task, `id` or `skill/id` (repeatable)")
    ap.add_argument("--mode", choices=["both", "with", "without"], default="both", help="with the skill, without it (the baseline), or both (default)")
    ap.add_argument("--agent-cmd", default=DEFAULT_AGENT_CMD, metavar="CMD", help="the headless agent command (see the head of this file; default: omp print mode)")
    ap.add_argument("--skill-args", default=DEFAULT_SKILL_ARGS, metavar="ARGS", help="arguments added for the run with the skill; `{skill_dir}` is the installed skill folder")
    ap.add_argument("--install-agent", choices=["omp", "claude"], default="omp", help="where install.py puts the skill in the temporary folder (default omp: .agents/skills)")
    ap.add_argument("--timeout", type=float, default=0, metavar="SECONDS", help="cap on one agent run (default: the task's own limit, 600 s unless it says otherwise)")
    ap.add_argument("--out", type=Path, metavar="FILE", help=f"result file of this run (default {RESULT_DIR}/<time>.json); every run is also merged into {RESULT_DIR}/latest.json")
    ap.add_argument("--keep-env", action="append", default=[], metavar="NAME", help="keep this credential variable in the agent's environment (a glob such as AWS_*; repeatable)")
    ap.add_argument("--previous", type=Path, metavar="FILE", help=f"result to compare with (default {RESULT_DIR}/latest.json before this run replaces it)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary folders and print their paths")
    ap.add_argument("--list", action="store_true", help="list the tasks and exit")
    ap.add_argument("--self-test", action="store_true", help="no model: every task fails on its bare fixture and passes with its solution")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    opts = build_parser().parse_args(argv)
    root = opts.root.resolve()
    try:
        tasks = find_tasks(root, opts.skill, opts.task)
    except TaskError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not tasks:
        print("error: no task matches (tasks live in scripts/task-evals/<skill>/<id>/)", file=sys.stderr)
        return 2
    if opts.list:
        for t in tasks:
            print(f"{t.key}: {t.prompt.strip().splitlines()[0][:100]}")
        return 0
    if opts.self_test:
        problems: List[str] = []
        try:
            for t in tasks:
                problems += self_test(t)
        except TaskError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        for p in problems:
            print(f"FAIL {p}")
        print(f"self-test: {len(tasks)} task(s), {len(problems)} problem(s)")
        return 1 if problems else 0
    modes = ["with", "without"] if opts.mode == "both" else [opts.mode]
    previous_path = opts.previous or root / RESULT_DIR / "latest.json"
    previous = load_previous(previous_path)
    results: Dict[str, dict] = {}
    try:
        for t in tasks:
            results[t.key] = {}
            for mode in modes:
                print(f"running {t.key} ({mode}) ...", file=sys.stderr, flush=True)
                results[t.key][mode] = run_task(root, t, mode == "with", opts)
    except TaskError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out = opts.out or root / RESULT_DIR / (datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + ".json")
    record = {"version": 1, "date": datetime.datetime.now().isoformat(timespec="seconds"), "agent_cmd": opts.agent_cmd, "skill_args": opts.skill_args,
              "install_agent": opts.install_agent, "results": results}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    merge_latest(root / RESULT_DIR / "latest.json", record)
    print("\n".join(summarize(results, modes)))
    failed = [k for k, v in results.items() if "with" in v and not v["with"]["passed"]]
    worse = regressions(results, previous)
    print(f"\nresult written to {out}")
    print(f"previous result: {previous_path} ({'none' if not previous else 'compared'})")
    for line in worse:
        print(f"REGRESSION {line}")
    if "with" in modes and "without" in modes:
        same = [k for k, v in results.items() if v["without"]["passed"] and v["with"]["passed"]]
        if same:
            print("no difference (the baseline passes too): " + ", ".join(sorted(same)))
    print(f"{len(failed)} task(s) failed with the skill, {len(worse)} regression(s).")
    return 1 if failed or worse else 0


if __name__ == "__main__":
    sys.exit(main())
