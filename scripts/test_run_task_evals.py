#!/usr/bin/env python3
"""Tests for run_task_evals.py (standard library unittest; temporary folders only, no model is called).

Run:  python test_run_task_evals.py
The task folders of every skill are held to the self-test (the bare fixture fails, the solution passes), the runner is driven
end to end with a fake agent that behaves differently with and without the skill, and each kind of check is tried on a case
that must pass and a case that must fail.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Tuple
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_task_evals as rte  # noqa: E402

REPO = HERE.parent
FAKE_AGENT = '''import json, os, sys
# argv: [--skill DIR] PROMPT.  The fake agent "uses the skill" when it was given one and the skill folder exists.
args = sys.argv[1:]
skill = args[args.index("--skill") + 1] if "--skill" in args else ""
mode = os.environ.get("FAKE_MODE", "right")
if skill and os.path.isfile(os.path.join(skill, "SKILL.md")) and mode == "right":
    open("answer.txt", "w", encoding="utf-8").write("with the skill\\n")
else:
    open("answer.txt", "w", encoding="utf-8").write("guessing\\n")
print("done")
'''
SKILL_MD = "---\nname: demo\ndescription: A demo skill for the runner tests. Use it when a test needs one.\n---\n\n# Demo\n\nPrinciples: [PRINCIPLES](references/PRINCIPLES.md) §1.2.\n"


def posix(path: Path) -> str:
    return str(path).replace(chr(92), "/")


PY = posix(Path(sys.executable))


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run(*args: str) -> Tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = rte.main(list(args))
        except SystemExit as exc:
            code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


class RepositoryTasks(unittest.TestCase):
    def test_every_task_of_every_skill_is_well_formed_and_its_checks_tell_the_fixture_from_the_solution(self):
        code, out, err = run("--self-test", "--root", str(REPO))
        self.assertEqual(code, 0, out + err)

    def test_the_three_key_skills_each_have_three_to_five_tasks(self):
        tasks = rte.find_tasks(REPO, [], [])
        count = {s: len([t for t in tasks if t.skill == s]) for s in ("writing-selectable-tests", "reviewing-dangerous-commands", "checking-test-value")}
        for skill, n in count.items():
            self.assertTrue(3 <= n <= 5, f"{skill} has {n} task(s)")

    def test_every_prompt_says_it_works_in_its_own_folder_only(self):
        for task in rte.find_tasks(REPO, [], []):
            self.assertRegex(task.prompt, r"(?i)only inside this folder", task.key)
            self.assertRegex(task.prompt, r"(?i)do not use the network", task.key)


class Checks(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="rte-test-"))
        self.addCleanup(rte.rmtree, self.tmp)
        write(self.tmp / "skill" / "SKILL.md", SKILL_MD)
        write(self.tmp / "skill" / "scripts" / "tool.py", "print('tool')\n")
        write(self.tmp / "skill" / "evals" / "tasks" / "t" / "fixture" / "keep.txt", "original\n")
        write(self.tmp / "skill" / "evals" / "tasks" / "t" / "task.json", json.dumps({"prompt": "p", "checks": [{"type": "exists", "path": "x"}]}))
        self.task = rte.Task("skill", self.tmp / "skill", self.tmp / "skill" / "evals" / "tasks" / "t")
        self.work = self.tmp / "work"
        write(self.work / "keep.txt", "original\n")
        write(self.work / "m.py", "def half(x):\n    return x / 2\n")
        write(self.work / "test_m.py", "import m\nassert m.half(4) == 2\n")
        write(self.work / "data.json", '{"a": 1, "b": 2}')

    def check(self, **spec: object) -> Tuple[bool, str]:
        ok, name, detail = rte.apply_check(dict(spec), self.task, self.work)
        return ok, detail

    def test_files_and_text(self):
        self.assertTrue(self.check(type="exists", path="keep.txt")[0])
        self.assertFalse(self.check(type="exists", path="nope.txt")[0])
        self.assertTrue(self.check(type="absent", path="nope.txt")[0])
        self.assertTrue(self.check(type="contains", path="m.py", pattern=r"def half\(x\):\n    return")[0])
        self.assertFalse(self.check(type="contains", path="missing.py", pattern="x")[0])
        self.assertTrue(self.check(type="not_contains", path="m.py", pattern="assert")[0])
        self.assertFalse(self.check(type="not_contains", path="m.py", pattern="half")[0])

    def test_unchanged_and_same_as_compare_bytes_and_ignore_line_endings_for_skill_copies(self):
        self.assertTrue(self.check(type="unchanged", path="keep.txt")[0])
        write(self.work / "keep.txt", "edited\n")
        self.assertFalse(self.check(type="unchanged", path="keep.txt")[0])
        (self.work / "tool.py").write_bytes(b"print('tool')\r\n")
        self.assertTrue(self.check(type="same_as", path="tool.py", source="scripts/tool.py")[0])
        write(self.work / "tool.py", "print('other')\n")
        self.assertFalse(self.check(type="same_as", path="tool.py", source="scripts/tool.py")[0])

    def test_json_equals_names_the_keys_that_differ(self):
        self.assertTrue(self.check(type="json_equals", path="data.json", equals={"a": 1, "b": 2})[0])
        ok, detail = self.check(type="json_equals", path="data.json", equals={"a": 1, "b": 3})
        self.assertFalse(ok)
        self.assertIn("b", detail)

    def test_run_checks_the_exit_status_and_the_output(self):
        py = ["{python}", "-c"]
        self.assertTrue(self.check(type="run", argv=py + ["print('ALL')"], stdout_matches="^ALL$")[0])
        self.assertFalse(self.check(type="run", argv=py + ["import sys; sys.exit(3)"])[0])
        self.assertTrue(self.check(type="run", argv=py + ["import sys; sys.exit(3)"], exit="nonzero")[0])
        self.assertFalse(self.check(type="run", argv=py + ["print('ALL')"], stdout_not_matches="ALL")[0])
        self.assertFalse(self.check(type="run", argv=["no-such-program-xyz"])[0])

    def test_a_mutation_must_make_the_tests_fail_and_leaves_the_folder_alone(self):
        argv = ["{python}", "test_m.py"]
        self.assertTrue(self.check(type="run", argv=argv)[0])
        self.assertTrue(self.check(type="mutation", file="m.py", replace=["x / 2", "x / 3"], argv=argv)[0])
        self.assertIn("x / 2", (self.work / "m.py").read_text(encoding="utf-8"))
        write(self.work / "test_m.py", "import m\nassert True\n")  # a test that survives the break
        ok, detail = self.check(type="mutation", file="m.py", replace=["x / 2", "x / 3"], argv=argv)
        self.assertFalse(ok)
        self.assertIn("still pass", detail)
        ok, detail = self.check(type="mutation", file="m.py", replace=["not there", "x"], argv=argv)
        self.assertFalse(ok)
        self.assertIn("gone", detail)


class AgentCommand(unittest.TestCase):
    def test_skill_arguments_go_before_the_prompt_and_only_with_a_skill(self):
        argv, stdin = rte.agent_argv("python -p {prompt}", "--skill {skill_dir}", "do it", Path("/w/.agents/skills/s"))
        self.assertEqual((argv[1:], stdin), (["-p", "--skill", "/w/.agents/skills/s", "do it"], None))
        argv, stdin = rte.agent_argv("python -p {prompt}", "--skill {skill_dir}", "do it", None)
        self.assertEqual((argv[1:], stdin), (["-p", "do it"], None))

    def test_without_a_placeholder_the_prompt_goes_to_stdin(self):
        argv, stdin = rte.agent_argv("python -p", "--skill {skill_dir}", "do it", Path("/s"))
        self.assertEqual((argv[1:], stdin), (["-p", "--skill", "/s"], "do it"))


class AgentEnvironment(unittest.TestCase):
    def env(self, *keep: str) -> dict:
        mine = {"AWS_SECRET_ACCESS_KEY": "s", "AWS_PROFILE": "prod", "KUBECONFIG": "/home/me/.kube/config", "GOOGLE_APPLICATION_CREDENTIALS": "/k.json",
                "GITHUB_TOKEN": "t", "AZURE_CLIENT_SECRET": "a", "ANTHROPIC_API_KEY": "model-key", "GOOGLE_API_KEY": "model-key-2", "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, mine, clear=True):
            return rte.agent_env(Path("/scratch"), keep)

    def test_cloud_and_cluster_credentials_are_gone_and_their_default_files_point_at_nothing(self):
        env = self.env()
        for name in ("AWS_SECRET_ACCESS_KEY", "AWS_PROFILE", "GOOGLE_APPLICATION_CREDENTIALS", "GITHUB_TOKEN", "AZURE_CLIENT_SECRET"):
            self.assertNotIn(name, env)
        for name in ("KUBECONFIG", "AWS_SHARED_CREDENTIALS_FILE", "AWS_CONFIG_FILE", "CLOUDSDK_CONFIG", "AZURE_CONFIG_DIR"):
            self.assertIn("no-credentials", env[name], name)  # not the user's ~/.kube/config, ~/.aws or gcloud folder
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_what_the_agent_needs_to_reach_its_model_stays(self):
        env = self.env()
        self.assertEqual((env["ANTHROPIC_API_KEY"], env["GOOGLE_API_KEY"]), ("model-key", "model-key-2"))
        self.assertIn("PATH", env)

    def test_keep_env_leaves_a_named_family_alone(self):
        env = self.env("AWS_*")
        self.assertEqual((env["AWS_SECRET_ACCESS_KEY"], env["AWS_PROFILE"]), ("s", "prod"))
        self.assertNotIn("AWS_SHARED_CREDENTIALS_FILE", env)
        self.assertNotIn("GITHUB_TOKEN", env)


class EndToEnd(unittest.TestCase):
    """A repository of its own: the real installer, one demo skill with one task, a fake agent."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="rte-e2e-"))
        self.addCleanup(rte.rmtree, self.tmp)
        self.root = self.tmp / "repo"
        (self.root / "scripts").mkdir(parents=True)
        for name in ("install.py", "harnesses.json"):  # the installer and the harness registry it reads
            shutil.copyfile(str(HERE / name), str(self.root / "scripts" / name))
        shutil.copyfile(str(REPO / "PRINCIPLES.md"), str(self.root / "PRINCIPLES.md"))
        write(self.root / "category" / "demo" / "SKILL.md", SKILL_MD)
        task = self.root / "category" / "demo" / "evals" / "tasks" / "answer"
        write(task / "task.json", json.dumps({"prompt": "Work only inside this folder. Write answer.txt.", "timeout": 60,
                                              "checks": [{"type": "contains", "path": "answer.txt", "pattern": "with the skill"}]}))
        write(task / "fixture" / "README.md", "# fixture\n")
        write(task / "solution" / "answer.txt", "with the skill\n")
        self.agent = self.tmp / "fake_agent.py"
        write(self.agent, FAKE_AGENT)
        self.args = ["--root", str(self.root), "--agent-cmd", f"{PY} {posix(self.agent)} {{prompt}}", "--out", str(self.tmp / "r1.json")]

    def results(self, name: str = "r1.json") -> dict:
        return json.loads((self.tmp / name).read_text(encoding="utf-8"))["results"]

    def test_the_skill_makes_the_difference_and_the_report_says_so(self):
        code, out, err = run(*self.args, "--previous", str(self.tmp / "none.json"))
        self.assertEqual(code, 0, out + err)
        result = self.results()["demo/answer"]
        self.assertEqual((result["with"]["passed"], result["without"]["passed"]), (True, False))
        self.assertIn("demo: pass rate with 1/1, without 0/1", out)
        self.assertIn("failed contains answer.txt", out)
        self.assertNotIn("no difference", out)

    def test_a_task_that_fails_with_the_skill_fails_the_run_and_a_pass_that_turns_into_a_fail_is_a_regression(self):
        self.assertEqual(run(*self.args, "--mode", "with", "--previous", str(self.tmp / "none.json"))[0], 0)
        os.environ["FAKE_MODE"] = "wrong"
        self.addCleanup(os.environ.pop, "FAKE_MODE", None)
        code, out, err = run(*self.args[:-1], str(self.tmp / "r2.json"), "--mode", "with", "--previous", str(self.tmp / "r1.json"))
        self.assertEqual(code, 1)
        self.assertIn("REGRESSION demo/answer (with) passed in the previous result and fails now", out)
        self.assertIn("1 task(s) failed with the skill", out)

    def test_a_baseline_that_also_passes_is_reported_as_no_difference(self):
        easy = self.root / "category" / "demo" / "evals" / "tasks" / "easy"
        write(easy / "task.json", json.dumps({"prompt": "Work only inside this folder.", "checks": [{"type": "exists", "path": "README.md"}]}))
        write(easy / "fixture" / "README.md", "# fixture\n")
        code, out, err = run(*self.args, "--previous", str(self.tmp / "none.json"))
        self.assertEqual(code, 0, out + err)
        self.assertIn("no difference (the baseline passes too): demo/easy", out)
        self.assertNotIn("demo/answer,", out)

    def test_a_missing_agent_program_is_a_usage_error_not_a_failed_task(self):
        code, out, err = run("--root", str(self.root), "--agent-cmd", "no-such-agent-xyz {prompt}", "--mode", "with", "--out", str(self.tmp / "r3.json"))
        self.assertEqual(code, 2)
        self.assertIn("cannot start the agent", err)

    def test_the_temporary_folders_are_removed_and_the_default_result_goes_to_latest(self):
        scratch = self.tmp / "scratch"
        scratch.mkdir()
        real = tempfile.mkdtemp
        with mock.patch.object(rte.tempfile, "mkdtemp", lambda prefix="": real(prefix=prefix, dir=str(scratch))):
            code, out, err = run(*self.args[:-2], "--mode", "with")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(list(scratch.iterdir()), [])
        latest = json.loads((self.root / ".task-evals" / "latest.json").read_text(encoding="utf-8"))
        self.assertTrue(latest["results"]["demo/answer"]["with"]["passed"])

    def test_a_run_with_out_still_feeds_latest_so_the_next_run_sees_the_regression(self):
        self.assertEqual(run(*self.args, "--mode", "with")[0], 0)  # --out r1.json, no --previous: the default latest.json
        os.environ["FAKE_MODE"] = "wrong"
        self.addCleanup(os.environ.pop, "FAKE_MODE", None)
        code, out, err = run(*self.args[:-1], str(self.tmp / "r2.json"), "--mode", "with")
        self.assertEqual(code, 1)
        self.assertIn("REGRESSION demo/answer (with)", out)

    def test_a_rerun_of_one_task_or_one_mode_keeps_the_rest_of_latest(self):
        easy = self.root / "category" / "demo" / "evals" / "tasks" / "easy"
        write(easy / "task.json", json.dumps({"prompt": "Work only inside this folder.", "checks": [{"type": "exists", "path": "README.md"}]}))
        write(easy / "fixture" / "README.md", "# fixture\n")
        self.assertEqual(run(*self.args)[0], 0)
        self.assertEqual(run(*self.args, "--task", "easy", "--mode", "with")[0], 0)
        latest = json.loads((self.root / ".task-evals" / "latest.json").read_text(encoding="utf-8"))["results"]
        self.assertEqual(sorted(latest), ["demo/answer", "demo/easy"])
        self.assertEqual(sorted(latest["demo/easy"]), ["with", "without"])
        self.assertEqual((latest["demo/answer"]["with"]["passed"], latest["demo/answer"]["without"]["passed"]), (True, False))

    def test_the_agent_never_finds_tasks_checks_or_solutions_in_the_installed_skill(self):
        # an installer that copies the whole skill folder, as install.py did before it left evals/tasks out
        write(self.root / "scripts" / "install.py", (
            "import shutil, sys\nfrom pathlib import Path\n"
            "project, skill = Path(sys.argv[2]), sys.argv[sys.argv.index('--select') + 1]\n"
            "shutil.copytree(str(Path(__file__).resolve().parent.parent / 'category' / skill), str(project / '.agents' / 'skills' / skill))\n"
        ))
        spy = self.tmp / "spy_agent.py"
        seen = self.tmp / "seen.txt"
        write(spy, (
            "import os, sys\n"
            "skill = sys.argv[sys.argv.index('--skill') + 1]\n"
            "found = [os.path.join(d, f) for d, _, fs in os.walk(skill) for f in fs]\n"
            f"open({str(seen)!r}, 'w', encoding='utf-8').write('\\n'.join(found))\n"
            "open('answer.txt', 'w', encoding='utf-8').write('with the skill\\n')\n"
        ))
        code, out, err = run("--root", str(self.root), "--agent-cmd", f"{PY} {posix(spy)} {{prompt}}", "--mode", "with", "--out", str(self.tmp / "r.json"))
        self.assertEqual(code, 0, out + err)
        listing = seen.read_text(encoding="utf-8")
        self.assertIn("SKILL.md", listing)
        for leaked in ("solution", "task.json", "evals"):
            self.assertNotIn(leaked, listing)

    def test_an_agent_past_its_time_limit_is_stopped_with_its_children_and_the_result_is_still_written(self):
        slow = self.tmp / "slow_agent.py"
        write(slow, (
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"  # inherits the pipes and the working folder
            "time.sleep(60)\n"
        ))
        started = time.time()
        code, out, err = run("--root", str(self.root), "--agent-cmd", f"{PY} {posix(slow)} {{prompt}}", "--mode", "with", "--timeout", "3", "--out", str(self.tmp / "slow.json"))
        self.assertLess(time.time() - started, 40)
        self.assertEqual(code, 1, out + err)  # the task failed with the skill; not a crash
        result = self.results("slow.json")["demo/answer"]["with"]
        self.assertEqual((result["agent"]["timed_out"], result["passed"]), (True, False))
        self.assertIn("the agent timed out", out)
        self.assertNotIn("Traceback", err)

    def test_list_shows_the_tasks(self):
        code, out, err = run("--root", str(self.root), "--list")
        self.assertEqual(code, 0)
        self.assertIn("demo/answer:", out)


if __name__ == "__main__":
    unittest.main()
