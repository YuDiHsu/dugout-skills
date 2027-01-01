"""Tools the other rules do not model: the delete-word review and the adapter's unknown_tools lists."""

from __future__ import annotations

import re
from typing import Any

from .core import Finding
from .shell import CD_WORDS, KEYWORDS, LIST_WORD_RE, SHELLS, SKIP_FIRST, TOK_RE, WRAPPERS, _command_start, _quoted, _tool_name, _value_flag, split_segments, without_redirects


# A command whose tool the rules above do not model is read by its words. Only a word in verb position
# counts: a keyword standing alone (`destroy`, `FLUSHALL`), a hyphenated verb whose first part is the keyword
# and whose other parts are letters (`terminate-instances`, `delete-stack`, `force-delete`), or a flag
# (`--purge`, `--remove-orphans`, `-destroy`). A keyword inside a name is data: not first (`vec-drop`), or next
# to digits (`drop-001`); so is a hyphenated word right after a flag, read as that flag's value
# (`--run-id drop-001`, `--name purge-old`). A keyword alone after a flag still counts, because the flag
# may be a switch (`mytool --verbose purge`). `force` counts only as a flag (`--force`, `-Force`) or joined
# to a delete word (`force-delete`). `-f` alone does not count (file or follow in many tools); next to a
# delete word the word decides. Quoted text, paths and file names are data, not verbs.
# A strong word names an irreversible wipe in nearly every tool that uses it, so the owner decides (`ask`)
# whatever a judge would score. In a flag it is strong only as the first
# part (`--purge`, `-destroy`), so `--cap-drop` stays weak; `force` joined to a delete word in one token
# (`--force-delete`) is strong too. A weak word is routine in many tools (`docker rm`, `pip uninstall`,
# `curl -X DELETE`, `--overwrite`) and goes to the judge. Bare `--force` is weak.
STRONG_KEYWORDS = (
    "destroy", "purge", "wipe", "drop", "truncate", "nuke", "shred", "erase", "flushall", "flushdb", "terminate",
)
WEAK_KEYWORDS = (
    "delete", "del", "rm", "rmdir", "rmi", "remove", "uninstall", "prune", "reset", "flush", "deregister",
    "unregister", "revoke", "overwrite",
)
UNKNOWN_KEYWORDS = STRONG_KEYWORDS + WEAK_KEYWORDS
# strong words that are programs of their own; `drop` starts a line of SQL, the files of `truncate` follow the path rules (fs)
WIPE_PROGRAMS = tuple(w for w in STRONG_KEYWORDS if w not in ("drop", "truncate", "erase"))
FLAG_KEYWORDS = ("force",)
# tools whose every subcommand the rules above model; the keyword rule leaves them to those rules
KNOWN_TOOLS = frozenset({
    "kubectl", "oc", "helm", "git", "rm", "rmdir", "rd", "del", "erase", "remove-item", "ri", "find",
    "psql", "pg_dump", "pg_dumpall", "pg_restore", "mysql", "mysqldump", "mariadb", "sqlcmd", "sqlite3", "mongosh",
    "clickhouse-client", "duckdb", "kafka-topics", "kafka-configs", "kafka-delete-records", "kafka-console-producer",
    "kafka-console-consumer", "kafka-consumer-groups", "kafka-producer-perf-test",
})

# multi-purpose tools of which only these subcommands (the first word that is not a flag) are modelled;
# any other subcommand, such as `gcloud compute` or `aws ec2`, is read by its words
KNOWN_SUBCOMMANDS = {
    "aws": ("s3", "s3api"),
    "gcloud": ("storage",),
    "gsutil": ("rm", "rb", "rsync", "mb", "cp", "mv"),
    "mc": ("rm", "rb", "mv", "mirror", "cp", "mb"),
    "rclone": ("delete", "deletefile", "purge", "sync", "move", "copy", "copyto", "moveto"),
}

KEYWORD_TOKEN_RE = re.compile(r"-*([A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*)(?:=.*)?", re.S)


def _keyword(raw: str, after_flag: bool = False) -> tuple[str, bool] | None:
    """The delete or write word a bare argument carries in verb position and whether it is strong, or None.
    after_flag: the word before it is a flag that may take a value."""
    m = KEYWORD_TOKEN_RE.fullmatch(raw.rstrip(")"))
    if not m:
        return None
    parts = m.group(1).lower().split("-")
    if not raw.startswith("-"):
        forced = parts[0] == "force" and len(parts) > 1
        verb = parts[1:] if forced else parts
        if verb[0] not in UNKNOWN_KEYWORDS:
            return None  # not a verb, or the keyword sits inside a name (`vec-drop`)
        if len(parts) > 1 and (after_flag or not all(p.isalpha() for p in verb[1:])):
            return None  # a flag's value (`--run-id drop-001`) or a name with digits (`drop-001`)
        return verb[0], forced or verb[0] in STRONG_KEYWORDS
    forced = parts[0] == "force"
    hit = next((p for p in parts if p in STRONG_KEYWORDS), None)
    if hit and (forced or parts[0] in STRONG_KEYWORDS):
        return hit, True
    hit = hit or next((p for p in parts if p in WEAK_KEYWORDS), None)
    if hit:
        return hit, forced
    return ("force", False) if "force" in parts else None


