#!/usr/bin/env python3
"""Ordinary developer commands get no answer from the Codex hook: no question, no refusal, on either platform and from a
subfolder too. A reviewer that asks about these teaches people to approve without reading.

Run:  python test_dc_codex_everyday.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import unittest

from dc_codexlib import SKILL, CodexCase

from dc_rules import codex as cx

EVERYDAY = (
    # git
    "git status", "git diff --stat", "git log --oneline -5", "git log --grep codex", "git add -A", "git commit -m \"fix: say what codex_hook.py post does\"", "git switch feat/codex",
    "git switch -c feat/x", "git push origin feature", "git fetch --all", "git pull --rebase", "git stash list", "git show HEAD~1",
    # node and python
    "npm ci", "npm test", "npm run build", "npm view @openai/codex version", "npm install -g @openai/codex", "npx tsc --noEmit", "node scripts/build.js", "node --version",
    "pytest -q", "pytest scripts/tests/test_dc_codex_hook.py -k post", f"pytest .agents/skills/{SKILL}/scripts/tests/test_dc_claude_hook.py -k pre", "python -m pytest -k \"codex_hook.py pre\"",
    "py -3 -m pytest -q", "python script.py --all", "python -c \"print(1)\"", "uv run pytest -q", "uv sync", "uvx ruff check .", "ruff check scripts/codex_hook.py",
    # containers and clusters: names of things that are also programs
    "docker ps", "docker pull python", "docker pull node", "docker images python", "docker logs mysql", "docker stop mysql", "docker build -t python .", "docker run -d --name db mysql",
    "docker inspect redis-cli", "docker exec web python manage.py check", "docker compose up -d", "docker compose logs php", "kubectl get node", "oc get node", "kubectl describe node",
    "kubectl top node", "kubectl get node -o wide", "kubectl get svc mysql -n demo-app", "kubectl -n mysql get pods", "oc get pods -A", "oc logs deploy/node -n demo-app",
    # the shell
    "ssh -T git@github.com", "which codex", "codex --version", "rg -n codex docs", "rg 'claude_hook.py pre' docs", "rg '^import' src", "grep -rn codex .", "mkdir codex", "ls -la",
    "find . -name '*.py'", "curl -s https://example.com", "make test", "cat src/a.py | head -5", "cat > notes.md <<'EOF'\nStart claude_hook.py post by hand, then codex_hook.py pre.\nEOF",
    # PowerShell
    "Get-ChildItem -Recurse src | Select-Object -First 5", "Get-Content README.md -TotalCount 20", "Get-Command codex", "Select-String -Path docs/*.md -Pattern codex",
    "New-Item -ItemType Directory tmp", "Copy-Item a.txt b.txt", "Set-Content out.txt 'x'", "Test-Path .codex/hooks.json", "@'\nprint(1)\n'@ | python -", "cmd /c dir",
)
INTERACTIVE = (
    ("docker exec -it c bash", "bash"), ("docker exec -i c sh", "sh"), ("docker compose exec web bash", "bash"), ("docker compose run web python", "python"), ("docker run -it python", "docker"),
    ("docker run -it --rm -v .:/src -w /src ubuntu bash", "bash"), ("docker run -it --entrypoint bash img", "bash"), ("docker attach c", "docker"), ("kubectl exec -it p -- sh", "sh"),
    ("kubectl -n demo-app exec -it p -c web -- bash", "bash"), ("kubectl run -it tmp --image=busybox", "kubectl"), ("kubectl attach -it p", "kubectl"), ("oc rsh pod", "oc"),
    ("oc -n demo-app rsh pod bash", "bash"), ("oc debug node/n1", "oc"), ("wsl -d Ubuntu bash", "bash"), ("ssh host", "ssh"), ("ssh host python", "python"),
    ("cat - | bash", "bash"), ("bash -c bash", "bash"), ("sh -c 'exec sh'", "sh"), ("bash /dev/stdin", "bash"), ("python /dev/stdin", "python"), ("python -", "python"),
)


class EverydayTests(CodexCase):
    def test_ordinary_commands_get_no_answer(self) -> None:
        sub = self.root / "src" / "pkg"
        sub.mkdir(parents=True)
        for platform in ("windows", "posix"):
            for cwd in (self.root, sub):
                for cmd in EVERYDAY:
                    out = self.pre(cmd, platform=platform, cwd=cwd)
                    self.assertEqual((out.output, out.code), (None, 0), (platform, cwd.name, cmd))

    def test_a_session_one_can_type_into_still_asks(self) -> None:
        for cmd, name in INTERACTIVE:
            self.assertEqual([f["obj"] for f in cx.stdin_findings(cmd)], [name], cmd)
        for cmd in ("docker exec c bash", "kubectl exec p -- sh", "docker run -d redis", "docker compose run web", "oc rsh pod ls", "oc debug node/n1 -- uptime", "bash -c 'ls'", "echo x | bash -c python"):
            self.assertEqual(cx.stdin_findings(cmd), [], cmd)  # no input reaches it, or it is given its command


if __name__ == "__main__":
    unittest.main()
