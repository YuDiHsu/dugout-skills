"""git rules, including the live proof that a branch is already merged into a protected branch."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from typing import Any

from .core import Finding, glob_any


GIT_VALUE_FLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
GIT_REPO_FLAGS = ("-C", "--git-dir", "--work-tree")  # they move the repository away from the folder the classifier tracks
GIT_PROBE_SECONDS = 5  # one live git question
GIT_PROBE_BUDGET = 9  # all live questions of one command; the extension gives the classifier 15 s


def _git_run(cwd: str, args: list[str], timeout: float) -> tuple[int, str] | None:
    """Run `git args` in cwd without a prompt or a pipe a stuck child could hold open: (exit code, stdout),
    or None when git is missing, fails to start or takes longer than `timeout` seconds. Never raises."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        with tempfile.TemporaryFile() as out:
            proc = subprocess.Popen(["git", *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL, env=env)
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                return None
            out.seek(0)
            return proc.returncode, out.read().decode("utf-8", "replace")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class _GitProbe:
    """Read-only questions to git about the repository in one folder. Every answer is None or False when git
    cannot say, so a caller that treats those as "not proven" never allows on a failure."""

    def __init__(self, cwd: str) -> None:
        self.cwd = cwd
        self.left = float(GIT_PROBE_BUDGET)
        self._refs: list[tuple[str, str, str]] | None = None

    def run(self, args: list[str]) -> tuple[int, str] | None:
        if self.left <= 0:
            return None
        start = time.monotonic()
        res = _git_run(self.cwd, args, min(GIT_PROBE_SECONDS, self.left))
        self.left -= time.monotonic() - start
        return res

    def refs(self) -> list[tuple[str, str, str]] | None:
        """(refname, object id, symref target or "") of every local and remote-tracking branch; None when unknown."""
        if self._refs is None:
            res = self.run(["for-each-ref", "--format=%(refname)%09%(objectname)%09%(symref)", "refs/heads", "refs/remotes"])
            if res is None or res[0] != 0:
                return None
            rows = [line.split("\t") for line in res[1].splitlines() if line.strip()]
            self._refs = [(r[0], r[1], r[2] if len(r) > 2 else "") for r in rows if len(r) >= 2]
        return self._refs

    def is_ancestor(self, sha: str, target: str) -> bool:
        res = self.run(["merge-base", "--is-ancestor", sha, target])
        return res is not None and res[0] == 0


SHA_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _merge_targets(refs: list[tuple[str, str, str]], protected: list[str], remote: str | None, skip: str) -> list[str]:
    """The refs a deleted branch must already be on: protected local branches (only when `remote` is None),
    protected remote-tracking branches and each remote's `HEAD` (only the named remote's when `remote` is set).
    `skip` is the branch being deleted, and anything that points at it, such as a `HEAD` that names it."""
    out: list[str] = []
    for name, _sha, symref in refs:
        if name == skip or symref == skip:
            continue
        if name.startswith("refs/heads/"):
            if remote is None and glob_any(protected, name[len("refs/heads/"):]):
                out.append(name)
        elif name.startswith("refs/remotes/"):
            rem, _, branch = name[len("refs/remotes/"):].partition("/")
            if (remote is None or rem == remote) and (branch == "HEAD" or glob_any(protected, branch)):
                out.append(name)
    return out


def _unmerged_local(branches: list[str], protected: list[str], cwd: str | None) -> list[str]:
    """The local branches whose tip is not provably on a protected branch (local or remote-tracking) or a
    remote's HEAD, checked with git in `cwd`; all of them when cwd is unknown or git cannot answer. Merged
    into the current HEAD does not count: HEAD may be a feature branch."""
    if cwd is None:
        return list(branches)
    probe = _GitProbe(cwd)
    refs = probe.refs()
    if refs is None:
        return list(branches)
    tips = {name: sha for name, sha, _ in refs}
    out: list[str] = []
    for b in branches:
        ref = f"refs/heads/{b}"
        sha = tips.get(ref)
        if sha is None or glob_any(protected, b) or not any(probe.is_ancestor(sha, t) for t in _merge_targets(refs, protected, None, ref)):
            out.append(b)
    return out


def _unmerged_remote(remote: str, branches: list[str], protected: list[str], cwd: str | None) -> list[str]:
    """The branches of a configured remote whose real tip (`git ls-remote`, network) is not provably on that
    remote's protected branches or its HEAD, as last fetched; all of them when cwd is unknown, `remote` is not a
    configured remote name (a URL, `ext::...`), a branch is gone from the remote, or git cannot answer."""
    if cwd is None:
        return list(branches)
    probe = _GitProbe(cwd)
    names = probe.run(["remote"])
    refs = probe.refs() if names is not None and names[0] == 0 and remote in names[1].split() else None
    if refs is None:
        return list(branches)
    live = probe.run(["ls-remote", remote, *[f"refs/heads/{b}" for b in branches]])
    if live is None or live[0] != 0:
        return list(branches)
    tips: dict[str, str] = {}
    for line in live[1].splitlines():
        sha, _, ref = line.partition("\t")
        tips[ref.strip()] = sha.strip()
    out: list[str] = []
    for b in branches:
        sha = tips.get(f"refs/heads/{b}", "")
        skip = f"refs/remotes/{remote}/{b}"
        if not SHA_RE.fullmatch(sha) or glob_any(protected, b) or not any(probe.is_ancestor(sha, t) for t in _merge_targets(refs, protected, remote, skip)):
            out.append(b)
    return out


def git(args: list[str], ad: dict[str, Any], cwd: str | None = None) -> list[Finding]:
    """`cwd` is the folder the command runs in (the tracked folder; None is unknown): deleting a branch that git
    proves is already merged into a protected branch is allowed instead of judged, which needs the repository."""
    i = 0
    repo_moved = False
    while i < len(args) and args[i].startswith("-"):
        repo_moved = repo_moved or args[i] in GIT_REPO_FLAGS or args[i].startswith(("--git-dir=", "--work-tree="))
        i += 1 if "=" in args[i] or args[i] not in GIT_VALUE_FLAGS else 2
    if i >= len(args):
        return []
    sub, rest = args[i], args[i + 1 :]
    if repo_moved:
        cwd = None
    protected = ad["git"]["protected_branches"]
    pos = [x for x in rest if not x.startswith("-")]
    if sub == "push":
        if "--mirror" in rest:
            return [Finding("ask", "git-mirror-push", "git push --mirror overwrites every remote ref", "")]
        force = any(x in ("-f", "--force") or x.startswith("--force-with-lease") for x in rest)
        delete = "--delete" in rest or "-d" in rest
        refspecs = pos[1:]

        def dst(r: str) -> str:
            r = r.lstrip("+")
            r = r.split(":", 1)[1] if ":" in r else r
            return r[len("refs/heads/"):] if r.startswith("refs/heads/") else r

        deleted = [dst(r) for r in refspecs if r.startswith(":")] + ([dst(r) for r in refspecs] if delete else [])
        forced = [dst(r) for r in refspecs if not r.startswith(":")] if force else [dst(r) for r in refspecs if r.startswith("+")]
        for branch in deleted:
            if glob_any(protected, branch):
                return [Finding("block", "git-delete-protected", f"git push deletes protected branch {branch}; ask the owner", branch)]
        for branch in forced:
            if glob_any(protected, branch):
                return [Finding("block", "git-force-protected", f"git force-push to protected branch {branch}; push a new branch and open a pull request instead", branch)]
        if force and not refspecs:
            return [Finding("ask", "git-force-push", "git force-push without a named branch rewrites whatever branch is checked out", "")]
        out = []
        if forced:
            out.append(Finding("judge", "git-force-push", f"git force-push rewrites remote history of {', '.join(forced)}", ",".join(forced)))
        unmerged = _unmerged_remote(pos[0], deleted, protected, cwd) if deleted else []
        if unmerged:
            which = "" if unmerged == deleted else f": {', '.join(unmerged)}"
            out.append(Finding("judge", "git-delete-branch", f"git push deletes remote branch {', '.join(deleted)} (not provably merged{which}; fetch the remote first if the branch was just merged)", ",".join(unmerged)))
        return out
    if sub in ("filter-branch", "filter-repo"):
        return [Finding("ask", "git-rewrite-history", f"git {sub} rewrites the whole history", "")]
    if sub == "reset" and "--hard" in rest:
        return [Finding("judge", "git-reset-hard", "git reset --hard discards uncommitted work", "")]
    if sub == "clean" and any(re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*|--force", x) for x in rest) and not ({"-n", "--dry-run"} & set(rest)):
        return [Finding("judge", "git-clean", "git clean deletes untracked files", "")]
    if sub == "branch" and ("-D" in rest or ({"-d", "--delete"} & set(rest) and {"-f", "--force"} & set(rest))):
        if not pos or {"-r", "--remotes"} & set(rest):  # nothing named, or remote-tracking refs: nothing to prove
            return [Finding("judge", "git-branch-delete", "git branch -D deletes unmerged local work", ",".join(pos))]
        unmerged = _unmerged_local(pos, protected, cwd)
        if not unmerged:
            return []
        note = "" if unmerged == pos else f" (not provably merged: {', '.join(unmerged)})"
        return [Finding("judge", "git-branch-delete", f"git branch -D deletes unmerged local work{note}", ",".join(unmerged))]
    if sub == "stash" and pos[:1] and pos[0] in ("drop", "clear"):
        return [Finding("judge", "git-stash-drop", f"git stash {pos[0]} discards stashed work", "")]
    if sub == "update-ref" and "-d" in rest:
        return [Finding("judge", "git-update-ref", "git update-ref -d deletes a ref", ",".join(pos))]
    return []
