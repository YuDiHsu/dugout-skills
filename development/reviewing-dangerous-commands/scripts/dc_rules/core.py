"""Names the other danger-reviewer modules share: skill constants, decisions, the approval marker lines, `Finding`.

Part of the classifier in danger_classify.py (read its docstring first); projects import the public names from there."""

from __future__ import annotations

import fnmatch
import re


SKILL = "reviewing-dangerous-commands"
ADAPTER_REL = f".agents/adapters/{SKILL}/adapter.md"
LOG_REL = ".omp/logs/danger-review.jsonl"
GRANTS_REL = ".omp/state/danger-review-grants.json"
QUEUE_REL = ".omp/state/danger-review-queue.json"  # the default of the adapter key queue.file
# The queue file is a report of what waits, never approval state (approvals live in the extension's memory), so a
# call may read it. Rule `queue-file` refuses only what may write it: a `danger_classify.py queue` command other
# than `queue list` (words taken after quotes, commas, brackets and line continuations are removed), and a command
# that names the file and is not a plain reader (see `_queue_write` in classify.py).
QUEUE_WRITE_COMMAND_RE = re.compile(r"danger_classify\.py(?:\s+--?[\w-]+(?:[= ]\s*(?!queue\b)[^\s-]\S*)?)*\s+queue\s+(?!list\b)\S", re.I)
QUEUE_READERS = frozenset((
    "cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "wc", "ls", "dir", "stat", "file", "jq", "type",
    "get-content", "gc", "test", "[", "diff", "cmp", "sha256sum", "md5sum", "echo", "printf",
))
QUEUE_GIT_READERS = frozenset(("add", "diff", "status", "log", "show", "commit", "grep", "ls-files", "check-ignore", "blame"))
DECISIONS = ("allow", "judge", "ask", "block")
RANK = {d: i for i, d in enumerate(DECISIONS)}

# The adapter key `judge_instead_of_ask` may name the built-in `ask` rules in DELEGABLE and any id that is not built in
# (the project's own rules and its hook's). OWNER_ONLY holds every other built-in id that can ask or block; a new one goes
# into one of the two sets (tests/test_dc_delegate.py reads the ids out of the code and fails for one that is in neither).
DELEGABLE = frozenset(("fs-outside", "kafka-unknown-topic", "qdrant-unknown-collection", "storage-unknown-bucket"))
OWNER_ONLY = frozenset((
    "adapter-error", "approval-forgery", "approval-marker", "classifier-error", "eval-load-unreadable", "grants-file", "project-hook-error", "queue-file",
    "claude-hook-bypass", "claude-hook-env", "claude-hook-files", "claude-hook-nested",
    "codex-hook-bypass", "codex-hook-env", "codex-hook-files", "codex-hook-nested", "codex-hook-stdin",
    "fs-git", "fs-project", "fs-protected", "fs-root", "hc-answers-dialog",
    "git-delete-protected", "git-force-protected", "git-force-push", "git-mirror-push", "git-rewrite-history", "git-worktree-repair",
    "helm-foreign-write", "k8s-cluster-write", "k8s-delete-all-namespaces", "k8s-foreign-write", "k8s-node-access", "k8s-pod-access",
    "k8s-protected", "k8s-secret-foreign", "k8s-secret-values", "k8s-secret-write", "k8s-volume-delete",
    "kafka-foreign", "kafka-protected", "qdrant-alias", "qdrant-foreign", "qdrant-protected",
    "sql-drop-database", "sql-protected-db", "storage-bucket-delete", "storage-foreign", "storage-foreign-write", "storage-protected",
    "unknown-tool-strong-keyword",
))

# The omp extension puts one comment line before a call (`#` for bash and Python, `//` for JavaScript):
#   danger-review: owner-approved   the owner said Yes (or an unexpired grant covers the call)
#   danger-review: reviewed         the classifier allowed a text the judge pattern still matches
#   danger-review: context: ...     the classifier's reading of a call it sends to the judge
# The judge rule skips a text that starts with the first two, so the judge cannot override the owner's Yes
# or second-guess what the classifier already allowed. Only the extension may add any of them: a call whose
# first line already starts with `danger-review:` is refused (MARKER_GUARD, in the prefilter too, so such a
# call is always classified).
APPROVED = "danger-review: owner-approved"
REVIEWED = "danger-review: reviewed"
CONTEXT = "danger-review: context: "
MARKER_GUARD = r"^\s*(?:#|//)\s*danger-review:"
MARKER_GUARD_RE = re.compile(MARKER_GUARD, re.I)


def base(t: str) -> str:
    b = re.split(r"[\\/]", t)[-1].lower()
    return b[:-4] if b.endswith(".exe") else b


def glob_any(patterns: list[str], value: str | None) -> bool:
    if value is None:
        return False
    v = value.lower()
    return any(fnmatch.fnmatchcase(v, p.lower()) for p in patterns)


class Finding:
    """One thing a rule saw. `use` (an adapter rule's supported command) is kept apart for the owner dialog; it is
    already part of `why`. `review_error` marks a finding that says the review itself failed, not what the call does.
    `names` and `inside` are for unclear.py: the volume claims that are deleted (or the manifests of a command that names no
    namespace), when all of them stand in the text, and for such a command its findings in a namespace of the project. `subject` says
    what such a command acts on: `obj` is the same for all of them, and a refusal of one is not a refusal of the others."""

    __slots__ = ("decision", "rule", "why", "obj", "use", "review_error", "names", "inside", "subject")

    def __init__(self, decision: str, rule: str, why: str, obj: str = "", use: str = "", review_error: bool = False) -> None:
        self.decision, self.rule, self.why, self.obj, self.use, self.review_error = decision, rule, why, obj, use, review_error
        self.names: tuple[str, ...] = ()
        self.inside: list[Finding] | None = None
        self.subject = ""


def verb_obj(verb: str, obj: str) -> str:
    """The object of a grantable `ask` finding, led by the verb (`patch deployment/x`, `delete data/raw`), so the
    owner's Yes for one verb is not a Yes for another on the same object. An object that names a scope or a
    kind, or is empty (not grantable, see `grantable`), is returned as it is and stays not grantable."""
    return f"{verb} {obj}" if _names_one_object(obj) else obj


GRANT_SCOPE_PREFIXES = ("namespace ", "the current namespace", "every namespace", "the project folder")


def _names_one_object(obj: str) -> bool:
    if not obj or any(x in obj for x in ("$", "*", "VALUE")):
        return False
    return not (obj.startswith(GRANT_SCOPE_PREFIXES) or "," in obj or re.fullmatch(r"[A-Za-z0-9]+", obj))
