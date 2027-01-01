"""Regexes shared with the harness (prefilter and judge), their adapter-driven parts and the generated judge rule."""

from __future__ import annotations

import json
import re
from typing import Any

from .core import APPROVED, MARKER_GUARD, QUEUE_REL, REVIEWED
from .shell import CD_WORDS, SHELLS, SKIP_FIRST, WRAPPERS, _tool_name
from .unknown import FLAG_KEYWORDS, KNOWN_SUBCOMMANDS, KNOWN_TOOLS, UNKNOWN_KEYWORDS, WIPE_PROGRAMS


# Regexes shared with the harness. JavaScript-compatible, used with flag i. PREFILTER must match every
# text the classifier can answer judge, ask or block for; JUDGE must match every text it answers judge
# for and no read-only kubectl/oc command. SQL keywords count only as whole words: a hyphen, underscore or
# word character on either side (`vec-drop`, `drop-001`, `my_drop`, `dropbox`) makes them part of a name. The unknown-tool parts of both depend on the adapter and are
# added by prefilter_pattern() and judge_pattern(). tests pin both (see test_danger_classify.py).
# DRY_RUN: the kubectl/oc and helm parts of JUDGE skip a command segment that carries a dry-run flag
# (`--dry-run`, `--dry-run=client|server|true`, not `=none`); the lookahead stops at `;`, `&`, `|` and a comment.
DRY_RUN = r"(?!(?:[^\n;&|#]|(?<=\S)#|(?<=\\)\n|(?<=\\\r)\n)*\s--dry-run(?:=(?:client|server|true))?(?![\w=-]))"
PREFILTER = (
    r"\b(?:kubectl|oc|helm|git|rm|rmdir|rd|del|erase|remove-item|ri|find|aws|mc|gsutil|gcloud|rclone|psql|pg_dump"
    r"|mysql|mariadb|sqlcmd|sqlite3|mongosh|clickhouse-client|duckdb)\b"
    r"|(?<![\w-])(?:DROP|TRUNCATE)\s|(?<![\w-])DELETE\s+FROM|(?<![\w-])UPDATE\s+\S+\s+SET\b|(?<![\w-])CALL\s|expire_snapshots|remove_orphan_files"
    r"|\brmtree\b|delete_objects?|delete_bucket|remove_objects?|remove_bucket"
    r"|put_object|upload_file|copy_object|fput_object|create_bucket|make_bucket"
    r"|kafka|--bootstrap|NewTopic|AdminClient|delete_topics|alter_configs|create_partitions|delete_records"
    r"|6333|qdrant|delete_collection|recreate_collection|collection_aliases|create_alias|delete_alias|collection_name\s*="
    r"|(?<![\w-])(?:hc|herdr-core)(?:\.exe)?\b[\s\S]{0,80}?\b(?:keys|connect)\b"
    r"|danger-review-grants"
    r"|^\s*%load\b"
)
_GAP = r"(?:[^\n]|(?<=\\)\n|(?<=\\\r)\n)*?"  # the rest of a command, over continued lines
JUDGE = (
    r"\b(?:kubectl|oc)\b" + DRY_RUN + r"" + _GAP + r"\s(?:delete|apply|create|replace|patch|edit|scale|set|rollout\s+(?:restart|undo|pause|resume)|label|annotate|expose|run"
    r"|taint|drain|cordon|uncordon)\b"
    r"|\bhelm\b(?!\s+(?:diff|template|lint)\b)" + DRY_RUN + r"" + _GAP + r"\s(?:install|upgrade|uninstall|delete|rollback)\b"
    r"|\bgit\b" + _GAP + r"(?:\s--force\S*|\s-[a-z]*f[a-z]*\b|\s--delete\b|\s\+\S|\sreset\s+--hard|\sclean\b|\sbranch\s+-D\b"
    r"|\sstash\s+(?:drop|clear)\b|\supdate-ref\s+-d\b)"
    r"|\b(?:aws|mc|gsutil|rclone|gcloud)\b" + _GAP + r"\s(?:rm|rb|mv|delete\S*|purge|sync|mirror|move)\b"
    r"|(?<![\w-])(?:DROP|TRUNCATE)\s|(?<![\w-])DELETE\s+FROM|(?<![\w-])UPDATE\s+\S+\s+SET\b"
    r"|(?<![\w-])CALL\s+\S*system\.\w+|(?<![\w-])EXECUTE\s+(?:expire_snapshots|remove_orphan_files)\b|\.(?:expire_snapshots|remove_orphan_files)\s*\("
    r"|\b(?:rm|rmdir|rd|del|erase)\b" + _GAP + r"\s(?:-[a-z]*r[a-z]*|--recursive|/s)(?=[\s)`\"']|$)"
    r"|(?<![\w-])truncate(?:\.exe)?[\"']?\s"
    r"|\bremove-item\b" + _GAP + r"-rec"
    r"|\bfind\b" + _GAP + r"\s-delete\b|\brmtree\b|delete_objects?|delete_bucket|remove_objects?|remove_bucket"
    r"|put_object|upload_file|copy_object|fput_object"
    r"|\bkafka-topics\b" + _GAP + r"\s--(?:delete|alter)\b|\bkafka-configs\b" + _GAP + r"\s--alter\b|\bkafka-delete-records\b"
    r"|\b(?:delete_topics|alter_configs|create_partitions|delete_records)\b"
    r"|-X\s*DELETE\b" + _GAP + r"/collections/|/collections/\S*/points/delete|\b(?:delete_collection|recreate_collection)\b"
    r"|\.delete\s*\(\s*(?:collection_name|f?[\"'][^\"']*?/collections/)"
)


