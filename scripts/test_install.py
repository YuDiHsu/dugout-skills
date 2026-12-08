"""Tests for scripts/install.py lock handling (standard library unittest; run: python scripts/test_install.py)."""
import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import install  # noqa: E402

LOCK = "skills.lock.json"


def run_install(project: Path, source: str, select, force=False):
    info = {"source": source, "commit": "abc", "dirty": False}
    args = argparse.Namespace(select=select, path=str(project), target=None, force=force, dry_run=False,
                              allow_uncommitted=True, scaffold_adapters=False)
    err = io.StringIO()
    with mock.patch.object(install, "git_info", return_value=info), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(err):
        code = install.cmd_install(args, "project")
    return code, err.getvalue()


class SameSource(unittest.TestCase):
    def test_equivalent_forms(self):
        base = "https://github.com/O/R"
        for other in (base + ".git", base + "/", base + ".git/", "HTTPS://GitHub.com/O/R", "  " + base + "\n",
                      "git@github.com:O/R.git", "git@GitHub.com:O/R"):
            self.assertTrue(install.same_source(base, other), other)

    def test_different(self):
        self.assertFalse(install.same_source("https://github.com/O/R", "https://github.com/O/R2"))
        self.assertFalse(install.same_source("https://github.com/O/R", "https://gitlab.com/O/R"))


class LockKept(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name)
        self.names = sorted(s.name for s in install.discover())
        self.assertGreaterEqual(len(self.names), 2)

    def tearDown(self):
        self.tmp.cleanup()

    def lock(self):
        return json.loads((self.proj / ".agents" / install.LOCK_NAME).read_text(encoding="utf-8"))

    def test_select_repin_keeps_entries_across_url_forms(self):
        self.assertEqual(run_install(self.proj, "https://github.com/O/R", ["all"])[0], 0)
        code, err = run_install(self.proj, "git@github.com:O/R.git", [self.names[0]], force=True)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(self.lock()["skills"]), self.names)
        self.assertNotIn("[lock]", err)

    def test_takeover_keeps_entries_and_warns(self):
        run_install(self.proj, "https://github.com/O/R", ["all"])
        code, err = run_install(self.proj, "https://github.com/X/Y", [self.names[0]], force=True)
        self.assertEqual(code, 0)
        lock = self.lock()
        self.assertEqual(sorted(lock["skills"]), self.names)
        self.assertEqual(lock["source"], "https://github.com/X/Y")
        self.assertIn("[lock]", err)
        self.assertIn("https://github.com/O/R", err)
        self.assertIn(self.names[1], err)

    def test_other_source_without_force_fails(self):
        run_install(self.proj, "https://github.com/O/R", ["all"])
        with self.assertRaises(SystemExit):
            run_install(self.proj, "https://github.com/X/Y", [self.names[0]])


if __name__ == "__main__":
    unittest.main()