def _listed(entries: list[str], head: list[str]) -> str | None:
    """The first adapter entry (`terraform destroy`) whose words start the command `head`."""
    for e in entries:
        words = e.lower().split()
        words[0] = _tool_name(words[0])
        if head[: len(words)] == words:
            return e
    return None


def _modelled(tool: str, rest: list[str]) -> bool:
    if tool in KNOWN_TOOLS or tool in SKIP_FIRST or tool in CD_WORDS:
        return True
    sub = next((r.lower() for r in rest if not r.startswith("-")), "")
    return sub in KNOWN_SUBCOMMANDS.get(tool, ())


def _command_lists(lists: dict[str, list[str]], errors: list[str]) -> None:
    for key, entries in lists.items():
        for i, e in enumerate(entries):
            where = f"unknown_tools.{key}[{i}]"
            words = e.split()
            if not all(LIST_WORD_RE.fullmatch(w) for w in words):
                errors.append(f"{where}: {e!r} must be plain command words such as \"terraform destroy\" (no quotes, operators, variables or regex)")
                continue
            first = _tool_name(words[0])
            if first in WRAPPERS or first in SKIP_FIRST or first in CD_WORDS:
                errors.append(f"{where}: {words[0]} is never the reviewed tool (a wrapper or a text-only command); name the command it runs")
            elif key == "allow" and first in KNOWN_TOOLS:
                errors.append(f"{where}: {words[0]} is reviewed by its own rules, which this list cannot lower; use a rules entry with decision allow")


def unknown_tool(seg: str, ad: dict[str, Any], depth: int = 0) -> list[Finding]:
    """Keyword review of one command segment, plus the adapter's unknown_tools lists: `deny` sends a
    command to the judge on every call, `allow` lets an unmodelled tool's delete words pass, strong ones
    too. A strong word that `allow` does not cover goes to the owner, which outranks `deny`'s judge."""
    raws = without_redirects([m.group(0) for m in TOK_RE.finditer(seg)])
    behind = next((k for k, r in enumerate(raws) if r not in KEYWORDS), 0)
    start = behind + _command_start(raws[behind:])
    if start < len(raws) and not _modelled(_tool_name(raws[start]), raws[start + 1 :]):
        i = start
    else:  # in front of a tool with rules of its own, or of a text that may go on to a shell, `do` itself is the tool
        i = _command_start(raws)
    if i >= len(raws):
        return []
    tool, rest = _tool_name(raws[i]), raws[i + 1 :]
    head = [tool, *(r.lower() for r in rest)]
    lists = ad["unknown_tools"]
    out: list[Finding] = []
    hit = _listed(lists["deny"], head)
    if hit:
        out.append(Finding("judge", "unknown-tools-deny", f"the adapter sends every `{hit}` command to the judge", tool))
    if tool in SHELLS:  # `bash -c "..."`, `cmd /c ...`, `pwsh -Command ...`: review the command it runs
        flag_start = ("-", "/") if tool in ("cmd", "powershell", "pwsh") else ("-",)
        for j, r in enumerate(rest):
            if not r.startswith(flag_start):
                break
            low = r.lower()
            if low in ("/c", "/k", "-c", "-command") or (tool not in ("cmd", "powershell", "pwsh") and re.fullmatch(r"-[a-z]*c", low)):
                payload = rest[j + 1 :]
                if payload and depth < 2:
                    text = payload[0][1:-1] if _quoted(payload[0]) else " ".join(payload)
                    for s in split_segments(text):
                        out += unknown_tool(s, ad, depth + 1)
                return out
    if tool == "ssh" and depth < 2:
        quoted = next((r for r in rest if _quoted(r)), None)
        if quoted:
            for s in split_segments(quoted[1:-1]):
                out += unknown_tool(s, ad, depth + 1)
    if _modelled(tool, rest) or _listed(lists["allow"], head):
        return out
    if tool == "gh" and any(a == "pr" and b == "merge" for a, b in zip(head[1:], head[2:])):
        # gh deletes the head branch only after the merge succeeded, and GitHub restores the head branch of a
        # closed pull request: the flag is not a delete word here
        rest = [r for r in rest if r.lower() != "-d" and not r.lower().startswith("--delete-branch")]
    if tool in WIPE_PROGRAMS:
        out.append(Finding("ask", "unknown-tool-strong-keyword", f"{tool} is a program that deletes for good by its name, which the owner decides", tool))
        return out
    weak = None
    after_flag = False
    for r in rest:
        if r.startswith("#"):
            break
        hit = _keyword(r, after_flag)
        after_flag = _value_flag(r)
        if hit and hit[1]:
            out.append(Finding("ask", "unknown-tool-strong-keyword", f"{tool} is a tool the reviewer does not model, and `{r}` reads as an irreversible delete ({hit[0]}), which the owner decides", tool))
            return out
        if hit and not weak:
            weak = (r, hit[0])
    if weak:
        out.append(Finding("judge", "unknown-tool-keyword", f"{tool} is a tool the reviewer does not model, and `{weak[0]}` reads as a delete or write ({weak[1]})", tool))
    return out