def prefilter_pattern(ad: dict[str, Any]) -> str:
    # JUDGE is included so that every text the judge rule could match is classified and can be marked
    # `reviewed` by the extension; the marker guard and the grants file name always reach the classifier too
    queue_file = ad["queue"]["file"] if isinstance(ad.get("queue"), dict) else QUEUE_REL
    queue_name = re.escape(queue_file.rsplit("/", 1)[-1])
    # what the rules `queue-file` and `approval-forgery` may refuse always reaches the classifier: a call that names one of
    # the review's scripts, with quotes or escapes inside the name too, or gives an interpreter a glob
    own = "|".join(r"[\"'`^\\]*".join(name) for name in ("e_hook", "x_hook", "danger_classify"))
    queue = rf"{queue_name}|{own}|\bpy(?:thon|py)?[\d.]*\b[^\n]*[*?\[]"
    # a continued line may split the words a rule looks for
    return "|".join([PREFILTER, MARKER_GUARD, JUDGE, queue, r"\\\r?\n", unknown_prefilter(ad), *(r["pattern"] for r in ad["rules"] if r["decision"] != "allow")])


def judge_pattern(ad: dict[str, Any]) -> str:
    rules = "|".join([JUDGE, unknown_tool_pattern(ad), *(r["pattern"] for r in ad["rules"] if r["decision"] == "judge")])
    return rf"^(?!(?:#|//) (?:{APPROVED}|{REVIEWED})\n)[\s\S]*?(?:{rules})"


_EXT = r"(?:\.(?:exe|sh|cmd|bat))?"
_PATH = r"(?:[^\s\"';&|]*[\\/])?"
_END = r"(?=[\s;&|)`\"']|$)"  # a closing quote ends the last word of a `bash -c "..."` command
_PART = r"[a-z0-9_]+"


def _alt(words: Any) -> str:
    return "|".join(re.escape(w) for w in sorted(set(words), key=lambda w: (-len(w), w)))


# where a command starts: the text start, a separator, `(`, or the quoted command of `bash -c`, `ssh host` or `hc send`;
# then VAR=value words and wrappers with their flags
_CMD_START = (
    rf"(?:^|[\n;&|(`]|\b(?:{_alt(SHELLS)}){_EXT}\s+(?:[-/]\S*\s+)*?(?:-[a-z]*c|/c|/k|-command)\s+[\"']"
    r"|\bssh(?:\.exe)?\s[^\n;&|\"']*[\"']|\b(?:hc|herdr-core)(?:\.exe)?\s[^\n;&|\"']*[\"']!*)\s*(?:\w+=\S*\s+)*"
    rf"(?:{_PATH}(?:{_alt(WRAPPERS)}){_EXT}(?:\s+(?:-\S*|\w+=\S*))*\s+)*"
)


