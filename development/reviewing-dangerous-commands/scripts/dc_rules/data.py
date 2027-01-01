"""SQL, object storage, Kafka and Qdrant rules."""

from __future__ import annotations

import re
from typing import Any

from .core import Finding, glob_any, verb_obj
from .shell import tool_word


SQL_ASK = re.compile(r"(?<![\w-])DROP\s+(?:DATABASE|SCHEMA|NAMESPACE|CATALOG)\b", re.I)
# the names behind one of these; a name that goes on in what the program puts there (`drill_{x}`, 'drill_' + x) is none
_SQL_NAME = r"[\w\"`.$-]+"
SQL_ASK_NAMES = re.compile(rf"{SQL_ASK.pattern}\s+(?:IF\s+EXISTS\s+)?({_SQL_NAME}(?:\s*,\s*{_SQL_NAME})*)(?=\s*(?:[;\"'`)]|CASCADE\b|RESTRICT\b|WITH\b|$))", re.I)
SQL_JUDGE = re.compile(
    r"(?<![\w-])DROP\s+(?:TABLE|VIEW|MATERIALIZED\s+VIEW|INDEX|FUNCTION|PROCEDURE|SEQUENCE|TYPE|USER|ROLE)\b"
    r"|(?<![\w-])TRUNCATE\s+(?:TABLE\s+)?[\w\"`.\[\]]+"
    r"|(?<![\w-])DELETE\s+FROM\b"
    r"|\bALTER\s+TABLE\b[^;]*\bDROP\b"
    r"|(?<![\w-])UPDATE\s+[\w\"`.\[\]]+\s+SET\b(?![^;]*\bWHERE\b)"
    # table-format maintenance (Iceberg and similar): drops snapshots or files for good
    r"|(?<![\w-])CALL\s+[\w\"`.]*\bsystem\.\w+"
    r"|(?<![\w-])EXECUTE\s+(?:expire_snapshots|remove_orphan_files)\b"
    r"|\.(?:expire_snapshots|remove_orphan_files)\s*\(",
    re.I,
)
SQL_CLIENT = re.compile(
    r"\b(?:psql|pg_dump|pg_dumpall|pg_restore|mysql|mysqldump|mariadb|sqlcmd|sqlite3|mongosh|clickhouse-client|duckdb)\b", re.I
)
# code handed to an interpreter on the command line (python -c, uv run python -c, node -e, ...)
INLINE_CODE_RE = re.compile(r"\b(?:python[\d.]*|py|node|bun|deno|ruby|perl|php)(?:\.exe)?(?:\s+-[\w.]+)*?\s+-[ce]\b", re.I)


def sql(s: str, code: bool, ad: dict[str, Any]) -> list[Finding]:
    """SQL text in code (a code cell or inline interpreter code), or passed to a database client."""
    client = SQL_CLIENT.search(s) is not None
    if not code and not client:
        return []
    out = []
    m = SQL_ASK.search(s)
    if m:
        f = Finding("ask", "sql-drop-database", f"SQL {m.group(0)} removes a whole database or schema", m.group(0))
        named = SQL_ASK_NAMES.findall(s)
        if len(named) == len(SQL_ASK.findall(s)):
            f.names = tuple(n.strip("\"`") for group in named for n in re.split(r"\s*,\s*", group))
        out.append(f)
    else:
        m = SQL_JUDGE.search(s)
        if m:
            words = " ".join(m.group(0).split()[:3])
            out.append(Finding("judge", "sql-destructive", f"SQL {words} deletes or rewrites rows, objects or table history", m.group(0)[:60]))
    if out or client:
        for db in ad["sql"]["protected_databases"]:
            if re.search(rf"(?<![\w.-]){re.escape(db)}(?![\w-])", s, re.I):
                out.append(Finding("ask", "sql-protected-db", f"touches protected database {db}", db))
    return out


BUCKET_DELETE = "bucket-delete"


