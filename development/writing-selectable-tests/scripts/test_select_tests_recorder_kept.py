#!/usr/bin/env python3
"""End-to-end tests of who inherits what a test read: every place where a result can stay behind for a later test keeps the
later test selected, and a read that left nothing behind stays with the test that made it. Needs pytest and coverage, else skipped.

Run:  python test_select_tests_recorder_kept.py
"""

from __future__ import annotations

import importlib.abc
import importlib.util
import os
import sys
import unittest
from typing import Dict, List, Optional

from select_tests_recorder_testlib import HAVE, RECORDER, MiniCase, store_of
from test_select_tests import new_temp, rmtree, tearDownModule  # noqa: F401

READ = "def read(path):\n    with open(path, encoding='utf-8') as fh:\n        return fh.read()\n\n"
FIRST = "from pkg import helper\n\ndef test_a():\n    assert helper.get()\n"
SECOND = "from pkg import helper\n\ndef test_b():\n    assert helper.get()\n"


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class KeptResultTests(MiniCase):
    """test_a makes the helper read data/f.txt, test_b only receives what the helper kept."""

    def both_selected(self, files: Dict[str, str], change: str = "data/f.txt", expected: Optional[List[str]] = None) -> None:
        root = self.recorded({"data/f.txt": "one\n", "tests/test_a.py": FIRST, "tests/test_b.py": SECOND, **files})
        self.assertEqual(self.selected_after(root, change, "two\n"), expected or ["tests/test_a.py", "tests/test_b.py"])

    def helper(self, code: str, **more: str) -> None:
        self.both_selected({"pkg/helper.py": READ + code, **more})

    def test_a_module_global(self):
        self.helper("VALUE = ''\n\ndef get():\n    global VALUE\n    if not VALUE:\n        VALUE = read('data/f.txt')\n    return VALUE\n")

    def test_a_singleton_guarded_by_none(self):
        self.helper(
            "class Config:\n    def __init__(self):\n        self.text = read('data/f.txt')\n\n_ONE = None\n\n"
            "def get():\n    global _ONE\n    if _ONE is None:\n        _ONE = Config()\n    return _ONE.text\n"
        )

    def test_an_lru_cache_with_and_without_a_limit(self):
        for size in ("None", "4"):
            with self.subTest(maxsize=size):
                self.helper(f"import functools\n\n@functools.lru_cache(maxsize={size})\ndef get():\n    return read('data/f.txt')\n")

    def test_a_cache_by_key_when_the_second_test_also_reads_another_key(self):
        helper = READ + "_C = {}\n\ndef get(name):\n    if name not in _C:\n        _C[name] = read('data/' + name)\n    return _C[name]\n"
        files = {
            "data/g.txt": "g\n", "pkg/helper.py": helper,
            "tests/test_a.py": "from pkg import helper\n\ndef test_a():\n    assert helper.get('f.txt')\n",
            "tests/test_b.py": "from pkg import helper\n\ndef test_b():\n    assert helper.get('f.txt')\n    assert helper.get('g.txt')\n",
        }
        self.both_selected(files)

    def test_a_class_attribute(self):
        self.helper("class Box:\n    text = None\n\ndef get():\n    if Box.text is None:\n        Box.text = read('data/f.txt')\n    return Box.text\n")

    def test_an_instance_held_by_a_module(self):
        for body in ("", "    __slots__ = ('text',)\n"):
            with self.subTest(body=body):
                self.helper(
                    "class Box:\n" + body + "    def __init__(self):\n        self.text = None\n\n    def load(self):\n        if self.text is None:\n"
                    "            self.text = read('data/f.txt')\n        return self.text\n\nBOX = Box()\n\ndef get():\n    return BOX.load()\n"
                )

    def test_a_closure(self):
        self.helper(
            "def make():\n    kept = None\n\n    def inner():\n        nonlocal kept\n        if kept is None:\n            kept = read('data/f.txt')\n"
            "        return kept\n    return inner\n\nget = make()\n"
        )

    def test_a_default_argument_and_a_function_attribute(self):
        self.helper("def get(kept=[]):\n    if not kept:\n        kept.append(read('data/f.txt'))\n    return kept[0]\n")
        self.helper("def get():\n    if not hasattr(get, 'kept'):\n        get.kept = read('data/f.txt')\n    return get.kept\n")

    def test_a_thread_local_and_a_context_variable(self):
        self.helper(
            "import threading\n\n_L = threading.local()\n\ndef get():\n    if not hasattr(_L, 'text'):\n        _L.text = read('data/f.txt')\n    return _L.text\n"
        )
        self.helper(
            "import contextvars\n\n_V = contextvars.ContextVar('v', default='')\n\ndef get():\n    if not _V.get():\n        _V.set(read('data/f.txt'))\n    return _V.get()\n"
        )

    def test_a_buffer_that_is_filled_in_place(self):
        self.helper("import io\n\n_B = io.StringIO()\n\ndef get():\n    if not _B.getvalue():\n        _B.write(read('data/f.txt'))\n    return _B.getvalue()\n")

    def test_a_value_a_helper_stores_in_another_module(self):
        self.both_selected({
            "pkg/box.py": "ITEMS = {}\n",
            "pkg/helper.py": READ + "from pkg import box\n\ndef get():\n    box.ITEMS.setdefault('f', read('data/f.txt'))\n    return True\n",
            "tests/test_b.py": "from pkg import box\n\ndef test_b():\n    assert box.ITEMS.get('f', 'x')\n",
        })

    def test_a_module_loaded_by_path_and_kept_by_a_helper(self):
        self.both_selected({
            "extra/tool.py": "VALUE = open('data/f.txt', encoding='utf-8').read()\n",
            "pkg/helper.py": (
                "import importlib.util\n\n_M = None\n\ndef get():\n    global _M\n    if _M is None:\n"
                "        spec = importlib.util.spec_from_file_location('tool', 'extra/tool.py')\n        _M = importlib.util.module_from_spec(spec)\n"
                "        spec.loader.exec_module(_M)\n    return _M.VALUE\n"
            ),
        })

    def test_a_global_of_a_conftest(self):
        self.both_selected({
            "tests/conftest.py": (
                "import pytest\n\n_KEPT = {}\n\n@pytest.fixture\ndef text():\n    if 'f' not in _KEPT:\n"
                "        with open('data/f.txt', encoding='utf-8') as fh:\n            _KEPT['f'] = fh.read()\n    return _KEPT['f']\n"
            ),
            "tests/test_a.py": "def test_a(text):\n    assert text\n", "tests/test_b.py": "def test_b(text):\n    assert text\n",
        })

    def test_a_session_fixture_and_what_a_test_adds_to_its_value(self):
        conftest = (
            "import pytest\n\n@pytest.fixture(scope='session')\ndef box():\n    with open('data/g.txt', encoding='utf-8') as fh:\n        return {'g': fh.read()}\n"
        )
        fill = "def test_{0}(box):\n    if 'f' not in box:\n        with open('data/f.txt', encoding='utf-8') as fh:\n            box['f'] = fh.read()\n    assert box['f']\n"
        files = {
            "data/g.txt": "g\n", "tests/conftest.py": conftest, "tests/test_a.py": fill.format("a"), "tests/test_b.py": fill.format("b"),
            "tests/test_c.py": "def test_c():\n    pass\n",
        }
        self.both_selected(files)
        self.both_selected(files, "data/g.txt")

    def test_a_connection_in_a_session_fixture_whose_content_cannot_be_seen(self):
        self.both_selected({
            "tests/conftest.py": "import sqlite3\nimport pytest\n\n@pytest.fixture(scope='session')\ndef db():\n    con = sqlite3.connect(':memory:')\n    yield con\n    con.close()\n",
            "pkg/helper.py": READ + (
                "def get(db):\n    db.execute('create table if not exists t (x text)')\n    if not db.execute('select count(*) from t').fetchone()[0]:\n"
                "        db.execute('insert into t values (?)', (read('data/f.txt'),))\n    return db.execute('select x from t').fetchone()[0]\n"
            ),
            "tests/test_a.py": "from pkg import helper\n\ndef test_a(db):\n    assert helper.get(db)\n",
            "tests/test_b.py": "from pkg import helper\n\ndef test_b(db):\n    assert helper.get(db)\n",
            "tests/test_c.py": "from pkg import helper\n\ndef test_c():\n    assert helper.read('pkg/__init__.py') == ''\n",
        })

    def test_the_output_of_a_child_process(self):
        self.both_selected({
            "pkg/worker.py": "print(open('data/f.txt', encoding='utf-8').read())\n",
            "pkg/helper.py": (
                "import subprocess, sys\n\n_OUT = {}\n\ndef get():\n    if 'f' not in _OUT:\n"
                "        _OUT['f'] = subprocess.run([sys.executable, 'pkg/worker.py'], capture_output=True, text=True).stdout\n    return _OUT['f']\n"
            ),
        })

    def test_a_file_one_test_writes_and_the_next_reads(self):
        target = os.path.join(new_temp("select-tests-shared-"), "out.txt").replace("\\", "/")
        self.addCleanup(rmtree, os.path.dirname(target))
        make = f"TARGET = {target!r}\n\n"
        self.helper(make + (
            "import os\n\ndef get():\n    if not os.path.exists(TARGET):\n        text = read('data/f.txt')\n        with open(TARGET + '.new', 'w', encoding='utf-8') as fh:\n"
            "            fh.write(text)\n        os.replace(TARGET + '.new', TARGET)\n    return read(TARGET)\n"
        ))
        os.unlink(target)
        self.both_selected({
            "pkg/worker.py": f"import sys\nopen({target!r}, 'w', encoding='utf-8').write(open('data/f.txt', encoding='utf-8').read())\n",
            "pkg/helper.py": READ + make + (
                "import os, subprocess, sys\n\ndef get():\n    if not os.path.exists(TARGET):\n        subprocess.run([sys.executable, 'pkg/worker.py'], check=True)\n    return read(TARGET)\n"
            ),
        })

    def test_an_environment_variable(self):
        self.helper(
            "import os\n\ndef get():\n    if 'ST_KEPT' not in os.environ:\n        os.environ['ST_KEPT'] = read('data/f.txt').strip()\n    return os.environ['ST_KEPT']\n"
        )

    def test_a_thread_that_outlives_the_test(self):
        self.helper(
            "import threading, time\n\n_ASK, _GOT, _BOX = threading.Event(), threading.Event(), []\n\ndef work():\n    text = read('data/f.txt')\n    _ASK.wait()\n"
            "    _BOX.append(text)\n    _GOT.set()\n    time.sleep(60)\n\ndef get():\n    if not _BOX:\n        threading.Thread(target=work, daemon=True).start()\n"
            "        _ASK.set()\n        _GOT.wait(30)\n    return _BOX[0]\n"
        )

    def test_an_attribute_put_on_a_module_or_class_of_an_installed_package(self):
        self.helper("import json\n\ndef get():\n    if not hasattr(json, 'st_kept'):\n        json.st_kept = read('data/f.txt')\n    return json.st_kept\n")
        self.helper(
            "import json\n\ndef get():\n    if not hasattr(json.JSONDecoder, 'st_kept'):\n        setattr(json.JSONDecoder, 'st_kept', read('data/f.txt'))\n    return json.JSONDecoder.st_kept\n"
        )

    def test_a_flag_that_gets_the_value_it_had(self):
        """False before and False after: nothing to compare, but another content would have made it True for both tests."""
        tests = {
            "tests/test_a.py": "from pkg import helper\n\ndef test_a():\n    assert helper.get() is False\n",
            "tests/test_b.py": "from pkg import helper\n\ndef test_b():\n    assert helper.on() is False\n",
        }
        shapes = {
            "global": "ON = False\n\ndef get():\n    global ON\n    ON = 'yes' in read('data/f.txt')\n    return ON\n\ndef on():\n    return ON\n",
            "item": "ON = {'x': False}\n\ndef get():\n    ON['x'] = 'yes' in read('data/f.txt')\n    return ON['x']\n\ndef on():\n    return ON['x']\n",
            "self": (
                "class Box:\n    def __init__(self):\n        self.on = False\n\n    def load(self):\n        self.on = 'yes' in read('data/f.txt')\n        return self.on\n\n"
                "BOX = Box()\nget = BOX.load\n\ndef on():\n    return BOX.on\n"
            ),
        }
        for name, code in shapes.items():
            with self.subTest(shape=name):
                self.both_selected({"pkg/helper.py": READ + code, **tests})

    def test_a_result_kept_during_the_collection(self):
        self.helper(
            "KEPT = {}\n\ndef get():\n    if 'f' not in KEPT:\n        KEPT['f'] = read('data/f.txt')\n    return KEPT['f']\n",
            **{"tests/test_a.py": "import pytest\nfrom pkg import helper\n\n@pytest.mark.parametrize('c', [helper.get()])\ndef test_a(c):\n    assert c\n"},
        )

    # A wider fixture that leaves something behind: what it was given before it ran counts, whoever read it.
    def fixture_keeps(self, conftest: str, test_a: str, helper: str = "") -> None:
        """The session fixture `svc` puts what it was given into the environment; test_b only looks there."""
        self.both_selected({
            "pkg/helper.py": READ + helper,
            "tests/conftest.py": "import os\nimport pytest\nfrom pkg import helper\n\n" + conftest,
            "tests/test_a.py": test_a,
            "tests/test_b.py": "import os\n\ndef test_b():\n    assert os.environ['ST_SVC']\n",
        })

    def test_a_wider_fixture_keeps_the_value_of_another_fixture(self):
        cfg = "@pytest.fixture(scope='session')\ndef cfg():\n    return helper.read('data/f.txt').strip()\n\n"
        self.fixture_keeps(
            cfg + "@pytest.fixture(scope='session')\ndef svc(cfg):\n    os.environ['ST_SVC'] = cfg\n", "def test_a(svc):\n    pass\n"
        )
        self.fixture_keeps(
            cfg + "@pytest.fixture(scope='session')\ndef svc(request):\n    os.environ['ST_SVC'] = request.getfixturevalue('cfg')\n",
            "def test_a(cfg, svc):\n    pass\n",
        )

    def test_a_wider_fixture_keeps_what_the_test_left_before_it(self):
        svc = "@pytest.fixture(scope='session')\ndef svc():\n    os.environ['ST_SVC'] = helper.BOX[0]\n"
        self.fixture_keeps(
            svc, "from pkg import helper\n\ndef test_a(request):\n    helper.BOX.append(helper.read('data/f.txt').strip())\n    request.getfixturevalue('svc')\n",
            "BOX = []\n",
        )
        self.fixture_keeps(
            svc,
            "from pkg import helper\n\nTEXT = helper.read('data/f.txt').strip()\n\ndef test_a(request):\n    helper.BOX.append(TEXT)\n    request.getfixturevalue('svc')\n",
            "BOX = []\n",
        )

    def test_a_wider_fixture_of_a_test_module_keeps_what_the_module_read(self):
        head = "import os\nimport pytest\nfrom pkg import helper\n\nTEXT = helper.read('data/f.txt').strip()\n\n"
        use = "\ndef test_a(svc):\n    pass\n"
        self.fixture_keeps("", head + "@pytest.fixture(scope='module')\ndef svc():\n    os.environ['ST_SVC'] = TEXT\n" + use)
        self.fixture_keeps(
            "@pytest.fixture(scope='session')\ndef svc(request):\n    os.environ['ST_SVC'] = request.param\n",
            head + "@pytest.mark.parametrize('svc', [TEXT], indirect=True)" + use,
        )

    # -- and nothing more than that
    def test_a_read_that_leaves_nothing_behind_stays_with_its_test(self):
        helper = READ + "import subprocess, sys\n\nTRACE = []\n\ndef run(path):\n    subprocess.run([sys.executable, path], check=True)\n"
        root = self.recorded({
            "pkg/helper.py": helper, "pkg/worker.py": "open('data/w.txt', encoding='utf-8').read()\n", "data/w.txt": "w\n",
            "data/f.txt": "f\n", "data/g.txt": "g\n", "data/s.txt": "s\n",
            "tests/test_a.py": (
                "import pytest\nfrom pkg import helper\n\n@pytest.fixture(scope='module')\ndef shared():\n    return helper.read('data/s.txt')\n\n"
                "def test_a(shared, tmp_path, monkeypatch):\n    monkeypatch.setattr(helper, 'TRACE', [1])\n    monkeypatch.setenv('ST_X', '1')\n    assert helper.read('data/f.txt')\n"
                "    (tmp_path / 'out.txt').write_text('x', encoding='utf-8')\n    helper.run('pkg/worker.py')\n"
            ),
            "tests/test_b.py": "from pkg import helper\n\ndef test_b():\n    assert helper.read('data/g.txt')\n",
        })
        for rel in ("data/f.txt", "data/s.txt", "data/w.txt", "pkg/worker.py"):
            self.assertEqual(self.selected_after(root, rel, "x = 1\n"), ["tests/test_a.py"], rel)
        self.assertEqual(self.selected_after(root, "data/g.txt", "x\n"), ["tests/test_b.py"])

    def test_what_a_test_reads_after_a_wider_fixture_changed_something_stays_with_it(self):
        """A session fixture that sets an environment variable or starts a thread, as a Spark session does: the reads of the
        test that happened to need it first are not the other tests' of the process."""
        root = self.recorded({
            "data/f.txt": "f\n", "data/s.txt": "s\n", "pkg/helper.py": READ,
            "tests/conftest.py": (
                "import os, threading, time\nimport pytest\nfrom pkg import helper\n\n@pytest.fixture(scope='session')\ndef svc():\n"
                "    os.environ['ST_SVC'] = helper.read('data/s.txt')\n    threading.Thread(target=time.sleep, args=(60,), daemon=True).start()\n    yield object()\n\n"
                "@pytest.fixture(autouse=True)\ndef started(request):\n    if 'svc' in request.fixturenames:\n        request.getfixturevalue('svc')\n    yield\n"
            ),
            "tests/test_a.py": "from pkg import helper\n\ndef test_a(svc):\n    assert helper.read('data/f.txt')\n",
            "tests/test_b.py": "def test_b(svc):\n    assert svc\n",
            "tests/test_c.py": "import os\n\ndef test_c():\n    assert os.environ['ST_SVC']\n",
        })
        self.assertEqual(self.selected_after(root, "data/f.txt", "x\n"), ["tests/test_a.py"])
        self.assertEqual(self.selected_after(root, "data/s.txt", "x\n"), ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"])

    def test_a_script_one_test_module_loads_by_path_is_no_dependency_of_the_others(self):
        load = (
            "import importlib.util, sys\n\nspec = importlib.util.spec_from_file_location('tool', 'extra/tool.py')\nmod = importlib.util.module_from_spec(spec)\n"
            "sys.modules['tool'] = mod\nspec.loader.exec_module(mod)\n\ndef test_a():\n    assert mod.V == 1\n"
        )
        root = self.recorded({"extra/tool.py": "V = 1\n", "tests/test_a.py": load, "tests/test_b.py": "def test_b():\n    pass\n"})
        self.assertEqual(self.selected_after(root, "extra/tool.py", "V = 1  # edited\n"), ["tests/test_a.py"])
        deps = {d[0] for d in store_of(root)["tests"]["tests/test_b.py::test_b"]["deps"]}
        self.assertNotIn("extra/tool.py", deps)


@unittest.skipUnless(HAVE, "needs pytest and coverage: pip install pytest coverage")
class RealPathTests(unittest.TestCase):
    """The remembered folders give what os.path.realpath gives, also when a link is made after the first question."""

    def test_links_made_during_the_run_are_followed(self):
        spec = importlib.util.spec_from_file_location("st_recorder_under_test", RECORDER)
        assert spec is not None and isinstance(spec.loader, importlib.abc.InspectLoader)
        rec = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rec)
        root, outside = new_temp("select-tests-real-"), new_temp("select-tests-links-")
        self.addCleanup(rmtree, root)
        self.addCleanup(rmtree, outside)
        (root / "sub").mkdir()
        (root / "sub" / "f.txt").write_text("f", encoding="utf-8")
        rec.Rec.root, rec.Rec.root_n = os.path.realpath(root), os.path.normcase(os.path.realpath(root))
        sys.addaudithook(lambda event, args: rec._on_link(args) if event in ("os.symlink", "os.rename") else None)
        folder, file = outside / "late", outside / "late.txt"
        self.assertIsNone(rec.rel_of(str(folder / "f.txt")))
        self.assertIsNone(rec.rel_of(str(file)))
        try:
            os.symlink(root / "sub", folder, target_is_directory=True)
            os.symlink(root / "sub" / "f.txt", file)
        except OSError:
            self.skipTest("this account may not make symbolic links")
        self.assertEqual(rec.rel_of(str(folder / "f.txt")), "sub/f.txt")
        self.assertEqual(rec.rel_of(str(file)), "sub/f.txt")


if __name__ == "__main__":
    unittest.main()
