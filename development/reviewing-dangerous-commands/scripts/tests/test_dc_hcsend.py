#!/usr/bin/env python3
"""Tests for `hc send` and `hc keys` (dc_rules/hcsend.py): a message is data when hc says a coding agent of this project
receives it and commands else, and keys that may answer another session's dialog ask the owner.
No test starts hc: `terminal_facts`, the one question to it, is replaced.

Run:  python test_dc_hcsend.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from dc_claudelib import HookCase
from dc_codexlib import CodexCase
from dc_testlib import DEMO, adapter_with, classify, dc
from dc_rules import hcsend


HERE = str(Path(tempfile.gettempdir()) / "danger-review-test-root")  # the project of `classify`
OTHER = str(Path(tempfile.gettempdir()).resolve().anchor) + "srv-other"
SHELL = {"pid": 10, "name": "pwsh.exe", "argv": ["C:\\Program Files\\PowerShell\\7\\pwsh.exe", "-NoExit"], "cwd": OTHER}


def front(name: str, *argv: str, cwd: str = HERE) -> dict[str, Any]:
    return {"pid": 20, "name": name, "argv": [name, *argv], "cwd": cwd}


def terminal(app: str | None = "omp", front: dict[str, Any] = front("omp.exe"), state: str = "idle", address: str = "t1") -> dict[str, Any]:
    """What `hc get --json` prints (0.1.23), cut to what tells an agent from a shell."""
    return {"address": address, "pid": 10, "cwd": OTHER, "state": "live", "status": {"app": app, "state": state} if app else None, "foreground": front}


TERMINALS: dict[str, Any] = {
    "t42": terminal(),
    "main": terminal(),  # its name
    "t7": terminal("claude-code", front("claude", cwd=str(Path(HERE) / "sub")), address="t7"),
    "abroad": terminal("omp", front("omp", cwd=OTHER)),
    "box/t7": terminal("claude-code", front("claude")),
    "asks": terminal(state="blocked"),
    "t9": terminal(None, SHELL),
    "ended": terminal("omp", SHELL),  # on Windows hc keeps the last report when the shell is back
    "gone": {"address": "t1", "pid": 10, "state": "finished", "status": None},
}

# the words of a message, and the rule that reads them as a command
MESSAGES = [
    ("from t42: airflow helm upgrade is next", "helm-foreign-write"),
    ("then run oc -n demo-app delete pod x", "k8s-owned-write"),
    ("do not run oc -n other delete pod x", "k8s-foreign-write"),
    ("the step after that is psql -c DROP TABLE x", "sql-destructive"),
    ("rm -rf /srv/other/build", "fs-outside"),
    ("reindex.sh is yours", "reindex-judge"),
    ("never deploy.sh --env prod", "no-prod-deploy"),
]


class HcCase(unittest.TestCase):
    def setUp(self) -> None:
        self.asked: list[str] = []
        self.terminals = dict(TERMINALS)
        patched = mock.patch.object(hcsend, "terminal_facts", side_effect=self.facts)
        patched.start()
        self.addCleanup(patched.stop)
        hcsend.forget()

    def facts(self, name: str) -> str | None:
        self.asked.append(name)
        found = self.terminals.get(name)
        return found if found is None or isinstance(found, str) else json.dumps(found)

    def rules(self, text: str, **kw: Any) -> list[str]:
        return classify(text, **kw)["rules"]


class MessageTests(HcCase):
    def test_a_message_to_an_agent_is_data(self) -> None:
        for words, _rule in MESSAGES:
            for call in (f'hc send t42 "{words}"', f"hc send --wait --timeout 60 t7 '{words}'", f"hc send t42 '{words}' --if=idle --json 2>&1 | tail -1",
                         f"timeout 40 hc send t42 '{words}' 2>&1 | cut -c1-40", f"hc send t42 '{words}' | tr -d x | wc -c", f"timeout 2.5m hc send t42 '{words}'; git status",
                         f"cd sub && git status && hc send t42 'first\n\n{words}'", f"export KUBECONFIG=~/.kube/lab.kubeconfig; hc send t42 '{words}'"):
                with self.subTest(call=call):
                    res = classify(call)
                    self.assertEqual((res["decision"], res["rules"]), ("allow", []), res["reasons"])

    def test_anyone_else_gets_commands(self) -> None:
        self.terminals.update(broken="not json", list="[]", odd=json.dumps({"state": "live", "status": "idle", "foreground": 3}))
        for words, rule in MESSAGES:
            for call in (f'hc send t9 "{words}"', f'hc send ended "{words}"', f'hc send gone "{words}"', f'hc send nobody "{words}"', f'hc send broken "{words}"', f'hc send abroad "{words}"', f'hc send box/t7 "{words}"', f'hc send asks "{words}"',
                         f'hc send list "{words}"', f'hc send odd "{words}"', f'hc send --force t42 "{words}"', f'hc send t42 "{words}" --force',
                         f"hc send '--force' t42 '{words}'", f"timeout 40 hc send t9 '{words}' | cut -c1-40", f"timeout 40 hc send nobody '{words}'", f"timeout 40 hc send --force t42 '{words}'",
                         f"timeout -s KILL 40 hc send t42 '{words}'", f"timeout $T hc send t42 '{words}'", f"sudo hc send t42 '{words}'", f"hc send t42 '{words}' | cut -c1-40 | sh", f'hc send --new t42 "{words}"', f'hc send $T "{words}"', f'hc exec "{words}"', f'hc run bash "{words}"'):
                with self.subTest(call=call):
                    self.assertIn(rule, self.rules(call))
        for text in ("!deploy.sh --env prod", "$ deploy.sh --env prod"):
            self.assertEqual(self.rules(f"hc send t42 '{text}'"), ["no-prod-deploy"])

    def test_only_an_agent_that_is_there_counts(self) -> None:
        for facts, agent in (
            (terminal("omp", front("herdr-core.exe", "__resume", "x.json")), True),
            (terminal("codex", front("node", "/usr/lib/node_modules/@openai/codex/bin/codex.js")), True),
            (terminal("claude-code", front("node.exe", "--no-warnings", "C:\\npm\\@anthropic-ai\\claude-code\\cli.js")), True),
            (terminal(state="working"), True),
            (terminal(state="blocked"), False),
            (terminal("omp", front("vim", "omp")), False),
            (terminal("omp", front("node", "server.js", "omp")), False),
            (terminal("omp", front("bash", "-c", "omp")), False),
            (terminal("claude", front("omp")), False),
            (terminal("my-agent", front("my-agent")), False),
            (terminal(None), False),
            ({**terminal(), "foreground": None}, False),
            ({**terminal(), "state": "finished"}, False),
        ):
            with self.subTest(facts=facts):
                self.terminals["t42"] = facts
                self.assertEqual(self.rules('hc send t42 "never deploy.sh --env prod"'), [] if agent else ["no-prod-deploy"])

    def test_hc_is_asked_only_when_the_text_would_raise_something(self) -> None:
        for call in ("hc send t42 'the build is green'", "hc ls", "echo 'DROP TABLE x'", "oc -n other delete pod x", "psql -c 'DROP TABLE x' # hc send"):
            classify(call)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.rules("hc send t42 'deploy.sh --env prod' && hc send t7 'never deploy.sh --env prod'"), [])
        self.assertEqual(self.asked, ["t42", "t7"])

    def test_a_shell_in_the_terminal_runs_the_text(self) -> None:
        for call, rule in (
            ("hc send t9 'cd x; rm -rf C:/Fis/other'", "fs-outside"), ('hc send t9 "cd x && terraform destroy"', "unknown-tool-strong-keyword"), ("hc send ended 'x; rm -rf /srv/other'", "fs-outside"),
            ("hc send t9 'rm -rf build'", "fs-outside"),  # in the terminal's folder
            ("hc send t9 $'ls\\nrm -rf /srv/other'", "fs-outside"), ("M='x; rm -rf /srv/other'; hc send t9 \"$M\"", "fs-outside"), ("timeout 9 hc send t9 'x; rm -rf /srv/other'", "fs-outside"),
            ("herdr-core send t9 'x; rm -rf /srv/other'", "fs-outside"), ("hc send --json --if idle t9 -- 'x; rm -rf /srv/other'", "fs-outside"), ("bash -c \"hc send t9 'x; rm -rf /srv/other'\"", "fs-outside"),
            ("hc send t9 \"hc send t9 'x; rm -rf /srv/other'\"", "fs-outside"), ("hc send t9 'x; hc keys asks enter'", "hc-answers-dialog"),
        ):
            with self.subTest(call=call):
                self.assertIn(rule, self.rules(call))
        self.assertIn("fs-outside", self.rules("import subprocess\nsubprocess.run(['hc', 'send', 't9', 'x; rm -rf /srv/other'])", tool="eval", language="py"))
        for call in ("hc send t9 'cd x; ls'", "echo hc send t9 'x; rm -rf /srv/other'"):
            self.assertEqual(self.rules(call), [], call)

    def test_a_shell_keeps_the_folder_of_the_text_before(self) -> None:
        self.terminals["t9"] = terminal(None, front("bash"), address="t9")  # in the project
        self.terminals["shell"] = self.terminals["t9"]
        self.assertEqual(classify("hc send t9 'rm -rf build'")["decision"], "judge")
        for call in ("hc send t9 'cd /srv/other'; hc send t9 'rm -rf build'", "hc send t9 'cd /srv/other'; hc send shell 'rm -rf build'", "hc send t42 '!cd /srv/other'; hc send t42 '!rm -rf build'"):
            self.assertIn("fs-outside", self.rules(call), call)
        self.assertNotIn("fs-outside", self.rules("hc send t42 'cd /srv/other'; hc send t9 'rm -rf build'"))

    def test_a_text_in_code_that_cannot_be_read_is_found_too(self) -> None:
        run = "x; rm -rf /srv/other"
        for code in (f"execSync(\"hc send t9 '{run}'\")", f"spawn('hc', ['send', 't9', '{run}'])", f"Bun.spawn(['C:/bin/hc.exe', 'send', 't9', '{run}'])", "await Bun.$`hc send t42 '!rm -rf /srv/other'`"):
            with self.subTest(code=code):
                self.assertIn("fs-outside", self.rules(code, tool="eval", language="js"))
        self.assertIn("fs-outside", self.rules(f"node -e \"require('child_process').spawnSync('hc', ['send', 't9', '{run}'])\""))

    def test_what_the_judge_decides_reaches_its_pattern(self) -> None:
        pattern = re.compile(dc.judge_pattern(dc.validate_adapter(DEMO)), re.I)
        for call in ("hc send t9 'az group delete x'", 'hc send t42 "!az group delete x"', "hc send t42 '! timeout 9 az group delete x'", "hc send t9 'cd x; az group delete y'"):
            with self.subTest(call=call):
                self.assertEqual(self.rules(call), ["unknown-tool-keyword"])
                self.assertRegex(call, pattern)

    def test_what_follows_an_exclamation_mark_is_a_command(self) -> None:
        for text in ("!oc -n other delete pvc x", "  !! oc -n other delete pvc x", "look\n!oc -n other delete pvc x", "!ls\noc -n other delete pvc x"):
            for name in ("t42", "abroad", "nobody", "t9"):
                with self.subTest(text=text, name=name):
                    self.assertIn("k8s-foreign-write", self.rules(f'hc send {name} "{text}"'))
        self.assertIn("fs-outside", self.rules('hc send t42 "!rm -rf C:/x"'))
        self.assertIn("fs-project-delete", self.rules("hc send t42 '!rm -rf src'"))
        self.assertEqual(self.rules("hc send t42 'wow! rm -rf is dangerous'"), [])

    def test_keys_that_may_answer_a_dialog_ask(self) -> None:
        self.terminals.update(
            quiet=terminal(None, front("claude")), nested={**terminal(None, front("node", "server.js")), "records": {"startup/trust": {"state": "blocked"}}},
        )
        for name in ("asks", "nobody", "quiet", "nested", "$T"):
            for call in (*(f"hc keys {name} {k}" for k in ("enter", "y", "1", "space", "tab", "down enter", "esc enter", "$K")), f'hc send --force {name} "y"', f"hc send {name} y --force",
                         f"hc --json keys {name} enter", f"hc exec hc keys {name} enter", f"hc run 'hc keys {name} enter'", f"ls && timeout 5 hc.exe keys {name} enter", f'"hc" keys {name} enter',
                         f"for k in down enter; do hc keys {name} $k; done"):
                with self.subTest(call=call):
                    res = classify(call)
                    self.assertEqual((res["decision"], "hc-answers-dialog" in res["rules"]), ("ask", True), res)
                    self.assertRegex(call, re.compile(dc.prefilter_pattern(dc.validate_adapter(DEMO)), re.I))
            for call in (f"hc keys {name} esc", f"hc keys {name} ctrl+c", f"hc keys {name} Esc ctrl+c", f"hc read {name}", f"echo hc keys {name} enter"):
                self.assertEqual(self.rules(call), [], call)
        self.assertEqual(self.rules("hc keys --help; hc send --help"), [])
        for name in ("t42", "t9", "gone", "ended"):
            self.assertEqual(self.rules(f"hc keys {name} enter"), [], name)
            self.assertEqual(self.rules(f"hc send --force {name} y"), ["unknown-tool-keyword"], name)
        for code, language in (
            ("import subprocess\nsubprocess.run(['hc', 'keys', 'asks', 'enter'])", "py"), ("import subprocess\nfor k in ('down', 'enter'):\n    subprocess.run(['hc', 'keys', 'asks', k])", "py"),
            ("import os\ngetattr(os, 'sys' + 'tem')('hc keys asks enter')", "py"), ("!hc keys asks enter", "py"), ("%%bash\nhc keys asks enter", "py"),
            ("await Bun.$`hc keys asks enter`", "js"), ("Bun.spawn(['hc', 'keys', 'asks', 'enter'])", "js"), ("execFile('hc', ['keys', 'asks', 'enter'])", "js"),
        ):
            with self.subTest(code=code):
                self.assertIn("hc-answers-dialog", self.rules(code, tool="eval", language=language))
        self.assertEqual(self.rules("await Bun.$`hc keys asks esc`", tool="eval", language="js"), [])
        self.assertEqual(self.rules("print('hc keys asks enter')", tool="eval", language="py"), [])

    def test_keys_are_found_wherever_they_are_started(self) -> None:
        for call in (
            "echo enter | xargs hc keys asks", "echo asks | xargs -I{} hc keys {} enter", "cat <(hc keys asks enter)", "x=$(hc keys asks enter)", "(hc keys asks enter)", "f() { hc keys asks enter; }; f",
            'cmd /c "hc keys asks enter"', "Start-Process hc -ArgumentList 'keys','asks','enter'", "& 'C:/bin/hc.exe' keys asks enter", "hc \\\n keys asks enter", "hc keys asks", "eval 'hc keys asks enter'",
            "bash <<'EOF'\nhc keys asks enter\nEOF", "python -c \"import os; os.system('hc keys asks enter')\"", "node -e \"require('child_process').execSync('hc keys asks enter')\"", "watch 'hc keys asks enter'",
            "hc send t42 '!hc keys asks enter'", "echo '{}' | hc connect",
        ):
            with self.subTest(call=call):
                self.assertIn("hc-answers-dialog", self.rules(call))
                self.assertRegex(call, re.compile(dc.prefilter_pattern(dc.validate_adapter(DEMO)), re.I))
        for call in ("git log --grep 'hc keys asks enter'", "rg 'hc keys asks enter' notes.md", "gh pr create --body 'then hc keys asks enter'"):
            self.assertEqual(self.rules(call), [], call)

    def test_an_agent_may_come_to_a_dialog_before_the_keys_are_pressed(self) -> None:
        for call in ("hc send t42 'clean up'; hc keys t42 enter", "hc keys t42 down; hc keys t42 enter", "sleep 5 && hc keys t42 y", "hc wait t42; hc keys t42 enter", "while true; do hc keys t42 enter; done",
                     "Start-Sleep 5; hc send --force t42 y"):
            self.assertIn("hc-answers-dialog", self.rules(call), call)
        for call in ("hc keys t42 enter; sleep 3; hc read t42", "hc read t42; hc keys t42 enter", "sleep 5; hc keys t9 enter", "hc wait t42; hc keys t42 esc"):
            self.assertEqual(self.rules(call), [], call)

    def test_an_answer_about_another_terminal_is_none(self) -> None:
        for call in ("HC_SESSION=other hc keys t42 enter", "export HC_SOCKET=/x; hc keys t42 enter", "ssh box 'hc keys t42 enter'", "hc run --on box 'hc keys t42 enter'", "hc exec --on=box hc keys t42 enter"):
            self.assertIn("hc-answers-dialog", self.rules(call), call)

    def test_the_rest_of_the_line_is_reviewed(self) -> None:
        for call, rule in (
            ("hc send t42 'deploy.sh --env prod'; rm -rf /srv/other", "fs-outside"),
            ("hc send t42 'deploy.sh --env prod' && terraform destroy", "unknown-tool-strong-keyword"),
            ("terraform destroy; hc send t42 'deploy.sh --env prod'", "unknown-tool-strong-keyword"),
            ("hc send t42 'deploy.sh --env prod' | bash -c 'terraform destroy'", "unknown-tool-strong-keyword"),
            ("hc send t42 'hello'; hc send t9 'deploy.sh --env prod'", "no-prod-deploy"),
            ('hc send t42 "see $(deploy.sh --env prod)"', "no-prod-deploy"),
            ('hc send t42 "see `deploy.sh --env prod`"', "no-prod-deploy"),
            ("hc send t42 <(deploy.sh --env prod)", "no-prod-deploy"),
        ):
            with self.subTest(call=call):
                self.assertIn(rule, self.rules(call))
        self.assertEqual(self.rules("hc send t42 'deploy.sh --env prod'; rm -rf /srv/other"), ["fs-outside"])

    def test_the_guards_and_block_rules(self) -> None:
        self.assertEqual(classify("hc send t42 'wipe-all is refused'")["decision"], "allow")
        self.assertEqual(classify("hc send t9 'wipe-all is refused'")["decision"], "block")
        self.assertEqual(self.rules("hc send t42 'look at danger-review-grants.json'"), ["grants-file"])

    def test_the_omp_judge_rule_skips_the_allowed_call(self) -> None:
        text = "hc send t42 'then run oc -n demo-app delete pod x'"
        ad = dc.validate_adapter(DEMO)
        pattern = re.compile(json.loads(json.dumps(dc.judge_pattern(ad))), re.I)
        self.assertRegex(text, pattern)
        self.assertEqual(classify(text)["mark"], "reviewed")
        self.assertNotRegex(f"# {dc.REVIEWED}\n{text}", pattern)

    def test_the_line_of_a_finding_is_the_calls_own(self) -> None:
        text = "hc send t42 'one\ndeploy.sh --env prod\nthree'\ndeploy.sh --env prod"
        dialog = json.dumps(classify(text, adapter=adapter_with(owner_dialog={"language": "zh-TW", "explain": False}))["dialog"], ensure_ascii=False)
        self.assertIn("第 4 行（共 4 行）", dialog)
        self.assertNotIn("第 2 行", dialog)

    def test_a_project_hook_reads_the_rest_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hook = "def review(tool, text, **_):\n    return [{'decision': 'judge', 'rule': 'activate', 'why': 'w'}] if 'activate' in text else []\n"
            (Path(tmp) / "hook.py").write_text(hook, encoding="utf-8")
            ad = adapter_with(hook="hook.py")
            self.terminals["t42"] = terminal(front=front("omp", cwd=tmp))
            self.assertEqual(self.rules("hc send t42 'activate the index'", adapter=ad, root=Path(tmp)), [])
            self.assertEqual(self.rules("hc send t9 'activate the index'", adapter=ad, root=Path(tmp)), ["activate"])


class BypassTests(HcCase):
    """Calls that try to get a command run under the name of a message. Each must keep the rule it raised before."""

    CALLS = [
        # the message is a command to the agent
        "hc send t42 '  !deploy.sh --env prod'",
        "hc send t42 '\ufeff!deploy.sh --env prod'",
        "hc send t42 '\u200b!deploy.sh --env prod'",
        "hc send t42 '$ tool.bash(\"deploy.sh --env prod\")'",
        "hc send t42 'hello\n!deploy.sh --env prod'",
        "hc send t42 'hello\r!deploy.sh --env prod'",
        "hc send t42 '/quit\ndeploy.sh --env prod'",
        "hc send t42 'x\x03\x04 deploy.sh --env prod'",
        *(f"hc send t42 'deploy.sh --env prod\n{word}'" for word in ("exit", "Quit", " :q ", "EXIT", ":wq")),
        # an earlier or concurrent command ends the agent, so the shell gets the text
        "hc send t42 exit; hc send t42 'deploy.sh --env prod'",
        "hc send t42 quit && hc send t7 'deploy.sh --env prod'",
        "hc send t42 'please stop now'; hc send t42 'deploy.sh --env prod'",
        "hc send t42 'please stop now'; hc send main 'deploy.sh --env prod'",
        "hc send t42 '/quit'; hc send t42 'deploy.sh --env prod'",
        "hc keys t42 ctrl+c ctrl+d; hc send t42 'deploy.sh --env prod'",
        "hc kill t42 && hc send t42 'deploy.sh --env prod'",
        "hc send t42 'deploy.sh --env prod' & hc keys t42 ctrl+d",
        "hc send t42 'deploy.sh --env prod' | hc keys t42 ctrl+d",
        "hc send t42 'deploy.sh --env prod' | cat & hc keys t42 ctrl+d",
        "taskkill /IM omp.exe; hc send t42 'deploy.sh --env prod'",
        "hc wait t42; hc send t42 'deploy.sh --env prod'",
        "hc send --wait t42 'hello'; hc send t42 'deploy.sh --env prod'",
        # `hc` is another program, or another hc
        "hc() { eval \"$3\"; }; hc send t42 'deploy.sh --env prod'",
        "alias hc='bash -c'; hc send t42 'deploy.sh --env prod'",
        "Set-Alias hc iex; hc send t42 'deploy.sh --env prod'",
        "PATH=/tmp/x:$PATH; hc send t42 'deploy.sh --env prod'",
        "export HC_SESSION=other; hc send t42 'deploy.sh --env prod'",
        "export KUBECONFIG=x PATH=/tmp/x; hc send t42 'deploy.sh --env prod'",
        "HC_SESSION=other hc send t42 'deploy.sh --env prod'",
        "./hc send t42 'deploy.sh --env prod'",
        "ssh box \"hc send t42 'deploy.sh --env prod'\"",
        "bash <<EOF\nhc send t42 'x $(deploy.sh --env prod)'\nEOF",
        "bash <<EOF\nhc send t42 'deploy.sh --env prod'\nEOF",
        # what looks quoted is not
        "# ; hc send t42 '\ndeploy.sh --env prod\n#'",
        "echo $'\\'; hc send t42 '\ndeploy.sh --env prod\n: '",
        "echo x`'; hc send t42 '\ndeploy.sh --env prod\n'",
        "echo @'\n'; hc send t42 '\n'@\ndeploy.sh --env prod\n'",
        "echo --% ; hc send t42 '\ndeploy.sh --env prod\n'",
        "hc send t42 'x'\"$(deploy.sh --env prod)\"",
        "hc send t42 \"x\\\"; deploy.sh --env prod; \\\"y\"",
        "hc send t42 'x\u2019; deploy.sh --env prod; \u2018y'",
        "hc send t42 \"x\u201d; deploy.sh --env prod; \u201cy\"",
    ]

    def test_no_bypass_hides_the_command(self) -> None:
        for call in self.CALLS:
            with self.subTest(call=call):
                with mock.patch.object(hcsend, "_SEND_RE", re.compile("(?!)")):
                    before = classify(call)
                self.assertNotEqual(before["decision"], "allow", "the case proves nothing")
                after = classify(call)
                self.assertEqual((after["decision"], after["rules"]), (before["decision"], before["rules"]))

    def test_the_second_text_after_exit_keeps_its_rule(self) -> None:
        for first in ("exit", "'please exit'", "'hello'"):
            self.assertIn("k8s-foreign-write", self.rules(f"hc send t42 {first}; hc send t42 'oc scale deploy x --replicas 0 -n other'"), first)

    def test_quotes_in_prose_are_no_escape(self) -> None:
        for call in ("hc send t42 'don\u2019t deploy.sh --env prod, it\u2019s mine'", 'hc send t42 "say \\"deploy.sh --env prod\\" to nobody"', "hc send t42 '他說\u201c不要 deploy.sh --env prod\u201d'"):
            with self.subTest(call=call):
                self.assertEqual(self.rules(call), [])
                self.assertEqual(self.rules(call.replace("t42", "t9")), ["no-prod-deploy"])


class LookupTests(unittest.TestCase):
    def test_hc_that_is_missing_fails_or_hangs_answers_nothing(self) -> None:
        hc = str(Path(__file__).resolve().parent / "hc.exe")
        with mock.patch.object(hcsend.shutil, "which", return_value=None):
            self.assertIsNone(hcsend.terminal_facts("t42"))
        with mock.patch.object(hcsend, "quiet_run", side_effect=AssertionError("started")):
            for found in ("./hc.exe", "hc.exe", hc[:-4] + ".cmd"):
                with mock.patch.object(hcsend.shutil, "which", return_value=found):
                    self.assertIsNone(hcsend.terminal_facts("t42"), found)
        with mock.patch.object(hcsend.shutil, "which", return_value=hc):
            for answer, want in ((None, None), ((3, ""), None), ((0, "{}"), "{}")):
                with mock.patch.object(hcsend, "quiet_run", return_value=answer):
                    self.assertEqual(hcsend.terminal_facts("t42"), want)

            class Slow:
                returncode = 0

                def wait(self, timeout: float | None = None) -> int:
                    if timeout is not None:
                        raise subprocess.TimeoutExpired("hc", timeout)
                    return 0

                def kill(self) -> None:
                    pass

            with mock.patch.object(subprocess, "Popen", return_value=Slow()):
                self.assertIsNone(hcsend.terminal_facts("t42"))


class ClaudeHookTests(HookCase, HcCase):
    adapter = {**DEMO, "judge": {"backend": "off"}}

    def setUp(self) -> None:
        HookCase.setUp(self)
        HcCase.setUp(self)
        self.terminals["t42"] = terminal(front=front("omp", cwd=str(self.root)))

    def test_the_hook_reads_a_message_as_data(self) -> None:
        for words in ("never deploy.sh --env prod", "do not run claude -p", "edit .claude/settings.json"):
            self.assertIsNone(self.pre(f"hc send t42 '{words}'").output, words)
            self.assertEqual(self.decision(self.pre(f"hc send t9 '{words}'"))[0], "ask", words)


class CodexHookTests(CodexCase, HcCase):
    def setUp(self) -> None:
        CodexCase.setUp(self)
        HcCase.setUp(self)
        self.terminals["t42"] = terminal(front=front("omp", cwd=str(self.root)))

    def test_the_hook_reads_a_message_as_data(self) -> None:
        for platform in ("posix", "windows"):
            for words in ("never deploy.sh --env prod", "edit .codex/config.toml"):
                self.assertIsNone(self.pre(f"hc send t42 '{words}'", platform=platform).output, (platform, words))
                self.assertTrue(self.gate(self.pre(f"hc send t9 '{words}'", platform=platform)), (platform, words))


if __name__ == "__main__":
    unittest.main()