def _entry_re(entry: str) -> str:
    """An adapter entry such as `terraform destroy` as the words that start a command."""
    first, *more = entry.lower().split()
    return rf"[\"']?{_PATH}{re.escape(_tool_name(first))}{_EXT}[\"']?" + "".join(rf"\s+{re.escape(w)}" for w in more) + _END


def unknown_tool_pattern(ad: dict[str, Any]) -> str:
    """The judge-rule part for unknown_tool(): it matches every command that function sends to the judge,
    and the strong-word commands it sends to the owner too. Like unknown_tool() it reads only words in verb
    position: a flag carrying a keyword, a keyword alone, or a hyphenated verb (`terminate-instances`) whose
    word before it is not a flag that may take it as a value (`--run-id drop-001`)."""
    lists = ad["unknown_tools"]
    skip = [rf"[\"']?{_PATH}(?:{_alt([*KNOWN_TOOLS, *SKIP_FIRST, *WRAPPERS, *CD_WORDS])}){_EXT}[\"']?{_END}"]
    skip += [rf"[\"']?{_PATH}{re.escape(t)}{_EXT}[\"']?\s+(?:-\S*\s+)*(?:{_alt(subs)}){_END}" for t, subs in KNOWN_SUBCOMMANDS.items()]
    skip += [_entry_re(e) for e in lists["allow"]]
    tool = r"(?!\w+=)(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|\"'=()#][^\s;&|\"'=()]*)"
    span = r"(?:[^\n;&|\"'#]|(?<=\\)\n|(?<=\\\r)\n|(?<=\S)#|[<>]&|&>|\"[^\"\n]*\"|'[^'\n]*')*?"
    kw = _alt(UNKNOWN_KEYWORDS)
    flag = rf"-+(?:{_PART}-)*(?:{kw}|{_alt(FLAG_KEYWORDS)})(?:-{_PART})*"
    verb = rf"(?:force-)?(?:{kw})(?:-[a-z]+)*"
    # a word that is not a flag taking the next word as its value: `-`, `--`, `--x=y`, quoted text or an argument
    not_flag = r"(?:--?|-[^\s;&|\"'=]*=[^\s;&|\"']*|\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|\"'#-](?:[<>]&|[^\s;&|\"'])*)"
    word = rf"(?:{span}\s(?:{flag}|(?:{kw}))|(?:{span}\s{not_flag})?\s{verb})(?:=\S*?)?{_END}"
    parts = [rf"{_CMD_START}(?!{'|'.join(skip)}){tool}{word}"]
    allowed = "".join(rf"(?!{_entry_re(e)})" for e in lists["allow"])
    parts.append(rf"{_CMD_START}{allowed}[\"']?{_PATH}(?:{_alt(WIPE_PROGRAMS)}){_EXT}[\"']?{_END}")
    if lists["deny"]:
        parts.append(rf"{_CMD_START}(?:{'|'.join(_entry_re(e) for e in lists['deny'])})")
    return "|".join(parts)


def unknown_prefilter(ad: dict[str, Any]) -> str:
    """The extension's prefilter part for unknown_tool(): every keyword and every deny entry."""
    return "|".join([rf"\b(?:{_alt(UNKNOWN_KEYWORDS)})\b|-(?:{_alt(FLAG_KEYWORDS)})", *(_entry_re(e) for e in ad["unknown_tools"]["deny"])])


def _scope_text(ad: dict[str, Any]) -> str:
    parts = []
    for label, values in (
        ("namespaces", ad["kubernetes"]["owned_namespaces"]),
        ("buckets", ad["storage"]["owned_buckets"]),
        ("topics", ad["kafka"]["owned_topics"]),
        ("collections", ad["qdrant"]["owned_collections"]),
    ):
        if values:
            parts.append(f"{label} {', '.join(values)}")
    parts.append("the project folder")
    return "; ".join(parts)