def _bucket(name: str | None) -> str | None:
    """A literal bucket name, or None when it is built from variables."""
    return None if not name or re.search(r"[$%{]", name) else name


def _url_bucket(url: str, scheme: str) -> str | None:
    return _bucket(url[len(scheme):].split("/", 1)[0]) if url.startswith(scheme) else None


def _storage_ops(toks: list[str]) -> list[tuple[str, str | None, str]]:
    """(operation, bucket or None, tool) for object-storage commands that delete, write or create."""
    ops: list[tuple[str, str | None, str]] = []
    for i, t in enumerate(toks):
        b = tool_word(toks, i)
        rest = toks[i + 1 :]
        pos = [x for x in rest if not x.startswith("-")]
        sub = pos[0] if pos else ""
        if b == "aws" and sub == "s3" and len(pos) > 1:
            op = pos[1]
            urls = [x for x in pos[2:] if x.startswith("s3://")]
            buckets = [_url_bucket(x, "s3://") for x in urls]
            if op == "rb":
                ops += [(BUCKET_DELETE, bk, "aws s3 rb") for bk in buckets or [None]]
            elif op == "mb":
                ops += [("create", bk, "aws s3 mb") for bk in buckets or [None]]
            elif op == "rm":
                ops += [("delete", bk, "aws s3 rm") for bk in buckets or [None]]
            if op == "mv" and len(pos) > 2 and pos[2].startswith("s3://"):
                ops.append(("delete", _url_bucket(pos[2], "s3://"), "aws s3 mv"))
            if op == "sync" and "--delete" in rest and len(pos) > 3:
                ops.append(("delete", _url_bucket(pos[3], "s3://") if pos[3].startswith("s3://") else None, "aws s3 sync --delete"))
            if op in ("cp", "mv", "sync") and len(pos) > 3 and pos[3].startswith("s3://"):
                ops.append(("write", _url_bucket(pos[3], "s3://"), f"aws s3 {op}"))
        elif b == "aws" and sub == "s3api" and len(pos) > 1:
            api = pos[1]
            bk = _bucket(next((rest[k + 1] for k, x in enumerate(rest[:-1]) if x == "--bucket"), None))
            if api.startswith("delete-"):
                ops.append((BUCKET_DELETE if api == "delete-bucket" else "delete", bk, f"aws s3api {api}"))
            elif api == "create-bucket":
                ops.append(("create", bk, f"aws s3api {api}"))
            elif api in ("put-object", "copy-object", "upload-part", "complete-multipart-upload") or api.startswith("put-bucket-"):
                ops.append(("write", bk, f"aws s3api {api}"))
        elif b == "mc" and sub in ("rm", "rb", "mv", "mirror", "cp", "mb"):
            paths = [x for x in pos[1:] if "/" in x]
            buckets = [_bucket(x.split("/")[1]) if len(x.split("/")) > 1 else None for x in paths]
            if sub == "rm" or (sub == "mirror" and "--remove" in rest):
                ops += [("delete", bk, f"mc {sub}") for bk in (buckets[-1:] if sub == "mirror" else buckets) or [None]]
            elif sub in ("rb", "mb"):
                ops += [(BUCKET_DELETE if sub == "rb" else "create", bk, f"mc {sub}") for bk in buckets or [None]]
            if sub == "mv" and len(paths) > 1:
                ops.append(("delete", buckets[0], "mc mv"))
            if sub in ("cp", "mv", "mirror") and len(pos) > 2 and "/" in pos[-1]:
                ops.append(("write", buckets[-1], f"mc {sub}"))
        elif b == "gsutil" and sub:
            urls = [x for x in pos[1:] if x.startswith("gs://")]
            buckets = [_url_bucket(x, "gs://") for x in urls]
            if sub in ("rm", "rb") or (sub == "rsync" and "-d" in rest):
                ops += [(BUCKET_DELETE if sub == "rb" else "delete", bk, f"gsutil {sub}") for bk in (buckets[-1:] if sub == "rsync" else buckets) or [None]]
            elif sub == "mb":
                ops += [("create", bk, "gsutil mb") for bk in buckets or [None]]
            if sub in ("cp", "mv", "rsync") and len(pos) > 2 and pos[-1].startswith("gs://"):
                ops.append(("write", _url_bucket(pos[-1], "gs://"), f"gsutil {sub}"))
        elif b == "gcloud" and sub == "storage" and len(pos) > 1:
            urls = [x for x in pos if x.startswith("gs://")]
            if pos[1] == "rm" or pos[1:3] == ["buckets", "delete"]:
                ops += [(BUCKET_DELETE if pos[1] == "buckets" else "delete", _url_bucket(u, "gs://"), "gcloud storage") for u in urls or ["gs://$"]]
            elif pos[1:3] == ["buckets", "create"]:
                ops += [("create", _url_bucket(u, "gs://"), "gcloud storage") for u in urls or ["gs://$"]]
            elif pos[1] in ("cp", "mv", "rsync") and pos[-1].startswith("gs://"):
                ops.append(("write", _url_bucket(pos[-1], "gs://"), f"gcloud storage {pos[1]}"))
        elif b == "rclone" and sub:
            remotes = [x for x in pos[1:] if ":" in x and not re.match(r"^[A-Za-z]:[\\/]", x)]
            buckets = [_bucket(r.split(":", 1)[1].split("/", 1)[0]) for r in remotes]
            if sub in ("delete", "deletefile", "purge", "sync", "move"):
                target = buckets[:1] if sub == "move" else buckets[-1:]
                ops += [("delete", bk, f"rclone {sub}") for bk in target or [None]]
            if sub in ("copy", "copyto", "sync", "move", "moveto") and len(pos) > 2 and pos[-1] in remotes:
                ops.append(("write", buckets[-1], f"rclone {sub}"))
    return ops


