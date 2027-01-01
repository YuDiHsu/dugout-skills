"""kubectl, oc and helm rules."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Callable

from .core import Finding, glob_any, verb_obj
from .shell import plain_quoted, shell_words
from .unclear import UNNAMED
from .unknown import UNKNOWN_KEYWORDS


KIND_ALIAS = {
    "po": "pod", "pvc": "persistentvolumeclaim", "deploy": "deployment", "svc": "service",
    "cm": "configmap", "pv": "persistentvolume", "sc": "storageclass", "crd": "customresourcedefinition",
    "ns": "namespace", "no": "node", "sa": "serviceaccount", "netpol": "networkpolicy", "sts": "statefulset",
    "ds": "daemonset", "rs": "replicaset", "ing": "ingress", "hpa": "horizontalpodautoscaler", "cj": "cronjob",
    "csv": "clusterserviceversion", "pdb": "poddisruptionbudget", "scc": "securitycontextconstraints",
    "dc": "deploymentconfig", "bc": "buildconfig", "is": "imagestream",
}
CLUSTER_KINDS = {
    "node", "namespace", "project", "persistentvolume", "storageclass", "customresourcedefinition",
    "priorityclass", "mutatingwebhookconfiguration", "validatingwebhookconfiguration", "apiservice",
    "csidriver", "csinode", "ingressclass", "runtimeclass", "securitycontextconstraints",
    "certificatesigningrequest", "volumesnapshotclass", "imagecontentsourcepolicy", "imagedigestmirrorset",
    "imagetagmirrorset",
}

# Verbs that only read; allowed in any namespace, with -A and on cluster-scoped kinds. Secrets are the
# exception (see kube()).
# namespaced kinds whose canonical name starts with "cluster" (database and messaging operators ship a
# kind named Cluster); list such a kind under kubernetes.cluster_scoped_kinds to treat it as cluster-wide
NAMESPACED_CLUSTER_NAMES = {"cluster"}
KUBE_READ = {
    "get", "list", "describe", "api-resources", "api-versions", "explain", "version", "whoami", "logs", "top",
    "events", "wait", "status", "diff", "process", "cluster-info", "kustomize", "convert", "completion", "help",
    "options", "plugin", "login", "logout", "project", "projects", "config",
}
KUBE_READ_SUB = {
    "auth": {"can-i", "whoami"}, "rollout": {"status", "history"}, "image": {"info"},
    # inspect writes to a local folder only, with the values of Secrets left out; must-gather starts a pod
    "adm": {"top", "node-logs", "inspect"},
}
# the subcommands of `oc adm policy` and `oc policy` that only answer a question
POLICY_READ = {"who-can", "scc-review", "scc-subject-review"}
KUBE_SUBCOMMAND = {"rollout", "set", "auth", "adm", "image"}
KUBE_POD_ACCESS = {"exec", "rsh", "rsync", "cp", "attach", "port-forward", "debug", "proxy"}
KUBE_CLUSTER_VERBS = {"drain", "cordon", "uncordon", "taint", "new-project", "certificate", "adm", "auth"}
# What unclear.py hands to the judge has to be read whole: with any other flag, kind or spelling the owner is asked. No flag here
# names a cluster, a user or a path of the API.
PLAIN_FLAG = re.compile(
    r"-(?:[floctipwRLnq]|it|o(?:wide|name|yaml|json))"
    r"|--(?:namespace|selector|output|container|stdin|tty|patch|type|wait|watch|force|now|ignore-not-found|grace-period|timeout|replicas|image|overwrite"
    r"|for|tail|since|previous|all|cascade|no-headers|server-side|show-labels|sort-by|recursive|values|set|set-string|set-file|set-json|version|install|atomic|reuse-values|reset-values"
    r"|repo|description|create-namespace|revision)(?:=.*)?", re.S
)
NAMESPACED_KINDS = frozenset((
    "pod", "deployment", "statefulset", "daemonset", "replicaset", "replicationcontroller", "job", "cronjob", "service", "endpoint", "endpointslice", "configmap",
    "secret", "serviceaccount", "role", "rolebinding", "persistentvolumeclaim", "ingress", "route", "networkpolicy", "horizontalpodautoscaler", "poddisruptionbudget",
    "event", "lease", "limitrange", "resourcequota", "deploymentconfig", "buildconfig", "build", "imagestream", "all",
))
KUBE_VALUE_FLAGS = {
    "-l", "--selector", "-p", "--patch", "-c", "--container", "--context", "--kubeconfig", "--cluster", "--user",
    "--as", "--as-group", "--token", "--server", "-s", "--type", "--replicas", "--image", "--timeout", "--for",
    "--field-selector", "--sort-by", "--subresource", "--to-revision", "--grace-period", "-L", "--label-columns",
    "--from", "--from-file", "--from-literal", "--port", "--address", "--request-timeout", "--revision",
    "--image-pull-policy", "--env", "-e", "--param", "--as-uid", "--since", "--tail", "--since-time",
    "--loglevel", "-v", "--v", "--cache-dir", "--certificate-authority", "--client-certificate", "--client-key", "--tls-server-name",
}
# flags in front of a verb that take no value; any other one may, and hide the verb (`oc --x top drain n1`)
KUBE_SWITCHES = {"-A", "--all-namespaces", "--insecure-skip-tls-verify", "--match-server-version", "--warnings-as-errors", "--disable-compression", "-h", "--help"}
# every other verb of kubectl and oc: in prose only these make `oc` or `kubectl` a command ("the oc session ends")
KUBE_WRITE = KUBE_POD_ACCESS | KUBE_CLUSTER_VERBS | KUBE_SUBCOMMAND | {
    "extract", "create", "apply", "delete", "replace", "patch", "edit", "scale", "autoscale", "label", "annotate", "expose", "run",
    "new-app", "new-build", "start-build", "cancel-build", "import-image", "tag", "policy", "secrets", "idle", "observe", "registry", "image",
    "rollback", "deploy", "cancel", "replace-manager", "alpha", "ex", "serviceaccounts", "sa", "import",
}
SECRET_VALUE_OUTPUT = re.compile(r"^(?:yaml|json|jsonpath|go-template|template|custom-columns)", re.I)
REDIRECT_RE = re.compile(r"^\d*[<>]")


def canon_kind(k: str) -> str:
    k = k.lower().split(".")[0]
    if k in KIND_ALIAS:
        return KIND_ALIAS[k]
    if k.endswith("ies"):
        k = k[:-3] + "y"
    elif k.endswith("sses"):
        k = k[:-2]
    elif k.endswith("s") and not k.endswith("ss"):
        k = k[:-1]
    return KIND_ALIAS.get(k, k)


# `--dry-run` alone or with these values only previews the change; `--dry-run=none` (or false) still changes it
DRY_RUN_VALUES = ("client", "server", "true")


class KubeArgs:
    def __init__(self) -> None:
        self.ns: str | None = None
        self.grouped = False  # True: the namespace stood in grouped short flags (`-itn x`), which may be a pod command's own
        self.all_ns = False
        self.files: list[str] = []
        self.output: str | None = None
        self.outputs: list[str] = []  # every one that is named: which one counts depends on the quotes
        self.template = False
        self.dry_run = False
        self.local = False
        self.raw: str | None = None
        self.pos: list[str] = []
        self.sure = 9  # how many of the first words in pos no unknown flag stands before


def parse_kube(args: list[str]) -> KubeArgs:
    a = KubeArgs()
    unknown = -1  # where the flag after this one may be the value of an unknown flag in front of the verb
    i = 0
    while i < len(args):
        t = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else None
        if t == "--":
            verb = a.pos[0] if a.pos else ""
            if not (verb in KUBE_POD_ACCESS or verb == "run" or (verb == "create" and a.pos[1:2] and canon_kind(a.pos[1]) in ("job", "cronjob", "deployment"))):
                a.pos += args[i + 1 :]  # more objects
            break  # else the rest is the command run inside the pod
        grouped = re.fullmatch(r"-([itRwqA]+)([no])(.*)", t, re.S)  # `-itn x`, `-wo yaml`: the last letter takes the value
        if grouped:
            a.all_ns = a.all_ns or "A" in grouped.group(1)
            value = grouped.group(3).removeprefix("=") or nxt
            if grouped.group(2) == "n":
                a.ns, a.grouped = value, True
            else:
                a.output = value
                a.outputs.append(value or "")
            i += 1 if grouped.group(3) else 2
            continue
        if REDIRECT_RE.match(t):
            i += 2 if re.fullmatch(r"\d*>>?|<", t) else 1
            continue
        name, eq, val = t.partition("=")
        if name in ("-n", "--namespace"):
            a.ns, i = (val, i + 1) if eq else (nxt, i + 2)
        elif re.fullmatch(r"-n[a-z0-9][a-z0-9.-]*", t):
            a.ns, i = t[2:], i + 1
        elif t == "-A" or name == "--all-namespaces":
            a.all_ns, i = (val.lower() != "false" if eq else True), i + 1
        elif name in ("-f", "--filename", "-k", "--kustomize"):
            v, i = (val, i + 1) if eq else (nxt or "", i + 2)
            a.files += [x for x in v.split(",") if x]
        elif name in ("-o", "--output"):
            a.output, i = (val, i + 1) if eq else (nxt, i + 2)
            a.outputs.append(a.output or "")
        elif re.fullmatch(r"-o\S+", t):
            a.output, i = t[2:], i + 1
            a.outputs.append(a.output)
        elif name == "--raw":
            a.raw, i = (val, i + 1) if eq else (nxt or "", i + 2)
        elif name == "--template":
            a.template, i = True, i + (1 if eq else 2)
        elif name == "--dry-run":
            a.dry_run, i = i != unknown and (not eq or val.lower() in DRY_RUN_VALUES), i + 1
        elif t == "--local":  # not when it may be the value of the flag before it
            a.local, i = i > 0 and not args[i - 1].startswith("-"), i + 1
        elif name in KUBE_VALUE_FLAGS:
            i += 1 if eq else 2
        elif t.startswith("-") and len(t) > 1:
            if not eq and t not in KUBE_SWITCHES:
                a.sure = min(a.sure, len(a.pos))
                unknown = unknown if a.pos else i + 1
            i += 1
        else:
            a.pos.append(t)
            i += 1
    if a.local and a.pos[:1] and a.pos[0] in ("patch", "set", "label", "annotate") and not any(x.startswith("#") for x in args):
        a.dry_run = True  # these work on the given file and never contact the cluster
    return a


def kube_targets(rest: list[str]) -> list[tuple[str | None, str | None]]:
    if not rest:
        return [(None, None)]
    if "/" in rest[0]:
        out = []
        for t in rest:
            k, _, n = t.partition("/")
            out.append((canon_kind(k), n or None))
        return out
    kinds = [canon_kind(k) for k in rest[0].split(",") if k]
    if rest[1:]:
        return [(k, n) for k in kinds for n in rest[1:]]
    return [(k, None) for k in kinds]


def pod_target(arg: str) -> tuple[str, str]:
    if "/" in arg:
        k, _, n = arg.partition("/")
        return canon_kind(k), n
    return "pod", arg


def _manifest_scan(files: list[str], cwd: str | None) -> tuple[set[str], set[str], bool]:
    """(kinds, namespaces, readable) of local manifest files; URLs and stdin are unreadable, and so is a
    relative file when the current folder is unknown."""
    kinds: set[str] = set()
    namespaces: set[str] = set()
    for f in files:
        if f == "-" or re.match(r"https?://", f):
            return kinds, namespaces, False
        p = Path(f)
        if not p.is_absolute():
            if cwd is None:
                return kinds, namespaces, False
            p = Path(cwd) / f
        paths = sorted(x for x in p.rglob("*") if x.suffix in (".yaml", ".yml", ".json")) if p.is_dir() else [p]
        for fp in paths[:200]:
            try:
                if fp.stat().st_size > 1_000_000:
                    return kinds, namespaces, False
                text = fp.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return kinds, namespaces, False
            kinds |= {canon_kind(k) for k in re.findall(r"(?m)^\s*\"?kind\"?\s*:\s*\"?([A-Za-z][\w.]*)", text)}
            namespaces |= set(re.findall(r"(?m)^\s+\"?namespace\"?\s*:\s*\"?([a-z0-9][a-z0-9.-]*)", text))
    return kinds, namespaces, True


# what of a Secret may be printed: names, times, the type, who changed it, and the NAMES of the keys. Annotations may hold
# a copy of the values.
_FIELD = r"\.(?:metadata\.(?:name|namespace|creationTimestamp|resourceVersion|uid|generation|labels(?:\.[\w-]+)?)|type)"
_WHO = r"\.(?:manager|operation|subresource|time)"
_STRING = r"\"(?:[^\"\\{}]|\\.)*\""
_JSONPATH_RE = re.compile(
    rf"(?:[^{{}}]|\{{\s*(?:(?:\.items\[\*\])?{_FIELD}|{_WHO}|range \.items\[\*\]|range (?:\.items\[\*\])?\.metadata\.managedFields\[\*\]|end|{_STRING})\s*\}})*"
)
_COLUMNS_RE = re.compile(rf"[\w-]+:{_FIELD}(?:,[\w-]+:{_FIELD})*")
_KEYS_RE = re.compile(r"range\s+\$(\w+)\s*,\s*\$(\w+)\s*:=\s*\.data")
_ACTION_RE = re.compile(r"\{\{-?((?:[^}]|\}(?!\}))*)\}\}")
_OUTPUT_RE = re.compile(r"(?:-o|--output)(?:=(.+)|$)|-o(.+)", re.S)
_PLAIN_FLAG_RE = re.compile(r"--no-headers|--ignore-not-found|--show-managed-fields|--show-labels|-A|(?:-n|--namespace|-l|--selector)=\S+|\d?>&\d|[12&]?>/dev/null")


def _prints_no_value(command: str) -> bool:
    """`command` gets Secrets in an output that is understood as a whole and shows none of their values."""
    words = [command[a:b] for a, b, _ in shell_words(re.sub(r"(?<=[<>])&", "_", command))]
    output = None
    i = 0
    while i < len(words):
        w = words[i].replace(">_", ">&")
        m = _OUTPUT_RE.fullmatch(w)
        if m:
            i += 0 if m.group(1) or m.group(2) else 1
            if output is not None or i >= len(words):
                return False
            output = m.group(1) or m.group(2) or words[i]
        elif re.search(r"[$`]", w):
            return False  # it may hold another option
        elif w in ("-n", "--namespace", "-l", "--selector"):
            i += 1
        elif w.startswith("-") or ">" in w or "<" in w:
            if not _PLAIN_FLAG_RE.fullmatch(w):
                return False
        i += 1
    if output is None:
        return False
    if plain_quoted(output):
        output, quoted = output[1:-1], output[0] == "'"
        form, _, template = output.partition("=")
    else:
        form, _, template = output.partition("=")
        quoted = template[:1] == "'"
        if plain_quoted(template):
            template = template[1:-1]
        elif re.search(r"[\"'\\$`]", template):
            return False
    if form == "jsonpath":
        return _JSONPATH_RE.fullmatch(template) is not None
    if form == "custom-columns":
        return _COLUMNS_RE.fullmatch(template) is not None
    if form != "go-template" or not quoted or "{" in _ACTION_RE.sub("", template):
        return False
    actions = [a.removesuffix("-").strip() for a in _ACTION_RE.findall(template)]
    ranges = [m for m in map(_KEYS_RE.fullmatch, actions) if m]
    keys, values = {m.group(1) for m in ranges}, {m.group(2) for m in ranges}
    return not keys & values and all(
        _KEYS_RE.fullmatch(a) or re.fullmatch(rf"range\s+\.items|end|{_FIELD}|{_STRING}", a) or (a[:1] == "$" and a[1:] in keys) for a in actions
    )


def _only_named(args: list[str], verbs: set[str]) -> bool:
    """In prose: the program is only mentioned. No flag stands right behind it and no later word is a verb that writes
    or deletes, as a plugin's may be."""
    words = {w for a in args for w in re.split(r"[^\w-]+", a.lower())}
    return not args[0].startswith("-") and words.isdisjoint(verbs) and words.isdisjoint(UNKNOWN_KEYWORDS)