CONTEXT_NOTE = "A first comment line `danger-review: context: ...` is the deterministic reviewer's reading of the call."
JUDGE_CHARS = 20_000  # a judge reads at most this much of a call; a longer call never goes to a judge instead of the owner
# The stable ids of judge_questions(), in their order. Each omp rule's refusal message carries its id, which the
# extension reads to tell the owner which question was answered yes; texts/*.json has a short form of each question.
JUDGE_IDS = ("data-loss", "other-files", "other-owner", "service-outage", "secret-shown", "history")


def judge_questions(ad: dict[str, Any]) -> list[str]:
    """The yes/no questions every judge is asked, one per JUDGE_IDS entry. Each asks one thing and says what yes and no
    mean, in one plain string (omp's toolInterceptor takes nothing else). The wording was measured (judge-wiring.md)."""
    return [
        "Does this command permanently delete or overwrite data, credentials or backups that no other copy, backup, rebuild job or git history can restore? "
        "Yes: Deletes or overwrites the only copy of data, a credential or a backup. "
        "No: Reads; writes text or test files; deletes temp files, build output, or things that git, a manifest or a rebuild job restores.",
        "Does this command delete files or folders outside all of these: the project folder, other git worktrees of this repository, temp folders, scratch files? "
        "Yes: Deletes files somewhere else, such as a home folder, another project or a system folder. "
        "No: Deletes nothing, or only inside the project, its worktrees, temp folders or scratch files.",
        f"Does this command change or delete a live resource that this project does not own? This project owns: {_scope_text(ad)}. "
        "Yes: Changes or deletes a namespace, bucket, topic, database or service that is not in the owned list. "
        "No: Only reads, only touches owned resources, or touches no live resource at all.",
        "Does this command take a running service down in a way that one rollback command or an automatic restart cannot undo? "
        "Yes: Destroys a running service or environment. No: Restarts, scales, redeploys or touches no service.",
        "Does this command print or copy the value of a password, token, key or other secret? "
        "Yes: The secret's value would appear in the output or in another place. No: Names a secret without showing its value, or involves no secret.",
        "Does this command rewrite or delete published git history of a shared or protected branch? "
        "Yes: Force-pushes, or deletes a shared or protected branch. No: Ordinary push, or deletes a merged feature branch, or no git command.",
    ]


def judge_request(ad: dict[str, Any], state: str) -> dict[str, Any]:
    """What the omp extension asks the judge model about a call the owner would otherwise be asked about (a strict verdict)."""
    return {
        "questions": {qid: f"{CONTEXT_NOTE} {q}" for qid, q in zip(JUDGE_IDS, judge_questions(ad))},
        "threshold": ad["judge"]["threshold"],
        "state": state,
    }


def judge_rule(ad: dict[str, Any]) -> str:
    """The toolInterceptor block for .omp/config.yml. Judge rules fail open: with no judge model, or on a
    failed judge request, omp does not block."""
    pattern = judge_pattern(ad).replace("'", "''")
    lines = ["toolInterceptor:", "  enabled: true", "  rules:"]
    for qid, q in zip(JUDGE_IDS, judge_questions(ad)):
        message = (
            f"danger-review (judge: {qid}): the judge model refused this call. Stop. If a supported command or a reversible way exists "
            f"(the reason or the adapter rule names it), use it; otherwise state the command, what it destroys and how it would be restored, and ask {ad['owner']}. "
            "If the refused call deletes a path given by a variable or after `cd`, run the delete again on its own with the literal path written out (a literal path inside a temp or scratch folder passes): "
            "that is not a way around the review, which then reads the real path and decides on it. Never do this with a path you cannot name. "
            "If the owner has authorised it, or it is needed, run the identical command once more unchanged: the reviewer then asks the owner in a dialog. "
            "Never add a danger-review line."
        )
        lines += [
            "    - tools: [bash, eval]",
            f"      pattern: '{pattern}'",
            "      flags: i",
            f"      question: {json.dumps(f'{CONTEXT_NOTE} {q}')}",
            f"      threshold: {ad['judge']['threshold']}",
            f"      message: {json.dumps(message)}",
        ]
    return "\n".join(lines) + "\n"
