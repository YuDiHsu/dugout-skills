#!/usr/bin/env python3
"""Tests for calls that do nothing dangerous and the nearest ones that do: search patterns and replacement texts
(dc_rules/textargs.py), reads of oc, names of a Secret's keys, variables, and the folder a delete is read from.

Run:  python test_dc_textargs.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Iterable
from unittest import mock

from dc_claudelib import HookCase
from dc_testlib import DEMO, adapter_with, classify, dc, remove_tree
from dc_rules import fs as dc_fs, textargs, worktrees

BLOCK_ENV = {"id": "no-env", "pattern": r"(?:^|[\s\"'/])\.env\b", "decision": "block", "why": "the .env file holds secrets"}
AD = adapter_with(rules=[*DEMO["rules"], BLOCK_ENV])
T = "deploy.sh --env prod"  # the project rule no-prod-deploy reads it anywhere in a call


def dc_root() -> Path:
    return Path(tempfile.gettempdir()) / "danger-review-test-root"


class Case(unittest.TestCase):
    def verdicts(self, decision: str, calls: Iterable[str], rule: str | None = None) -> None:
        for call in calls:
            with self.subTest(call=call):
                res = classify(call, adapter=AD)
                self.assertEqual(res["decision"], decision, (res["rules"], res["reasons"]))
                if rule:
                    self.assertIn(rule, res["rules"])


class SearchPatternTests(Case):
    def test_what_a_search_looks_for_is_text(self) -> None:
        self.verdicts("allow", (
            f'grep -n "{T}" x.py', f"grep -rnE '{T}|other' src docs", f"egrep -i '{T}' x", f"grep -A 3 -n '{T}' x", f"grep -nA3 '{T}' x", f"grep --include '*.py' -rn '{T}' .",
            f"grep -e '{T}' -e 'x' f", f"grep --regexp='x' --max-count 3 --regexp '{T}' f", f'grep -n "a\\"\\|{T}\\"" x.py', f"rg -n '{T}' -g '*.md' docs | head -5 | cut -c1-80",
            f"rg -n --glob '!docs' '{T}' .", f'git grep -n -i "{T}\\|other" -- scripts/*.py', f"git -C sub --no-pager grep '{T}'", f"ast-grep run -p '{T}' -l py src", f"ast-grep --pattern '{T}' src",
            f"cd sub && sed -n 1,5p x; grep -n '{T}' x 2>/dev/null | sort -u | wc -l", f"ls | grep -c '{T}' 2>&1 | tail -1", "rg wipe-all docs", "grep -n '.env' .gitignore",
            f"grep -n '{T}' x; terraform plan", f"grep -n 'two\n{T}' x",
        ))
        self.verdicts("ask", (f"grep -n '{T}' x; terraform destroy", f"grep -n '{T}' x && oc -n other delete pod x"))
        self.assertEqual(textargs.without_text_arguments("grep -n 'a\nb' x\nls"), "grep -n '\n' x\nls")

    def test_what_may_run_or_open_the_pattern_is_read(self) -> None:
        self.verdicts("ask", (
            # the output of the search runs, or is written where it may run
            f"grep -h '{T}' x | sh", f"grep -h '{T}' x | head -1 | bash", f"grep -h '{T}' x | xargs -I{{}} sh -c '{{}}'", f"grep -h '{T}' x |& sh", f"$(grep -h '{T}' x)", f"eval \"$(grep -h '{T}' x)\"",
            f"`grep -h '{T}' x`", f"grep -h '{T}' x > run.sh; sh run.sh", f"grep -h '{T}' x | tee run.sh; sh run.sh", f"grep -h '{T}' x | sort -o run.sh; sh run.sh",
            f"grep -h '{T}' x | awk '{{system($0)}}'", f"grep -h '{T}' x | sed 's/x/y/e'", f"{{ grep -h '{T}' x; }} | sh", f"(grep -h '{T}' x) | sh", f"for f in a; do\ngrep -h '{T}' $f\ndone | sh",
            f"bash <(grep -h '{T}' x)", f"grep -h '{T}' x | uniq - run.sh",
            # the option names a program
            f"rg --pre '{T}' x", f"rg --pre='{T}' x y", f"rg --pre sh '{T}' x", f"git grep -O'{T}' x", f"git grep --open-files-in-pager='{T}' x", f"git -c core.pager='{T}' grep x",
            # it is not that program, or not a plain text
            f"./grep '{T}'", f"sudo sg '{T}'", f"mygrep '{T}'", f"grep() {{ sh -c \"$1\"; }}; grep '{T}'", f"alias grep='sh -c'; grep '{T}'", f"source x.sh; grep '{T}' f", f". ./x.sh; grep '{T}' f",
            f"PATH=/x:$PATH; grep '{T}' f", f"printf -v PATH /x; grep '{T}' f", f"PATH=/x grep '{T}' f", f"hash -p /x/run grep; grep '{T}' f", f'grep "$({T})" x', f'grep "`{T}`" x', f"grep 'x'$({T}) f",
            f"bash -c \"grep '{T}' x\"", f"# it's\n{T}; grep 'x' f", f"echo $'\\'; grep '\n{T}\n: '",
            # an option nobody knows may take the word before it
            f"grep --unknown 'x' '{T}'", f"rg --files '{T}'",
        ), "no-prod-deploy")

    def test_a_file_that_is_opened_is_no_pattern(self) -> None:
        self.verdicts("block", (
            "grep x .env", "grep 'x' '.env'", "grep -e x .env", "grep -f pats .env", "grep .env -e x", "grep -xF 'x' '.env'", "grep '.env' $OPTS", 'grep ".env" "$X"', "grep '.env' {-e,x}", "grep '.env' '-e' x",
            "grep '.env' \\-e x", "rg --type-list .env", "rg -f .env x", "git grep -e x -- .env", "ast-grep -p x .env", "cat .env | grep '.env'", "grep '.env' x; cat .env", "xargs grep '.env'",
        ), "no-env")

    def test_another_shell_may_end_the_text_elsewhere(self) -> None:
        ad = dc.validate_adapter(DEMO)
        call = f'grep "a\\"; {T}; \\"b" x'
        root = Path(tempfile.gettempdir()) / "danger-review-test-root"
        self.assertEqual(dc.classify("bash", call, ad, root)["decision"], "allow")
        self.assertEqual(dc.classify("bash", call, ad, root, other_shell=True)["decision"], "ask")


class PowerShellTests(HookCase):
    def test_the_hook_says_which_shell_it_is(self) -> None:
        call = f"grep -n '{T}' x.py"
        self.assertIsNone(self.pre(call).output)
        self.assertEqual(self.decision(self.pre(call, tool="PowerShell"))[0], "ask")


class ReplacementTests(Case):
    def test_a_replacement_is_read(self) -> None:
        self.verdicts("ask", (f"sd 'a' '{T}' x.md", f"perl -pi -e 's/a/{T}/' x.md", f"sd 'a' '{T}' .githooks/pre-commit"))  # a later call may run the file


class ReadTests(Case):
    def test_reads_of_oc(self) -> None:
        self.verdicts("allow", (
            "oc image info quay.io/x/y:1 --filter-by-os=linux/amd64", "oc adm node-logs --role=master --path=kube-apiserver/", "oc adm node-logs n1 --path=x", "oc adm inspect ns/x", "oc adm top nodes",
            "oc adm policy who-can get pods", "oc policy who-can get pods", "oc adm policy scc-review -f x.yaml", "command oc -n other get pods", 'oc() { command oc "$@"; }; oc -n other get pods',
            "oc --loglevel 5 get pods", "oc --loglevel 5 -n other get pods",
        ))
        self.verdicts("ask", (
            "oc image mirror a b", "oc image append --to x", "oc adm must-gather", "oc adm drain n1", "oc adm policy add-cluster-role-to-user x y", "oc policy add-role-to-user x y", "oc adm policy", "oc adm prune images",
            "command oc -n other delete pod x", 'oc() { command oc "$@"; }; oc -n other delete pod x', 'oc() { command oc -n other "$@"; }; oc delete pod x', 'oc() { command oc "$@"; oc delete ns x; }; oc get pods',
            'kubectl() { command oc delete "$@"; }; kubectl ns x',
        ))

    def test_an_unknown_flag_never_hides_the_verb(self) -> None:
        self.verdicts("ask", (
            "oc --new top adm drain n1", "oc adm --new top drain n1", "oc adm --new node-logs drain n1", "oc image --new info mirror a b", "oc adm policy --new who-can add-cluster-role-to-user x y",
            "oc --loglevel 5 -n other delete pod x", "oc --new get delete pod x", "oc --new get -n other delete pod x", "oc --one get --two get delete ns x",
        ))

    def test_the_names_in_a_secret(self) -> None:
        get = "oc -n demo-app get secret x"
        self.verdicts("allow", (
            f"{get} -o go-template='{{{{range $k, $v := .data}}}}{{{{$k}}}} {{{{end}}}}{{{{\"\\n\"}}}}'", f"{get} -o 'go-template={{{{range $k,$_ := .data}}}}{{{{$k}}}}{{{{end}}}}'",
            "oc -n demo-app get secrets -o go-template='{{range .items}}{{.metadata.name}}{{range $k, $v := .data}} {{$k}}{{end}}{{end}}'", f"{get} -o jsonpath='{{.metadata.creationTimestamp}}'",
            f"{get} -o jsonpath={{.type}} 2>/dev/null", f"{get} -ojsonpath='{{.type}}{{\"\\n\"}}'", f"{get} --show-managed-fields -o jsonpath='{{range .metadata.managedFields[*]}}{{.manager}} {{.time}}{{end}}'",
            f"{get} -o custom-columns=NAME:.metadata.name,TYPE:.type",
        ))
        self.verdicts("ask", (
            f"{get} -o go-template='{{{{range $k, $v := .data}}}}{{{{$v}}}}{{{{end}}}}'", f"{get} -o go-template='{{{{range $k, $v := .data}}}}{{{{.}}}}{{{{end}}}}'", f"{get} -o go-template='{{{{range $v := .data}}}}{{{{$v}}}}{{{{end}}}}'",
            f"{get} -o go-template='{{{{range $k, $v := .data}}}}{{{{$k}}}}{{{{$v | base64decode}}}}{{{{end}}}}'", f"{get} -o go-template='{{{{range $a, $b := .data}}}}{{{{range $b, $a := .data}}}}{{{{$a}}}}{{{{end}}}}{{{{end}}}}'",
            f"{get} -o go-template='{{{{range $k, $v := .data}}}}{{{{$k}}}}{{{{end}}}}{{{{.data}}}}'", f"{get} -o go-template='{{{{range $k, $v := .metadata.annotations}}}}{{{{$k}}}}{{{{end}}}}'", f"{get} -o go-template-file=x",
            f"{get} -o go-template=\"{{{{range $k, $v := .data}}}}{{{{$k}}}}{{{{end}}}}\"", f"{get} -o jsonpath='{{.metadata.annotations}}'", f"{get} -o jsonpath='{{.metadata}}'", f"{get} -o jsonpath='{{.metadata.name}}{{.data}}'",
            f"{get} -o jsonpath='{{.type}}' -o yaml", f"{get} -o jsonpath='{{.type}}' -oyaml", f"{get} -o jsonpath='{{.type}}' --template='{{{{.data}}}}'", f"{get} -o jsonpath='{{.type}}'\"{{.data}}\"", f"{get} -o jsonpath='{{.type}}'$X",
            f"{get} -o jsonpath=\"{{.type}}$X\"", f"{get} -o jsonpath='{{.type}}' -v=9", f"{get} -o jsonpath='{{.type}}' $X", f"{get} -o custom-columns=N:.metadata.name,D:.data", f"{get} -o custom-columns=A:.metadata.annotations", f"{get} -o yaml", f"{get} -Ao yaml", f"{get} -wojson", f"{get} -o jsonpath='{{.type}}' -Ao yaml",
        ), "k8s-secret-values")
        self.verdicts("ask", ("oc -n other get secret x -o jsonpath='{.type}'",), "k8s-secret-foreign")

    def test_an_output_named_twice_shows_the_secret(self) -> None:
        get = "oc get secret x -n demo-app -o jsonpath='{.metadata.name}' "
        self.verdicts("ask", (
            get + "'-o' yaml", get + "\"--output=yaml\"", get + "'--template={{.data}}'", get + "\\-o yaml", get + "-o yaml", "oc --unknown get secret x -n demo-app -o yaml", "oc --unknown get cm,secrets -n demo-app -o yaml",
        ), "k8s-secret-values")

    def test_a_variable_with_one_value(self) -> None:
        self.verdicts("allow", ('n="-n demo-app"; oc $n get cluster; for p in 1 2; do oc $n get pod pg-$p; done', 'export KUBECONFIG=~/.kube/x\nn="-n demo-app"\noc ${n} get pods -o jsonpath=\'{"\\n"}\''))
        self.verdicts("judge", ('n="-n demo-app"; oc $n delete pod x', "NS=demo-app; oc -n $NS delete pod x", "NS=demo-app && oc --namespace=${NS} delete pod x"), "k8s-owned-write")
        self.verdicts("ask", (
            'n="-n other"; oc $n delete pod x', "oc $n delete pod x", 'oc $n delete pod x; n="-n demo-app"', 'n="-n demo-app"; n="-n other"; oc $n delete pod x', 'n="-n demo-app"; read -r n < f; oc $n delete pod x',
            'n="-n demo-app"; for n in a b; do oc $n delete pod x; done', 'n="-n demo-app" oc $n delete pod x', 'false && n="-n demo-app"; oc $n delete pod x', 'if false; then n="-n demo-app"; fi; oc $n delete pod x',
            '(n="-n demo-app"); oc $n delete pod x', 'n="-n demo-app" & oc $n delete pod x', 'n="-n demo-app"; . ./x.sh; oc $n delete pod x', 'n="-n demo-app"; eval "$x"; oc $n delete pod x', 'n="-n demo-app"; unset n; oc $n delete pod x',
            'n="-n demo-app"; printf -vn "%s" "-n other"; oc $n delete pod x', 'n="-n demo-app"; declare -n r=n; r=x; oc $n delete pod x', 'n="-n $X"; oc $n delete pod x', "NS=demo-app; oc -n $NSX delete pod x", 'OC="oc -n other"; $OC delete pod x',
        ))

    def test_a_variable_that_is_not_read_here_keeps_its_name(self) -> None:
        """In single quotes, behind a backslash, in another shell or after a comment sign, $d is not the value."""
        delete = "d=--dry-run=client; oc delete ns other "
        self.verdicts("allow", (delete + "$d", delete + "\"$d\""))
        self.verdicts("ask", (
            delete + "'$d'", delete + "\\$d", delete + "\"\\$d\"", delete + "# $d", "d=--dry-run=client; bash -c 'oc delete ns other $d'", "d=--dry-run=client\nbash <<'EOF'\noc delete ns other $d\nEOF",
            "UID=--dry-run=client; oc delete ns other $UID", "echo \\\nd=--dry-run=client; oc delete ns other $d", "v=get; oc '$v' delete ns other",
        ))

    def test_a_function_that_does_more_than_call_the_program(self) -> None:
        self.verdicts("allow", ('oc() { command oc "$@"; }; oc get pods -n demo-app',))
        self.verdicts("ask", ('oc() { command oc "$@" | sh; }; oc get cm x -n demo-app', 'oc() { command oc "$@" -n other; }; oc delete pod x -n demo-app'))

    def test_do_is_not_the_tool(self) -> None:
        self.verdicts("allow", ("for d in a b; do devbox purge --all $d; done", "if x; then devbox purge --all; fi", "while ! devbox purge --all; do sleep 1; done"))
        self.verdicts("ask", (
            "for d in a b; do mytool purge $d; done", "for d in a; do terraform destroy; done", "if x; then rm -rf /srv/x; fi", "{ rm -rf /srv/x; }", "for d in a; do timeout 5 mytool wipe $d; done",
            "for d in a; do echo mytool purge | sh; done",
        ))
        self.verdicts("judge", ("for d in a; do rm -rf build/$d; done", "for d in a; do docker rm $d; done", "for d in a; do git worktree remove --force $d; done"))
        self.assertEqual(classify("for d in a; do mytool purge $d; done")["objects"], ["mytool"])

    def test_a_search_pattern_in_python(self) -> None:
        for code in (r'ctx("https://kafka.apache.org/", r"kafka-topics\.sh[^.]{0,120}--delete", 100)', r'ctx("x", r"kafka-topics.*--delete")', r"ctx('kafka', r'NewTopic\(name, 1, 1')"):
            self.assertEqual(classify(code, tool="eval")["decision"], "allow", code)
        for code in ('ctx("kafka-topics.sh --delete --topic x")', 'ctx("kafka-topics.sh $*--delete")', 'ctx("kafka-topics.sh", "--delete")', 'ctx("kafka", NewTopic("x", 1, 1))'):
            self.assertEqual(classify(code, tool="eval")["decision"], "ask", code)


class DeletedPathTests(Case):
    def test_every_command_of_a_nested_text_is_read(self) -> None:
        self.verdicts("allow", (
            "wsl -e sh -c 'rm -rf /tmp/a && mkdir /tmp/a && cd /mnt/c/x'", "wsl bash -c 'rm -rf /tmp/a /tmp/b; ls -d /tmp/* 2>/dev/null | wc -l'", "bash -c 'cd /tmp && rm -rf a'",
        ))
        body = "gh pr create --title x --body \"a %scd ~/x && rm -rf y%s was read as a delete\""
        self.verdicts("allow", (body % ("\\`", "\\`"),))
        for live in ("`", "\\\\`"):  # the backtick starts a command
            self.assertNotEqual(classify(body % (live, live))["decision"], "allow", live)
        self.verdicts("ask", (
            "wsl -e sh -c 'rm -rf /tmp/a && rm -rf /srv/x'", "wsl -e sh -c 'mkdir /tmp/a && rm -rf /srv/x'", "bash -c \"ls; rm -rf /srv/x\"", "bash -c 'cd /srv && rm -rf build'", "bash -c 'ls\nrm -rf /srv/x'",
            "timeout 60 wsl -e bash -lc \"ls\nrm -rf /srv/x\"", "ssh box 'ls && rm -rf /srv/x'", "bash -c '(cd /srv && rm -rf x)'", "bash -c 'if true; then rm -rf /srv/x; fi'", "bash -c 'cd /tmp; rm -rf ../srv/x'",
            "gh pr create --body 'rm -rf build && rm -rf /srv/x'",
        ), "fs-outside")

    def test_the_folder_after_a_cd(self) -> None:
        temp = tempfile.gettempdir().replace("\\", "/")
        for folder in ("/tmp", temp):
            self.verdicts("allow", (f"cd {folder}; rm -rf x", f"cd {folder} && rm -rf x && mkdir x", f"(cd {folder} && rm -rf x)", f"mkdir -p {folder}/a && cd {folder}/a && rm -rf x"))
            self.verdicts("judge", (f"(cd {folder} && ls); rm -rf x", f"cd {folder} | cat; rm -rf x", f"cd {folder} & rm -rf x", f"false && cd {folder}; rm -rf x", f"[ -d x ] || cd {folder}; rm -rf x",
                                    f"cd {folder} && ls || rm -rf x", f"cd {folder} || rm -rf x"))
            self.verdicts("allow", (f"cd {folder} || exit 1; rm -rf x", f"cd {folder}/a || cd {folder}; rm -rf x"))
            self.verdicts("ask", (f"cd /srv || cd {folder}; rm -rf x", f"false && cd {folder}; rm -rf data/raw", f"(cd {folder}); rm -rf data/raw"))
        self.verdicts("ask", ("cd /tmp; rm -rf ../etc", "cd /tmp; rm -rf /srv/x", "cd /tmpx; rm -rf y", "cd /tmp/..; rm -rf y", "false || cd /srv; rm -rf /srv/x"), "fs-outside")

    def test_a_cd_that_may_not_hold(self) -> None:
        for call in (
            "cd /tmp/a; rm -rf build", "cd /tmp/a\nrm -rf *", "cd /tmp/a && ls; rm -rf build", "if false; then\ncd /tmp\nfi\nrm -rf build", "f() {\ncd /tmp\n}\nrm -rf build",
            "cd /tmp; { cd /srv; }; rm -rf x", "cd /tmp; command cd /srv; rm -rf x", "cd /tmp; eval cd /srv; rm -rf x", "cd /tmp; . ./env.sh; rm -rf x", "cd /tmp \\\n| cat; rm -rf data/raw",
        ):
            with self.subTest(call=call):
                self.assertNotEqual(classify(call)["decision"], "allow")
        self.verdicts("allow", ("cd /tmp/a && rm -rf build", "cd /tmp/a || exit 1; rm -rf build"))

    def test_quoted_temp_variable_joined_to_a_path(self) -> None:
        self.verdicts("ask", ('rm -rf "$TEMP"/x/../../y', 'rm -rf "$TEMP"/.omp', 'TEMP=/srv; rm -rf "$TEMP"/x'), "fs-outside")
        self.verdicts("block", ('rm -rf "$TMPDIR"/..',), "fs-root")
        self.verdicts("judge", ('rm -rf "$TEMP"/select-tests-*', 'rm -rf "${TMPDIR}"/x'), "fs-variable")
        self.assertEqual(classify('rm -rf "$TEMP"/select-tests-*')["objects"], ["$TEMP/select-tests-*"])
        self.verdicts("block", ('rm -rf "$TEMP"/', 'rm -rf "$TEMP"/*', 'rm -rf "$X"/*'), "fs-root")
        self.verdicts("ask", ('rm -rf "$X"/etc', 'rm -rf "$TEMP" /etc', 'rm -rf "$TEMP"/x /etc'), "fs-outside")

    @unittest.skipUnless(os.name == "nt", "Git Bash drives")
    def test_the_git_bash_form_of_a_drive(self) -> None:
        temp = os.path.realpath(tempfile.gettempdir()).replace("\\", "/")
        patch = mock.patch.object(tempfile, "tempdir", temp)  # without a short name such as RUNNER~1
        patch.start()
        self.addCleanup(patch.stop)
        self.verdicts("allow", (f"rm -rf /{temp[0].lower()}{temp[2:]}/evalan",))
        self.verdicts("ask", (f"rm -rf /{temp[0].lower()}{temp[2:]}/../x", "rm -rf /c/Windows/x", "rm -rf /q/x", "del /f /s x"), "fs-outside")
        self.verdicts("block", ("rm -rf /c/", "rm -rf /c/*"), "fs-root")


class PlainReadingTests(Case):
    def test_a_continued_line_is_one_command(self) -> None:
        self.verdicts("block", ("git push \\\n  --force origin main", "git push \\\r\n  --force origin main"))
        self.verdicts("ask", ("rm \\\n  -rf /srv/x", "oc delete \\\n  pod x \\\n  -n other", "deploy.sh \\\n  --env prod"))
        self.verdicts("allow", ("oc get pods \\\n  -n demo-app",))
        self.assertRegex("deploy.sh \\\n  --env prod", dc.prefilter_pattern(AD))  # a harness sends it to the classifier

    def test_a_comment_changes_no_command(self) -> None:
        self.verdicts("ask", ("oc delete ns other # --dry-run=client", "oc get secret x -n demo-app -o yaml # -o name", "# a \\\nrm -rf /srv/x"))
        self.verdicts("allow", ("ls # rm -rf /srv/x", "echo 'a # b'; ls"))

    def test_a_clobbering_redirection_is_no_pipe(self) -> None:
        self.verdicts("ask", ("rm >| grep -rf /srv/x", "oc >| grep delete ns other", f"awk >| grep 'BEGIN{{system(\"{T}\")}}'"))


class SubstitutionTests(Case):
    def test_a_command_that_builds_a_word_is_read(self) -> None:
        for form in ("x=$(%s)", "echo $(%s)", "echo \"done: $(%s)\"", "ls ~%s~", "cat <(%s)", "x=$(ls; %s)", "echo $(echo $(%s))", "cd $(%s)", "x=$(%s 2>&1); echo \"$x\"", "bash -c 'x=$(%s)'", "git log $(%s)", "x=$(%s"):
            form = form.replace("~", "`")
            self.verdicts("ask", (form % "rm -rf /srv/x",), "fs-outside")
            self.verdicts("ask", (form % "oc delete ns other",), "k8s-cluster-write")
            self.verdicts("ask", (form % "terraform destroy",), "unknown-tool-strong-keyword")
            self.verdicts("allow", (form % "oc get pods -n other",))

    def test_what_bash_does_not_run_is_text(self) -> None:
        self.verdicts("allow", (
            "echo '$(rm -rf /srv/x)'", "echo \"\\$(rm -rf /srv/x)\"", "echo \"a \\`rm -rf /srv/x\\` b\"", "echo $((1 + 2))", "git commit -m 'fix $(rm -rf /srv/x)'", "echo $(date) 'rm -rf /srv/x'",
        ))

    def test_the_folder_and_the_variables_reach_it(self) -> None:
        self.verdicts("allow", ("cd /tmp; x=$(rm -rf a)", 'n="-n demo-app"; x=$(oc $n get pods)'))
        self.verdicts("ask", ("cd /srv; x=$(rm -rf a)",), "fs-outside")
        self.verdicts("judge", ("cd \"$X\"; x=$(rm -rf a)",), "fs-after-cd")


class FolderTests(Case):
    def test_a_cd_inside_a_substitution_counts_there(self) -> None:
        for form in ("cd /tmp; x=$(cd /srv && rm -rf build)", "echo $(cd /srv; rm -rf build)", "x=~cd /srv && rm -rf build~", "x=$(cd /srv; ls); y=$(cd /srv && rm -rf build)"):
            self.verdicts("ask", (form.replace("~", "`"),), "fs-outside")
        self.verdicts("judge", ("x=$(cd /srv; ls); rm -rf build",), "fs-project-delete")

    def test_the_strictest_folder_it_may_run_in_counts(self) -> None:
        self.verdicts("ask", ("ls x || cd /etc; rm -rf build", "ls x || cd /etc && rm -rf build", "cd /tmp/a || return; rm -rf build", "cd -- /tmp/a; rm -rf build", "cd -P /tmp/a; rm -rf build"), "fs-outside")
        for call in ("cd /tmp && true & rm -rf build", "cd missing && cd /tmp; rm -rf build", "cd /tmp/a; truncate -s 0 data.db", "cd /tmp/a || exit | tee log; rm -rf build"):
            with self.subTest(call=call):
                self.assertNotEqual(classify(call)["decision"], "allow")
        self.assertNotEqual(dc.classify("bash", "cd /tmp; rm -rf build", AD, dc_root(), None, None, other_shell=True)["decision"], "allow")

    def test_a_subshell_that_looks_like_arithmetic(self) -> None:
        self.verdicts("ask", ("echo $((rm -rf /srv/x); true)", "x=$((1 + $(rm -rf /srv/x)))"), "fs-outside")
        self.verdicts("allow", ("echo $(( (1 + 2) * 3 ))",))

    def test_an_unknown_flag_may_take_the_dry_run(self) -> None:
        self.verdicts("ask", ("oc --unknown --dry-run=client delete ns other",), "k8s-cluster-write")
        self.verdicts("allow", ("oc delete ns other --force --dry-run=client"))



class JudgePatternTests(Case):
    def test_what_the_judge_decides_matches_its_rule(self) -> None:
        rule = re.compile(dc.judge_pattern(AD), re.I)
        for call in (
            "git push \\\n  --force origin feature", "rm \\\n  -rf build", "rm \\\r\n  -rf build", "oc delete pod x -n demo-app # --dry-run=client", "mytool \\\n  remove x",
            "truncate -s 0 a.log", "truncate.exe -s 0 a.log", "echo `docker system prune`", "x=$(rm build -r)",
        ):
            with self.subTest(call=call):
                self.assertEqual(classify(call)["decision"], "judge")
                self.assertRegex(call, rule)
        self.assertNotRegex("oc delete ns x --dry-run=client", rule)


class ProgramNameTests(Case):
    def test_a_program_that_wipes_by_its_name(self) -> None:
        self.verdicts("ask", ("shred -u secrets.txt", "sudo shred x", "if true; then shred -u x; fi", "purge", "for f in a b; do wipe $f; done", "/usr/bin/shred x", "bash -c 'nuke --all'"), "unknown-tool-strong-keyword")
        self.verdicts("allow", ("man shred", "which shred", "ls shred", "cat purge.md"))
        self.assertEqual(classify("purge --all", adapter=adapter_with(unknown_tools={"allow": ["purge"], "deny": []}))["decision"], "allow")

    def test_truncate_follows_the_path_rules(self) -> None:
        self.verdicts("ask", ("truncate -s 0 /srv/x.log", "truncate --size=0 data/raw/a.csv", "truncate -s0 ~/x", "truncate -s 0 a.log /srv/x", "truncate -s +1M -s 0 /srv/x"))
        self.verdicts("judge", ("truncate -s 0 a.log", "for f in a b; do truncate -s 0 a.log; done"), "fs-project-delete")
        self.verdicts("allow", ("truncate -s 0 /tmp/x", "truncate -s +1M /srv/x", "truncate --size '>1M' /srv/x"))


class NothingThereTests(unittest.TestCase):
    """A delete outside the project of folders that hold no file, the shells a removed worktree leaves behind."""

    def setUp(self) -> None:
        self.base = Path(os.path.realpath(tempfile.mkdtemp(prefix="dr-empty-")))
        self.addCleanup(remove_tree, self.base)
        self.root = self.base / "proj"
        for folder in ("proj/build", "empty/a/b", "empty2", "full", "hidden/a", "deep"):
            (self.base / folder).mkdir(parents=True)
        (self.base / "full" / "x.txt").write_text("x", encoding="utf-8")
        (self.base / "hidden" / "a" / ".keep").write_text("", encoding="utf-8")
        # the folders lie in the temp folder, where every delete passes: the tests look past that rule
        for name, value in (("nothing_there", worktrees.nothing_there), ("_in_temp", lambda norm, full: False)):
            patched = mock.patch.object(dc_fs, name, value)
            patched.start()
            self.addCleanup(patched.stop)

    def rules(self, call: str, **sections: object) -> list[str]:
        res = classify(call.replace("@", self.base.as_posix()), adapter=adapter_with(**sections), root=self.root)
        self.assertEqual(res["decision"] == "allow", not res["rules"])
        return res["rules"]

    def test_it_passes_when_nothing_is_there(self) -> None:
        for call in (
            "rm -rf ../empty", "rm -rf @/empty", "rm -rf ../empty ../empty2 ../never-made", "rm -r '../empty' 2>/dev/null; ls -d ../empty",
            "cd @/proj; ls -A ../empty | head -3; git worktree prune -v; rm -rf ../empty ../empty2; ls -d ../empty{,2} 2>&1 | head -2",
            "git worktree remove --force ../empty && rm -rf ../empty && echo done", "cd @/full && rm -rf ../empty", "git status --short; rm -rf ../empty | cat",
        ):
            with self.subTest(call=call):
                self.assertEqual(self.rules(call), [])

    def test_anything_that_is_there_asks(self) -> None:
        for call in ("rm -rf ../full", "rm -rf ../empty ../full", "rm -rf ../hidden", "rm -rf ../full/x.txt", "rm -rf ../empty; rm -rf ../full", "rm -rf ../deep/../full"):
            with self.subTest(call=call):
                self.assertIn("fs-outside", self.rules(call))
        for k in range(worktrees.EMPTY_FOLDERS + 1):
            (self.base / "deep" / str(k)).mkdir()
        self.assertEqual(self.rules("rm -rf ../deep"), ["fs-outside"])
        with mock.patch.object(worktrees.os, "scandir", side_effect=PermissionError):
            self.assertEqual(self.rules("rm -rf ../empty"), ["fs-outside"])

    def test_a_link_asks(self) -> None:
        for at, to in (("linked", "full"), ("empty/a/link", "full"), ("empty2/link", "empty"), ("dangling", "never-made")):
            link, target = self.base / at, self.base / to
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
            else:
                link.symlink_to(target, target_is_directory=True)
        for call in ("rm -rf ../linked", "rm -rf ../linked/sub", "rm -rf ../empty", "rm -rf ../empty2", "rm -rf ../dangling", "cd ../linked; rm -rf ../never-made"):
            with self.subTest(call=call):
                self.assertEqual(self.rules(call), ["fs-outside"])

    def test_a_call_that_may_fill_the_folder_first_asks(self) -> None:
        for call in (
            "mv ~/src ../empty/; rm -rf ../empty", "cp -r ~/src ../empty && rm -rf ../empty", "mkdir ../empty/x; rm -rf ../empty", "tar xf x.tar -C ../empty; rm -rf ../empty", "./x.sh; rm -rf ../empty",
            "uv run x.py; rm -rf ../empty", "bash -c 'mv a ../empty'; rm -rf ../empty", "echo x > ../empty/x; rm -rf ../empty", "ls > ../empty/x; rm -rf ../empty", "ls | tee ../empty/x; rm -rf ../empty",
            "git clone x ../empty; rm -rf ../empty", "git worktree add ../empty; rm -rf ../empty", "git diff --output=../empty/x; rm -rf ../empty", "git log '--output=../empty/x'; rm -rf ../empty",
            "git -c alias.status=x status; rm -rf ../empty", "sort x -o ../empty/x; rm -rf ../empty", "sed -n 'w ../empty/x' y; rm -rf ../empty", "awk '{print > \"../empty/x\"}' y; rm -rf ../empty",
            "find . -exec mv {} ../empty +; rm -rf ../empty", "for d in a b; do rm -rf ../empty; mv ~/src ../empty; done", "while true; do rm -rf ../empty; done", "mv ~/src ../empty/ & rm -rf ../empty",
            "ls & rm -rf ../empty", "rm -rf ../empty &", "sleep 60; rm -rf ../empty", "rm -rf ../empty $(mv ~/src ../empty)", "rm -rf ../empty; mv ~/src ../empty; rm -rf ../empty", "export X=1; rm -rf ../empty",
            "rm -rf ../empty <<EOF\n$(mv ~/src ../empty)\nEOF",
        ):
            with self.subTest(call=call):
                self.assertIn("fs-outside", self.rules(call))

    def test_a_path_that_is_not_literal_or_runs_elsewhere_asks(self) -> None:
        for call in (
            "rm -rf ../empt*", "rm -rf ../empty{,2}", "rm -rf ~/never-made-dr", "rm -rf ../never\"-made\"", "rm -rf ../never\\ made", "rm -rf local://never-made", "cd ../never-made; rm -rf ../empty",
            "bash -c 'rm -rf ../empty'", "ssh box 'rm -rf @/never-made'", "wsl -e sh -c 'rm -rf @/never-made'", "sudo rm -rf ../empty", "find ../empty -delete",
        ):
            with self.subTest(call=call):
                self.assertNotEqual(self.rules(call), [])
        ad, call = dc.validate_adapter(DEMO), f"rm -rf {self.base.as_posix()}/empty"
        self.assertEqual(dc.classify("bash", call, ad, self.root)["decision"], "allow")
        self.assertEqual(dc.classify("bash", call, ad, self.root, other_shell=True)["decision"], "ask")
        self.assertEqual(dc.classify("eval", f"shutil.rmtree('{self.base.as_posix()}/empty')", ad, self.root)["decision"], "ask")

    def test_the_other_rules_for_a_path_stay(self) -> None:
        self.assertEqual(self.rules("rm -rf data/raw"), ["fs-protected"])
        self.assertEqual(self.rules("rm -rf build"), ["fs-project-delete"])
        self.assertEqual(self.rules("rm -rf ../empty build"), ["fs-project-delete"])
        self.assertEqual(self.rules("rm -rf ../empty .git"), ["fs-git"])
        self.assertEqual(self.rules("rm -rf @"), ["fs-project"])


if __name__ == "__main__":
    unittest.main()
