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
# A text that runs a queue command other than `queue list`, or imports the queue module, writes or could write the
# owner's approval state: refused (rule `queue-file`), like a text naming the grants file. `queue list` only reads.
QUEUE_COMMAND_RE = re.compile(r"danger_classify\b[^\n;&|]*?\bqueue\b(?![ \t]+list\b)", re.I)
QUEUE_WORD_RE = re.compile(r"\bqueue\b", re.I)  # with the name `dc_rules` in the same text: the module is being used
DECISIONS = ("allow", "judge", "ask", "block")
RANK = {d: i for i, d in enumerate(DECISIONS)}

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
    __slots__ = ("decision", "rule", "why", "obj")

    def __init__(self, decision: str, rule: str, why: str, obj: str = "") -> None:
        self.decision, self.rule, self.why, self.obj = decision, rule, why, obj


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
