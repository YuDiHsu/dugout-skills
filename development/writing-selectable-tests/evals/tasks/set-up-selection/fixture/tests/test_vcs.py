import subprocess
import sys
import unittest


class VcsTests(unittest.TestCase):
    def test_git_answers(self):
        done = subprocess.run(["git", "--version"], capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0, sys.platform
