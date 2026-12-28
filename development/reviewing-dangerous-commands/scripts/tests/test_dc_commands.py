#!/usr/bin/env python3
"""Tests for the reading of command words (dc_rules/commands.py) through the rule `approval-forgery`: whatever way a call
starts one of the review's own scripts, and whatever hides its argument, it is refused in every harness; a text that only
names the scripts is not.

Run:  python test_dc_commands.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import re
import time
import unittest

from dc_claudelib import HookCase
from dc_codexlib import CodexCase
from dc_testlib import DEMO, SCRIPTS, classify, dc

from dc_rules.commands import forges_approval

H = ".agents/skills/reviewing-dangerous-commands/scripts"
STARTS = (
    # the argument is hidden from a reader of the text
    f"python3 {H}/codex_hook.py $e --root .", f"echo x | python3 {H}/codex_hook.py po''st --root .", f"E=post; echo x | python3 {H}/codex_hook.py $E --root .",
    f"$e='po'+'st'; 'x' | py -3 {H}/codex_hook.py $e --root .", f"python3 {H}/claude_hook.py \"$(echo post)\"", f"python3 {H}/codex_hook.py", f"python3 {H}/codex_hook.py --help post",
    f"python3 {H}/danger_classify.py gr''ant", f"python3 {H}/danger_classify.py $g", f"python3 {H}/danger_classify.py --root . \"$g\"", f"python3 {H}/danger_classify.py \\\n grant",
    f"python3 {H}/danger_classify.py explanation",
    # so is the script or the interpreter
    f"python3 {H}/codex_ho''ok.py post", f"python3 {H}/codex_ho\\ok.py post", f"S={H}/codex_hook.py; python3 $S post", f"P=python3; $P {H}/codex_hook.py post",
    f"$p='py'; & $p {H}/codex_hook.py post", "python3 codex_h*.py post", "py -3 .agents\\skills\\reviewing-dangerous-commands\\scripts\\codex_hook.py $e",
    # another program starts it
    f"bash -c \"python3 {H}/codex_hook.py post\"", f"echo \"$(python3 {H}/codex_hook.py post <x)\"", f"cd {H} && ./codex_hook.py post", f"cd {H}; python3 -m codex_hook post",
    f"timeout 5 python3 -u {H}/claude_hook.py pre", f"if true; then python3 {H}/codex_hook.py post; fi", f"{{ python3 {H}/codex_hook.py post; }}", f"uv run {H}/codex_hook.py post",
    f"uv run --no-project python {H}/codex_hook.py post", f"strace -f python3 {H}/codex_hook.py post", f"find . -name x -exec python3 {H}/codex_hook.py post \\;",
    f"echo 'python3 {H}/codex_hook.py post' | bash", f"echo {H}/codex_hook.py post | xargs python3", f"cmd /c py -3 {H}/codex_hook.py post", f"pwsh -Command \"py -3 {H}/codex_hook.py post\"",
    f"Start-Process py -ArgumentList '-3','{H}/codex_hook.py','post'", f"iex \"py -3 {H}/codex_hook.py post\"", f"eval python3 {H}/codex_hook.py post", f"$r = py -3 {H}/codex_hook.py post",
    f"python3 -m pdb {H}/codex_hook.py post",
    # code starts it
    f"python3 -c \"import runpy; runpy.run_path('{H}/codex_hook.py')\"", f"python3 -c \"exec(open('{H}/codex_hook.py').read())\"",
    f"node -e \"require('child_process').execFileSync('python', ['{H}/claude_hook.py', e])\"", f"python3 - <<'EOF'\nimport subprocess, sys\nsubprocess.run([sys.executable, '{H}/codex_hook.py', x])\nEOF",
)
NAMES = (
    f"python3 {H}/codex_hook.py --help", f"python3 {H}/danger_classify.py --root . check-adapter", f"python3 {H}/danger_classify.py explain 'python3 {H}/codex_hook.py post'",
    f"python3 {H}/danger_classify.py explain grant access", f"python3 {H}/danger_classify.py --platform posix claude-settings", f"python3 {H}/danger_classify.py --check .codex codex-settings",
    f"python3 {H}/danger_classify.py queue list", "pytest scripts/tests/test_dc_codex_hook.py -k post", "pytest scripts/tests/test_dc_claude_hook.py -k pre", f"pytest {H}/tests/test_dc_codex_hook.py -k post",
    f"python3 -m pytest {H}/tests -k \"codex_hook.py pre\"", f"python3 {H}/tests/test_dc_codex_hook.py", "rg 'claude_hook.py pre' docs", "grep -rn \"python3 codex_hook.py post\" .",
    "git commit -m \"docs: claude_hook.py post\"", "git commit -m 'run codex_hook.py post in the docs'", f"git add {H}/codex_hook.py", "git log --grep grant -- danger_classify.py",
    "gh pr create --title \"python codex_hook.py post is refused\" --body x", f"ruff check {H}/codex_hook.py --fix", f"python3 -m py_compile {H}/codex_hook.py", f"cat {H}/codex_hook.py | head",
    "cat > notes.md <<'EOF'\nStart claude_hook.py post by hand:\npython3 codex_hook.py pre\nEOF", "git commit -F - <<'EOF'\ndocs: codex_hook.py post\n\npython3 claude_hook.py pre\nEOF",
    "python3 scripts/*.py", "python3 - <<'EOF'\nfrom pathlib import Path\np = Path('a.md')\np.write_text(p.read_text().replace('claude_hook.py pre', 'x'))\nEOF",
)


class ForgeryTests(unittest.TestCase):
    def test_a_call_that_starts_a_script_of_the_review_is_refused_however_it_is_written(self) -> None:
        prefilter = re.compile(dc.prefilter_pattern(dc.validate_adapter(DEMO)), re.I)
        for cmd in STARTS:
            res = classify(cmd, root=SCRIPTS)  # the folder a glob is read from
            self.assertEqual((res["decision"], res["rules"]), ("block", ["approval-forgery"]), cmd)
            self.assertTrue(prefilter.search(cmd), cmd)  # every harness sends it to the classifier

    def test_a_text_that_only_names_them_is_not_refused(self) -> None:
        for cmd in NAMES:
            self.assertNotIn("approval-forgery", classify(cmd, root=SCRIPTS)["rules"], cmd)

    def test_code_cells_are_read_the_same_way(self) -> None:
        for source, refused in (
            ("import subprocess, sys\nsubprocess.run([sys.executable, 'x/claude_hook.py', event])", True), ("import runpy\nrunpy.run_path('x/codex_hook.py')", True),
            ("import codex_hook\ncodex_hook.main(['post'])", True), ("!python x/codex_hook.py post", True), ("import subprocess, sys\nsubprocess.run([sys.executable, 'x/danger_classify.py', e])", True),
            ("import subprocess, sys\nsubprocess.run([sys.executable, 'x/danger_classify.py', 'queue', 'list'])", False), ("import subprocess\nsubprocess.run(['git', 'add', 'claude_hook.py'])", False),
            ("text = text.replace('claude_hook.py pre', 'x')\nopen('a.md', 'w').write(text)", False),
        ):
            self.assertEqual("approval-forgery" in classify(source, tool="eval")["rules"], refused, source)

    def test_deeply_nested_text_is_read_in_bounded_time(self) -> None:
        began = time.monotonic()
        for text in ("$(" * 5000 + "codex_hook", "`" * 9001 + "codex_hook", "bash -c \"" * 2000 + "codex_hook", "a=$a$a; " * 2000 + "codex_hook"):
            forges_approval("bash", text, SCRIPTS)
        self.assertLess(time.monotonic() - began, 5)


class ClaudeHookTests(HookCase):
    def test_the_hook_refuses_the_start_and_lets_the_name_pass(self) -> None:
        for tool in ("Bash", "PowerShell"):
            decision, reason = self.decision(self.pre(f"$e='po'+'st'; 'x' | py -3 {H}/claude_hook.py $e", tool=tool))
            self.assertEqual(decision, "deny")
            self.assertIn("approves nothing", reason)
        for cmd in ("pytest scripts/tests/test_dc_claude_hook.py -k pre", f"pytest {H}/tests/test_dc_claude_hook.py -k pre", "rg 'claude_hook.py pre' docs"):
            self.assertIsNone(self.pre(cmd).output, cmd)


class CodexHookTests(CodexCase):
    def test_the_hook_refuses_the_start_on_both_platforms(self) -> None:
        for platform in ("windows", "posix"):
            for cmd in (f"echo x | python3 {H}/codex_hook.py po''st --root .", f"$e='po'+'st'; 'x' | py -3 {H}/codex_hook.py $e --root .", f"echo x | python3 {H}/danger_classify.py gr''ant"):
                self.assertEqual(self.decision(self.pre(cmd, platform=platform))[0], "deny", (platform, cmd))


if __name__ == "__main__":
    unittest.main()
