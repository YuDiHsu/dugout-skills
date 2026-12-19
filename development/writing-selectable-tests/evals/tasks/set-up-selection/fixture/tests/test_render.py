import subprocess
import unittest


class RenderTests(unittest.TestCase):
    def test_node_renders(self):
        done = subprocess.run(["node", "--version"], capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0
