import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ReportTests(unittest.TestCase):
    def test_report_prints_the_total(self):
        env = {"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
        done = subprocess.run(["python", "-I", "-S", str(ROOT / "report.py")], capture_output=True, text=True, encoding="utf-8", env=env)
        assert done.stdout.strip() == "total: 3", done.stderr

    def test_data_file_is_there(self):
        assert os.path.exists(ROOT / "data" / "items.csv")

    def test_git_is_available(self):
        done = subprocess.run(["git", "--version"], capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0