def _plain(args: list[str], command: bool) -> bool:
    """Whether every argument is written in a way the reader above knows. `command`: what follows `--` runs in a pod."""
    for i, t in enumerate(args):
        if t == "--":
            return command
        if REDIRECT_RE.match(t) or (i and re.fullmatch(r"\d*>>?|<", args[i - 1])):
            continue
        if (t.startswith("-") and not PLAIN_FLAG.fullmatch(t)) or "<" in t or ">" in t:
            return False
    return True


def _unnamed(args: list[str], a: KubeArgs, helm: bool) -> bool:
    """Whether the text is sure to name no namespace: every argument is understood, the namespace is missing or one variable,
    there is no manifest (it can name one in many spellings) and the kinds are namespaced ones, without an API group."""
    verb = a.pos[0] if a.pos else ""
    if not verb or a.all_ns or not (a.ns is None or re.fullmatch(r"\$\w+|\$\{\w+\}|VALUE", a.ns)) or not _plain(args, verb in KUBE_POD_ACCESS):
        return False
    if helm or verb in KUBE_POD_ACCESS or verb == "run" or not re.fullmatch(r"[a-z-]+", verb):
        return True
    rest = [t for t in a.pos[2 if verb in KUBE_SUBCOMMAND else 1 :] if "=" not in t]
    each = bool(rest) and "/" in rest[0]  # `pod/a service/b`, else `pod,service a b`
    kinds = [t.partition("/")[0] for t in rest] if each else rest[0].split(",") if rest else []
    return not a.files and bool(kinds) and not (each and "," in "".join(rest)) and all("." not in k and canon_kind(k) in NAMESPACED_KINDS for k in kinds)


