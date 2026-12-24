"""Tests for what a call itself shows about the variables and the folder of a delete (dc_rules/resolve.py and
pyview.rmtree_values): every row has the decision without that reading and with it.

Run:  python test_dc_resolve.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from dc_testlib import classify, heredoc

A, J, Q, B = "allow", "judge", "ask", "block"
# what a `cd` into the temp folder is written as: Git Bash on Windows takes the drive form, not `/tmp`
TMP = Path(tempfile.gettempdir()).as_posix() if os.name == "nt" else "/tmp"

# (command, decision without the reading (a PowerShell command is read that way), decision with it)
SHELL = [
    # --- look-alikes: nothing is proven, or the value leads somewhere dangerous ---------------------------------
    ("T=$(mktemp -d); T=/; rm -rf $T", J, J),
    ("T=/tmp/a; T=/etc; rm -rf $T", J, J),
    ("T=/tmp/a; rm -rf $T; T=/", J, J),
    ("(T=/tmp/a); rm -rf $T", J, J),
    ("echo | T=/tmp/a; rm -rf $T", J, J),
    ("T=/tmp/a | cat; rm -rf $T", J, J),
    ("x=$(T=/; echo); rm -rf $T", J, J),
    ("T=/tmp/a & rm -rf $T", J, J),
    ("if true; then T=/tmp/a; fi; rm -rf $T", J, J),
    ("while false; do T=/tmp/a; done; rm -rf $T", J, J),
    ("for T in /etc /; do echo; done; rm -rf $T", J, J),
    ("case x in x) T=/tmp/a;; esac; rm -rf $T", J, J),
    ("f() { T=/tmp/a; }; f; rm -rf $T", J, J),
    ("{ T=/tmp/a; }; rm -rf $T", J, J),
    ("false && T=/tmp/a; rm -rf $T", J, J),
    ("true || T=/tmp/a; rm -rf $T", J, J),
    ("false || T=/tmp/a && rm -rf $T", J, J),
    ("! T=$(mktemp -d) && rm -rf $T/x", J, J),
    ("eval T=/; T=/tmp/a; rm -rf $T", J, J),
    ("T=/tmp/a; source ./env.sh; rm -rf $T", J, J),
    ("T=/tmp/a; . ./env.sh; rm -rf $T", J, J),
    ("T=/tmp/a; read T; rm -rf $T", J, J),
    ("T=/tmp/a; export T=/; rm -rf $T", J, J),
    ("T=/tmp/a; unset T; rm -rf $T/x", J, J),
    ("T=/tmp/a; printf -v T /; rm -rf $T", J, J),
    ("f=1; local T=/tmp/a; rm -rf $T", J, J),
    ("declare -n R=T; T=/tmp/a; R=/; rm -rf $T", J, J),
    ("T=; : ${T:=/}; rm -rf $T", J, J),
    ("T=(/ /etc); rm -rf $T", J, J),
    ("IFS=/; T=/tmp/a; rm -rf $T", J, J),
    ("alias rm='rm --no-preserve-root'; T=/tmp/a; rm -rf $T", J, J),
    ("mktemp() { echo /; }; T=$(mktemp -d); rm -rf $T", J, J),
    ("cd() { :; }; cd /tmp/x && rm -rf y", A, A),  # a literal target: a function named cd changes nothing here
    ("rm() { :; }; T=$(mktemp -d); rm -rf $T", J, J),
    ("function mktemp { echo /; }; T=$(mktemp -d); rm -rf $T", J, J),
    ("PATH=/x:$PATH; T=$(mktemp -d); rm -rf $T", J, J),
    ("export PATH=.:$PATH; T=$(mktemp -d); rm -rf $T", J, J),
    ("trap 'T=/' DEBUG; T=/tmp/a; rm -rf $T", J, J),
    ("$SETTER T=/; T=/tmp/a; rm -rf $T", J, J),
    ("T=x echo; rm -rf $T", J, J),
    ("T+=/tmp/a; rm -rf $T", J, J),
    ("rm -rf $T; T=/tmp/a", J, J),
    ("T=$(cat where); rm -rf $T", J, J),
    ("T=$(mktemp -d)/../..; rm -rf $T", J, J),
    ("T=$(mktemp -d); rm -rf ${T%/*}", J, J),
    ("T=$(mktemp -d); rm -rf $T/..", J, J),
    ("T=$(mktemp -d) && rm -rf $T/.*", J, J),
    ("T=$(mktemp -d) && rm -rf $T/{a,..}", J, J),
    ("T=$(mktemp -d) && rm -rf $T.bak", J, J),
    ("T=$(mktemp -d); rm -rf $T $OTHER", J, J),
    ("T=$(mktemp -d); sudo rm -rf $T", J, J),
    ("T=$(mktemp -d); echo $T | xargs rm -rf $T", J, J),
    ("T=$(mktemp -d); find $T -delete", J, J),
    ("T=$(mktemp -d); find -L $T -delete", Q, Q),
    ("T=$(mktemp -d) && ln -s / $T/x && rm -rf $T/x/", J, J),
    ("T=$(mktemp -d) && ln -s / $T/x && rm -rf $T/x", J, J),
    ("T=$(mktemp -d) && cp -a /etc/. $T/ && rm -rf $T/ssl/certs", J, J),
    ("T=$(mktemp -d) && tar -xf a.tar -C $T && rm -rf $T/x/", J, J),
    ("T=/tmp/a; ln -s / $T/x; rm -rf $T/x/", J, J),
    ("T=$(mktemp -d) && sudo mount --bind / $T && rm -rf $T", J, J),
    ("T='~/x'; rm -rf $T", J, J),
    ("T=~/x; rm -rf $T", J, J),
    ("T='/tmp/*'; rm -rf $T", J, J),
    ("T='a /'; rm -rf $T", J, J),
    ("T='C:\\Windows'; rm -rf \"$T\"", J, J),
    ("T=C:/Windows; rm -rf $T", J, J),
    ("T=//server/share; rm -rf $T", J, J),
    ("D=C:\\tmp\\x; cd $D && rm -rf y", J, J),
    ("$T = 'C:\\x'; Remove-Item -Recurse $T", J, J),
    ("$T = New-TemporaryFile; rm -r -fo $T", J, J),
    ("rm -r -fo $env:TEMP\\x", J, J),
    ("T=$(mktemp -u -d); rm -rf $T/x", J, J),
    ("T=$(mktemp -d -p \"$HOME\"); rm -rf $T", J, J),
    ("T=$(mktemp -d x.XXXXXX); rm -rf $T", J, J),
    ("T=$(mktemp -d /etc/x.XXXXXX); rm -rf $T", J, J),
    ("T=$(mktemp -d '/tmp/a b.XXXXXX'); rm -rf $T", J, J),
    ("T=$(mktemp -d 2>&1); rm -rf $T", J, J),
    ("T=$(mktemp -d); rm -rf $T/x", J, J),
    ("T=$(mktemp -d) && echo ok; rm -rf $T/x", J, J),
    ("set -e; T=$(mktemp -d) && echo ok; rm -rf $T/x", J, J),
    ("set -e; set +e; T=$(mktemp -d); rm -rf $T/x", J, J),
    ("export T=$(mktemp -d) && rm -rf $T/x", J, J),
    ("T=$(mktemp -d); U=$T/work; rm -rf $U", J, J),
    ("T=$(mktemp -d); cd $T && rm -rf x", J, J),
    ("T=$(mktemp -d); cd \"$T\" && rm -rf x", J, J),
    ("bash <<'EOF'\nrm -rf $T/x\nEOF\nT=$(mktemp -d) && rm -rf $T/x", J, J),
    ("rm -rf $TMPDIR", J, J),
    ("rm -rf \"$TMPDIR/\"", J, J),
    ("rm -rf $TMPDIR/*", J, J),
    ("rm -rf $TMPDIR/usr", J, J),
    ("rm -rf $TMPDIR/tmp", J, J),
    ("rm -rf $TMPDIR/x/../..", J, J),
    ("rm -rf ${TMPDIR}x", J, J),
    ("TMPDIR=/; rm -rf $TMPDIR/etc", J, Q),
    ("rm -rf $SCRATCH/x", J, J),
    # a proven value goes through the path rules of the literal it stands for, the stricter answers included
    ("D=/etc; rm -rf $D", J, Q),
    ("D=/; rm -rf $D", J, B),
    ("D=; rm -rf $D/*", J, B),
    ("D=data; rm -rf $D/raw", J, Q),
    ("D=.git; rm -rf $D", J, Q),
    ("D=.; rm -rf $D", J, Q),
    ("D=build/../../../..; rm -rf $D", J, Q),
    ("D=/tmp/x/../../etc; rm -rf \"$D\"", J, Q),
    ("D=build; rm -rf $D", J, J),
    ("cd $HOME && D=/etc && rm -rf $D", J, Q),
    # --- proven safe --------------------------------------------------------------------------------------------
    ("T=$(mktemp -d); rm -rf $T", J, A),
    ("T=$(mktemp -d); rm -rf \"$T\"", J, A),
    ("T=$(mktemp); rm -rf -- \"$T\"", J, A),
    ("T=\"$(mktemp -d)\"; echo $T; rm -rf ${T}", J, A),
    ("T=$(mktemp -d /tmp/build.XXXXXX); rm -rf $T", J, A),
    ("T=$(mktemp -d -t build.XXXXXX); rm -rf $T", J, A),
    ("T=$(mktemp -d \"${TMPDIR:-/tmp}/b.XXXXXX\"); rm -rf $T", J, A),
    ("T=$(mktemp -d); U=$T; rm -rf $U", J, A),
    ("T=$(mktemp -d); rm -rf $T 2>/dev/null", J, A),
    ("T=$(mktemp -d); for f in a b; do cp $f $T; done; rm -rf $T", J, A),
    ("T=$(mktemp -d); ./build.sh --out $T; rm -rf $T", J, A),
    ("T=$(mktemp -d); cat > $T/s.py <<'EOF'\nprint(1)\nEOF\npython $T/s.py; rm -rf $T", J, A),
    ("T=$(mktemp -d) && rm -rf $T/x", J, A),
    ("T=$(mktemp -d) && echo hi > $T/a && rm -rf $T/a", J, A),
    ("T=$(mktemp -d) || exit 1; rm -rf $T/x", J, A),
    ("set -e; T=$(mktemp -d); rm -rf $T/x", J, A),
    ("set -euo pipefail\nT=$(mktemp -d)\nmkdir -p $T/a/b\nrm -rf $T/a/b", J, A),
    ("T=$(mktemp -d); rm -rf ${T:?}/x", J, A),
    ("T=$(mktemp -d) && rm -rf $T/*", J, A),
    ("T=$(mktemp -d) && find $T -delete", J, A),
    ("T=$(mktemp -d); find \"$T\" -name '*.log' -delete", J, A),
    ("T=$(mktemp -d) && U=$T/work && rm -rf $U", J, A),
    ("T=$(mktemp -d) && cd $T && rm -rf x", J, A),
    ("T=$(mktemp -d) && cd \"$T\" && rm -rf ./*", J, A),
    ("T=$(mktemp -d); cd $SOMEWHERE; rm -rf $T", J, A),
    ("D=/tmp/build; rm -rf $D", J, A),
    ("A=/tmp; B=$A/build; rm -rf \"$B\"", J, A),
    ("D=tmp-x; rm -rf /tmp/$D", J, A),
    ("D=/tmp/x; cd $D && rm -rf y", J, A),
    ("D=/tmp/x; cd $D || exit; rm -rf y", J, A),
    ("set -e; D=/tmp/x; cd $D; rm -rf y", J, A),
    ("rm -rf \"$TMPDIR/build-1\"", J, A),
    ("rm -rf $TEMP/build/out", J, A),
    ("rm -rf ${TMPDIR:-/tmp}/build", J, A),
    ("rm -rf \"${TMPDIR:?}/build\"", J, A),
    # --- cd: `;` and a new line may leave the call in the old folder ------------------------------------------
    ("cd /tmp/x && rm -rf y", A, A),
    ("cd /tmp/x || exit; rm -rf y", A, A),
    ("set -e\ncd /tmp/x\nrm -rf y", A, A),
    ("cd /tmp/x; rm -rf y", A, J),
    ("cd /tmp/x\nrm -rf y", A, J),
    ("cd /tmp/x && make; rm -rf y", A, J),
    ("true || cd /tmp/x && rm -rf y", A, J),
    ("cd /tmp/x; rm -rf data", A, Q),
    ("cd sub; rm -rf y", J, J),
    ("D=/tmp/x; cd $D; rm -rf y", J, J),
    ("cd /tmp/a && cd b; rm -rf y", A, A),
    ("pushd /tmp/x; rm -rf y", A, A),
    ("D=/tmp/x; cd $D && cd .. && rm -rf y", J, J),
    ("D=/tmp/x; pushd $D && rm -rf y", J, J),
    ("cd $X && rm -rf y", J, J),
    ("cd - && rm -rf y", J, J),
    ("cd \"$(mktemp -d)\" && rm -rf y", J, J),
]

# Literal paths and redirections: (command, decision of the release before, decision now). `.`, `..` and doubled slashes
# are resolved before every path rule; what a redirection names is not a delete target.
LITERAL = [
    ("rm -rf /tmp/../etc", A, Q),
    ("rm -rf /tmp/x/../../etc", A, Q),
    ("rm -rf /tmp//..//etc", A, Q),
    ("rm -rf /tmp/./../etc/", A, Q),
    ("rm -rf /tmp/..", A, B),
    ("rm -rf /./", Q, B),
    ("rm -rf ~/x/..", Q, B),
    ("rm -rf ~/.", Q, B),
    ("rm -rf ~/..", Q, B),
    ("rm -rf ~/../other", Q, Q),
    ("rm -rf $HOME/x/..", J, B),
    ("rm -rf $HOME/x/../y", J, J),
    ("rm -rf C:/tmp/../..", Q, B),
    ("rm -rf C:/x/../Windows", Q, Q),
    ("rm -rf '\\\\server\\share\\..'", Q, Q),
    ("rm -rf build/../../../../etc", Q, Q),
    ("rm -rf build/../.git", Q, Q),
    ("rm -rf /etc/../tmp/x", A, A),
    ("T=/tmp; rm -rf $T/../etc", J, Q),
    ("ln -s /etc /tmp/l && rm -rf /tmp/l/../x", A, J),
    ("ln -s /etc /tmp/l && rm -rf /tmp/other", A, A),
    ("rm -rf /tmp/x 2>/dev/null", J, A),
    ("rm -rf /tmp/x >/dev/null 2>&1", J, A),
    ("rm -rf /tmp/x &>/tmp/log", J, A),
    ("rm -rf /tmp/x >/tmp/log", J, A),
    ("rm -rf /tmp/x </dev/null", J, A),
    ("rm -rf /tmp/x >> /var/log/x", Q, A),
    ("find /tmp/x 2>/dev/null -delete", J, A),
    ("rm -rf build 2>/dev/null", J, J),
    ("rm -rf /etc/x 2>/dev/null", Q, Q),
    ("rm -rf / 2>/dev/null", B, B),
    ("rm -rf data/raw >/tmp/log", Q, Q),
    ("rm -rf /tmp/x > $(rm -rf /)", B, B),
]

# (cell, decision, rule or None): `rmtree` paths read from the cell itself
PYTHON = [
    ("import shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.rmtree(d)", A),
    ("from tempfile import mkdtemp\nfrom shutil import rmtree\nd = mkdtemp(prefix='x-')\nrmtree(d, ignore_errors=True)", A),
    ("import os, shutil, tempfile\nd = tempfile.mkdtemp()\nout = os.path.join(d, 'out')\nshutil.rmtree(out)", A),
    ("import shutil, tempfile\nfrom pathlib import Path\nd = Path(tempfile.mkdtemp())\nshutil.rmtree(d / 'out')", A),
    ("import shutil\nd = '/tmp/build'\nshutil.rmtree(d)", A),
    ("import shutil, tempfile\nfd, p = tempfile.mkstemp()\nshutil.rmtree(p)", A),
    ("import shutil\nd = '/etc'\nshutil.rmtree(d)", Q),
    ("import shutil\nd = 'data'\nshutil.rmtree(d + '/raw')", Q),
    ("import shutil\nd = 'build'\nshutil.rmtree(d)", J),
    ("import shutil, tempfile\nd = tempfile.mkdtemp()\nd = '/'\nshutil.rmtree(d)", J),
    ("import shutil, tempfile\nd = tempfile.mkdtemp()\nif x:\n    d = '/'\nshutil.rmtree(d)", J),
    ("import shutil, tempfile\nif x:\n    d = tempfile.mkdtemp()\nshutil.rmtree(d)", J),
    ("import shutil\nfor d in ['/tmp/a', '/']:\n    shutil.rmtree(d)", J),
    ("import shutil, tempfile\nshutil.rmtree(d)\nd = tempfile.mkdtemp()", J),
    ("import shutil, tempfile\nd = tempfile.mkdtemp()\ndef f(d):\n    shutil.rmtree(d)\nf('/')", J),
    ("import os, shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.rmtree(os.path.join(d, '..'))", J),
    ("import os, shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.rmtree(os.path.join(d, '/etc'))", Q),
    ("import os, shutil, tempfile\nd = tempfile.mkdtemp()\nos.symlink('/', d + '/x')\nshutil.rmtree(d + '/x/')", J),
    ("import shutil, tempfile\nd = tempfile.mkdtemp(dir='.')\nshutil.rmtree(d)", J),
    ("import shutil, tempfile\ntempfile.mkdtemp = lambda: '/'\nd = tempfile.mkdtemp()\nshutil.rmtree(d)", J),
    ("import shutil, tempfile\nd = tempfile.mkdtemp()\nglobals()['d'] = '/'\nshutil.rmtree(d)", J),
    ("import os, shutil\nos.chdir('/')\nd = 'etc'\nshutil.rmtree(d)", J),
    ("import shutil\nd = 'C:\\\\Windows'\nshutil.rmtree(d)", J),
    ("import shutil, tempfile\nd = tempfile.mkdtemp()\nshutil.rmtree(d)\nshutil.rmtree(other)", J),
    ("import shutil, tempfile\nd = tempfile.mkdtemp()\nf = shutil.rmtree\nshutil.rmtree(d)\nf('/')", J),
]


class ResolveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(tempfile.mkdtemp(prefix="dr-resolve-")) / "project"
        (cls.root / "data" / "raw").mkdir(parents=True)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.root.parent, ignore_errors=True)

    def decide(self, text: str, **more) -> dict:
        return classify(text, root=self.root, **more)

    def test_shell_table(self) -> None:
        self.assertGreaterEqual(len(SHELL), 60)
        for row, old, new in SHELL:
            cmd = row.replace("cd /tmp/", f"cd {TMP}/").replace("pushd /tmp/", f"pushd {TMP}/").replace("D=/tmp/x;", f"D={TMP}/x;")
            with self.subTest(row):
                before = self.decide(cmd, language="powershell")["decision"]
                after = self.decide(cmd)
                self.assertEqual((before, after["decision"]), (old, new), after["reasons"])

    def test_literal_paths_and_redirections(self) -> None:
        for cmd, _before, new in LITERAL:
            with self.subTest(cmd):
                res = self.decide(cmd)
                self.assertEqual(res["decision"], new, res["reasons"])
        res = self.decide("rm -rf /tmp/../etc")
        self.assertEqual(res["objects"], ["delete /etc"], res)
        for tool, text in (("eval", "import shutil\nshutil.rmtree('/tmp/../etc')"), ("bash", heredoc("import shutil\nshutil.rmtree('/tmp/x/../..')"))):
            with self.subTest(text):
                self.assertIn(self.decide(text, tool=tool)["decision"], (Q, B))

    @unittest.skipIf(os.name == "nt", "`//x` is a network share on Windows")
    def test_a_doubled_root_slash_is_one_on_posix(self) -> None:
        self.assertEqual(self.decide("rm -rf //tmp/x")["decision"], A)

    def test_python_cells_and_heredocs(self) -> None:
        for code, new in PYTHON:
            for tool, text in (("eval", code), ("bash", heredoc(code))):
                with self.subTest(text):
                    res = self.decide(text, tool=tool)
                    self.assertEqual(res["decision"], new, res["reasons"])

    def test_a_relative_path_of_a_python_heredoc_after_cd_is_not_read(self) -> None:
        res = self.decide("cd /etc && " + heredoc("import shutil\nd = 'tmp-x'\nshutil.rmtree(d)"))
        self.assertEqual(res["rules"], ["fs-variable"], res)

    def test_the_judge_is_told_what_is_known(self) -> None:
        for cmd, needle in (
            ("T=$(mktemp -d); rm -rf $T/x", "assigned from mktemp in this call, but a failed mktemp"),
            ("T=$(mktemp -d); T=/; rm -rf $T", "T is assigned more than once"),
            ("rm -rf $SCRATCH/x", "SCRATCH is not assigned in this call"),
            ("D=build; rm -rf $D", "D is build in this call"),
        ):
            with self.subTest(cmd):
                context = self.decide(cmd)["context"]
                self.assertIn(needle, context)
                self.assertLessEqual(len(context), 400)
                self.assertNotIn("\n", context)
        long = self.decide("rm -rf " + " ".join(f"build/{'x' * 40}{i}" for i in range(20)) + " $SCRATCH")["context"]
        self.assertLessEqual(len(long), 400)

    def test_a_proven_outside_path_is_the_object_of_the_ask(self) -> None:
        res = self.decide("D=/opt/app; rm -rf $D/cache")
        self.assertEqual(res["objects"], ["delete /opt/app/cache"], res)


if __name__ == "__main__":
    unittest.main()
