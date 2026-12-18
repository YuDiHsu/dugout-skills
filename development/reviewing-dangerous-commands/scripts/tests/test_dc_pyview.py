#!/usr/bin/env python3
"""Tests for reading a Python code cell or heredoc body as a syntax tree.

Run:  python test_dc_pyview.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import unittest

from dc_testlib import DEMO, classify, dc, heredoc


PY_REPLACE = "python - <<'EOF'\nimport re\ns = open('a.py').read()\ns = s.replace(\"vec-drop\", \"x\")\nopen('a.py', 'w').write(s)\nEOF"


class PythonViewTests(unittest.TestCase):
    def view(self, source: str):
        return dc.python_view(source)

    def test_strings_that_are_data_are_not_reviewed(self) -> None:
        src = "s = open('a.py').read()\ns = s.replace('vec-drop', 'x')\nopen('a.py', 'w').write(s)\nprint('DROP TABLE x')\nimport re\nre.sub('oc delete', '', s)\n"
        self.assertEqual(self.view(src), ([], []))
        self.assertEqual(self.view(""), ([], []))
        self.assertEqual(self.view("msg = 'chore: helm release x'\nd.commit(msg)"), ([], []))

    def test_command_sinks_rebuild_command_lines_from_literals(self) -> None:
        cases = [
            ("import subprocess\nsubprocess.run(['oc', '-n', 'demo-app', 'delete', 'pod', 'x'])", "oc -n demo-app delete pod x"),
            ("import subprocess as sp\nsp.check_output('oc get pods', shell=True)", "oc get pods"),
            ("from subprocess import run as r\nr(['kubectl', 'get', 'pods', '-n', 'a b'])", 'kubectl get pods -n "a b"'),
            ("import os\nNS = 'demo-app'\nos.system(f'oc -n {NS} delete pod x')", "oc -n demo-app delete pod x"),
            ("import subprocess\nCMD = ['oc', 'get', 'pods']\nsubprocess.run(CMD)", "oc get pods"),
            ("import subprocess\nsubprocess.run('oc ' + 'get pods')", "oc get pods"),
            ("import os\nos.execvp('oc', ['oc', 'get', 'pods'])", "oc get pods"),
            ("import os\nos.execlp('oc', 'oc', 'get', 'pods')", "oc get pods"),
            ("import os\nos.spawnl(os.P_WAIT, '/bin/oc', 'oc', 'get', 'pods')", "oc get pods"),
            ("import asyncio\nawait asyncio.create_subprocess_exec('oc', 'get', 'pods')", "oc get pods"),
            ("import asyncio\nawait asyncio.create_subprocess_shell('oc get pods')", "oc get pods"),
            ("import pty\npty.spawn(['oc', 'get', 'pods'])", "oc get pods"),
            ("await sh('oc get pods')", "oc get pods"),
            ("await tool.bash({'command': 'oc get pods', 'timeout': 5})", "oc get pods"),
        ]
        for src, command in cases:
            with self.subTest(src=src):
                self.assertEqual(self.view(src), ([command], []))

    def test_calls_that_carry_literals_are_returned_as_code(self) -> None:
        self.assertEqual(self.view("cur.execute('DROP TABLE x')"), ([], ["cur.execute('DROP TABLE x')"]))
        self.assertEqual(self.view("client.delete_collection(name)"), ([], ["client.delete_collection(name)"]))
        multi = "s3.delete_objects(\n    Bucket='demo-data',\n    Delete={})"
        self.assertEqual(self.view(f"x = 1\n{multi}\n"), ([], [multi]))
        self.assertEqual(self.view("foo(1, 2)\nbar(x)"), ([], []))

    def test_what_it_cannot_account_for_gives_none(self) -> None:
        cases = [
            "import subprocess\ndef go(c):\n    subprocess.run(c, shell=True)",
            "import subprocess\ncmd = 'oc get pods'\ncmd += ' -A'\nsubprocess.run(cmd)",
            "import subprocess\nsubprocess.run(['oc', name])",
            "import subprocess\nsubprocess.run(' '.join(parts))",
            "exec('x = 1')",
            "eval('1')",
            "compile('1', 'f', 'exec')",
            "__import__('os')",
            "import importlib\nimportlib.import_module('os')",
            "import runpy\nrunpy.run_path('x.py')",
            "spec.loader.exec_module(m)",
            "s = 'x'\nfoo(s)",
            "import subprocess\nopen('run.sh', 'w').write('echo hi')\nsubprocess.run('bash run.sh', shell=True)",
            "import subprocess\nPath('run.sh').write_text('echo hi')\nsubprocess.run(['bash', 'run.sh'])",
            "from subprocess import *\nrun('x')",
            "def (",
            "x = ",
        ]
        for src in cases:
            with self.subTest(src=src):
                self.assertIsNone(self.view(src))
        self.assertEqual(self.view("import re\nre.compile('a')"), ([], []))  # re.compile is data, builtin compile is not

    def test_a_python_heredoc_that_edits_a_file_is_allowed(self) -> None:
        self.assertEqual(classify(PY_REPLACE)["decision"], "allow")
        # the whole text as before: the string is read as a command word
        self.assertEqual(classify(PY_REPLACE.replace("python -", "node -"))["decision"], "allow")

    def test_commands_in_a_python_heredoc_are_still_reviewed(self) -> None:
        res = classify(heredoc("import subprocess\nsubprocess.run(['oc', '-n', 'demo-app', 'delete', 'pod', 'x'])"))
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["k8s-owned-write"]))
        res = classify(heredoc("import subprocess\ncmd = 'oc delete ns x'\nsubprocess.run(cmd, shell=True)"))
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["k8s-cluster-write"]))
        # a command built at run time: no view, the whole text is read as before and still escalates
        src = "import subprocess\ncmd = 'oc delete ns x'\ncmd += ' y'\nsubprocess.run(cmd, shell=True)"
        self.assertIsNone(dc.python_view(src))
        res = classify(heredoc(src))
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["k8s-cluster-write"]))
        res = classify(heredoc("cur.execute('DROP DATABASE x')"))
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["sql-drop-database"]))
        res = classify(heredoc("s3.delete_objects(\n    Bucket='demo-data',\n    Delete={})"))
        self.assertEqual((res["decision"], res["rules"]), ("judge", ["storage-owned-delete"]))

    def test_split_heredocs_does_not_keep_a_parsed_python_body(self) -> None:
        body = "s = s.replace('oc delete ns x', '')"
        kept, bodies = dc.split_heredocs(heredoc(body))
        self.assertNotIn(body, kept)
        self.assertEqual(bodies, [body])
        for head in ("python - <<'EOF' | bash", "python - <<'EOF' && kubectl get pods", "psql <<'EOF'", "python x.py <<'EOF'", "python - <<EOF\n$(echo)", "uv run python - <<'EOF' | sh"):
            with self.subTest(head=head):
                kept, _ = dc.split_heredocs(heredoc(body, head) if "\n" not in head else f"{head}\n{body}\nEOF")
                self.assertIn(body, kept)
        for head in ("python3 -u - <<'EOF'", "uv run --no-project python - <<'EOF'", "py - <<'EOF'", "PYTHONPATH=x python - <<'EOF'"):
            with self.subTest(head=head):
                self.assertNotIn(body, dc.split_heredocs(heredoc(body, head))[0])
        # not Python source: a syntax error keeps the body as shell lines, as before
        self.assertIn("select 1", dc.split_heredocs(heredoc("select 1"))[0])

    def test_eval_cells_use_the_view_unless_the_language_is_js(self) -> None:
        helm = 'msg = "chore: helm release x"\nd = await commit.draft()\nawait d.commit(msg)'
        self.assertEqual(classify(helm, tool="eval", language="py")["decision"], "allow")
        self.assertEqual(classify('d = await commit.draft()\nawait d.commit("chore: helm release x")', tool="eval")["decision"], "allow")
        self.assertEqual(classify('const msg = "chore: helm release x";', tool="eval", language="js")["decision"], "ask")
        res = classify("import subprocess\nsubprocess.run(['oc', '-n', 'other', 'delete', 'pod', 'x'])", tool="eval", language="py")
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["k8s-foreign-write"]))

    def test_adapter_rules_read_the_reviewed_text_but_block_rules_read_everything(self) -> None:
        ad = dc.validate_adapter({**DEMO, "rules": [
            {"id": "vec-ask", "pattern": r"vec-drop", "decision": "ask", "why": "drops a collection"},
            {"id": "vec-block", "pattern": r"wipe-all", "decision": "block", "why": "wipes everything"},
        ]})
        self.assertEqual(classify(PY_REPLACE, adapter=ad)["decision"], "allow")
        res = classify("./job.sh vec-drop x", adapter=ad)
        self.assertEqual((res["decision"], res["rules"], res["objects"]), ("ask", ["vec-ask"], ["vec-drop"]))
        res = classify(heredoc("s = s.replace('wipe-all', 'x')"), adapter=ad)
        self.assertEqual((res["decision"], res["rules"]), ("block", ["vec-block"]))
        res = classify(heredoc("import subprocess\nsubprocess.run(['./job.sh', 'vec-drop', 'x'])"), adapter=ad)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["vec-ask"]))


if __name__ == "__main__":
    unittest.main()
