"""The facts of the owner dialog: what the reviewer itself knows about a call that needs the owner. Display only:
nothing here decides, and no agent-facing text, log line, queue record or grant is built from it.

Fixed texts are interface labels only, one file per language in `texts/` (the answers decide whether a call runs, so
they never come from a model). The reasons are the reviewer's own English ones; an explanation in the owner's
language is written by a model at dialog time (explain.py). Everything quoted from the call is made harmless first
(`visible`): it cannot imitate a line of the dialog or hide characters. Every quoted part is held to a number of rows,
so a long call cannot push the findings out of view. Part of the classifier in danger_classify.py.

Order: the title, the model's explanation when there is one, every rule with its reasons, `use` and objects, the
triggering lines with number and total, the call, the title once more. Every finding is listed, so no one line reads
as the only risk. What is cut is counted. A triggering line beyond CALL_ROWS is still listed with the triggering
lines, and when only some findings have a proven line the dialog says so."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable

from .core import Finding, RANK


LABEL_LANGUAGES = ("en", "zh-TW")  # each has texts/<language>.json
TEXTS_DIR = Path(__file__).resolve().parent / "texts"
CALL_ROWS = 40  # rows of the quoted call; the rest is counted
OBJECTS_SHOWN = 10  # objects of one finding
OBJECT_ROWS = 3
REASONS_SHOWN = 5  # different reasons of one rule
REASON_ROWS = 4
SHOWN_LINES = 5  # triggering lines
LINE_ROWS = 4
FIRST_LINE_LIMIT = 300  # characters of the first line in the batch listing
WIDTH = 76  # quoted text is wrapped here, so a narrower dialog rarely wraps it again without the prefix
MARKS = ("\u2502 ", "\u2506 ")  # the first and a wrapped row of a quoted line
# A multi-line call is searched for its triggering lines only within these bounds; past them no line is named
SEARCH_LINES, SEARCH_CHARS, SEARCH_CANDIDATES, SEARCH_SECONDS = 200, 20_000, 20, 2.0
SEARCH_BY = 5.0  # seconds after the classifier began to read the call: the extension gives it 15 in all

# characters that take no room or render as blank and are not in a control or format category
_INVISIBLE = frozenset((0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x2800, 0x3164, 0xFFA0, *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)))
_HIDDEN_CATEGORIES = frozenset(("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp", "Zs"))
_TOKEN_RE = re.compile("[ \t\u3000]{17,}|\t{5,}|(?s:.)")  # a padding run, else one character


def _shown(token: str) -> str:
    if len(token) > 1:
        return f"\u27e8{len(token)} spaces\u27e9"
    if token == "\t":
        return "    "
    o = ord(token)
    if token != " " and o != 0x3000 and (o in _INVISIBLE or unicodedata.category(token) in _HIDDEN_CATEGORIES):
        return f"\u27e8U+{o:04X}\u27e9"
    return token


def visible(line: str) -> str:
    """One line of agent-controlled text: control, ANSI escape, bidirectional, zero-width and other invisible
    characters and unusual spaces appear as `<U+XXXX>` (in angle quotes), a long run of spaces as its length."""
    return "".join(_shown(m.group()) for m in _TOKEN_RE.finditer(line))


def _rows(line: str, indent: str, most: int, marks: tuple[str, str]) -> tuple[list[str], int]:
    """line as at most `most` quoted rows, and how many of its characters they hold."""
    rows: list[str] = []
    row: list[str] = []
    width, mark = 0, marks[0]
    for m in _TOKEN_RE.finditer(line):
        shown = _shown(m.group())
        w = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in shown)
        if width + w > WIDTH:
            rows.append(indent + mark + "".join(row))
            if len(rows) == most:
                return rows, m.start()
            row, width, mark = [], 0, marks[1]
        row.append(shown)
        width += w
    rows.append(indent + mark + "".join(row))
    return rows, len(line)


def quote(text: str, labels: dict[str, str], most: int, indent: str = "", marks: tuple[str, str] = MARKS) -> list[str]:
    """text with every line, and every wrapped row of it, marked as quoted, in at most `most` rows. A run of blank
    lines is one counted row; what does not fit is counted in a last row."""
    lines = text.split("\n")
    rows: list[str] = []
    i = offset = 0  # offset: the characters of text before lines[i]
    while i < len(lines):
        line = lines[i].removesuffix("\r")
        used = 0
        if len(rows) < most:
            if not line.strip(" \t\r"):
                end = i + 1
                while end < len(lines) and not lines[end].strip(" \t\r"):
                    end += 1
                if end - i > 1:
                    rows.append(indent + labels["blank"].format(count=end - i))
                    offset += sum(len(lines[k]) + 1 for k in range(i, end))
                    i = end
                    continue
            new, used = _rows(line, indent, most - len(rows), marks)
            rows += new
            if used >= len(line):
                offset += len(lines[i]) + 1
                i += 1
                continue
        if len(text) > offset + used:
            rows.append(indent + labels["cut"].format(lines=len(lines) - i, count=len(text) - offset - used))
        break
    return rows


def flat(text: str, limit: int = 0) -> str:
    """A text that is not quoted (a name, a project's sentence) as one line."""
    one = visible(" ".join(text.split()))
    return one[: limit - 3] + "..." if limit and len(one) > limit else one


def label_language(language: str) -> str:
    """The language of the fixed labels for a BCP 47 tag: its own file, else English."""
    return next((known for known in LABEL_LANGUAGES if known.lower() == language.lower()), "en")


def load_labels(language: str) -> dict[str, str]:
    return json.loads((TEXTS_DIR / f"{label_language(language)}.json").read_text(encoding="utf-8"))


def reason_of(f: Finding) -> str:
    """The finding's English reason without the rule's `use`, which is shown on its own."""
    return f.why.removesuffix(f". Use: {f.use}") if f.use else f.why


def _key(f: Finding) -> tuple[str, str, str, str]:
    return (f.decision, f.rule, f.why, f.obj)


def search_until(started: float) -> float:
    """The time.monotonic() at which the search for triggering lines stops, for a call whose reading began at started."""
    return min(time.monotonic() + SEARCH_SECONDS, started + SEARCH_BY)


def locate(tool: str, text: str, findings: list[Finding], scan: Callable[[str], list[Finding]], risky: re.Pattern[str], deadline: float) -> dict[tuple[str, str, str, str], list[int]]:
    """{finding: the 1-based lines that cause it}, only where that is proven with the reviewer's own reading: a line
    that gives the finding on its own, the whole text no longer giving it once every such line is blanked, and (with
    several) still giving it when only that line is left, so a line that is data (a here document for `cat`) is not
    named. A finding that needs more than one line, or a project hook's, gets no line. Nothing past `deadline`."""
    lines = text.split("\n")
    if len(lines) < 2 or len(lines) > SEARCH_LINES or len(text) > SEARCH_CHARS:
        return {}
    candidates = [i for i, line in enumerate(lines) if risky.search(line)]
    if not candidates or len(candidates) > SEARCH_CANDIDATES:
        return {}

    def found(source: str) -> set[tuple[str, str, str, str]]:
        if time.monotonic() > deadline:
            raise TimeoutError
        return {_key(f) for f in scan(source)}

    def without(blank: list[int]) -> str:
        out = list(lines)
        for i in blank:
            indent = out[i][: len(out[i]) - len(out[i].lstrip())]
            out[i] = indent + "pass" if indent else ""  # an indented Python line may not be empty
        return "\n".join(out)

    try:
        alone = {i: found(lines[i].strip()) for i in candidates}
        out: dict[tuple[str, str, str, str], list[int]] = {}
        for key in dict.fromkeys(_key(f) for f in findings):
            mine = [i for i in candidates if key in alone[i]]
            if not mine or key in found(without(mine)):
                continue
            if len(mine) > 1:
                mine = [i for i in mine if key in found(without([j for j in mine if j != i]))]
            if mine:
                out[key] = [i + 1 for i in mine]
        return out
    except TimeoutError:
        return {}


def items_of(findings: list[Finding], lines: dict[tuple[str, str, str, str], list[int]]) -> list[dict[str, Any]]:
    """One item per rule (and `use`): its decision, English reasons, objects and triggering lines."""
    items: dict[tuple[str, str], dict[str, Any]] = {}
    for f in findings:
        item = items.setdefault((f.rule, f.use), {"decision": f.decision, "rule": f.rule, "use": f.use, "reasons": [], "objects": [], "lines": [], "located": True})
        if RANK[f.decision] > RANK[item["decision"]]:
            item["decision"] = f.decision
        if reason_of(f) not in item["reasons"]:
            item["reasons"].append(reason_of(f))
        if f.obj and f.obj not in item["objects"]:
            item["objects"].append(f.obj)
        at = lines.get(_key(f))
        item["lines"] = sorted({*item["lines"], *(at or ())})
        item["located"] = item["located"] and bool(at)
    return list(items.values())


def one_row(text: str, marks: tuple[str, str]) -> tuple[str, bool]:
    """text as one quoted row, ending in an ellipsis when it does not fit, and whether it did not."""
    rows, used = _rows(text, "", 1, marks)
    return (rows[0], False) if used >= len(text) else (rows[0][:-1] + "\u2026", True)


def compose(items: list[dict[str, Any]], labels: dict[str, str], owner: str, tool: str, text: str, broken: bool = False) -> dict[str, Any]:
    """The dialog data: `title`, `findings` (every item, then the triggering lines), `call` (the quoted call, then the
    title again), `summary` and `first` (the batch listing), the `labels` the extension needs, and `items` (for the
    Claude Code hook, which adds its own). `broken`: the review itself failed, and the title and first line say so."""
    items = sorted(items, key=lambda i: -RANK[i["decision"]])
    rules = flat(items[0]["rule"], 60) + (f" +{len(items) - 1}" if len(items) > 1 else "")
    title = labels["broken_title" if broken else "needs"].format(owner=flat(owner, 80), rules=rules)
    blocks: list[str] = [labels["broken"]] if broken else []
    summary: list[str] = []
    for item in items:
        name = labels["rule"].format(rule=flat(item["rule"], 80))
        use = visible(" ".join(item["use"].splitlines()))
        rows = [f"\u25a0 {name}", f"  {labels['original']}"]
        for reason in item["reasons"][:REASONS_SHOWN]:
            rows += quote(reason, labels, REASON_ROWS, "  ")
        if len(item["reasons"]) > REASONS_SHOWN:
            rows.append(f"  {labels['reasons_more'].format(count=len(item['reasons']) - REASONS_SHOWN)}")
        if use:
            rows.append(f"  {labels['use']}{use}")
        objects = ""
        if item["objects"]:
            rows.append(f"  {labels['objects']}")
            for obj in item["objects"][:OBJECTS_SHOWN]:
                rows += quote(obj, labels, OBJECT_ROWS, "  ")
            names = flat(", ".join(item["objects"][:OBJECTS_SHOWN]), 200)
            if len(item["objects"]) > OBJECTS_SHOWN:
                more = labels["objects_more"].format(count=len(item["objects"]) - OBJECTS_SHOWN)
                rows.append(f"  {more}")
                names += f" {more}"
            objects = labels["summary_objects"].format(objects=names)
        blocks.append("\n".join(rows))
        entry = labels["summary"].format(title=name, objects=objects, why=flat(item["reasons"][0], 200))
        if len(item["reasons"]) > 1:
            entry += f" (+{len(item['reasons']) - 1})"
        summary.append(f"{entry} {labels['use']}{use}" if use else entry)

    lines = text.split("\n")
    at = sorted({n for item in items for n in item["lines"]})
    if at:
        rows = [labels["lines_head"]]
        for n in at[:SHOWN_LINES]:
            rows.append(labels["line_no"].format(n=n, total=len(lines)))
            rows += quote(lines[n - 1].rstrip("\r"), labels, LINE_ROWS)
        if len(at) > SHOWN_LINES:
            rows.append(labels["lines_more"].format(count=len(at) - SHOWN_LINES))
        if not all(item["located"] for item in items):
            rows.append(labels["lines_unknown"])
        blocks.append("\n".join(rows))

    call = [labels["call_head"].format(tool=tool, lines=len(lines), chars=len(text)), *quote(text, labels, CALL_ROWS), "", title]
    first = lines[0].rstrip("\r")
    head = quote(first[:FIRST_LINE_LIMIT], labels, CALL_ROWS, "    ")
    if len(first) > FIRST_LINE_LIMIT:
        head.append("    " + labels["cut"].format(lines=1, count=len(first) - FIRST_LINE_LIMIT))
    return {
        "title": title,
        "findings": "\n\n".join(blocks),
        "call": "\n".join(call),
        "summary": summary,
        "first": "\n".join(head),
        "labels": labels,
        "items": items,
    }
