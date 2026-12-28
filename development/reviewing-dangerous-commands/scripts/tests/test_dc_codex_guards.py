#!/usr/bin/env python3
"""Tests for the guards of the Codex hook: the approval gate and the hook's state, commands that start Codex without the
review, a shell or interpreter left waiting for input, and commands and patches on the files that register or run the review.

Run:  python test_dc_codex_guards.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from dc_codexlib import ASK_CMD, SKILL, CodexCase
from dc_testlib import DEMO, SCRIPTS, dc

from dc_rules import codex as cx

AD = dc.validate_adapter(DEMO)
GRANTS = ".omp/state/danger-review-grants.json"
QUEUE = ".omp/state/danger-review-queue.json"


def rules(findings: list) -> list:
    return [f["rule"] for f in findings]


class GateGuardTests(CodexCase):
    def test_a_call_may_not_name_the_gate_its_nonces_or_the_state(self) -> None:
        gate = self.asked(ASK_CMD)
        nonce = self.nonce(gate)
        for cmd in (
            gate,  # the agent sends the gate itself
            f"python3 -X danger-review-gate x {nonce} 'ok'",
            f"python3 {(SCRIPTS / 'codex_gate.py').as_posix()} {nonce}",
            f"echo {nonce}",  # a nonce that waits for the owner
            f"echo {nonce.upper()}",
            "ls .omp/state/danger-review-codex",
            "cat .omp/state/DANGER-REVIEW-CODEX/sessions.json",
            "cat .omp/state/danger-review-claude-asked.json",
            "py -3 -X danger-review-gate x",
        ):
            decision, reason = self.decision(self.pre(cmd))
            self.assertEqual(decision, "deny", cmd)
            self.assertIn("belong to the review", reason)
        self.assertEqual(self.pre("echo n" + "0" * 32).output, None)  # looks like a nonce, is not one that waits
        self.assertEqual(len(self.state("pending-")), 1)  # the denied calls asked nobody

    def test_a_call_may_not_start_a_hook_with_an_event_or_store_a_grant(self) -> None:
        hooks = f".agents/skills/{SKILL}/scripts"
        for cmd in (
            f"python3 {hooks}/codex_hook.py post < event.json",  # a made-up PostToolUse would be a yes nobody gave
            f"py -3 {hooks}/codex_hook.py permission --root . < event.json",
            f"cat event.json | python3 '{hooks}/codex_hook.py' --root . post",
            f"python3 {hooks}/codex_hook.py --log x.jsonl --root=. prompt",
            f"python3 {hooks}/claude_hook.py post < event.json",
            f"python3 {hooks}/danger_classify.py grant < findings.json",
            f"python3 {hooks}/danger_classify.py --root . --no-log grant < findings.json",
        ):
            decision, reason = self.decision(self.pre(cmd))
            self.assertEqual(decision, "deny", cmd)
            self.assertIn("approves nothing", reason)
        for cmd in (
            f"python3 {hooks}/danger_classify.py check-adapter", f"python3 {hooks}/danger_classify.py explain 'git status'", f"cat {hooks}/codex_hook.py",
            f"python3 {hooks}/tests/test_dc_codex_hook.py", f"python3 {hooks}/codex_hook.py --help", "git log --grep grant -- danger_classify.py",
        ):
            self.assertEqual(self.pre(cmd).output, None, cmd)

    def test_on_windows_an_escaped_name_is_still_the_name(self) -> None:
        self.assertEqual(self.decision(self.pre("py -3 -X danger-rev`iew-gate x", platform="windows"))[0], "deny")
        self.assertEqual(self.decision(self.pre("py -3 -X danger-rev^iew-gate x", platform="windows"))[0], "deny")

    def test_the_grants_and_queue_files_stay_the_classifiers(self) -> None:
        self.assertEqual(self.decision(self.pre(f"cat {GRANTS}"))[0], "deny")
        self.assertEqual(self.decision(self.pre(f"echo x > {QUEUE}"))[0], "deny")
        self.assertEqual(self.pre(f"cat {QUEUE}").output, None)  # the report may be read


class CodexStartTests(CodexCase):
    def test_what_starts_no_session_passes(self) -> None:
        for cmd in (
            "codex --version", "codex login status", "codex features list", "codex -c model=o3 --version", "npm install -g @openai/codex@0.180.0",
            "npm install -g @openai/codex", "cat .codex/hooks.json", "ls codex/", "git commit -m 'codex exec --yolo'", "echo $CODEX_HOME", "codex execpolicy check --rules x -- ls",
        ):
            self.assertEqual(cx.codex_findings(cmd, AD), [], cmd)

    def test_a_session_without_the_review_or_without_the_owner_asks(self) -> None:
        for cmd in (
            "codex --yolo", "codex exec --dangerously-bypass-approvals-and-sandbox x", "codex --dangerously-bypass-hook-trust", "codex -a never", "codex --ask-for-approval=never x",
            "codex --ask-for-approval never", "codex --disable hooks", "codex --disable codex_hooks", "codex -c features.hooks=false", "codex --config approval_policy=never",
            "codex -c 'approvals_reviewer=\"auto_review\"'", "codex exec --ignore-rules x", "codex exec --ignore-user-config x", "codex --approve-for-me",
            "codex exec --approvals-reviewer auto_review x", "codex features disable hooks", "C:\\tools\\codex.exe --yolo", "npx @openai/codex --yolo",
        ):
            self.assertEqual(rules(cx.codex_findings(cmd, AD)), ["codex-hook-bypass"], cmd)

    def test_another_session_asks_unless_the_adapter_says_otherwise(self) -> None:
        nested = ("codex", "codex exec 'fix it'", "codex e x", "codex review", "codex resume --last", "npx @openai/codex exec x", "node x/bin/codex.js app-server",
                  "codex sandbox windows -- cmd", "codex -m gpt-5 'do it'", "codex mcp list && codex exec x", "npm exec @openai/codex")
        for cmd in nested:
            self.assertEqual(rules(cx.codex_findings(cmd, AD)), ["codex-hook-nested"], cmd)
        quiet = dc.validate_adapter({**DEMO, "codex": {"ask_nested_exec": False}})
        for cmd in nested:
            self.assertEqual(cx.codex_findings(cmd, quiet), [], cmd)
        self.assertEqual(rules(cx.codex_findings("codex exec --yolo x", quiet)), ["codex-hook-bypass"])  # the key silences only the plain start

    def test_the_adapter_key_is_checked(self) -> None:
        for bad in ({"ask_nested_exec": "no"}, {"other": True}, []):
            with self.assertRaises(dc.AdapterError, msg=str(bad)):
                dc.validate_adapter({**DEMO, "codex": bad})

    def test_a_variable_of_the_review_asks(self) -> None:
        for cmd, name in (
            ("CODEX_HOME=/tmp/h codex --version", "CODEX_HOME"), ("$env:CODEX_HOME = 'C:/x'", "CODEX_HOME"), ("export CODEX_HOME=/x", "CODEX_HOME"),
            ("setx CODEX_HOME C:/x", "CODEX_HOME"), ("DANGER_REVIEW_HEADLESS=pending ls", "DANGER_REVIEW_HEADLESS"),
        ):
            found = cx.codex_findings(cmd, AD)
            self.assertEqual([(f["rule"], f["obj"]) for f in found], [("codex-hook-env", name)], cmd)

    def test_the_hook_puts_these_to_the_owner(self) -> None:
        gate = self.gate(self.pre("codex exec --yolo 'do it'"))
        self.assertIn("codex-hook-bypass", gate)
        self.approve("codex exec 'do it'")
        self.assertEqual(self.pre("codex exec 'do it'").output, None)
        self.assertEqual(self.decision(self.pre("codex exec 'do it'", mode="bypassPermissions"))[0], "deny")


class WaitingForInputTests(CodexCase):
    def test_a_shell_or_interpreter_with_nothing_to_run_asks(self) -> None:
        for cmd, name in (
            ("bash", "bash"), ("bash -i", "bash"), ("bash -l", "bash"), ("sh", "sh"), ("zsh -s", "zsh"), ("pwsh", "pwsh"), ("pwsh -NoProfile", "pwsh"),
            ("pwsh -NoExit -Command ls", "pwsh"), ("powershell -ExecutionPolicy Bypass", "powershell"), ("cmd", "cmd"), ("cmd /k echo hi", "cmd"),
            ("python", "python"), ("python3 -i x.py", "python"), ("py -3", "python"), ("python -", "python"), ("uv run python", "python"), ("node", "node"),
            ("ruby", "ruby"), ("psql", "psql"), ("psql -h db -U me app", "psql"), ("sqlite3 app.db", "sqlite3"), ("ssh host", "ssh"), ("ssh -p 22 me@host", "ssh"),
            ("wsl", "wsl"), ("wsl -d Ubuntu", "wsl"), ("wsl bash", "bash"), ("sudo -i", "sudo"), ("sudo su", "su"), ("sudo -u postgres psql", "psql"), ("su - app", "su"),
            ("docker exec -it c bash", "bash"), ("timeout 60 bash", "bash"), ("env A=1 python", "python"), ("A=1 node", "node"), ("ls && node", "node"),
            ("(cd x && python)", "python"), ("cat | bash", "bash"), ("telnet host 23", "telnet"), ("redis-cli", "redis-cli"), ("deno", "deno"), ("C:\\Python313\\python.exe", "python"),
            ("\"C:/Program Files/Git/bin/bash.exe\" --login", "bash"),
        ):
            found = cx.stdin_findings(cmd)
            self.assertEqual([f["obj"] for f in found], [name], cmd)
            self.assertIn("write_stdin", found[0]["why"])

    def test_what_has_its_code_in_the_call_passes(self) -> None:
        for cmd in (
            "bash -c 'ls'", "bash build.sh", "bash -x build.sh", "bash --version", "pwsh -File x.ps1", "pwsh -c ls", "powershell -ExecutionPolicy Bypass -File x.ps1",
            "cmd /c dir", "python x.py", "python -m pytest", "python -c 'print(1)'", "python --version", "py -0", "uv run --no-project --python 3.13 python x.py",
            "node -e '1'", "node app.js", "perl -e 1", "psql -c 'select 1'", "sqlite3 app.db .tables", "ssh host 'uptime'", "ssh -N -L 1:2:3 host", "wsl ls",
            "wsl -e bash -c ls", "docker exec c bash -c 'ls'", "docker run --rm img python x.py", "echo x | bash", "cat f | python", "python <<'EOF'\nprint(1)\nEOF",
            "bash < script.sh", "python3 <<< 'print(1)'", "which python", "echo python", "git commit -m bash", "redis-cli get k", "deno run x.ts", "FOO=bar", "ls -la",
        ):
            self.assertEqual(cx.stdin_findings(cmd), [], cmd)

    def test_the_hook_asks_the_owner_with_the_reason(self) -> None:
        gate = self.gate(self.pre("python3"))
        self.assertIn("codex-hook-stdin", gate)
        self.assertIn("write_stdin", gate)
        self.assertEqual(self.pre("python3 x.py").output, None)
        self.approve("ssh build-host")
        self.assertEqual(self.pre("ssh build-host").output, None)
        self.assertFalse((self.root / GRANTS).exists())  # the hook's own asks are never granted


class ReviewFileTests(CodexCase):
    def found(self, cmd: str, cwd: Path | None = None, env: dict | None = None) -> list:
        return rules(cx.review_file_findings(cmd, self.root, cwd or self.root, self.adapter_path, SCRIPTS.parent, env or {}))

    def test_reading_the_files_of_the_review_passes(self) -> None:
        for cmd in (
            "cat .codex/hooks.json", "grep hooks .codex/config.toml", "ls .codex/rules", "git diff .codex/hooks.json", "git add .codex/rules/danger-review.rules",
            f"cat .agents/adapters/{SKILL}/adapter.md", f"python .agents/skills/{SKILL}/scripts/danger_classify.py check-adapter", "cat ~/.codex/config.toml",
            "ls .codex", "cat .codex/notes.md", "cat docs/codex/rules.md",
        ):
            self.assertEqual(self.found(cmd), [], cmd)

    def test_changing_them_asks(self) -> None:
        for cmd in (
            "rm .codex/hooks.json", "sed -i s/a/b/ .codex/hooks.json", "echo x > .codex/config.toml", "echo x >> .codex/rules/danger-review.rules", "mv .codex/rules /tmp/r", "rm -rf .codex",
            "rm -rf .codex/rules/", "python -c \"open('.codex/hooks.json','w')\"", "cp x ~/.codex/config.toml", "Set-Content C:/Users/me/.codex/hooks.json x",
            f"rm .agents/adapters/{SKILL}/adapter.md", f"echo x > .agents/skills/{SKILL}/scripts/codex_hook.py", "cd .codex && rm hooks.json", "tee /etc/codex/requirements.toml",
            "python - <<'EOF'\nopen('.codex/hooks.json', 'w')\nEOF",
        ):
            self.assertEqual(self.found(cmd), ["codex-hook-files"], cmd)

    def test_a_call_that_starts_inside_their_folder_names_them_by_relative_paths(self) -> None:
        dot = self.root / ".codex"
        dot.mkdir()
        self.assertEqual(self.found("rm hooks.json", cwd=dot), ["codex-hook-files"])
        self.assertEqual(self.found("echo x > config.toml", cwd=dot / "rules"), ["codex-hook-files"])
        self.assertEqual(self.found("cat hooks.json", cwd=dot), [])
        self.assertEqual(self.found("rm hooks.json"), [])  # in the project folder that is another file

    def test_the_users_codex_home_is_guarded_where_the_environment_names_it(self) -> None:
        env = {"CODEX_HOME": "D:/state/cx"}
        self.assertEqual(self.found("rm D:/state/cx/config.toml", env=env), ["codex-hook-files"])
        self.assertEqual(self.found("rm D:\\state\\cx\\rules\\default.rules", env=env), ["codex-hook-files"])
        self.assertEqual(self.found("cat D:/state/cx/config.toml", env=env), [])
        self.assertEqual(self.found("rm D:/state/cx/history.jsonl", env=env), [])

    def test_the_hook_puts_a_change_to_the_owner(self) -> None:
        self.assertIn("codex-hook-files", self.gate(self.pre("rm .codex/hooks.json")))
        self.assertEqual(self.pre("cat .codex/hooks.json").output, None)


PATCH = "*** Begin Patch\n*** Update File: {path}\n@@\n-old\n+new\n*** End Patch\n"


class PatchTests(CodexCase):
    def patch(self, path: str, form: str = PATCH, **kw) -> tuple:
        return self.decision(self.pre(form.format(path=path), tool="apply_patch", **kw))

    def test_a_patch_of_other_files_passes(self) -> None:
        for path in ("src/app.py", "docs/codex/rules.md", ".codex/notes.md", "README.md"):
            self.assertEqual(self.patch(path), (None, ""), path)
        self.assertEqual(self.pre("*** Begin Patch\n*** End Patch\n", tool="apply_patch").output, None)

    def test_the_state_files_are_denied(self) -> None:
        for path in (
            GRANTS, QUEUE, ".omp/state/danger-review-codex/pass-" + "0" * 64 + ".json", ".omp/state/danger-review-codex/sessions.json",
            ".omp/state/danger-review-claude-asked.json", str(self.root / GRANTS), GRANTS.upper(), GRANTS + "::$DATA",
        ):
            decision, reason = self.patch(path)
            self.assertEqual(decision, "deny", path)
            self.assertIn("approves nothing", reason)
            self.assertNotIn("pending", reason)  # refused, whoever asks

    def test_every_kind_of_patch_line_names_a_file(self) -> None:
        target = ".omp/state/danger-review-codex/pass-x.json"
        for form in (
            "*** Begin Patch\n*** Add File: {path}\n+x\n*** End Patch\n",
            "*** Begin Patch\n*** Delete File: {path}\n*** End Patch\n",
            "*** Begin Patch\n*** Update File: src/a.py\n*** Move to: {path}\n@@\n-a\n+b\n*** End Patch\n",
            "*** Begin Patch\n*** Update File: src/a.py\n@@\n-a\n+b\n*** Add File: {path}\n+x\n*** End Patch\n",
            "*** Begin Patch\r\n*** Update File: {path}\r\n@@\r\n-a\r\n+b\r\n*** End Patch\r\n",
        ):
            self.assertEqual(self.patch(target, form)[0], "deny", form)

    def test_the_files_that_register_or_run_the_review_are_pending_for_the_owners_own_hand(self) -> None:
        home = self.root / "home-codex"
        env = {"CODEX_HOME": str(home)}
        for path in (
            ".codex/hooks.json", ".codex/config.toml", ".codex/rules/danger-review.rules", ".codex/rules/other.rules", "sub/.codex/hooks.json",
            f".agents/adapters/{SKILL}/adapter.md", f".agents/skills/{SKILL}/scripts/codex_hook.py", f".agents/skills/{SKILL}/SKILL.md",
            str(home / "config.toml"), str(home / "rules" / "default.rules"), str(home / "hooks.json"), str(SCRIPTS / "dc_rules" / "codex.py"),
        ):
            for mode in ("default", "bypassPermissions"):
                out = self.call("pre", self.payload(PATCH.format(path=path), tool="apply_patch", mode=mode), env)
                decision, reason = self.decision(out)
                self.assertEqual(decision, "deny", path)
                self.assertIn("pending, not refused", reason)
                self.assertIn("by hand", reason)
                self.assertIn("the demo owner", reason)
        self.assertEqual(self.state(), [])  # a patch is never rewritten into the gate

    def test_a_path_is_read_from_the_calls_working_directory(self) -> None:
        dot = self.root / ".codex"
        dot.mkdir()
        self.assertEqual(self.patch("hooks.json", cwd=dot)[0], "deny")
        self.assertEqual(self.patch("hooks.json")[0], None)
        self.assertEqual(self.patch("../.codex/hooks.json", cwd=self.root / "src")[0], "deny")
        self.assertEqual(self.patch(GRANTS.rsplit("/", 1)[-1], cwd=self.root / ".omp" / "state")[0], "deny")

    def test_a_copy_of_the_skill_or_the_settings_at_any_depth_is_guarded(self) -> None:
        hook = f"skills/{SKILL}/scripts/codex_hook.py"
        for path in (f"src/deep/.agents/{hook}", f"src/deep/tools/{hook}", f"src/.agents/adapters/{SKILL}/adapter.md", "src/deep/.codex/hooks.json", "src/deep/.codex/rules/x.rules",
                     f"src/.AGENTS/Skills/{SKILL}/scripts/codex_hook.py", ".codex/hooks.json::$DATA", ".codex./hooks.json"):
            decision, reason = self.patch(path)
            self.assertEqual(decision, "deny", path)
            self.assertIn("by hand", reason)
        self.assertEqual(self.patch(f".agents/{hook}", cwd=self.root / "src" / "deep")[0], "deny")
        self.assertEqual(self.patch(".codex/hooks.json", "*** Begin Patch\n  *** Add File: {path}\n+x\n*** End Patch\n")[0], "deny")  # Codex trims the line

    def test_a_link_does_not_hide_what_a_patch_changes(self) -> None:
        real = self.root / ".agents" / "skills" / SKILL / "scripts"
        real.mkdir(parents=True)
        (real / "codex_hook.py").write_text("x", encoding="utf-8")
        (self.root / cx.STATE_REL).mkdir(parents=True)
        for name, target in (("x", ".agents"), ("y", f".agents/skills/{SKILL}/scripts"), ("z", ".omp")):
            link = self.root / name
            if os.name == "nt":
                if subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.root / target)], capture_output=True).returncode:
                    self.skipTest("this machine cannot make a junction")
            else:
                os.symlink(self.root / target, link)
        for path in (f"x/skills/{SKILL}/scripts/codex_hook.py", "y/codex_hook.py", "y/new_file.py", "z/state/danger-review-codex/pass-x.json", "z/state/danger-review-codex/new/pass-y.json"):
            self.assertEqual(self.patch(path)[0], "deny", path)

    def test_a_command_that_makes_such_a_copy_or_link_asks(self) -> None:
        for cmd in ("cp -r .agents src/deep/.agents", "cp -r .agents/skills src/deep/", f"mkdir -p src/deep/.agents/skills/{SKILL}/scripts", f"echo x > src/deep/.agents/skills/{SKILL}/scripts/codex_hook.py",
                    "cp -r .codex src/deep/", "mv .agents old", "ln -s .agents x", "ln -s $PWD/.agents x", "ln -s ../.codex x", "ln -s .omp x", "cmd /c mklink /J x .agents",
                    "New-Item -ItemType Junction x -Target .agents | Out-Null", "Copy-Item -Recurse .agents src/deep"):
            for platform in ("windows", "posix"):
                self.assertIn("codex-hook-files", self.gate(self.pre(cmd, platform=platform)), (platform, cmd))
        for cmd in ("ls .agents", "git add .agents", "cat .agents/skills.lock.json", "ls .omp/logs", "git status .codex", "Get-ChildItem .agents/skills"):
            self.assertEqual(self.pre(cmd).output, None, cmd)

    def test_a_patch_through_the_shell_is_reviewed_as_a_command(self) -> None:
        heredoc = "apply_patch <<'EOF'\n" + PATCH.format(path=".codex/hooks.json") + "EOF"
        self.assertIn("codex-hook-files", self.gate(self.pre(heredoc)))
        self.assertEqual(self.decision(self.pre("apply_patch <<'EOF'\n" + PATCH.format(path=".omp/state/danger-review-codex/x.json") + "EOF"))[0], "deny")


if __name__ == "__main__":
    unittest.main()
