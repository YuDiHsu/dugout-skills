"""What the judge model may decide while the owner is away (adapter key `away`, started by the owner with `/away` in omp).

An `ask` is handed over when the call itself does not show that it touches what stays with the owner: a namespace the text does
not name, a database or volume with a test name, a strong word of a tool nobody modelled. What is plainly someone else's, the
only copy of data, a Secret or published history waits. Everything not named here waits too."""

from __future__ import annotations

import fnmatch
import re
from typing import Any

from .core import DELEGABLE, Finding


PLAIN = DELEGABLE | {"unknown-tool-strong-keyword"}
# handed over only when the finding carries `inside`: the namespace is not in the text, and this is what the same command
# is in a namespace of the project, so that leaving out `-n` never gets a call past a rule that waits
UNNAMED = frozenset(("k8s-foreign-write", "k8s-pod-access", "k8s-secret-foreign", "helm-foreign-write"))
TEST_NAMED = frozenset(("k8s-volume-delete", "sql-drop-database"))  # handed over when every name is a test name
NO_NAMESPACE = "the current namespace (no -n)"
BUILT_AT_RUN_TIME = re.compile(r"[${}%`*?<>]|VALUE|[-_.]$")  # part of the name is not in the text


def names_no_namespace(where: str) -> bool:
    """Whether a finding's place (`namespace x`, NO_NAMESPACE, `every namespace`) says that the text holds no namespace."""
    return where == NO_NAMESPACE or (where.startswith("namespace ") and BUILT_AT_RUN_TIME.search(where) is not None)


def is_test_name(name: str, patterns: list[str]) -> bool:
    return not BUILT_AT_RUN_TIME.search(name) and any(fnmatch.fnmatchcase(name.lower(), p.lower()) for p in patterns)


def reading(f: Finding, ad: dict[str, Any]) -> str:
    """The reason of a finding as the judge is told it: what was checked, where the owner's reason says what was not."""
    if f.rule in TEST_NAMED and f.names and all(is_test_name(n, ad["away"]["test_names"]) for n in f.names):
        return f"{f.why}; every name ({', '.join(f.names)}) is a test or drill object by this project's own list, made to be deleted"
    return f.why


def judge_may_decide(f: Finding, ad: dict[str, Any]) -> bool:
    """Whether this `ask` finding goes to the judge while the owner is away."""
    away = ad["away"]
    if away is None or f.review_error:
        return False
    if f.rule in PLAIN or f.rule in away["judge"]:
        return True
    if f.rule in UNNAMED:
        return f.inside is not None and all(i.decision == "judge" or (i.decision == "ask" and judge_may_decide(i, ad)) for i in f.inside)
    if f.rule in TEST_NAMED:
        return bool(f.names) and all(is_test_name(n, away["test_names"]) for n in f.names)
    return False