CODE_DELETE_RE = re.compile(r"\.(delete_objects?|delete_bucket|remove_objects?|remove_bucket)\s*\(")
CODE_WRITE_RE = re.compile(r"\.(put_object|upload_file|upload_fileobj|copy_object|fput_object|create_bucket|make_bucket)\s*\(")
CODE_BUCKET_RE = re.compile(r"\b(?:Bucket|bucket_name|bucket)\s*=\s*[\"']([\w.-]+)[\"']")


def storage(s: str, toks: list[str], ad: dict[str, Any]) -> list[Finding]:
    ops = _storage_ops(toks)
    code_ops: list[tuple[str, str | None, str]] = []
    for m in CODE_DELETE_RE.finditer(s):
        bm = CODE_BUCKET_RE.search(s, m.end()) or CODE_BUCKET_RE.search(s)
        code_ops.append((BUCKET_DELETE if "bucket" in m.group(1) else "delete", bm.group(1) if bm else None, m.group(1)))
    for m in CODE_WRITE_RE.finditer(s):
        bm = CODE_BUCKET_RE.search(s, m.end()) or CODE_BUCKET_RE.search(s)
        code_ops.append(("create" if "bucket" in m.group(1) else "write", bm.group(1) if bm else None, m.group(1)))
    out = []
    st = ad["storage"]
    for op, bucket, tool in ops + code_ops:
        verb = "delete bucket" if op == BUCKET_DELETE else "create bucket" if op == "create" else op
        protected = glob_any(st["protected_buckets"], bucket)
        owned = glob_any(st["owned_buckets"], bucket)
        if op == BUCKET_DELETE:
            out.append(Finding("ask", "storage-bucket-delete", f"{tool} deletes a whole bucket ({bucket or 'unknown'})", verb_obj(verb, bucket or "")))
        elif op in ("write", "create"):
            what = "creates bucket" if op == "create" else "writes to bucket"
            if bucket is None and op == "write" and (op, bucket, tool) in code_ops:
                out.append(Finding("judge", "storage-unknown-write", f"{tool} writes to a bucket the reviewer cannot read", ""))
            elif bucket is None:
                out.append(Finding("ask", "storage-unknown-bucket", f"{tool} {what} the reviewer cannot read", ""))
            elif protected:
                out.append(Finding("ask", "storage-protected", f"{tool} {what} {bucket}, which is protected", verb_obj(verb, bucket)))
            elif not owned:
                out.append(Finding("ask", "storage-foreign-write", f"{tool} {what} {bucket}, which this project does not own", verb_obj(verb, bucket)))
        elif bucket is None:
            out.append(Finding("ask", "storage-unknown-bucket", f"{tool} deletes objects in a bucket the reviewer cannot read", ""))
        elif protected:
            out.append(Finding("ask", "storage-protected", f"{tool} deletes objects in protected bucket {bucket}", verb_obj(verb, bucket)))
        elif owned:
            out.append(Finding("judge", "storage-owned-delete", f"{tool} deletes objects in owned bucket {bucket}", bucket))
        else:
            out.append(Finding("ask", "storage-foreign", f"{tool} deletes objects in bucket {bucket}, which this project does not own", verb_obj(verb, bucket)))
    return out


