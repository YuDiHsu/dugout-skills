"""kubectl, oc and helm rules."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Callable

from .core import Finding, glob_any, verb_obj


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
KUBE_READ_SUB = {"auth": {"can-i", "whoami"}, "rollout": {"status", "history"}, "adm": {"top"}}
KUBE_SUBCOMMAND = {"rollout", "set", "auth", "adm"}
KUBE_POD_ACCESS = {"exec", "rsh", "rsync", "cp", "attach", "port-forward", "debug", "proxy"}
KUBE_CLUSTER_VERBS = {"drain", "cordon", "uncordon", "taint", "new-project", "certificate", "adm", "auth"}
KUBE_VALUE_FLAGS = {
    "-l", "--selector", "-p", "--patch", "-c", "--container", "--context", "--kubeconfig", "--cluster", "--user",
    "--as", "--as-group", "--token", "--server", "-s", "--type", "--replicas", "--image", "--timeout", "--for",
    "--field-selector", "--sort-by", "--subresource", "--to-revision", "--grace-period", "-L", "--label-columns",
    "--from", "--from-file", "--from-literal", "--port", "--address", "--request-timeout", "--revision",
    "--image-pull-policy", "--env", "-e", "--param", "--as-uid", "--since", "--tail", "--since-time",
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
        self.all_ns = False
        self.files: list[str] = []
        self.output: str | None = None
        self.template = False
        self.dry_run = False
        self.pos: list[str] = []


def parse_kube(args: list[str]) -> KubeArgs:
    a = KubeArgs()
    i = 0
    while i < len(args):
        t = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else None
        if t == "--":
            break  # the rest is the command run inside the pod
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
        elif re.fullmatch(r"-o\S+", t):
            a.output, i = t[2:], i + 1
        elif name == "--template":
            a.template, i = True, i + (1 if eq else 2)
        elif name == "--dry-run":
            a.dry_run, i = (not eq or val.lower() in DRY_RUN_VALUES), i + 1
        elif name in KUBE_VALUE_FLAGS:
            i += 1 if eq else 2
        elif t.startswith("-") and len(t) > 1:
            i += 1
        else:
            a.pos.append(t)
            i += 1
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


# what may be approved for one namespace for a while: verbs that change workloads there, never kinds that hold
# credentials, data or access rights (which cluster and identity the call selects is part of the scope, grants.py)
SCOPE_VERBS = frozenset(("apply", "create", "delete", "patch", "replace", "scale", "label", "annotate", "rollout", "set"))
UNSCOPED_KINDS = frozenset(("secret", "persistentvolumeclaim", "persistentvolume", "serviceaccount", "role", "rolebinding", "cluster"))
NAMESPACE_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")


def _plain_namespace(ns: str | None) -> bool:
    """One namespace that is not the cluster's own."""
    return bool(ns) and NAMESPACE_RE.fullmatch(str(ns)) is not None and not str(ns).startswith(("kube-", "openshift"))


def _namespace_scope(a: KubeArgs, args: list[str], vlabel: str, verb: str, kinds: set[str], targets: list[tuple[str | None, str | None]],
                     protected: Callable[[str | None, str | None, str | None], dict[str, str] | None], cwd: str | None) -> tuple[str, str, bool] | None:
    if a.all_ns or not _plain_namespace(a.ns) or verb not in SCOPE_VERBS:
        return None
    if a.files:
        if any(x.split("=")[0] in ("-k", "--kustomize") for x in args):
            return None
        fkinds, fns, readable = _manifest_scan(a.files, cwd)
        if not readable or fns - {a.ns}:
            return None
        kinds = kinds | fkinds
    if any(k in UNSCOPED_KINDS or k in CLUSTER_KINDS for k in kinds) or any(protected(k, n, a.ns) for k, n in targets):
        return None
    return (vlabel, f"namespace {a.ns}", False)


def kube(cli: str, args: list[str], ad: dict[str, Any], cwd: str | None) -> list[Finding]:
    k8s = ad["kubernetes"]
    a = parse_kube(args)
    if a.dry_run or not a.pos:  # --dry-run, =client, =server: nothing changes
        return []
    verb, rest = a.pos[0], a.pos[1:]
    sub = rest[0] if rest else ""
    owned_ns = k8s["owned_namespaces"]
    owned = a.ns is not None and not a.all_ns and glob_any(owned_ns, a.ns)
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
    read = sub in KUBE_READ_SUB[verb] if verb in KUBE_READ_SUB else verb in KUBE_READ
    if verb in KUBE_SUBCOMMAND:
        rest = rest[1:]
    targets = kube_targets(rest) if verb not in KUBE_POD_ACCESS else []
    kinds = {k for k, _ in targets if k}

    if read:
        if verb in ("get", "list", "describe") and "secret" in kinds:
            values = verb != "describe" and (a.template or bool(a.output and SECRET_VALUE_OUTPUT.match(a.output)))
            if values:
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
        in_owned = ns is not None and not a.all_ns and glob_any(owned_ns, ns)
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
        scope = _namespace_scope(a, args, vlabel, verb, kinds, targets, protected, cwd)
        return [Finding("ask", "k8s-foreign-write", f"{label} in {where}, which this project does not own", where, scope=scope)]
    for k, n in targets:
        p = protected(k, n, a.ns)
        if p:
            return [Finding("ask", "k8s-protected", f"{label} on protected {k} {n}: {p['why']}", verb_obj(vlabel, f"{k}/{n}"))]
    if "secret" in kinds and verb != "create":
        return [Finding("ask", "k8s-secret-write", f"{label} changes or deletes a Secret", where)]
    if verb == "delete" and "persistentvolumeclaim" in kinds:
        return [Finding("ask", "k8s-volume-delete", f"{label} deletes a volume claim and its data", where)]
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
HELM_VALUE_FLAGS = {
    "--kube-context", "--kubeconfig", "-f", "--values", "--set", "--set-string", "--set-file", "--set-json",
    "--version", "--timeout", "-o", "--output", "--repo", "--description", "--post-renderer", "--max", "--revision",
}


def helm(args: list[str], ad: dict[str, Any]) -> list[Finding]:
    ns: str | None = None
    all_ns = False
    pos: list[str] = []
    dry_run = False
    i = 0
    while i < len(args):
        t = args[i]
        name, eq, val = t.partition("=")
        if name in ("-n", "--namespace"):
            ns, i = (val, i + 1) if eq else (args[i + 1] if i + 1 < len(args) else None, i + 2)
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
    if dry_run or not pos or pos[0] in HELM_READ:
        return []
    owned = ns is not None and not all_ns and glob_any(ad["kubernetes"]["owned_namespaces"], ns)
    where = f"namespace {ns}" if ns else "the current namespace (no -n)"
    if not owned:
        runs_code = any(x.split("=")[0] == "--post-renderer" for x in args)
        scoped = not all_ns and _plain_namespace(ns) and not runs_code and pos[0] in ("install", "upgrade", "rollback", "uninstall", "test")
        return [Finding("ask", "helm-foreign-write", f"helm {pos[0]} in {where}, which this project does not own", where, scope=(f"helm {pos[0]}", where, False) if scoped else None)]
    return [Finding("judge", "helm-owned-write", f"helm {pos[0]} in owned {where}", where)]
