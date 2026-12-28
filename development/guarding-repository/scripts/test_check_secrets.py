#!/usr/bin/env python3
"""Tests for check_secrets.py (Python 3.9+, standard library only).

Run:  python test_check_secrets.py [-v]
Every test stages changes in a throwaway git repository in a temporary folder; skipped when git is missing.
All "secrets" below are made-up strings. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check_secrets.py"
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
DOT_ENV = "." + "env"  # the file name of an environment file, spelled out in one place


@unittest.skipIf(shutil.which("git") is None, "git is not installed")
class SecretsTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="secrets-test-")  # its cleanup removes git's read-only objects on Windows too
        self.addCleanup(folder.cleanup)
        self._tmp = folder.name
        self.root = Path(self._tmp).resolve()
        self.git("init", "-q")
        self.write("README.md", "# demo\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=str(self.root), env=GIT_ENV, capture_output=True, text=True, encoding="utf-8", check=True)

    def write(self, rel: str, text: str) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))

    def stage_hook(self, rel: str, text: str, *extra: str):
        self.write(rel, text)
        self.git("add", "-A")
        return subprocess.run([sys.executable, str(SCRIPT), *extra], cwd=str(self.root), capture_output=True, text=True, encoding="utf-8")

    def unstage_remove(self, rel: str) -> None:
        os.remove(self.root / rel)
        self.git("add", "-A")

    def assertBlocked(self, r, needle: str) -> None:
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("blocked:", r.stderr)
        self.assertIn(needle, r.stderr)

    def test_help(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--exclude", r.stdout)

    def test_clean_change_passes(self) -> None:
        r = self.stage_hook("app.py", "import os\npassword = os.environ['PASSWORD']\ntoken = get_token()\n")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_placeholders_pass(self) -> None:
        text = "API_TOKEN=changeme\nDB_PASSWORD=${DB_PASSWORD}\nSECRET_KEY=<your-key>\nTOKEN=xxxx\nPASSWORD=\"your-password\"\n"
        self.assertEqual(self.stage_hook("config.sh", text).returncode, 0)

    def test_environment_files_blocked_but_example_allowed(self) -> None:
        self.assertBlocked(self.stage_hook(DOT_ENV, "A=1\n"), f"{DOT_ENV}: environment file")
        self.unstage_remove(DOT_ENV)
        self.assertBlocked(self.stage_hook("prod" + DOT_ENV, "A=1\n"), f"prod{DOT_ENV}: environment file")
        self.unstage_remove("prod" + DOT_ENV)
        r = self.stage_hook(DOT_ENV + ".example", "A=1\n")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_assigned_secret_blocked_and_value_masked(self) -> None:
        r = self.stage_hook("settings.sh", "export DB_PASSWORD=hunter2hunter2\n")
        self.assertBlocked(r, "settings.sh:")
        self.assertNotIn("hunter2", r.stderr)
        self.unstage_remove("settings.sh")
        r = self.stage_hook("app.py", "client = Client(api_key=\"sk_live_abcdef123\")\n")
        self.assertBlocked(r, "app.py:")
        self.assertNotIn("sk_live", r.stderr)

    def test_aws_key_blocked(self) -> None:
        self.assertBlocked(self.stage_hook("notes.txt", "key AKIAABCDEFGHIJKLMNOP here\n"), "AWS access key")

    def test_private_key_blocked(self) -> None:
        self.assertBlocked(self.stage_hook("id.txt", "-----BEGIN RSA PRIVATE KEY-----\n"), "private key")

    def test_tls_verification_disabled_in_python_only(self) -> None:
        self.assertBlocked(self.stage_hook("app.py", "requests.get(u, verify=False)\n"), "TLS verification disabled")
        self.assertBlocked(self.stage_hook("app.py", "ctx.verify_mode = ssl.CERT_NONE\n"), "TLS verification disabled")
        self.assertEqual(self.stage_hook("app.py", "ok = 1\n").returncode, 0)
        self.assertEqual(self.stage_hook("notes.md", "never use verify=False\n").returncode, 0)

    def test_no_file_name_or_neighbour_hides_a_secret(self) -> None:
        key = "AKIAABCDEFGHIJKLMNOP\n"
        for name in ("設定.txt", "my conf.txt", "子目錄/a b.txt"):
            with self.subTest(name=name):
                self.assertBlocked(self.stage_hook(name, key), f"{name}: AWS access key")
                self.unstage_remove(name)
        self.assertBlocked(self.stage_hook("設定/" + DOT_ENV, "A=1\n"), f"設定/{DOT_ENV}: environment file")
        self.unstage_remove("設定/" + DOT_ENV)
        for before in ("++ x\n", "-- x\n", "a\fb\n"):  # `++ x` is shown as `+++ x`, which looks like a file header
            with self.subTest(before=before):
                self.assertBlocked(self.stage_hook("notes.txt", before + key), "notes.txt: AWS access key")
        (self.root / "latin.txt").write_bytes(b"caf\xe9\n")  # not UTF-8, and first in the diff
        self.assertBlocked(self.stage_hook("notes.txt", key), "notes.txt: AWS access key")

    def test_the_users_diff_settings_and_attributes_do_not_hide_a_secret(self) -> None:
        key = "AKIAABCDEFGHIJKLMNOP\n"
        for setting in ("diff.mnemonicPrefix", "diff.noprefix"):
            with self.subTest(setting=setting):
                self.git("config", setting, "true")
                self.assertBlocked(self.stage_hook("tools/notes.txt", key), "tools/notes.txt: AWS access key")
                self.git("config", "--unset", setting)
        self.git("config", "diff.relative", "true")
        r = subprocess.run([sys.executable, str(SCRIPT)], cwd=str(self.root / "tools"), capture_output=True, text=True, encoding="utf-8")
        self.assertBlocked(r, "tools/notes.txt: AWS access key")
        self.unstage_remove("tools/notes.txt")
        self.write(".gitattributes", "*.txt -diff\n")
        self.assertBlocked(self.stage_hook("notes.txt", key), "notes.txt: AWS access key")

    def test_a_link_replaced_by_a_file_is_read_and_a_binary_file_is_not(self) -> None:
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=str(self.root), input=b"README.md", capture_output=True, check=True)
        self.git("update-index", "--add", "--cacheinfo", "120000," + blob.stdout.decode("ascii").strip() + ",link.txt")
        self.git("commit", "-q", "-m", "link")
        self.assertBlocked(self.stage_hook("link.txt", "AKIAABCDEFGHIJKLMNOP\n"), "link.txt: AWS access key")
        self.unstage_remove("link.txt")
        self.assertEqual(self.stage_hook("image.bin", "\0\nAKIAABCDEFGHIJKLMNOP\n").returncode, 0)

    def test_exclude_glob(self) -> None:
        text = "AKIAABCDEFGHIJKLMNOP\n"
        self.assertBlocked(self.stage_hook("tools/hooks/h.txt", text), "AWS access key")
        self.assertEqual(self.stage_hook("tools/hooks/h.txt", text, "--exclude", "tools/hooks/*").returncode, 0)

    def test_usage_error_exits_2(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--bogus"], cwd=str(self.root), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