KAFKA_TRIGGER = re.compile(r"kafka|--bootstrap|Producer\s*\(|NewTopic|AdminClient|delete_topics|alter_configs|create_partitions|delete_records", re.I)
KAFKA_TOPIC_RES = (
    re.compile(r"--(?:topic|entity-name)[= ]\s*[\"']?([\w.\-]+)"),
    re.compile(r"\.(?:produce|send)\s*\(\s*(?:topic\s*=\s*)?f?[\"']([\w.\-]+)[\"']"),
    re.compile(r"NewTopic\s*\(\s*(?:name\s*=\s*)?[\"']([\w.\-]+)[\"']"),
    re.compile(r"delete_topics\s*\(\s*\[\s*[\"']([\w.\-]+)[\"']"),
    re.compile(r"\btopic\s*=\s*[\"']([\w.\-]+)[\"']"),
)


# a string that starts with it; `python -c x\(y\)` is a call again once a shell has read it
ESCAPED_CALL_RE = re.compile(r"(?:^|(?<=[\"']))[\w.]+\\+\((?!.*\\\))", re.S)


def kafka(s: str, ad: dict[str, Any], python: bool = False) -> list[Finding]:
    """Topic deletes, config changes, creation and produce; consuming and listing are reads. With python (source
    text from python_view) `NewTopic\\(` is a search pattern, not a call."""
    if python:
        s = ESCAPED_CALL_RE.sub(" ", s)
    if not KAFKA_TRIGGER.search(s):
        return []
    if re.search(r"--delete\b|delete_topics|delete_records|kafka-delete-records", s):
        verb = "delete"
    elif re.search(r"--alter\b|alter_configs|create_partitions|--reset-offsets\b[^\n]*--execute", s):
        verb = "alter"
    elif re.search(r"--create\b|NewTopic|create_topics", s):
        verb = "create"
    elif re.search(r"kafka-console-producer|kafka-producer-perf-test|\.produce\s*\(|\.send\s*\(", s):
        verb = "produce"
    else:
        return []
    kc = ad["kafka"]
    topics = sorted({t for rx in KAFKA_TOPIC_RES for t in rx.findall(s)})
    out = []
    for t in topics or [None]:
        if t is None:
            out.append(Finding("ask", "kafka-unknown-topic", f"Kafka {verb} on a topic the reviewer cannot read", ""))
        elif glob_any(kc["protected_topics"], t):
            out.append(Finding("ask", "kafka-protected", f"Kafka {verb} on protected topic {t}", verb_obj(verb, t)))
        elif not glob_any(kc["owned_topics"], t):
            out.append(Finding("ask", "kafka-foreign", f"Kafka {verb} on topic {t}, which this project does not own", verb_obj(verb, t)))
        elif verb in ("delete", "alter"):
            out.append(Finding("judge", "kafka-owned-change", f"Kafka {verb} on owned topic {t}", t))
    return out