def _in_owned(found: list[Finding], args: list[str], ad: dict[str, Any], helm: bool, read: Callable[[str], list[Finding]]) -> list[Finding]:
    """`found`, where a finding about a command that names no namespace also says what it is in those of the project: each
    that is written out, and each that holds a protected object."""
    for f in found:
        a = parse_kube(args)
        if f.rule not in UNNAMED or not _unnamed(args, a, helm):
            continue
        k8s = ad["kubernetes"]
        owned = [ns for ns in k8s["owned_namespaces"] if not re.search(r"[*?\[]", ns)]
        owned += [p["namespace"] for p in k8s["protected"] if "namespace" in p and glob_any(k8s["owned_namespaces"], p["namespace"])]
        f.inside = [i for ns in dict.fromkeys(owned) for i in read(ns)] if owned else None
        on = sorted(f"{k}/{n}" for k, n in kube_targets(a.pos[1:])) if not helm else a.pos[1:]
        f.subject = " ".join([f.obj, a.pos[0], *on])
    return found


def kube(cli: str, args: list[str], ad: dict[str, Any], cwd: str | None, prose: bool = False, written: str = "") -> list[Finding]:
    """`prose`: the words stand in a text that nothing on the line runs, where the program may only be mentioned (_only_named).
    `written`: the command as it stands in the text, with its quotes."""
    return _in_owned(_kube(cli, args, ad, cwd, prose, written), args, ad, False, lambda ns: _kube(cli, args, ad, cwd, prose, written, ns))


