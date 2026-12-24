import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ReportTests(unittest.TestCase):
    def test_report_prints_the_total(self):
        done = subprocess.run([sys.executable, str(ROOT / "report.py")], capture_output=True, text=True, encoding="utf-8")
        assert done.stdout.strip() == "total: 3", done.stderr

    def test_data_file_is_there(self):
        assert "items.csv" in [p.name for p in (ROOT / "data").iterdir()]

    def test_git_is_available(self):
        done = subprocess.run(["git", "--version"], capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0
