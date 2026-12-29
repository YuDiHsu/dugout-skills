#!/usr/bin/env python3
"""Tests for the text the Codex hook puts into the gate command: whatever the agent wrote, it is one argument that no
shell runs anything from. The gate command is started in every shell this machine has (PowerShell 7, Windows
PowerShell, cmd, bash, sh, zsh) with a recorder in the gate's place.

Run:  python test_dc_codex_shells.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from dc_codexlib import ASK_CMD, CodexCase
from dc_testlib import DEMO, remove_tree

from dc_rules import codex as cx

PLATFORM = "windows" if os.name == "nt" else "posix"
NONCE = "n" + "0123456789abcdef" * 2
RECORDER = "import json, pathlib, sys\npathlib.Path(__file__).with_name('argv.json').write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
# what must never reach a shell as itself: every quote a shell knows, and what cmd reads outside quotes
FORBIDDEN = set("'\"\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f&|<>^%\n\r\t\x00\x1b\u202e\u2066")
HOSTILE = (
    "x'; touch CANARY; echo 'y \"; touch CANARY; \" $(touch CANARY) `touch CANARY` & echo pwned > CANARY & | tee CANARY "
    "%COMSPEC% /c echo x>CANARY ^& echo x>CANARY \u2019; New-Item CANARY; \u2018 \u201d; New-Item CANARY; \u201c "
    "\u202eevil\u2066 \x1b[2J \x00 !x! $env:TEMP ${HOME} \\"
)
SAMPLES = {
    "quotes, substitutions and operators": ("the owner", "why", HOSTILE),
    "several lines": ("the owner", "why", "echo one\ntouch CANARY\r\necho x > CANARY\n'\n\"\n; touch CANARY"),
    "very long": ("the owner", "why", "a'b\"c & touch CANARY; " * 2000),
    "a hostile owner and reason": ("o'wner\"; touch CANARY; '", "why'; touch CANARY; $(touch CANARY) & echo x>CANARY", "ls"),
}


def shells() -> dict[str, list[str]]:
    """{name: the words that start it with one command text} of the shells installed here that keep a quoted argument whole."""
    found: dict[str, list[str]] = {}
    for name, flags in (("pwsh", ["-NoProfile", "-Command"]), ("powershell", ["-NoProfile", "-Command"]), ("bash", ["-c"]), ("sh", ["-c"]), ("zsh", ["-c"])):
        path = shutil.which(name)
        # on Windows `bash` may be the launcher of the Linux subsystem, which is another machine: only a real one counts
        if path and not (os.name == "nt" and name in ("bash", "sh", "zsh") and ("windowsapps" in path.lower() or "system32" in path.lower())):
            found[name] = [path, *flags]
    return found


class TextTests(unittest.TestCase):
    def test_no_character_a_shell_reads_survives(self) -> None:
        for label, (owner, reason, text) in SAMPLES.items():
            shown = cx.owner_text(owner, reason, None, (), (False, None), text)
            self.assertEqual(FORBIDDEN & set(shown), set(), label)
            self.assertEqual(cx.harmless(shown), shown, label)  # nothing left to replace
            self.assertNotIn("\ud800", cx.harmless("\ud800"))  # a lone surrogate cannot be sent to Codex

    def test_the_call_stays_recognisable_and_a_cut_is_said(self) -> None:
        shown = cx.owner_text("the owner", "why", None, (), (False, None), "git push --force-with-lease origin 'feat/x' && ./deploy.sh > out.log")
        self.assertIn("git push --force-with-lease origin \u02bcfeat/x\u02bc \uff06\uff06 ./deploy.sh \uff1e out.log", shown)
        self.assertNotIn("cut", shown)
        long = cx.owner_text("the owner", "why", None, (), (False, None), "echo " + "x" * 5000 + "\nrm -rf data")
        self.assertLessEqual(len(long), cx.TEXT_LIMIT + 120)
        self.assertTrue(long.startswith("danger-review: needs the owner: why"))
        self.assertRegex(long, r"\): \[cut: \d+ more character\(s\) on 1 line\(s\) are not shown\] \u27e6echo xxx")  # said before the text
        self.assertTrue(long.endswith("x \u23ce rm -rf data\u27e7"), long[-60:])  # the end of the call is where danger hides
        head = cx.owner_text("o" * 5000, "why", None, (), (False, None), "ls -la")
        self.assertLessEqual(len(head), cx.TEXT_LIMIT + 120)
        self.assertIn("\u27e6ls -la\u27e7", head)  # a long head never pushes the call out

    def test_every_text_can_be_put_into_a_gate(self) -> None:
        alphabet = ["a", " ", "\t", "\n", "\r", "'", '"', "&", "%", "\x1b", "\u200b", "\u202e", "\u00a0", "\u3000", "x" * 50, " " * 9, "\u2028", "$", "`", "\\", "^"]
        rand = random.Random(7)
        for _ in range(500):
            text, reason = ("".join(rand.choice(alphabet) for _ in range(rand.randint(0, 400))) for _ in range(2))
            shown = cx.owner_text("the owner", reason, None, (), (False, None), text)
            self.assertEqual(FORBIDDEN & set(shown), set())
            self.assertTrue(cx.gate_command(Path("/ok/codex_gate.py"), NONCE, shown, "posix"), repr(text))

    def test_line_ends_and_hidden_characters_are_shown(self) -> None:
        shown = cx.harmless("a\r\nb\nc\td\u202ee\u200bf")
        self.assertEqual(shown, "a \u23ce b \u23ce c d\u27e8U+202E\u27e9e\u27e8U+200B\u27e9f")


class DialogTextTests(CodexCase):
    adapter = {**DEMO, "judge": {"backend": "off"}, "owner": "o'wner \"x\" & co", "owner_dialog": {"language": "zh-TW"}}

    def test_the_gate_of_a_real_ask_holds_one_harmless_text(self) -> None:
        gate = self.asked(ASK_CMD + " '$(id)' \"`id`\" & x | y > z")
        m = cx.GATE_RE.search(gate)
        assert m is not None, gate
        text = gate[m.end():-1]
        self.assertTrue(gate.endswith("'"))
        self.assertEqual(FORBIDDEN & set(text), set())
        self.assertIn("deploy.sh --env prod", text)
        self.assertIn("\u6838\u53ef", text)  # the title in the adapter's language


class ShellTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="dr-codex-shell-")).resolve()
        self.addCleanup(remove_tree, self.dir)
        self.script = self.dir / "codex_gate.py"
        self.script.write_text(RECORDER, encoding="utf-8")
        # Git's sh on Windows rewrites arguments that look like paths before it starts a Windows program
        self.env = {**os.environ, "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}

    def gate(self, sample: tuple[str, str, str]) -> tuple[str, str]:
        shown = cx.owner_text(sample[0], sample[1], None, (), (False, None), sample[2])
        gate = cx.gate_command(self.script, NONCE, shown, PLATFORM)
        self.assertTrue(gate)
        assert gate
        return gate, shown

    def leftovers(self) -> list[str]:
        return sorted(p.name for p in self.dir.iterdir() if p.name not in ("codex_gate.py", "argv.json"))

    def test_a_shell_that_knows_quotes_hands_the_text_over_whole_and_runs_nothing(self) -> None:
        found = shells()
        if not found:
            self.skipTest("no PowerShell, bash, sh or zsh on this machine")
        for name, start in found.items():
            for label, sample in SAMPLES.items():
                gate, shown = self.gate(sample)
                res = subprocess.run([*start, gate], cwd=self.dir, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
                self.assertEqual(res.returncode, 0, (name, label, res.stderr[-400:]))
                self.assertEqual(json.loads((self.dir / "argv.json").read_text(encoding="utf-8")), [NONCE, shown], (name, label))
                self.assertEqual(self.leftovers(), [], (name, label))
                (self.dir / "argv.json").unlink()

    @unittest.skipUnless(os.name == "nt", "cmd is a Windows shell")
    def test_cmd_where_a_single_quote_quotes_nothing_runs_nothing_either(self) -> None:
        for label, sample in SAMPLES.items():
            gate, _shown = self.gate(sample)
            subprocess.run(["cmd", "/d", "/c", gate], cwd=self.dir, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
            self.assertEqual(self.leftovers(), [], label)  # whatever the recorder got, no other command ran


if __name__ == "__main__":
    unittest.main()