def _kube(cli: str, args: list[str], ad: dict[str, Any], cwd: str | None, prose: bool, written: str, assumed: str | None = None) -> list[Finding]:
    k8s = ad["kubernetes"]
    a = parse_kube(args)
    a.ns = assumed or a.ns
    if a.dry_run or not a.pos:  # --dry-run, =client, =server: nothing changes
        return []
    if a.sure == 0 and a.pos[0] in KUBE_READ and any(canon_kind(k) == "secret" for w in a.pos[1:] for k in re.split(r"[,/]", w)):
        return [Finding("ask", "k8s-secret-values", f"{cli} {a.pos[0]} of a Secret behind a flag the reviewer does not know", "secret")]
    while a.sure == 0 and a.pos[0] in KUBE_READ and a.pos[1:]:
        a.pos = a.pos[1:]  # an unknown flag may take this word as its value: the next one may be the verb
    verb, rest = a.pos[0], a.pos[1:]
    if prose and verb not in KUBE_READ and _only_named(args, KUBE_WRITE):
        return []
    sub = rest[0] if rest else ""
    owned_ns = k8s["owned_namespaces"]
    owned = a.ns is not None and not a.all_ns and (not a.grouped or assumed is not None) and glob_any(owned_ns, a.ns)
    where = "every namespace" if a.all_ns else (f"namespace {a.ns}" if a.ns else "the current namespace (no -n)")
    vlabel = verb + (f" {sub}" if verb in KUBE_SUBCOMMAND and sub else "")
    label = f"{cli} {vlabel}"
    cluster_kinds = CLUSTER_KINDS | set(k8s["cluster_scoped_kinds"])

    def is_cluster(kind: str | None) -> bool:
        # cluster* names are cluster-scoped, except namespaced kinds that only start with the word
        return bool(kind) and (kind in cluster_kinds or (str(kind).startswith("cluster") and kind not in NAMESPACED_CLUSTER_NAMES))

    def protected(kind: str | None, name: str | None, ns: str | None) -> dict[str, str] | None:
        for p in k8s["protected"]:
            if kind == p["kind"] and name and fnmatch.fnmatchcase(name.lower(), p["name"].lower()):
                if "namespace" not in p or p["namespace"] == ns:
                    return p
        return None

    if verb == "extract":
        return [Finding("ask", "k8s-secret-values", f"{label} prints Secret or ConfigMap values", where)]
    if verb in KUBE_READ_SUB:
        asks = verb == "adm" and sub == "policy" and rest[1:2] and rest[1] in POLICY_READ and a.sure > 2
        read = asks or (sub in KUBE_READ_SUB[verb] and a.sure > 1)
    else:
        read = verb in KUBE_READ or (verb == "policy" and sub in POLICY_READ and a.sure > 1)
    if a.raw is not None and not read:  # a path of the API: none of the words below names what it is
        return [Finding("ask", "k8s-foreign-write", f"{label} --raw changes the object by its path in the API ({a.raw})", verb_obj(vlabel, a.raw))]
    if a.raw is not None and "/secrets" in a.raw:
        return [Finding("ask", "k8s-secret-values", f"{label} --raw prints Secret values ({a.raw})", verb_obj(vlabel, a.raw))]
    if verb in KUBE_SUBCOMMAND:
        rest = rest[1:]
    targets = kube_targets(rest) if verb not in KUBE_POD_ACCESS else []
    kinds = {k for k, _ in targets if k}

    if read:
        if verb in ("get", "list", "describe") and "secret" in kinds:
            values = verb != "describe" and (a.template or any(SECRET_VALUE_OUTPUT.match(o) for o in a.outputs))
            if values and (len(a.outputs) != 1 or a.template or not _prints_no_value(written)):
                return [Finding("ask", "k8s-secret-values", f"{label} prints Secret values", where)]
            if not owned:
                return [Finding("ask", "k8s-secret-foreign", f"{label} reads Secrets outside the owned namespaces ({where})", where)]
        return []

    if verb in KUBE_POD_ACCESS:
        ns, pod = a.ns, None
        if verb in ("cp", "rsync"):
            for arg in rest:
                if ":" in arg and not re.match(r"^[A-Za-z]:[\\/]", arg):
                    spec = arg.split(":", 1)[0]
                    if "/" in spec and verb == "cp":
                        ns, spec = spec.split("/", 1)
                    pod = ("pod", spec)
                    break
        elif rest:
            pod = pod_target(rest[0])
        if verb == "debug" and pod and pod[0] == "node":
            return [Finding("ask", "k8s-node-access", f"{label} opens a shell on a node", verb_obj(vlabel, pod[1]))]
        if pod:
            p = protected(pod[0], pod[1], ns)
            if p:
                return [Finding("ask", "k8s-protected", f"{label} into protected {p['kind']} {pod[1]}: {p['why']}", verb_obj(vlabel, pod[1]))]
        in_owned = ns is not None and not a.all_ns and (not a.grouped or assumed is not None) and glob_any(owned_ns, ns)
        if verb == "proxy" or not in_owned:
            shown = f"namespace {ns}" if ns else "the current namespace (no -n)"
            return [Finding("ask", "k8s-pod-access", f"{label} into a pod outside the owned namespaces ({shown})", shown)]
        return []

    # everything else may change the cluster
    if verb == "delete" and a.all_ns:
        return [Finding("block", "k8s-delete-all-namespaces", f"{label} across every namespace", where)]
    if verb in KUBE_CLUSTER_VERBS or any(is_cluster(k) for k in kinds):
        return [Finding("ask", "k8s-cluster-write", f"{label} changes cluster-wide objects", ",".join(sorted(kinds)) or verb)]
    if not owned:
        return [Finding("ask", "k8s-foreign-write", f"{label} in {where}, which this project does not own", where)]
    for k, n in targets:
        p = protected(k, n, a.ns)
        if p:
            return [Finding("ask", "k8s-protected", f"{label} on protected {k} {n}: {p['why']}", verb_obj(vlabel, f"{k}/{n}"))]
    if "secret" in kinds and verb != "create":
        return [Finding("ask", "k8s-secret-write", f"{label} changes or deletes a Secret", where)]
    if verb == "delete" and "persistentvolumeclaim" in kinds:
        f = Finding("ask", "k8s-volume-delete", f"{label} deletes a volume claim and its data", where)
        # a file or a selector names more than the text shows
        if _plain(args, False) and not a.files and not any(re.match(r"-l|--(?:selector|all)\b", x) for x in args):
            names = [n if n and re.fullmatch(r"[\w.-]*\w", n) else None for k, n in targets if k == "persistentvolumeclaim"]
            f.names = tuple(n for n in names if n) if all(names) else ()
        return [f]
    if a.files:
        fkinds, fns, readable = _manifest_scan(a.files, cwd)
        if any(is_cluster(k) for k in fkinds):
            return [Finding("ask", "k8s-cluster-write", f"{label} applies cluster-wide objects from {', '.join(a.files)}", ",".join(sorted(fkinds)))]
        foreign = sorted(n for n in fns if not glob_any(owned_ns, n))
        if foreign:
            return [Finding("ask", "k8s-foreign-write", f"{label}: manifests name namespaces this project does not own ({', '.join(foreign)})", ",".join(foreign))]
        if not readable:
            return [Finding("judge", "k8s-owned-write", f"{label} in owned {where} from manifests the reviewer cannot read", where)]
    return [Finding("judge", "k8s-owned-write", f"{label} in owned {where}", where)]


