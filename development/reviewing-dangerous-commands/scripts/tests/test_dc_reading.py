#!/usr/bin/env python3
"""Tests for reading a command text: segments, redirections, wrappers, quoted JSON and message values.

Run:  python test_dc_reading.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from dc_testlib import DEMO, classify, dc, remove_tree
from dc_rules import shell as dc_shell


class CommandReadingTests(unittest.TestCase):
    def test_args_stop_at_the_first_shell_operator(self) -> None:
        self.assertEqual(dc.until_operator(["get", "pods", "|", "xargs"]), ["get", "pods"])
        self.assertEqual(dc.until_operator(["get", "pods", "&&", "x"]), ["get", "pods"])
        self.assertEqual(dc.until_operator(["get", "pods"]), ["get", "pods"])
        res = classify('bash -c "oc get pods | oc -n other delete pod x"')
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["k8s-foreign-write"]))

    def test_a_path_or_exe_is_a_tool_only_at_a_command_position(self) -> None:
        self.assertEqual(dc.tool_word(["cp", "/a/oc.exe", "x"], 1), "")
        self.assertEqual(dc.tool_word(["/a/oc.exe", "get"], 0), "oc")
        self.assertEqual(dc.tool_word(["oc.exe", "get"], 0), "oc")
        self.assertEqual(dc.tool_word(["sudo", "-u", "root", "/usr/bin/oc"], 3), "oc")
        self.assertEqual(dc.tool_word(["env", "A=1", "/x/oc"], 2), "oc")
        self.assertEqual(dc.tool_word(["cp", "oc", "x"], 1), "oc")
        for cmd in ("echo ok && /usr/bin/oc -n other delete pod x", "sudo -u root /usr/bin/oc -n other delete pod x", "oc.exe -n other delete pod x", "C:/tools/oc.exe -n other delete pod x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(classify(cmd)["decision"], "ask")

    def test_a_quoted_json_payload_is_data_except_its_command_keys(self) -> None:
        self.assertEqual(dc.texts_of("x -j '{\"query\": \"helm chart values\"}'"), ["x -j '{\"query\": \"helm chart values\"}'"])
        for cmd in (
            "mcp__x -j '{\"command\":\"oc -n other delete pod x\"}'",
            "mcp__x -j '{\"args\":{\"argv\":[\"oc\",\"-n\",\"other\",\"delete\",\"pod\",\"x\"]}}'",
            "mcp__x -j \"{\\\"script\\\":\\\"oc -n other delete pod x\\\"}\"",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(classify(cmd)["decision"], "ask")
        # a quoted string without white space is a word, not a command line
        self.assertEqual([t for t in dc.texts_of('x "oc" "get-pods"')], ['x "oc" "get-pods"'])


# prefixes that run the command after them unchanged: wrappers with their flags and operands, VAR=value words
WRAPPED = [
    "timeout 60 ", "timeout 5s ", "timeout -s KILL 5s ", "timeout --preserve-status -k 3 60 ", "nice ", "nice -n 5 ", "nice -n5 ", "nice -10 ",
    "nohup ", "time ", "time -p ", "command ", "env ", "env -i ", "env -i FOO=1 BAR=2 ", "env -u HOME ", "FOO=1 ", "stdbuf -oL ", "stdbuf -o L -e0 ",
    "timeout 60 nice -n 5 nohup env A=1 ", "sudo -u root ", "xargs -n 1 ",
]
# suffixes that redirect output or input: the words after the operator are not arguments of the command
REDIRECTED = ["2>&1", "2>/dev/null", ">out.txt", ">>out.txt", "&>out.txt", "<in.txt", "> out.txt", "2> err.txt", ">> out.txt", "&> out.txt", "< in.txt", "1>&2"]


class RedirectionAndWrapperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ad = dc.validate_adapter(DEMO)
        cls.root = Path(tempfile.mkdtemp(prefix="dr-test-")) / "proj"
        cls.root.mkdir()

    @classmethod
    def tearDownClass(cls) -> None:
        remove_tree(cls.root.parent)

    def c(self, cmd: str) -> dict:
        return classify(cmd, adapter=self.ad, root=self.root)

    def test_a_redirection_is_not_an_argument(self) -> None:
        self.assertEqual(dc.tokenize("git push origin --delete b 2>&1 > o.txt >>x &>y <z 2> /dev/null", True), ["git", "push", "origin", "--delete", "b"])
        self.assertEqual(dc.tokenize('git commit -m ">" x', True), ["git", "commit", "-m", ">", "x"])  # quoted text is data
        for cmd in ("git push origin --delete feat/x", "git branch -D old", "oc -n other delete pod x", "helm uninstall x"):
            bare = self.c(cmd)
            for tail in REDIRECTED:
                for line in (f"{cmd} {tail}", f"{cmd} {tail} | tail -1", f"cd {self.root} && {cmd} {tail}"):
                    with self.subTest(cmd=line):
                        res = self.c(line)
                        self.assertEqual((res["decision"], res["rules"], res["objects"]), (bare["decision"], bare["rules"], bare["objects"]), res)
                        self.assertEqual(res["reasons"], bare["reasons"])

    def test_a_redirection_is_not_an_unknown_tool_word(self) -> None:
        self.assertEqual(self.c("mytool sync > purge")["decision"], "allow")
        self.assertEqual(self.c("mytool sync 2>&1 | tail -1")["decision"], "allow")
        self.assertEqual(self.c("mytool delete-stack x > out.txt")["rules"], ["unknown-tool-keyword"])

    def test_a_wrapper_is_not_the_unknown_tool(self) -> None:
        for prefix in WRAPPED:
            for cmd, rules, obj in (
                ("git push origin --delete feat/x", ["git-delete-branch"], "feat/x"),
                ("git branch -D old", ["git-branch-delete"], "old"),
                ("az group delete -n rg-demo", ["unknown-tool-keyword"], "az"),
                ("terraform destroy", ["unknown-tool-strong-keyword"], "terraform"),
            ):
                with self.subTest(cmd=prefix + cmd):
                    res = self.c(prefix + cmd)
                    self.assertEqual(res["rules"], rules, res)
                    self.assertEqual(res["objects"], [obj], res)
            for cmd in ("ls", "git status", "mytool sync --setting x", "oc get pods -A", "git push origin main"):
                with self.subTest(cmd=prefix + cmd):
                    res = self.c(prefix + cmd)
                    self.assertEqual((res["decision"], res["rules"]), ("allow", []), res)

    def test_a_wrapped_git_delete_with_a_redirect_is_the_same_as_the_bare_command(self) -> None:
        bare = self.c("git push origin --delete feat/x")
        res = self.c("timeout 60 git push origin --delete feat/x 2>&1 | tail -1")
        self.assertEqual((res["rules"], res["objects"], res["reasons"]), (bare["rules"], bare["objects"], bare["reasons"]))
        self.assertEqual(res["objects"], ["feat/x"])

    def test_the_command_start_skips_wrapper_operands_only(self) -> None:
        self.assertEqual(dc_shell._command_start(["timeout", "60", "git", "push"]), 2)
        self.assertEqual(dc_shell._command_start(["timeout", "-s", "KILL", "60", "git"]), 4)
        self.assertEqual(dc_shell._command_start(["nice", "-n", "5", "ls"]), 3)
        self.assertEqual(dc_shell._command_start(["env", "A=1", "-i", "ls"]), 3)
        self.assertEqual(dc_shell._command_start(["ls", "-la"]), 0)
        self.assertEqual(dc_shell._command_start(["timeout", "60"]), 2)
        self.assertEqual(dc_shell._command_start(["60", "timeout"]), 0)  # an operand only counts after its wrapper
        self.assertEqual(dc.tool_word(["timeout", "60", "/usr/bin/git", "push"], 2), "git")
        self.assertEqual(dc.tool_word(["cp", "60", "/usr/bin/git"], 2), "")

    def test_gh_pr_merge_does_not_escalate_for_deleting_its_head_branch(self) -> None:
        for cmd in (
            "gh pr merge 31 --repo o/r --merge --delete-branch", "gh pr merge 31 -d", "gh pr merge --squash --delete-branch=true 31",
            "gh -R o/r pr merge 31 --delete-branch", "timeout 60 gh pr merge 31 --delete-branch 2>&1 | tail -3", "gh pr merge 31 --auto -d --subject done",
        ):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual((res["decision"], res["rules"]), ("allow", []), res)
        for cmd in (
            "gh pr merge 31 --delete-branch && gh repo delete o/r",
            "gh pr merge 31 --delete-branch; gh api -X DELETE repos/o/r/git/refs/heads/b",
            "gh pr close 31 --delete-branch", "gh api -X DELETE repos/o/r/git/refs/heads/b", "gh repo delete o/r --yes",
            "gh pr merge 31 --delete-branch --body purge", "gh pr merge 31 && gh pr close 2 -d --delete-branch",
        ):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.c(cmd)["decision"], "allow")
        self.assertEqual(self.c("gh pr merge 31 --delete-branch")["mark"], "reviewed")  # the judge pattern still matches the flag: not asked again


BLOCK_ENV = {"id": "no-env", "pattern": r"\.env", "decision": "block", "why": "the .env file holds secrets"}
ASK_ENV = {"id": "ask-env", "pattern": r"\.env", "decision": "ask", "why": "asks about .env"}


class MessageValueTests(unittest.TestCase):
    ad = dc.validate_adapter({"rules": [BLOCK_ENV]})

    def c(self, cmd: str, ad: dict | None = None) -> dict:
        return classify(cmd, adapter=ad or self.ad)

    def test_a_message_that_mentions_a_blocked_word_is_not_a_read(self) -> None:
        for cmd in ('git commit -m "docs: .env 不印出"', "git commit -m 'docs: .env'", 'git commit -am "docs: .env"', 'git commit -m".env"', 'git commit --message ".env"',
                    'git commit --message=".env"', "git commit --amend -m '.env' && echo ok", 'git tag -a v1 -m ".env"', 'git merge x -m ".env"',
                    'git notes add -m ".env"', 'git revert abc -m ".env"', 'git -C sub commit -m ".env"', 'git commit -m "a" -m ".env"', 'git commit -m "line1\n.env\nline3"',
                    "(git commit -m '.env')", 'gh pr create --title "fix .env" --body "do not print .env"', "gh issue edit 3 --body='.env'", 'gh pr edit 4 --title ".env" --base main'):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "allow", self.c(cmd))

    def test_a_message_that_runs_something_is_still_read(self) -> None:
        for cmd in ('git commit -m "$(cat .env)"', 'git commit -m "`cat .env`"', 'git commit -m "x $(cat .env)"', 'git commit -m "x"$(cat .env)', 'git commit -m "a" -m "$(cat .env)"',
                    'git commit -m "\\$HOME $(cat .env)"', 'gh pr create --body "$(cat .env)"', 'gh pr create --body="$(cat .env)"', 'git commit -m ".env"$X'):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual((res["decision"], res["rules"]), ("block", ["no-env"]), res)

    def test_only_the_message_is_dropped_not_the_rest_of_the_line(self) -> None:
        for cmd in ("git commit -F .env", "git commit -m 'x' -F .env", "git commit -m 'x' -- .env", "cat .env && git commit -m 'x'", "git commit -m 'x'; cat .env",
                    "git commit -m 'x' | cat .env", "git commit -m 'x'\ncat .env", "git commit -m 'x' && cat .env", "git commit -m '.env' && cat .env",
                    "git commit -m .env", "git commit -m x .env", "git log --grep '.env'", "echo '.env'", "git branch -m '.env'",
                    "git commit -F - <<'EOF'\n.env\nEOF", "gh pr create --title 'x' --body-file .env",
                    "gh api repos/x/y -f body='.env'", "git commit -m 'x' --message $'.env'"):
            with self.subTest(cmd=cmd):
                res = self.c(cmd)
                self.assertEqual((res["decision"], res["rules"]), ("block", ["no-env"]), res)

    def test_a_message_inside_a_larger_quote_is_not_unwrapped(self) -> None:
        for cmd in ("bash -c \"git commit -m 'a\" ; cat .env ; echo \"'\"", 'bash -c "git commit -m \\".env\\""', "echo \"git commit -m 'x'\"; cat .env"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.c(cmd)["decision"], "block", self.c(cmd))

    def test_other_rules_still_read_the_message(self) -> None:
        ad = dc.validate_adapter({"rules": [BLOCK_ENV, ASK_ENV]})
        res = self.c('git commit -m "docs: .env"', ad)
        self.assertEqual((res["decision"], res["rules"]), ("ask", ["ask-env"]), res)

    def test_the_helper_empties_only_the_values(self) -> None:
        self.assertEqual(dc.strip_message_values("git commit -m 'a b' -F f && git tag -a v -m \"c\""), "git commit -m '' -F f && git tag -a v -m ''")
        self.assertEqual(dc.strip_message_values("git commit --message='x'"), "git commit --message=''")
        text = 'git commit -m "$(date)" && echo "-m x"'
        self.assertEqual(dc.strip_message_values(text), text)
        self.assertEqual(dc.strip_message_values("git status"), "git status")


class ProseTests(unittest.TestCase):
    """`helm`, `oc` and `kubectl` in a text: only a verb the program has makes them a command, unless the text may be run."""

    def test_prose_is_no_command(self) -> None:
        for text in ("the Airflow Helm release waits for the owner", "- Polaris Helm chart values", "the lab oc session ends at noon", "a kubectl wrapper that prints"):
            for call in (f"git log --grep '{text}' 2>/dev/null | head -3; echo '{text}' 2>&1", f"cd sub && gh pr create --body '{text}'", f"git add x && gh issue comment 3 --body '{text}' | tail -1"):
                with self.subTest(call=call):
                    self.assertEqual(classify(call)["rules"], [])
        self.assertEqual(classify("gh issue create --title 'helm chart values'")["rules"], [])

    def test_a_verb_that_writes_counts_in_prose_too(self) -> None:
        for verb in ("install", "upgrade", "uninstall", "delete", "del", "un", "rollback", "push"):
            self.assertIn("helm-foreign-write", classify(f"sd x 'then helm {verb} x'")["rules"], verb)
        for words, rule in (("oc -n other delete pod x", "k8s-foreign-write"), ("oc extract secret/x", "k8s-secret-values"), ("oc get secret x", "k8s-secret-foreign"), ("oc rsh x", "k8s-pod-access"),
                            ("oc --loglevel 5 scale deploy x --replicas 0 -n other", "k8s-foreign-write"), ("helm --kube-as-user admin uninstall demo -n other", "helm-foreign-write"),
                            ("kubectl cnpg destroy pg 1 -n other", "k8s-foreign-write"), ("helm --debug someplugin x", "helm-foreign-write"), ("helm someplugin delete x", "helm-foreign-write")):
            for call in (f"sd x 'then {words}'", f'mcp__ssh_exec --command "{words}"', f"mcp__ssh_exec -j '{{\"command\": \"{words}\"}}'"):
                self.assertIn(rule, classify(call)["rules"], call)

    def test_only_a_line_that_surely_runs_no_text_holds_prose(self) -> None:
        text = "flock f helm someplugin x"
        for call in (
            f"ssh.exe box '{text}'", f"powershell.exe -Command '{text}'", f"python.exe -c '{text}'", f"\"$SHELL\" -c '{text}'", f"\"bash\" -c '{text}'", f"plink box '{text}'",
            f"hyperfine '{text}'", f"watchexec '{text}'", f"mytool --note '{text}'", f"sd x '{text}' run.sh && bash run.sh", f"echo go; sd x '{text}' y; ./y", f"sd x '{text}' | sh",
            f"./sd x '{text}'", f"sd() {{ eval \"$2\"; }}; sd x '{text}'", f"gh alias set x '{text}'", f"git -c alias.x='{text}' x; sd y '{text}' z", f"sd x '{text}' $(cat f)",
        ):
            with self.subTest(call=call):
                self.assertIn("helm-foreign-write", classify(call)["rules"])
        for code in (f"child.sendline('{text}')", f"import os\nos.startfile('{text}')", f"import os\ngetattr(os, 'sys' + 'tem')('{text}')"):
            with self.subTest(code=code):
                self.assertIn("helm-foreign-write", classify(code, tool="eval", language="py")["rules"])
        self.assertIn("helm-foreign-write", classify(f"const note = '{text}';", tool="eval", language="js")["rules"])

    def test_a_text_written_to_a_file_may_be_run_later(self) -> None:
        text = "helm mapkubeapis trino -n other"
        for call in (
            f"sd X '{text}' .githooks/pre-commit; git commit -m x", f"sd X '{text}' t.sh; rg --pre sh . t.sh", f"jq -rn --arg a '{text}' '$a' > .githooks/pre-commit; git commit -m x", f"jq -rn --arg a '{text}' '$a' >> t.sh; rg --pre sh . t.sh",
            f"jq -n --arg a '{text}' '$a' >t.sh", f"jq -n --arg a '{text}' '$a' &> t.sh", f"jq -n --arg a '{text}' '$a' >| t.sh", f"jq -n --arg a '{text}' '$a' 2>/dev/null > t.sh",
            f"jq -n --arg a '{text}' '$a' > /dev/null/../../t.sh", f"jq -n --arg a '{text}' '$a' | tee t.sh",
        ):
            with self.subTest(call=call):
                self.assertIn("helm-foreign-write", classify(call)["rules"])
        for tail in ("", " 2>/dev/null", " 2>&1 | tail -2"):
            self.assertEqual(classify(f"gh pr create --body '{text}'{tail}")["rules"], [], tail)
        self.assertIn("k8s-foreign-write", classify("gh pr create --body 'oc serviceaccounts new-token builder -n other'")["rules"])

    def test_a_question_to_a_documentation_tool_is_no_command(self) -> None:
        find, ask = "mcp__context7_resolve_library_id", "mcp__context7_query_docs"
        asked = f'{find} --libraryName "Apache Airflow Helm Chart" --query "migrateDatabaseJob command args override"'
        for call in (
            f'{asked}; {find} --libraryName "jmx_exporter" --query "rules pattern valueFactor boolean attribute"',
            f'{ask} --libraryId /prometheus/jmx_exporter --query "rules pattern format"; echo =======; {ask} --libraryId /apache/airflow --query "helm chart migrateDatabaseJob command args"',
            f"{ask} -j '{{\"libraryId\":\"/x/y\",\"query\":\"helm chart values; docker image x version\"}}' 2>&1 | grep -v '^$' | head",
            "mcp__codegraph_explore 'the helm chart reader'", "web_search 'airflow helm chart values'",
        ):
            with self.subTest(call=call):
                self.assertEqual(classify(call)["rules"], [])
        for call in (
            'mcp__ssh_exec --command "helm upgrade x y -n other"', f'mcp__ssh_exec --command "flock f helm someplugin x"; {asked}', f'{asked} --extra "$(helm someplugin x)"', f'{asked} "`helm someplugin x`"',
            f"{asked} | sh", f"{asked}; helm someplugin x", asked.replace(find, find + "_run"), asked.replace(find, "x" + find), asked.replace(find, "./" + find), asked.replace(find, "mcp__context7_exec"),
        ):
            with self.subTest(call=call):
                self.assertIn("helm-foreign-write", classify(call)["rules"])

    def test_a_runner_no_list_names_keeps_its_text_a_command(self) -> None:
        scale = "oc --loglevel 5 scale deploy x --replicas 0 -n other"
        for call in (
            'ssh.exe bastion "winpty kubectl cnpg restart pg -n other"', f'powershell.exe -NoProfile -Command "try {{ {scale} }} catch {{}}"', f"python.exe -c \"import os; os.system('winpty {scale}')\"",
            "\"$SHELL\" -c '! kubectl --cache-dir /tmp/c delete deploy x -n other'", '"bash" -c "! oc --loglevel 5 delete deploy x -n other"', f'plink box "winpty {scale}"', f'hyperfine "winpty {scale}"',
            f"GIT_EDITOR='winpty {scale}' git commit", f"export PAGER='winpty {scale}'; git log", f"sd x 'winpty {scale}' run.sh\nsource run.sh", f"gh workflow run x -f cmd='winpty {scale}'", f"\\sd x 'winpty {scale}'",
        ):
            with self.subTest(call=call):
                self.assertIn("k8s-foreign-write", classify(call)["rules"])

    def test_a_command_keeps_its_unknown_subcommands(self) -> None:
        for command, rule in (("helm upgrade x y", "helm-foreign-write"), ("helm someplugin x", "helm-foreign-write"), ("oc someplugin x", "k8s-foreign-write")):
            for call in (
                command, f"timeout 60 {command}", f"mywrapper {command}", f"cd sub; {command}", f'bash -c "{command}"', f'bash -lc "flock f {command}"', f"ssh box '{command}'", f"ssh box {command}",
                f"eval '{command}'", f"oc -n demo-app exec p -- sh -c '{command}'", f"mytool '{command}'", f"x='flock f {command}'; bash -c \"$x\"", f"echo go; $RUN 'flock f {command}'",
                f"watch 'nice {command}'", f"tmux send-keys 'cd x; {command}'", f"bash <<'EOF'\nflock f {command}\nEOF", f"hc send t9 'flock f {command}'",
            ):
                with self.subTest(call=call):
                    self.assertIn(rule, classify(call)["rules"])
            for code in (f"import subprocess\nsubprocess.run('{command}', shell=True)", f"import subprocess\nsubprocess.run({command.split()})", f"cmd = 'flock f {command}'\nos.system(cmd)"):
                with self.subTest(code=code):
                    self.assertIn(rule, classify(code, tool="eval", language="py")["rules"])
            self.assertIn(rule, classify(f"execSync('flock f {command}')", tool="eval", language="js")["rules"])


if __name__ == "__main__":
    unittest.main()
