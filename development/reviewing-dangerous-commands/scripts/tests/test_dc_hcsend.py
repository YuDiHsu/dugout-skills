#!/usr/bin/env python3
"""Tests for the message of `hc send` (dc_rules/hcsend.py): data when hc says a coding agent receives it, commands else.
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


SHELL = {"pid": 10, "name": "pwsh.exe", "argv": ["C:\\Program Files\\PowerShell\\7\\pwsh.exe", "-NoExit"], "cwd": "C:\\x"}


def terminal(app: str | None = "omp", front: dict[str, Any] | None = None, state: str = "idle") -> dict[str, Any]:
    """What `hc get --json` prints (0.1.23), cut to what tells an agent from a shell."""
    front = front or {"pid": 20, "name": "omp.exe", "argv": ["C:\\bin\\omp.exe"], "cwd": "C:\\x"}
    return {"address": "t1", "pid": 10, "state": "live", "status": {"app": app, "state": state} if app else None, "foreground": front}


def front(name: str, *argv: str) -> dict[str, Any]:
    return {"pid": 20, "name": name, "argv": [name, *argv], "cwd": "/x"}


TERMINALS: dict[str, Any] = {
    "t42": terminal(),
    "box/t7": terminal("claude-code", front("claude")),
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
            for call in (f'hc send t42 "{words}"', f"hc send --wait --timeout 60 box/t7 '{words}'", f"hc send t42 '{words}' --if=idle --json 2>&1 | tail -1",
                         f"cd sub && git status && hc send t42 'first\n\n{words}'", f"export KUBECONFIG=~/.kube/lab.kubeconfig; hc send t42 '{words}'"):
                with self.subTest(call=call):
                    res = classify(call)
                    self.assertEqual((res["decision"], res["rules"]), ("allow", []), res["reasons"])

    def test_anyone_else_gets_commands(self) -> None:
        self.terminals.update(broken="not json", list="[]", odd=json.dumps({"state": "live", "status": "idle", "foreground": 3}))
        for words, rule in MESSAGES:
            for call in (f'hc send t9 "{words}"', f'hc send ended "{words}"', f'hc send gone "{words}"', f'hc send nobody "{words}"', f'hc send broken "{words}"',
                         f'hc send list "{words}"', f'hc send odd "{words}"', f'hc send --force t42 "{words}"', f'hc send t42 "{words}" --force',
                         f"hc send '--force' t42 '{words}'", f'hc send --new t42 "{words}"', f'hc send $T "{words}"', f'hc exec "{words}"', f'hc run bash "{words}"'):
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
        classify("hc send t42 'deploy.sh --env prod' && hc send t42 'never deploy.sh --env prod'")
        self.assertEqual(self.asked, ["t42"])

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
        # an earlier or concurrent command ends the agent, so the shell gets the text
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

    def test_the_hook_reads_a_message_as_data(self) -> None:
        for words in ("never deploy.sh --env prod", "do not run claude -p", "edit .claude/settings.json"):
            self.assertIsNone(self.pre(f"hc send t42 '{words}'").output, words)
            self.assertEqual(self.decision(self.pre(f"hc send t9 '{words}'"))[0], "ask", words)


class CodexHookTests(CodexCase, HcCase):
    def setUp(self) -> None:
        CodexCase.setUp(self)
        HcCase.setUp(self)

    def test_the_hook_reads_a_message_as_data(self) -> None:
        for platform in ("posix", "windows"):
            for words in ("never deploy.sh --env prod", "edit .codex/config.toml"):
                self.assertIsNone(self.pre(f"hc send t42 '{words}'", platform=platform).output, (platform, words))
                self.assertTrue(self.gate(self.pre(f"hc send t9 '{words}'", platform=platform)), (platform, words))


if __name__ == "__main__":
    unittest.main()