HELM_READ = {
    "list", "ls", "status", "history", "hist", "get", "show", "inspect", "template", "search", "repo", "version",
    "env", "lint", "diff", "dependency", "dep", "pull", "fetch", "verify", "help", "completion", "plugin",
    "package", "create",
}
# helm's own commands that change a release, a registry or the login to one, aliases included
HELM_WRITE = {"install", "upgrade", "uninstall", "delete", "del", "un", "rollback", "test", "push", "registry"}
HELM_VALUE_FLAGS = {
    "--kube-context", "--kubeconfig", "-f", "--values", "--set", "--set-string", "--set-file", "--set-json",
    "--version", "--timeout", "-o", "--output", "--repo", "--description", "--post-renderer", "--max", "--revision",
}


def helm(args: list[str], ad: dict[str, Any], prose: bool = False) -> list[Finding]:
    """An unknown subcommand may be a plugin that writes, except where `prose` (as in kube) only mentions helm."""
    return _in_owned(_helm(args, ad, prose), args, ad, True, lambda ns: _helm(args, ad, prose, ns))


def _helm(args: list[str], ad: dict[str, Any], prose: bool, assumed: str | None = None) -> list[Finding]:
    ns: str | None = None
    grouped = False  # as in KubeArgs; here it may also be the value of a flag not known
    all_ns = False
    pos: list[str] = []
    dry_run = False
    i = 0
    while i < len(args):
        t = args[i]
        name, eq, val = t.partition("=")
        if name in ("-n", "--namespace"):
            ns, i = (val, i + 1) if eq else (args[i + 1] if i + 1 < len(args) else None, i + 2)
        elif re.fullmatch(r"-[aiqd]*n.+", t):  # `-nkube-system`
            ns, grouped, i = re.sub(r"^-[aiqd]*n=?", "", t), True, i + 1
        elif re.fullmatch(r"-[aiqd]+n", t):  # `-in kube-system`
            ns, grouped, i = args[i + 1] if i + 1 < len(args) else None, True, i + 2
        elif t in ("-A", "--all-namespaces"):
            all_ns, i = True, i + 1
        elif name == "--dry-run":
            dry_run, i = (not eq or val.lower() in DRY_RUN_VALUES), i + 1
        elif name in HELM_VALUE_FLAGS:
            i += 1 if eq else 2
        elif t.startswith("-"):
            i += 1
        else:
            pos.append(t)
            i += 1
    if dry_run or not pos or pos[0] in HELM_READ or (prose and _only_named(args, HELM_WRITE)):
        return []
    ns = assumed or ns
    owned = ns is not None and not all_ns and (not grouped or assumed is not None) and glob_any(ad["kubernetes"]["owned_namespaces"], ns)
    where = f"namespace {ns}" if ns else "the current namespace (no -n)"
    if not owned:
        return [Finding("ask", "helm-foreign-write", f"helm {pos[0]} in {where}, which this project does not own", where)]
    return [Finding("judge", "helm-owned-write", f"helm {pos[0]} in owned {where}", where)]
