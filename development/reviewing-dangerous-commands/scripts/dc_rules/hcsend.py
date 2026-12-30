"""`hc send <terminal> <text>` (herdr-core) types a text into another terminal. When a coding agent receives it, the text
is a message, not a command: it is data to the rules, like the message of a commit. When a shell receives it, it runs.

Only hc knows which of the two it is, so `without_agent_messages` asks it (`hc get <terminal> --json`), and only for a
send whose reading in this shell is certain. Whatever is not certain keeps the text as it is, and every rule reads it."""

from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from functools import lru_cache
from typing import Any

from .git import quiet_run
from .shell import CD_WORDS, SKIP_FIRST, UNSURE_RE, plain_quoted, shell_words


SECONDS = 2  # one question to hc; no answer in time means no agent is known there
# `status.app` of `hc get`, which the program reports itself (OSC 7501; hc keeps no list of agents), and what the
# program in front of that terminal is then called: its name, or the script a JavaScript runtime runs
_CLAUDE = re.compile(r"(?:^|/)claude$|/@anthropic-ai/claude-code/")
AGENTS = {
    "omp": re.compile(r"(?:^|/)omp$|/@oh-my-pi/pi-coding-agent/"),
    "claude": _CLAUDE,
    "claude-code": _CLAUDE,
    "codex": re.compile(r"(?:^|/)codex$|/@openai/codex/"),
}
STATES = ("idle", "working", "done", "error")  # not `blocked`: an answer to a dialog is no message
_RUNTIMES = ("node", "bun", "deno")

_SEND_RE = re.compile(r"(?<![\w.-])hc(?:\.exe)?[ \t]+send(?![\w-])", re.I)
_HC_RE = re.compile(r"(?<![\w-])(?:hc|herdr-core)(?![\w-])", re.I)
_TERMINAL_RE = re.compile(r"(?:[A-Za-z0-9][\w.-]*/)?[A-Za-z0-9][\w.-]*", re.A)
_FLAGS, _VALUE_FLAGS = ("--wait", "--json"), ("--if", "--timeout")  # not --force, which may answer a dialog
_READS = ("get", "ls", "read")  # hc commands that leave the program in a terminal alone and end at once
_BEFORE = {*CD_WORDS, *SKIP_FIRST, "git", "gh", "date", "true"}  # what may run on the line before a send
_KUBECONFIG_RE = re.compile(r"KUBECONFIG=[\w./~:-]*", re.A)  # the one `export` that may: it means nothing to hc or a shell
_THEN_RE = re.compile(r"[ \t\r]*(?:(?:;|&&|\|\||\n)\s*)?")  # the send has ended before what follows starts
_REDIRECT_RE = re.compile(r"\d?>{1,2}(\S*)")
# PowerShell ends a string at a curly quote too, and takes `\"` for a backslash and the end of the string
_CLOSERS = {"'": re.compile("['\u2018-\u201b]"), '"': re.compile("[\"\u201c-\u201e]")}
_OUTSIDE_RE = re.compile("[;&|<>(){}\\n\\r'\"`$@#\u2018-\u201e]")
# what an agent runs itself: `!` (a shell command), `$` (Python in omp), `/name` (its own command, which may end it)
_RUNS_RE = re.compile(r"[!$]|/[\w:-]+(?:\s|$)")


def terminal_facts(terminal: str) -> str | None:
    """What `hc get <terminal> --json` prints, or None when hc is missing, fails or does not answer in time."""
    program = shutil.which("hc")
    if not program or not os.path.isabs(program) or program.lower().endswith((".cmd", ".bat")):
        return None  # a relative one lies in the current folder, where the project could have put it
    # without the caller's address hc does not note that a parent has seen its child's news
    env = {k: v for k, v in os.environ.items() if k != "HC_TERMINAL_ID"}
    res = quiet_run([program, "get", terminal, "--json"], os.path.dirname(program), SECONDS, env)
    return res[1] if res is not None and res[0] == 0 else None


def _program(path: Any) -> str:
    return re.sub(r"\.(?:exe|[cm]?js)$", "", str(path).replace("\\", "/").lower())


def _is_agent(facts: Any) -> bool:
    """A live terminal whose program reports itself as a known agent and is still the one in front. The report alone is
    not enough: on Windows hc keeps it after the agent ended and the shell is back."""
    if not isinstance(facts, dict) or facts.get("state") != "live":
        return False
    status, front = facts.get("status"), facts.get("foreground")
    if not isinstance(status, dict) or not isinstance(front, dict) or status.get("state") not in STATES:
        return False
    agent, argv = AGENTS.get(str(status.get("app"))), front.get("argv")
    if agent is None or not isinstance(argv, list):
        return False
    name = _program(front.get("name")).rsplit("/", 1)[-1]
    if name in ("herdr-core", "hc"):
        return argv[1:2] == ["__resume"]  # hc's own helper, there as long as the agent it brought back
    if name in _RUNTIMES:
        script = next((a for a in argv[1:] if not str(a).startswith("-")), "")
        return agent.search(_program(script)) is not None
    return agent.search(name) is not None