QDRANT_TRIGGER = re.compile(r"6333|qdrant|collection_name\s*=|delete_collection|recreate_collection|update_collection_aliases|create_alias|delete_alias", re.I)
QDRANT_READ_POST = re.compile(r"^/points(?:/(?:search|scroll|query|count|recommend|discover|facet)\S*)?/?$|^/(?:search|scroll|query|count|recommend|discover|facet)\b")
QDRANT_CLIENT_RE = re.compile(
    r"\b(upsert|create_collection|set_payload|overwrite_payload|clear_payload|update_vectors|delete_vectors|delete)\s*\([^)]*collection_name\s*=\s*[\"']([\w.\-]+)[\"']"
)


def qdrant(s: str, ad: dict[str, Any]) -> list[Finding]:
    """Qdrant collections over REST (port 6333 or a host naming qdrant) or a client library."""
    if not QDRANT_TRIGGER.search(s):
        return []
    verbs = {v.upper() for v in re.findall(r"\.(get|put|post|delete|patch)\s*\(", s, re.I)}
    verbs |= {v.upper() for v in re.findall(r"-X\s*(GET|PUT|POST|DELETE|PATCH)\b", s, re.I)}
    verbs |= {v.upper() for v in re.findall(r"method\s*=\s*[\"'](\w+)[\"']", s)}
    if re.search(r"\bcurl\b", s) and not verbs and re.search(r"\s(?:-d|--data\S*)\s", s):
        verbs.add("POST")
    ops: list[tuple[str, str | None]] = []
    for coll, sub in re.findall(r"/collections/([\w.\-{}$]+)((?:/[\w.\-{}$/]*)?)", s):
        if coll == "aliases":
            if verbs - {"GET"}:
                ops.append(("alias", None))
            continue
        c = None if "{" in coll or "$" in coll else coll
        for v in sorted(verbs - {"GET"}):
            if v == "POST" and QDRANT_READ_POST.search(sub or ""):
                continue
            if "aliases" in sub:
                ops.append(("alias", None))
            elif v == "DELETE" and not sub.strip("/"):
                ops.append(("delete-collection", c))
            elif (v == "DELETE" and "/points" in sub) or sub.rstrip("/").endswith("/points/delete"):
                ops.append(("delete-points", c))
            else:
                ops.append(("write", c))
    for m in re.finditer(r"\b(?:delete_collection|recreate_collection)\s*\(\s*(?:collection_name\s*=\s*)?[\"']([\w.\-]+)[\"']", s):
        ops.append(("delete-collection", m.group(1)))
    if re.search(r"update_collection_aliases|create_alias|delete_alias", s):
        ops.append(("alias", None))
    for m in QDRANT_CLIENT_RE.finditer(s):
        ops.append(("delete-points" if m.group(1) == "delete" else "write", m.group(2)))
    qc = ad["qdrant"]
    out = []
    for op, c in dict.fromkeys(ops):
        what = op.replace("-", " ")
        if op == "alias":
            out.append(Finding("ask", "qdrant-alias", "Qdrant alias change reroutes every reader of the collection", ""))
        elif c is None:
            out.append(Finding("ask", "qdrant-unknown-collection", f"Qdrant {what} on a collection the reviewer cannot read", ""))
        elif glob_any(qc["protected_collections"], c):
            out.append(Finding("ask", "qdrant-protected", f"Qdrant {what} on protected collection {c}", verb_obj(what, c)))
        elif not glob_any(qc["owned_collections"], c):
            out.append(Finding("ask", "qdrant-foreign", f"Qdrant {what} on collection {c}, which this project does not own", verb_obj(what, c)))
        elif op != "write":
            out.append(Finding("judge", "qdrant-owned-delete", f"Qdrant {what} on owned collection {c}", c))
    return out
