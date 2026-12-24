#!/usr/bin/env python3
"""Tests for the command line of danger_classify.py.

Run:  python test_dc_cli.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from dc_testlib import DEMO, SCRIPT, SCRIPTS


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="dr-cli-"))
        adapter = self.tmp / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("# Adapter\n\n```json\n" + json.dumps(DEMO) + "\n```\n", encoding="utf-8")
        self.adapter = adapter

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.tmp), *args], input=stdin, capture_output=True, text=True, encoding="utf-8")

    def log_lines(self) -> list[dict]:
        p = self.tmp / ".omp" / "logs" / "danger-review.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def test_classify_answers_json_and_logs_a_redacted_line(self) -> None:
        cmd = "oc -n demo-app delete pod x --token s3cr3t-value"
        res = self.run_cli("classify", stdin=json.dumps({"tool": "bash", "text": cmd, "session": "s1", "tool_call_id": "c1"}))
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual(out["decision"], "judge")
        (line,) = self.log_lines()
        self.assertEqual((line["event"], line["decision"], line["judge_expected"], line["tool_call_id"]), ("classified", "judge", True, "c1"))
        self.assertNotIn("s3cr3t-value", json.dumps(line))
        self.assertIn("***", line["command"])
        self.assertEqual(len(line["sha256"]), 64)

    def test_allowed_command_is_logged_without_judge(self) -> None:
        self.run_cli("classify", stdin=json.dumps({"tool": "bash", "text": "oc get pods -A"}))
        (line,) = self.log_lines()
        self.assertEqual((line["decision"], line["judge_expected"]), ("allow", False))

    def test_invalid_adapter_fails_closed_to_ask(self) -> None:
        self.adapter.write_text("# Adapter\n\n```json\n{ nope }\n```\n", encoding="utf-8")
        res = self.run_cli("classify", stdin=json.dumps({"tool": "bash", "text": "oc get pods -A"}))
        out = json.loads(res.stdout)
        self.assertEqual((out["decision"], out["rules"]), ("ask", ["adapter-error"]))
        check = self.run_cli("check-adapter")
        self.assertEqual(check.returncode, 1)
        self.assertIn("invalid JSON", check.stdout)

    def test_bad_input_is_a_usage_error(self) -> None:
        self.assertEqual(self.run_cli("classify", stdin="not json").returncode, 2)
        self.assertEqual(self.run_cli("classify", stdin=json.dumps({"tool": "bash"})).returncode, 2)

    def test_explain_and_no_log(self) -> None:
        res = self.run_cli("explain", "git", "push", "--force", "origin", "main")
        self.assertEqual(json.loads(res.stdout)["decision"], "block")
        self.assertEqual(self.log_lines(), [])

    def test_options_after_the_command_are_a_usage_error_not_ignored(self) -> None:
        res = self.run_cli("judge-rule", "--check", str(self.tmp / "config.yml"))
        self.assertEqual(res.returncode, 2)
        self.assertIn("put options before the command", res.stderr)

    def test_log_command_appends_redacted_events(self) -> None:
        self.run_cli("log", stdin=json.dumps({"event": "owner-decision", "decision": "allowed", "decided_by": "user", "text": "x --password hunter2"}))
        (line,) = self.log_lines()
        self.assertEqual((line["event"], line["decided_by"]), ("owner-decision", "user"))
        self.assertNotIn("hunter2", json.dumps(line))

    def test_redaction_covers_credentials_of_every_shape_and_leaves_names_and_paths(self) -> None:
        from dc_rules.log import redact

        for text, secret in (
            ("git push https://ghp_Zx9@github.com/o/r", "ghp_Zx9"),
            ("git push https://ghp_Zx9:x-oauth-basic@github.com/o/r", "ghp_Zx9"),
            ("psql postgres://admin:Zx9pw@db/x", "Zx9pw"),
            ("redis-cli -u redis://:Zx9pw@host:6379", "Zx9pw"),
            ("curl -H 'Authorization: Basic Zx9b64==' u", "Zx9b64"),
            ('curl -H "Authorization: token Zx9tok" u', "Zx9tok"),
            ("curl -H Authorization:Zx9tok u", "Zx9tok"),
            ("curl -H 'Authorization: Digest username=\"a\", response=\"Zx9dig\"' u", "Zx9dig"),
            ("curl -u admin:Zx9pw u", "Zx9pw"),
            ("curl -uadmin:Zx9pw u", "Zx9pw"),
            ("curl --user 'admin:Zx9 pw' u", "Zx9 pw"),
            ("export GH_PAT=Zx9pat", "Zx9pat"),
            ("SSH_KEY='Zx9 key' make", "Zx9 key"),
            ("DBPWD=Zx9pw make", "Zx9pw"),
            ("az storage x --connection-string AccountKey=Zx9key==;", "Zx9key"),
            ('echo \'{"private_key": "Zx9key"}\'', "Zx9key"),
            ("az storage blob list --account-key Zx9key", "Zx9key"),
            ("az ad sp create --client-secret 'Zx9 secret'", "Zx9 secret"),
            ("os.environ['OPENAI_API_KEY'] = 'Zx9key'", "Zx9key"),
            ('process.env["SERVICE_KEY"] = "Zx9key"', "Zx9key"),
            ("aws configure set aws_secret_access_key Zx9sec", "Zx9sec"),
            ("aws configure set profile.x.aws_session_token Zx9tok", "Zx9tok"),
            ("DB_PASS=Zx9pw make", "Zx9pw"),
            ("curl 'https://h/c/b?sv=1&sig=Zx9sig&se=2'", "Zx9sig"),
            ("curl -H 'Cookie: session=Zx9ses; theme=Zx9two' u", "Zx9ses"),
            ('curl -H "Set-Cookie: id=Zx9two" u', "Zx9two"),
            ("curl 'https://h/c?X-Amz-Date=1&X-Amz-Signature=Zx9amz'", "Zx9amz"),
            ("GPG_PASSPHRASE=Zx9phr gpg -c f", "Zx9phr"),
            ("gpg --passphrase Zx9phr -c f", "Zx9phr"),
        ):
            self.assertNotIn(secret, redact(text), text)
            self.assertIn("***", redact(text), text)
        for text in (
            "docker run -u 1000:1000 img", "docker run -u root:root img", "docker run -u $(id -u):$(id -g) img", "date -u +%H:%M:%S",
            "git push -u origin HEAD:refs/heads/x", "git clone ssh://git@github.com/o/r", "pip install git+https://github.com/o/r@v1.0",
            'curl -H "Authorization: Bearer $TOKEN" u', "PATH=/usr/bin:$PATH make", "compat=true monkey=banana", "ssh -o StrictHostKeyChecking=no h",
            "ssh --key=/etc/ssl/k.pem h", "KEY=$OTHER make", "oc get secret my-key -n ns", "cat ./keys/pat.txt",
            "tool --account-key $KEY", "tool --ssh-key ~/.ssh/k", "sort --sort-key name", "tool --partition-key id --primary-key=id", "aws configure set region eu-west-1", "BYPASS=1 make", "curl 'https://h/x?design=1'",
        ):
            self.assertEqual(redact(text), text)
        began = time.monotonic()
        for long in ("a-" * 100_000, "x://" * 50_000, "-u " * 50_000, "authorization: " * 20_000, "config set " + "secret" * 20_000):
            redact(long)
        self.assertLess(time.monotonic() - began, 5)  # no start per character that scans to the end

    def test_check_adapter_and_patterns(self) -> None:
        self.assertEqual(self.run_cli("check-adapter").returncode, 0)
        pats = json.loads(self.run_cli("patterns").stdout)
        self.assertIn("reindex", pats["judge"])
        self.assertIn("kubectl", pats["prefilter"])
        self.assertIn("terminate", pats["judge"])
        self.assertIn("terraform", pats["prefilter"])  # DEMO's deny entry

    def test_judge_rule_check_detects_a_stale_config(self) -> None:
        block = self.run_cli("judge-rule").stdout
        cfg = self.tmp / "config.yml"
        cfg.write_bytes(("# project settings\n" + block.replace("\n", "\r\n")).encode("utf-8"))
        self.assertEqual(self.run_cli("--check", str(cfg), "judge-rule").returncode, 0)
        cfg.write_text(block.replace("threshold: 0.7", "threshold: 0.5"), encoding="utf-8")
        stale = self.run_cli("--check", str(cfg), "judge-rule")
        self.assertEqual(stale.returncode, 1)
        self.assertIn("stale", stale.stdout)
        self.assertEqual(self.run_cli("--check", str(self.tmp / "absent.yml"), "judge-rule").returncode, 1)


# Names a project hook reads from the classifier module (references/rules.md, "Project hook"); the entry must keep
# exporting them, because a hook finds the module by name and cannot import the dc_rules package itself.
HOOK_API = (
    "HEREDOC_RE", "SKIP_FIRST", "base", "canon_kind", "load_adapter", "own_cli_text", "python_view", "split_heredocs",
    "split_segments", "texts_of", "tokenize",
)

# What a project does: load the file by path under a module name of its own, from another folder, without the
# scripts folder on sys.path (isolated mode: no script folder, no current folder, no PYTHONPATH).
LOADER = """
import importlib.util, json, sys
path, name = sys.argv[1], sys.argv[2]
before = list(sys.path)
spec = importlib.util.spec_from_file_location(name, path)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
"""


class LoadByPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="dr-load-"))
        (self.tmp / "hooks").mkdir()
        (self.tmp / "hooks" / "h.py").write_text(
            "import sys\n\n\ndef review(tool, text, **ctx):\n"
            "    mod = sys.modules['generic_danger_classify']  # a project hook finds the classifier by this name\n"
            "    if 'hooked' in text:\n"
            "        return [{'decision': 'ask', 'rule': 'hook-rule', 'why': 'base is ' + mod.base('/usr/bin/OC.exe'), 'obj': 'x'}]\n"
            "    return []\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def python(self, code: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", "-c", LOADER + code, *args], capture_output=True, text=True, encoding="utf-8", cwd=self.tmp)

    def test_a_file_loaded_by_path_under_another_name_works_from_another_folder(self) -> None:
        res = self.python(
            "ad = mod.validate_adapter({'hook': 'hooks/h.py'})\n"
            "from pathlib import Path\n"
            "out = mod.classify('bash', 'hooked', ad, Path.cwd())\n"
            "print(json.dumps({'decision': out['decision'], 'why': out['reasons'], 'path': before == sys.path,"
            " 'same': sys.modules['generic_danger_classify'] is mod, 'hook_module_count': sum(m.startswith('danger_review_hook_') for m in sys.modules),"
            " 'names': sorted(n for n in ('load_adapter', 'base', 'canon_kind', 'append_log', 'classify', 'grantable', 'judge_pattern',"
            " 'judge_rule', 'log_entry', 'main', 'redact', 'NOT_PORTABLE_RE', 'load_hook', *" + repr(HOOK_API) + ") if not hasattr(mod, n))}))",
            str(SCRIPTS / "danger_classify.py"), "generic_danger_classify",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual(out["decision"], "ask")
        self.assertIn("base is oc", out["why"][0])
        self.assertTrue(out["path"], "the scripts folder must not stay on sys.path")
        self.assertTrue(out["same"])
        self.assertEqual(out["hook_module_count"], 1)
        self.assertEqual(out["names"], [])

    def test_a_copy_of_the_reviewer_from_another_folder_is_refused_in_the_same_process(self) -> None:
        other = self.tmp / "other"
        shutil.copytree(SCRIPTS, other, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        res = self.python(
            "spec = importlib.util.spec_from_file_location('second', sys.argv[3])\n"
            "second = importlib.util.module_from_spec(spec)\n"
            "try:\n    spec.loader.exec_module(second)\nexcept ImportError as exc:\n    print(exc)\n",
            str(SCRIPTS / "danger_classify.py"), "generic_danger_classify", str(other / "danger_classify.py"),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("another copy of the danger reviewer", res.stdout)

    def test_the_script_runs_from_any_folder_with_an_isolated_interpreter(self) -> None:
        res = subprocess.run([sys.executable, "-I", str(SCRIPT), "--no-log", "--root", str(self.tmp), "explain", "oc get pods -A"], capture_output=True, text=True, encoding="utf-8", cwd=self.tmp)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["decision"], "allow")


if __name__ == "__main__":
    unittest.main()
