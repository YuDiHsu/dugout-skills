#!/usr/bin/env python3
"""Tests for reading a Python code cell or heredoc body as a syntax tree.

Run:  python test_dc_pyview.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import time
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
            "s = ['x']\nfoo(s)",
            "s = 'x'\ns = 'y'\nfoo(s)",
            "s = 'x\\ny'\nfoo(s)",
            "import subprocess\nrun = subprocess.run\nrun('oc get pods', shell=True)",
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

    def test_a_name_that_holds_one_known_string_is_read_as_that_string(self) -> None:
        self.assertEqual(self.view("s = 'x'\nfoo(s)"), ([], ["foo(s)", "foo('x')", "_(s = 'x')", "_(_)"]))
        self.assertIn("storage-foreign", classify("B = 'other'\ns3.delete_objects(Bucket=B, Delete={})", tool="eval", language="py")["rules"])
        # a lookup helper from an earlier cell: a file name and a pattern are not an action
        src = "D = 'app/worker.py'\nq = {}\nq['kafka'] = L(D, r'^def conf', r'NewTopic\\(name, 1, 1')  # oc delete ns x\nfor a, b in q.items(): print(a, b)"
        self.assertEqual(classify(src, tool="eval", language="py")["decision"], "allow")

    def test_strings_reach_a_call_through_names_defaults_returns_and_lists(self) -> None:
        for src in (
            "s = 'DROP DATABASE x'\ncur.execute(s)",
            "a = 'DROP DATABASE x'\nb = a\ncur.execute(b)",
            "def go(s='DROP DATABASE x'):\n    cur.execute(s)\ngo()",
            "def text():\n    return 'DROP DATABASE x'\ncur.execute(text())",
            "class C:\n    sql = 'DROP DATABASE x'\ncur.execute(C.sql)",
            "todo = []\ntodo.append('DROP DATABASE x')\nfor s in todo:\n    cur.execute(s)",
            "for s in ['DROP DATABASE x']:\n    cur.execute(s)",
        ):
            with self.subTest(src=src):
                res = classify(src, tool="eval", language="py")
                self.assertEqual((res["decision"], res["rules"]), ("ask", ["sql-drop-database"]))

    def test_a_function_that_passes_its_arguments_on_is_reviewed_where_it_is_called(self) -> None:
        for src in (
            "def q(s):\n    cur.execute(s)\nq('DROP DATABASE x')",
            "def q(s):\n    t = s + ';'\n    cur.execute(t)\nq('DROP DATABASE x')",
            "def q(s):\n    cur.execute(s)\ndef r(s):\n    q(s)\nr('DROP DATABASE x')",
            "def q(*a, **k):\n    cur.execute(*a)\nq('DROP DATABASE x')",
            "def add(s):\n    cur.execute(s)\nadd('DROP DATABASE x')",
            "class DB:\n    def run(self, s):\n        self.cur.execute(s)\nDB().run('DROP DATABASE x')",
            "class DB:\n    def __init__(self, s):\n        self.s = s\n    def go(self):\n        cur.execute(self.s)\nDB('DROP DATABASE x').go()",
            "def q(s):\n    cur.execute(s)\nx = 'DROP DATABASE x'\nq(x)",
            "def ap(f, s):\n    f(s)\nap(cur.execute, 'DROP DATABASE x')",
            "log = lambda s: cur.execute(s)\nlog('DROP DATABASE x')",
            "import subprocess\nsubprocess.run(['psql'], input='DROP DATABASE x', text=True)",
        ):
            with self.subTest(src=src):
                res = classify(src, tool="eval", language="py")
                self.assertEqual((res["decision"], res["rules"]), ("ask", ["sql-drop-database"]))
        # a helper that only reads, writes or compares keeps its arguments as data
        src = "import re\ndef sub(path, pairs):\n    t = open(path).read()\n    for a, b in pairs:\n        assert t.count(a) == 1\n        t = t.replace(a, b)\n    open(path, 'w').write(t)\nsub('a.md', [('x', 'DROP DATABASE x')])"
        self.assertEqual(self.view(src), ([], []))

    def test_a_grant_command_that_reaches_a_runner_through_a_name_is_refused(self) -> None:
        script = "python .agents/skills/reviewing-dangerous-commands/scripts/danger_classify.py grant"
        for src in (f"cmd = '{script}'\nhost.run(cmd)", f"def go(c):\n    host.run(c)\ngo('{script}')", f"import subprocess\nrun = subprocess.run\nrun('{script}', shell=True)"):
            with self.subTest(src=src):
                self.assertIn("approval-forgery", classify(src, tool="eval", language="py")["rules"])

        # reading the script is not starting it
        read = "python -c \"\nimport ast\nast.parse(open('danger_classify.py',encoding='utf-8').read())\""
        self.assertEqual(classify(read)["decision"], "allow")

    def test_a_string_whose_way_is_not_certain_has_the_whole_text_reviewed(self) -> None:
        drop = "'DROP DATABASE x'"
        for src in (
            f"from pathlib import Path\np = Path('x.sql')\np.write_text({drop})\ncur.execute(p.read_text())",
            f"p = 'x.sql'\nopen(p, 'w').write({drop})\nhost.run_script(p)",
            f"import io\nb = io.StringIO('-- x')\nb.write({drop})\nhost.run(b)",
            f"todo = ['SET x=1']\ndef add_sql(s):\n    todo.append(s)\nadd_sql({drop})\nfor s in todo:\n    cur.execute(s)",
            f"class Job:\n    sql = {drop}\n    def __init__(self):\n        self.name = 'nightly'\n    def go(self):\n        cur.execute(self.sql)\nJob().go()",
            f"for type in [{drop}]:\n    cur.execute(type)",
            f"cmds = [\n    'delete pod tmp-1',\n    {drop},\n]\nfor c in cmds:\n    host.run(c)",
            f"s = 'x'\nmatch 1:\n    case s:\n        pass\nfoo(s, {drop})",
            f"s = 'SELECT 1'\nglobals()['s'] = {drop}\ncur.execute(s)",
            "s = 'DROP\tDATABASE x'\ncur.execute(s)",
        ):
            with self.subTest(src=src):
                self.assertEqual(classify(src, tool="eval", language="py")["decision"], "ask")
        # a known name given to one call hides nothing of the rest of the source
        for src in (
            f"class Job:\n    sql = {drop}\n    def go(self):\n        cur.execute(self.sql)\nJob().go()",
            f"S = None\ndef put():\n    global S\n    S = {drop}\nput()\ncur.execute(S)",
            f"q = Q()\nq.sql = {drop}\nq.run()",
            f"import os\nos.environ['Q'] = {drop}\nos.system('psql -c \"$Q\"')",
            f"import subprocess\nsubprocess.run(['docker', 'exec', '-i', 'db', 'psql'], input={drop}, text=True)",
            f"local['psql']['-c', {drop}]()",
            "drop = admin.delete_topics\ndrop([h])",
            f"import subprocess\nsubprocess.run(\"echo {drop} > x.sql\", shell=True)\nhost.run_script(h)",
            f"for type in [{drop}]:\n    cur.go(type.x)",
            "with Producer(conf) as p: p.produce(h, b'x')",
        ):
            with self.subTest(src=src):
                self.assertEqual(classify(f"h = 'db1'\nconnect(h)\n{src}", tool="eval", language="py")["decision"], "ask")

    def test_an_alias_of_a_reader_is_a_reader(self) -> None:
        src = "import pathlib\nP = pathlib.Path\ndef wr(p, s):\n    P(p).write_text(s)\nwr('a.md', 'oc delete ns x')"
        self.assertEqual(self.view(src), ([], []))

    def test_a_long_chain_of_methods_is_read_quickly(self) -> None:
        body = "".join(f"    def m{i}(self, s):\n        self.m{i + 1}(s)\n        u{i}(s)\n" for i in range(400))
        start = time.monotonic()
        self.assertIsNotNone(self.view(f"class C:\n{body}C().m0('x')"))
        self.assertLess(time.monotonic() - start, 5)

    def test_an_escaped_parenthesis_is_a_pattern_not_a_call(self) -> None:
        self.assertEqual(classify("L('a.py', r'delete_topics\\(')", tool="eval", language="py")["decision"], "allow")
        self.assertEqual(classify("remote(\"admin.delete_topics(['shared-events'])\")", tool="eval", language="py")["decision"], "ask")
        self.assertEqual(classify("kafka-topics --bootstrap-server b:9092 --delete --topic x\\(")["decision"], "ask")
        for text in ("r'python -c admin.delete_topics\\(names\\)'", "r'python -c admin.delete_topics\\(names\")\"'", "r'admin.delete_topics\\(names\\)'"):
            with self.subTest(text=text):
                self.assertEqual(classify(f"host.run({text})", tool="eval", language="py")["decision"], "ask")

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
        js = 'const msg = "chore: helm upgrade x";'  # no Python: read line by line, where a verb of helm counts
        self.assertEqual(classify(js, tool="eval", language="js")["decision"], "ask")
        self.assertEqual(classify(js.replace("upgrade", "release"), tool="eval", language="js")["decision"], "allow")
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
