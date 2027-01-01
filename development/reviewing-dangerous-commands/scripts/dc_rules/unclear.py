"""Which questions go to the judge model instead of the owner when the adapter has the key `judge_unclear`.

Those where the call does not show that it touches what is the owner's: a namespace the text does not name, a database or volume
with a test name, a strong word of a tool nobody modelled. What is plainly someone else's, the only copy of data, a Secret or
rewritten history stays with the owner, and so does everything not named here.

"The text does not name it" is a fact that has to be checked, so each form handed over is written out here and in kube.py
(`_unnamed`); a spelling that is not among them stays with the owner."""

from __future__ import annotations

import fnmatch
import re
from typing import Any

from .core import Finding
from .data import SQL_ASK


PLAIN = frozenset(("unknown-tool-strong-keyword",))
# handed over only when the finding carries `inside`: the namespace is not in the text, and this is what the same command
# is in a namespace of the project, so that leaving out `-n` never gets a call past a rule that stays with the owner
UNNAMED = frozenset(("k8s-foreign-write", "k8s-pod-access", "k8s-secret-foreign", "helm-foreign-write"))
# something in the call chooses the namespace or the cluster for the commands behind it, or quotes a word with `$'...'`,
# which reads like a variable
CHOOSES_NAMESPACE = re.compile(
    r"\b(?:oc|kubectl)\b[^\n;|&]*?\s(?:(?:new-)?project\s+[^\s;|&]|login\b|(?:set|use)-context\b)|\bkube(?:ns|ctx)\b|\bHELM_(?:NAMESPACE|KUBE\w+)\b|(?:^|[\s=])\$[\"']", re.I
)
_NAME = r"(?:\w+(?:-\w+)*|\\?\"\w+(?:-\w+)*\\?\")"
_DROP = rf"{SQL_ASK.pattern}\s+(?:IF\s+EXISTS\s+)?({_NAME}(?:\s*,\s*{_NAME})*)(?:\s+(?:CASCADE|RESTRICT))?\s*;?\s*"
# the statement is the whole word behind `-c`, or the whole argument of a call: nothing can add a name to it
SHELL_DROP = re.compile(rf"\s-[A-Za-z]*c\s+([\"']){_DROP}\1(?=[\s;|&)]|$)", re.I)
CODE_DROP = re.compile(rf"\(\s*([\"']){_DROP}\1\s*\)", re.I)


def dropped(tool: str, text: str) -> tuple[str, ...]:
    """The databases and schemas a call drops, when every DROP in it has one of the two forms; else nothing."""
    found = [m.group(2) for m in (CODE_DROP if tool == "eval" else SHELL_DROP).finditer(text)]
    if not found or len(found) != len(SQL_ASK.findall(text)):
        return ()
    return tuple(n.strip("\\\"") for group in found for n in re.split(r"\s*,\s*", group))


def test_names(f: Finding, ad: dict[str, Any], tool: str, text: str) -> tuple[str, ...]:
    """The names of what this finding deletes, when all of them are names of test objects by the adapter's list."""
    names = f.names if f.rule == "k8s-volume-delete" and "`" not in text else dropped(tool, text) if f.rule == "sql-drop-database" else ()
    patterns = [p.lower() for p in (ad["judge_unclear"] or {}).get("test_names", ())]
    return names if all(any(fnmatch.fnmatchcase(n.lower(), p) for p in patterns) for n in names) else ()


def reading(f: Finding, ad: dict[str, Any], tool: str, text: str) -> str:
    """The reason of a finding as the judge is told it."""
    names = test_names(f, ad, tool, text)
    return f"{f.why}; every name ({', '.join(names)}) is a test or drill object by this project's own list, made to be deleted" if names else f.why


def judge_may_decide(f: Finding, ad: dict[str, Any], tool: str, text: str) -> bool:
    """Whether the judge answers this `ask` finding of a call instead of the owner."""
    if f.review_error:
        return False
    if f.rule in ad["judge_instead_of_ask"]:
        return True
    if ad["judge_unclear"] is None:
        return False
    if f.rule in UNNAMED:
        if f.inside is None or CHOOSES_NAMESPACE.search(text) or any(text.count(re.split(r"[\\/]", n)[-1]) != 1 for n in f.names):
            return False  # `names`: the manifests, which must not be written by the same call
        return all(i.decision == "judge" or (i.decision == "ask" and judge_may_decide(i, ad, tool, text)) for i in f.inside)
    return f.rule in PLAIN or bool(test_names(f, ad, tool, text))
