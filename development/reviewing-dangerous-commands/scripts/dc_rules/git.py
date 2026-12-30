"""git rules, including the live proof that a branch is already merged into a protected branch."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from typing import Any

from .core import Finding, glob_any, verb_obj
from .shell import _cd_folder


GIT_VALUE_FLAGS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"}
GIT_REPO_FLAGS = ("--git-dir", "--work-tree")  # they move the repository somewhere the classifier cannot know; -C is followed
GIT_PROBE_SECONDS = 5  # one live git question
GIT_PROBE_BUDGET = 9  # all live questions of one command; the extension gives the classifier 15 s


def quiet_run(argv: list[str], cwd: str, timeout: float, env: dict[str, str]) -> tuple[int, str] | None:
    """Run argv in cwd without input or a pipe a stuck child could hold open: (exit code, stdout), or None when the
    program is missing, fails to start or takes longer than `timeout` seconds. Never raises."""
    try:
        with tempfile.TemporaryFile() as out:
            proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL, env=env)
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


def _git_run(cwd: str, args: list[str], timeout: float) -> tuple[int, str] | None:
    """quiet_run of `git args`, without a prompt."""
    return quiet_run(["git", *args], cwd, timeout, {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})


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

    def own_commits_problem(self, sha: str, target: str, emails: list[str]) -> str | None:
        """None when the tip and every commit the branch brought into `target` were authored by `email`; else why
        not (or that git cannot say). Let M be the oldest commit on the first-parent line of `target` that has the
        tip as an ancestor (`rev-list --first-parent --ancestry-path tip..target`). The branch's commits are the
        tip and everything reachable from it that M's first parent cannot reach (`tip --not M^1`): for a merge
        commit M, the commits that came in through its second parent. M itself is not checked, and neither is
        the history the branch forked from. When the tip is on the line itself (a fast-forward merge, or the
        tip is `target`) only the tip is checked. A squash merge is not on the target and never gets here."""
        path = self.run(["rev-list", "--first-parent", "--ancestry-path", f"{sha}..{target}"])
        if path is None or path[0] != 0:
            return "git cannot list its commits"
        line = path[1].split()
        revs = [sha] if not line else [sha, "--not", f"{line[-1]}^1"]
        log = self.run(["log", "--format=%ae", *revs]) if line else self.run(["log", "-1", "--format=%ae", sha])
        tip = self.run(["log", "-1", "--format=%ae", sha])
        if log is None or log[0] != 0 or tip is None or tip[0] != 0:
            return "git cannot list its commits"
        mine = {e.lower() for e in emails if e}
        for author in [tip[1].strip("\r\n"), *log[1].splitlines()]:
            author = author.strip()
            if not author or author.lower() not in mine:  # an empty author is never the owner
                return f"author {author or '(empty)'} is not you"
        return None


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


def _merged_into(probe: _GitProbe, sha: str, targets: list[str], emails: list[str] | None) -> str | None:
    """None when `sha` is on one of `targets` (and, when `emails` is a list, all of it is the owner's); else the reason."""
    for t in targets:
        if probe.is_ancestor(sha, t):
            if emails is None:
                return None
            return "git.owner_emails is empty" if not emails else probe.own_commits_problem(sha, t, emails)
    return "not merged"


def _unmerged_local(branches: list[str], protected: list[str], cwd: str | None, emails: list[str] | None = None, moved: set[str] | None = None) -> dict[str, str]:
    """The local branches whose tip is not provably on a protected branch (local or remote-tracking) or a
    remote's HEAD, checked with git in `cwd`, each with the reason; all of them when cwd is unknown or git cannot
    answer. Merged into the current HEAD does not count: HEAD may be a feature branch. With `emails` (the
    adapter's `git.owner_emails`) the branch's commits must also be the owner's. A branch an earlier command of
    the same line renamed, copied or moved (`moved`) is not what the live check saw."""
    if cwd is None:
        return {b: "not merged" for b in branches}
    probe = _GitProbe(cwd)
    refs = probe.refs()
    if refs is None:
        return {b: "not merged" for b in branches}
    tips = {name: sha for name, sha, _ in refs}
    out: dict[str, str] = {}
    for b in branches:
        ref = f"refs/heads/{b}"
        sha = tips.get(ref)
        if b in (moved or ()):
            out[b] = "renamed or moved earlier in this command"
            continue
        if sha is None or glob_any(protected, b):
            out[b] = "not merged"
            continue
        why = _merged_into(probe, sha, _merge_targets(refs, protected, None, ref), emails)
        if why:
            out[b] = why
    return out


def _unmerged_remote(remote: str, branches: list[str], protected: list[str], cwd: str | None, emails: list[str] | None = None) -> dict[str, str]:
    """The branches of a configured remote whose real tip (`git ls-remote`, network) is not provably on that
    remote's protected branches or its HEAD, as last fetched, each with the reason; all of them when cwd is
    unknown, `remote` is not a configured remote name (a URL, `ext::...`), a branch is gone from the remote, or git
    cannot answer. With `emails` (`git.owner_emails`) the branch's commits must also be the owner's."""
    nope = {b: "not merged" for b in branches}
    if cwd is None:
        return nope
    probe = _GitProbe(cwd)
    names = probe.run(["remote"])
    refs = probe.refs() if names is not None and names[0] == 0 and remote in names[1].split() else None
    if refs is None:
        return nope
    live = probe.run(["ls-remote", remote, *[f"refs/heads/{b}" for b in branches]])
    if live is None or live[0] != 0:
        return nope
    tips: dict[str, str] = {}
    for line in live[1].splitlines():
        sha, _, ref = line.partition("\t")
        tips[ref.strip()] = sha.strip()
    out: dict[str, str] = {}
    for b in branches:
        sha = tips.get(f"refs/heads/{b}", "")
        skip = f"refs/remotes/{remote}/{b}"
        if not SHA_RE.fullmatch(sha) or glob_any(protected, b):
            out[b] = "not merged"
            continue
        why = _merged_into(probe, sha, _merge_targets(refs, protected, remote, skip), emails)
        if why:
            out[b] = why
    return out


def _unmerged_note(unmerged: dict[str, str], all_branches: list[str], sep: str) -> str:
    """What follows the list of branches in a reason: which failed, and why when it is not just `not merged`."""
    if any(w != "not merged" for w in unmerged.values()):
        return sep + "; ".join(f"{b}: {w}" for b, w in unmerged.items())
    return "" if list(unmerged) == all_branches else f"{sep}{', '.join(unmerged)}"


def _protected_ref(ref: str, protected: list[str]) -> bool:
    """True for refs/heads/<protected> and refs/remotes/<remote>/<protected>."""
    if ref.startswith("refs/heads/"):
        return glob_any(protected, ref[len("refs/heads/"):])
    if ref.startswith("refs/remotes/"):
        return glob_any(protected, ref[len("refs/remotes/"):].partition("/")[2])
    return False


def git(args: list[str], ad: dict[str, Any], cwd: str | None = None, moved: set[str] | None = None) -> list[Finding]:
    """`cwd` is the folder the command runs in (the tracked folder; None is unknown): deleting a branch that git
    proves is already merged into a protected branch is allowed instead of judged, which needs the repository."""
    i = 0
    repo_moved = False
    while i < len(args) and args[i].startswith("-"):
        repo_moved = repo_moved or args[i] in GIT_REPO_FLAGS or args[i].startswith(("--git-dir=", "--work-tree="))
        if args[i] == "-C" and i + 1 < len(args):  # repeated -C compose, each relative to the one before
            target = args[i + 1]
            cwd = _cd_folder(target, cwd) if target else cwd
        i += 1 if "=" in args[i] or args[i] not in GIT_VALUE_FLAGS else 2
    if i >= len(args):
        return []
    sub, rest = args[i], args[i + 1 :]
    if repo_moved:
        cwd = None
    protected = ad["git"]["protected_branches"]
    emails = [e.lower() for e in ad["git"]["owner_emails"]] if ad["git"].get("own_branches_only") else None
    pos = [x for x in rest if not x.startswith("-")]
    if moved is not None:  # names whose branch this command renames, copies or moves: a later delete line must not trust the live check
        if sub == "branch" and not ({"-d", "-D", "--delete"} & set(rest)):
            if {"-m", "-M", "--move", "-c", "-C", "--copy"} & set(rest):
                moved.update(pos)
            elif {"-f", "--force"} & set(rest):
                moved.update(pos[:1])
        elif sub == "update-ref" and "-d" not in rest:
            moved.update(r[len("refs/heads/"):] for r in pos[:1] if r.startswith("refs/heads/"))
        elif sub in ("checkout", "switch") and {"-B", "-C"} & set(rest):
            moved.update(pos[:1])
    if sub == "update-ref" and "-d" not in rest and ("--stdin" in rest or any(_protected_ref(r, protected) for r in pos[:1])):
        return [Finding("judge", "git-update-ref", "git update-ref moves a protected branch or its remote-tracking ref (or reads refs from stdin); a merge proof would be forged", ",".join(pos[:1]))]
    if sub == "fetch":
        dsts = [r.lstrip("+").partition(":")[2] for r in pos[1:] if ":" in r]
        hit = [d for d in dsts if _protected_ref(d, protected)]
        if hit:
            return [Finding("judge", "git-fetch-protected", f"git fetch writes protected ref {', '.join(hit)}", ",".join(hit))]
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
        unmerged = _unmerged_remote(pos[0], deleted, protected, cwd, emails) if deleted else {}
        if unmerged:
            which = _unmerged_note(unmerged, deleted, ": ")
            out.append(Finding("judge", "git-delete-branch", f"git push deletes remote branch {', '.join(deleted)} (not provably merged{which}; fetch the remote first if the branch was just merged)", ",".join(unmerged)))
        return out
    if sub == "worktree" and pos[:1] == ["repair"]:
        return [Finding("ask", "git-worktree-repair", "git worktree repair can register any folder as a worktree of this repository, where a delete is then reviewed like one in the project", verb_obj("repair", ",".join(pos[1:])))]
    if sub in ("filter-branch", "filter-repo"):
        return [Finding("ask", "git-rewrite-history", f"git {sub} rewrites the whole history", "")]
    if sub == "reset" and "--hard" in rest:
        return [Finding("judge", "git-reset-hard", "git reset --hard discards uncommitted work", "")]
    if sub == "clean" and any(re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*|--force", x) for x in rest) and not ({"-n", "--dry-run"} & set(rest)):
        return [Finding("judge", "git-clean", "git clean deletes untracked files", "")]
    if sub == "branch" and ("-D" in rest or ({"-d", "--delete"} & set(rest) and {"-f", "--force"} & set(rest))):
        if not pos or {"-r", "--remotes"} & set(rest):  # nothing named, or remote-tracking refs: nothing to prove
            return [Finding("judge", "git-branch-delete", "git branch -D deletes unmerged local work", ",".join(pos))]
        unmerged = _unmerged_local(pos, protected, cwd, emails, moved)
        if not unmerged:
            return []
        note = _unmerged_note(unmerged, pos, " (not provably merged: ")
        note = f"{note})" if note else ""
        return [Finding("judge", "git-branch-delete", f"git branch -D deletes unmerged local work{note}", ",".join(unmerged))]
    if sub == "stash" and pos[:1] and pos[0] in ("drop", "clear"):
        return [Finding("judge", "git-stash-drop", f"git stash {pos[0]} discards stashed work", "")]
    if sub == "update-ref" and "-d" in rest:
        return [Finding("judge", "git-update-ref", "git update-ref -d deletes a ref", ",".join(pos))]
    return []