@lru_cache(maxsize=32)
def _receives_messages(terminal: str) -> bool:
    try:
        return _is_agent(json.loads(terminal_facts(terminal) or "null"))
    except ValueError:
        return False


def forget() -> None:
    """Ask hc again: an agent ends between two calls."""
    _receives_messages.cache_clear()


def _is_message(word: str) -> bool:
    """The word is one text that no shell expands or ends early, and nothing in it is a command to the agent. Every line
    counts: a program that did not ask for bracketed paste gets each as an input of its own."""
    if re.fullmatch(r"[A-Za-z0-9][\w.-]*", word, re.A):
        return True
    if not plain_quoted(word):
        return False
    inner = word[1:-1]
    if any(_OUTSIDE_RE.search(part) for part in _CLOSERS[word[0]].split(inner)[1::2]):
        return False
    if any(unicodedata.category(c) == "Cc" and c not in "\t\r\n" for c in inner):
        return False
    for line in inner.splitlines():
        start = next((i for i, c in enumerate(line) if unicodedata.category(c)[0] not in "CZ"), len(line))
        if _RUNS_RE.match(line, start):
            return False
    return True


def _words(text: str) -> list[tuple[int, int, bool]]:
    """shell_words with `2>&1` and `&>x` as one word each."""
    out: list[tuple[int, int, bool]] = []
    joined = False
    for start, end, operator in shell_words(text):
        if operator and text[start] == "&" and out and not out[-1][2] and out[-1][1] == start and text[start - 1] in "<>":
            out[-1] = (out[-1][0], end, False)
            joined = True
            continue
        if joined and not operator and out[-1][1] == start:
            out[-1] = (out[-1][0], end, False)
        else:
            out.append((start, end, operator))
        joined = False
    return out


def _commands(text: str) -> list[list[tuple[int, int]]]:
    """The spans of the words of every command of text."""
    out: list[list[tuple[int, int]]] = [[]]
    for start, end, operator in _words(text):
        if not operator:
            out[-1].append((start, end))
        elif out[-1]:
            out.append([])
    return [c for c in out if c]


def _message_of(raws: list[str]) -> tuple[str, int] | None:
    """(terminal, index of the text) of the words of a `hc send` whose every word is understood, else None."""
    plain: list[int] = []
    i = 2
    while i < len(raws):
        redirect = _REDIRECT_RE.fullmatch(raws[i])
        flag, _, value = raws[i].partition("=")
        if redirect:
            i += 1 if redirect.group(1) else 2
        elif raws[i] in _FLAGS:
            i += 1
        elif flag in _VALUE_FLAGS:
            value = value if "=" in raws[i] else "".join(raws[i + 1 : i + 2])
            if not re.fullmatch(r"\w+", value, re.A):
                return None
            i += 1 if "=" in raws[i] else 2
        elif raws[i].lstrip("\"'").startswith("-"):
            return None
        else:
            plain.append(i)
            i += 1
    if len(plain) != 2:
        return None
    first = raws[plain[0]]
    terminal = first[1:-1] if plain_quoted(first) else first
    return (terminal, plain[1]) if _TERMINAL_RE.fullmatch(terminal) and _is_message(raws[plain[1]]) else None


def without_agent_messages(text: str) -> str:
    """text with the message of every `hc send` that a coding agent receives emptied (its line breaks stay, so the lines
    keep their numbers); text itself when there is none. The line is read from its start up to the first command that
    could end the agent, change what `hc` means or hide where a text ends; nothing from there on is emptied."""
    if not _SEND_RE.search(text):
        return text
    commands = _commands(text)
    raws = [[text[a:b] for a, b in c] for c in commands]

    def ended(k: int) -> bool:
        """Command k, with the readers its output is piped into, ends before the command after it starts."""
        while True:
            gap = text[commands[k][-1][1] : commands[k + 1][0][0] if k + 1 < len(commands) else len(text)]
            if _THEN_RE.fullmatch(gap):
                return True
            k += 1
            if gap.strip() != "|" or k == len(commands) or raws[k][0] not in SKIP_FIRST:
                return False

    out: list[str] = []
    done = 0
    for k, (spans, words) in enumerate(zip(commands, raws)):
        first = re.sub(r"\.exe$", "", words[0].lower())
        if first != "hc":
            exported = first == "export" and len(words) == 2 and _KUBECONFIG_RE.fullmatch(words[1])
            if not (first in _BEFORE or exported) or any(_HC_RE.search(w) for w in words):
                break
            continue
        if words[1:2] != ["send"]:
            if len(words) > 1 and words[1] in _READS:
                continue
            break
        found = _message_of(words)
        if found is None or not ended(k):
            break
        start, end = spans[found[1]]
        if UNSURE_RE.search(text[done:start]) or not _receives_messages(found[0]):
            break
        out += [text[done:start], "'", "\n" * text.count("\n", start, end), "'"]
        done = end
        if "--wait" in words:  # the agent may have ended when the next command starts
            break
    return "".join(out) + text[done:] if out else text
