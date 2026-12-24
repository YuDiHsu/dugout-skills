"""The owner's remembered Yes (grants): for one object (exact grants) or, chosen in the dialog, for one scope of one
session (rule, action, one named place), and the grants file that holds both."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .core import GRANTS_REL, Finding, _names_one_object, base
from .shell import split_segments, texts_of, tokenize


TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
GRANTS_NAME = "danger-review-grants"

# the built-in rules whose findings may be approved for a scope; a rule that is not listed never is
SCOPE_RULES = frozenset(("k8s-foreign-write", "helm-foreign-write", "storage-foreign", "storage-foreign-write", "kafka-foreign", "fs-outside"))
# a call that mentions any of these is never approved for a scope, whatever its findings say
SCOPE_VETO_RE = re.compile(
    r"secret|credential|passw|token|apikey|(?:api|access)[-_]key|keytab|kubeconfig|id_rsa|\.env\b|backup|snapshot|database|schema|volume|pvc"
    r"|(?<![a-z])pvs?(?![a-z])|\blogin\b",
    re.I,
)

# Which cluster, account or brokers a call goes to. A scope grant holds what the granting call showed of it (also
# nothing) and covers only calls that show the same.
FAMILIES = {"k8s-foreign-write": "kube", "helm-foreign-write": "kube", "storage-foreign": "storage", "storage-foreign-write": "storage", "kafka-foreign": "kafka"}
SELECT_FLAGS = {
    "kube": ("--context", "--kube-context", "--kubeconfig", "--server", "--cluster", "--user", "--token", "--kube-token", "--as", "--as-group", "--as-uid", "--kube-apiserver", "--kube-as-user", "--kube-as-group"),
    "storage": ("--profile", "--endpoint-url", "--endpoint", "--account", "--project", "--configuration"),
    "kafka": ("--bootstrap-server", "--bootstrap-servers", "--broker-list", "--zookeeper", "--command-config", "--producer.config", "--consumer.config"),
}
SELECT_ENV = {"kube": r"KUBECONFIG|HELM_\w+", "storage": r"(?:AWS|CLOUDSDK|BOTO)_\w+", "kafka": r"KAFKA_\w+"}
# commands that change the default target of later calls
SWITCHES = {
    "kube": re.compile(
        r"\b(?:kubectl|oc)\b[^;&|\n]*?\sconfig\s+(?:use-context|use-cluster|use|set|set-context|set-cluster|set-credentials|unset)\b"
        r"|\boc(?:\s+-{1,2}[\w-]+(?:=\S+|\s+(?!(?:login|logout|project)\b)[^\s;&|-]\S*)?)*\s+(?:login|logout|project)(?![\w-])"
        r"|\bkubectx\b|\bkubens\b|update-kubeconfig|get-credentials"
    ),
    "storage": re.compile(r"\baws\s+(?:configure|sso)(?![\w-])|\bgcloud\s+(?:config|auth)(?![\w-])|\bgsutil\s+config\b"),
    "kafka": re.compile(r"(?!)"),
}
# a call that reads settings or code the reviewer cannot see may select a target it does not show
UNSEEN_TARGET_RE = re.compile(r"(?:^|[;&|\n(])\s*(?:source|\.|eval)\s|environ|putenv|\benv\s*=")


def _words(text: str) -> str:
    return re.sub(r"[\"',\[\]()]", " ", re.sub(r"\\\r?\n", " ", text))


def _segments(text: str) -> list[list[str]]:
    """The words of every command of the text, those inside quoted command lines too."""
    return [tokenize(s) for seg in split_segments(text) for s in texts_of(seg)]


def target_of(family: str | None, text: str) -> str | None:
    """The selectors of this family (None: of every family) that the call shows, sorted; "" for none. None when one
    is built from something that may differ from call to call."""
    names = [family] if family else list(SELECT_FLAGS)
    flags = {f for n in names for f in SELECT_FLAGS[n]}
    env = re.compile("|".join(SELECT_ENV[n] for n in names))
    found: set[str] = set()
    for toks in _segments(text):
        kube_cli = "kube" in names and any(base(t) in ("kubectl", "oc") for t in toks)
        for i, t in enumerate(toks):
            name, eq, value = t.partition("=")
            if name in flags or (kube_cli and name == "-s"):
                value = value if eq else (toks[i + 1] if i + 1 < len(toks) else "")
                name = "--server" if name == "-s" else name
            elif eq and env.fullmatch(name):
                pass
            elif i and toks[0] == "unset" and env.fullmatch(t):
                name, value = "unset", t
            else:
                continue
            value = re.sub(r"\$(?:HOME\b|\{HOME\})", "~", value)
            if "$" in value or "`" in value:
                return None
            found.add(f"{name}={value}")
    return " ".join(sorted(found))


def _persists(family: str | None, text: str) -> bool:
    """The call sets or unsets a selecting variable for the calls after it (not only for one command)."""
    env = re.compile("|".join(SELECT_ENV[n] for n in ([family] if family else SELECT_ENV)))
    for toks in _segments(text):
        if not toks:
            continue
        alone = all("=" in t for t in toks)
        if (alone or toks[0] in ("export", "unset", "declare", "typeset")) and any(env.fullmatch(t.partition("=")[0]) for t in toks):
            return True
    return False


def _switches(family: str | None, text: str) -> bool:
    words = _words(text)
    return any(SWITCHES[n].search(words) for n in ([family] if family else SWITCHES))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def grantable(rule: str, obj: str) -> bool:
    """An `ask` finding can be granted when its object is one thing: not empty, no variable, glob or placeholder
    (`$`, `*`, `VALUE`), and not a scope or a kind (it starts with `namespace `, `the current namespace`,
    `every namespace` or `the project folder`, holds a `,`, or is one bare word such as `persistentvolume`), so a
    Yes for one apply in a namespace is not a Yes for every write there. `patch deployment/demo-db` (the built-in
    rules lead the object with the verb, see `verb_obj`), `coll_a_001` and the text an adapter rule matched stay
    grantable."""
    return bool(rule) and _names_one_object(obj)


def scope_item(f: Finding) -> dict[str, Any] | None:
    """The scope this finding may be approved for, or None. A built-in rule must be listed in SCOPE_RULES; a project
    rule or hook finding carries a scope only when it says `scope_grant` (declared)."""
    if not f.scope:
        return None
    action, place, declared = f.scope
    if not (declared or f.rule in SCOPE_RULES) or not _names_one_place(place):
        return None
    return {"rule": f.rule, "action": action, "place": place, "target": "", **({"declared": True} if declared else {})}


def _names_one_place(place: str) -> bool:
    return bool(place) and not any(x in place for x in ("$", "*", "?", "`", ",")) and not place.startswith(("the current namespace", "every namespace", "the project folder"))


def _targeted(item: dict[str, Any] | None, tool: str, text: str) -> dict[str, Any] | None:
    """The scope with the target this call selects, or None when the call switches it or does not show it. Scopes of
    cluster, storage and Kafka calls exist only for `bash`: code can set the environment of what it starts."""
    if item is None:
        return None
    family = FAMILIES.get(item["rule"])
    if family is None and not item.get("declared"):
        return item
    if family and (tool != "bash" or UNSEEN_TARGET_RE.search(text)):
        return None
    target = target_of(family, text)
    return None if target is None or _switches(family, text) else {**item, "target": target}


def call_scopes(findings: list[Finding], text: str, tool: str = "bash") -> tuple[list[dict[str, Any]], bool]:
    """(the scopes of the call's findings, whether every finding has one). A call that mentions Secrets, credentials,
    backups, databases, schemas or volumes has none."""
    reviewed = [f for f in findings if f.decision != "allow"]
    # a kubeconfig named to select the cluster is compared, not a mention of credentials
    if SCOPE_VETO_RE.search(re.sub(r"(?:--kubeconfig[= ]\s*|\b(?:export\s+)?KUBECONFIG=)\S+", " ", text)):
        return [], False
    items = [_targeted(scope_item(f), tool, text) for f in reviewed]
    found = {(i["rule"], i["action"], i["place"]): i for i in items if i}
    return list(found.values()), bool(reviewed) and all(items)


def scope_phrase(item: dict[str, Any]) -> str:
    """What the dialog and the log say a scope is, such as `apply in namespace other (--context=prod)`."""
    action, place = item["action"], item["place"]
    if place.startswith(("namespace ", "bucket ", "folder ")):
        phrase = f"{action} in {place}"
    else:
        phrase = f"{action} on {place}" if place.startswith("topic ") else f"{action}: {place}"
    return f"{phrase} ({item['target']})" if item.get("target") else phrase


def _folds(path: str) -> str:
    return path.lower() if os.name == "nt" else path


def covered(item: dict[str, Any], granted: set[tuple[str, str, str, str]]) -> bool:
    """The same rule, action and target, and the same place; a granted folder covers the folders inside it."""
    rule, action, place = item["rule"], item["action"], item["place"]
    if (rule, action, place, item.get("target", "")) in granted:
        return True
    if not place.startswith("folder "):
        return False
    return any(r == rule and a == action and p.startswith("folder ") and _folds(place).startswith(_folds(p).rstrip("/") + "/") for r, a, p, _t in granted)


def _read(root: Path) -> dict[str, list[dict[str, Any]]]:
    try:
        data = json.loads((root / GRANTS_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    out = {}
    for key in ("grants", "scopes"):
        entries = data.get(key) if isinstance(data, dict) else None
        out[key] = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    return out


def _write(root: Path, data: dict[str, list[dict[str, Any]]]) -> None:
    path = root / GRANTS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    now = _now()
    live = {key: [e for e in entries if _unexpired(e, now)] for key, entries in data.items() if key == "grants" or entries}
    tmp.write_text(json.dumps(live, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _unexpired(entry: dict[str, Any], now: datetime) -> bool:
    try:
        return datetime.strptime(entry["expires"], TIME_FORMAT).replace(tzinfo=timezone.utc) > now
    except (KeyError, TypeError, ValueError):
        return False


def _times(ttl: int) -> dict[str, str]:
    now = _now()
    return {"granted_at": now.strftime(TIME_FORMAT), "expires": (now + timedelta(minutes=ttl)).strftime(TIME_FORMAT)}


def live_grants(root: Path) -> set[tuple[str, str]]:
    """(rule, obj) of every unexpired grant in the project's grants file."""
    now = _now()
    return {(e["rule"], e["obj"]) for e in _read(root)["grants"] if isinstance(e.get("rule"), str) and isinstance(e.get("obj"), str) and _unexpired(e, now)}


def store_grants(root: Path, findings: list[Any], ttl: int, who: dict[str, Any]) -> list[str]:
    """Store the owner's Yes for every grantable `ask` finding for ttl minutes (0 = off, stores nothing) and drop
    expired grants. Returns the "rule obj" strings stored."""
    if ttl <= 0:
        return []
    data = _read(root)
    stored: list[str] = []
    for f in findings:
        rule, obj = (f.get("rule"), f.get("obj")) if isinstance(f, dict) and f.get("decision") == "ask" else (None, None)
        if not (isinstance(rule, str) and isinstance(obj, str) and grantable(rule, obj)):
            continue
        data["grants"] = [e for e in data["grants"] if (e.get("rule"), e.get("obj")) != (rule, obj)]
        data["grants"].append({"rule": rule, "obj": obj, **_times(ttl), **who})
        stored.append(f"{rule} {obj}")
    if stored or (root / GRANTS_REL).exists():
        _write(root, data)
    return stored


def _key(e: dict[str, Any]) -> tuple[str, str, str] | None:
    key = (e.get("rule"), e.get("action"), e.get("place"))
    return key if all(isinstance(x, str) and x for x in key) else None  # type: ignore[return-value]


def live_scopes(root: Path, session: str) -> set[tuple[str, str, str, str]]:
    """(rule, action, place, target) of every unexpired scope grant of this session."""
    now = _now()
    return {(*k, str(e.get("target") or "")) for e in _read(root)["scopes"] if e.get("session") == session and _unexpired(e, now) for k in [_key(e)] if k}


def end_scopes(root: Path, session: str, text: str) -> list[str]:
    """Drop this session's cluster, storage, Kafka and project scope grants that the call makes stale: it switches the
    default target, or it sets a selecting variable for later calls to something else than the grant was given for."""
    data = _read(root)
    gone = []
    for e in data["scopes"]:
        family = FAMILIES.get(str(e.get("rule")))
        if e.get("session") != session or not _key(e) or not (family or e.get("declared") is True):
            continue
        if _switches(family, text) or (_persists(family, text) and target_of(family, text) != str(e.get("target") or "")):
            gone.append(e)
    if gone:
        data["scopes"] = [e for e in data["scopes"] if e not in gone]
        _write(root, data)
    return [f"{e['rule']}: {scope_phrase(e)}" for e in gone]


def store_scopes(root: Path, items: list[Any], ttl: int, who: dict[str, Any]) -> list[str]:
    """Store the owner's "do not ask again for this scope" for ttl minutes, bound to who["session"]. Nothing without
    a session, or with ttl 0. Returns what was stored, as "rule: scope"."""
    session = who.get("session")
    if ttl <= 0 or not session:
        return []
    data = _read(root)
    stored: list[str] = []
    for item in items:
        key = _key(item) if isinstance(item, dict) else None
        if not key or not (key[0] in SCOPE_RULES or item.get("declared") is True) or not _names_one_place(key[2]):
            continue
        target = str(item.get("target") or "")
        data["scopes"] = [e for e in data["scopes"] if not (e.get("session") == session and _key(e) == key and str(e.get("target") or "") == target)]
        data["scopes"].append({"rule": key[0], "action": key[1], "place": key[2], "target": target, **({"declared": True} if item.get("declared") is True else {}), **_times(ttl), **who})
        stored.append(f"{key[0]}: {scope_phrase(item)}")
    if stored:
        _write(root, data)
    return stored


def revoke_scopes(root: Path, items: list[Any], session: str | None) -> list[str]:
    """Drop this session's scope grants that cover any of these scopes: the owner said No to a call inside them."""
    data = _read(root)
    wanted = [i for i in items if isinstance(i, dict) and _key(i)]
    # a No ends them for every target: the owner refused what they cover
    gone = [e for e in data["scopes"] if e.get("session") == session and _key(e) and any(covered({**i, "target": ""}, {(*_key(e), "")}) for i in wanted)]  # type: ignore[misc]
    if gone:
        data["scopes"] = [e for e in data["scopes"] if e not in gone]
        _write(root, data)
    return [f"{e['rule']}: {scope_phrase(e)}" for e in gone]
