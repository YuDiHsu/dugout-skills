"""`hc send <terminal> <text>` (herdr-core) types a text into another terminal, `hc keys` presses keys there. When a coding
agent of this project receives a text, it is a message, not a command: data to the rules, like the message of a commit.
When a shell receives it, it runs. Keys can answer the dialog in which another session asks the owner.

Only hc knows what is in a terminal, so it is asked (`hc get <terminal> --json`):
  without_agent_messages  takes messages out of a call, only where the reading of the call is certain; whatever is not
                          certain keeps the text as it is, and every rule reads it
  calls_of                the `hc` calls of a text that reach the program in another terminal, for the two below
  typed                   the texts among them that a shell runs there, to be reviewed as commands
  answers                 the finding for one that may answer a dialog there"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from .commands import program, read
from .core import Finding
from .git import quiet_run
from .shell import CD_WORDS, SKIP_FIRST, UNSURE_RE, plain_quoted, shell_words
from .textargs import PRINTERS
from .worktrees import in_repository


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
_SECONDS_RE = re.compile(r"\d+(?:\.\d+)?[smh]?", re.A)  # of `timeout 40 hc send ...`
_THEN_RE = re.compile(r"[ \t\r]*(?:(?:;|&&|\|\||\n)\s*)?")  # the send has ended before what follows starts
_REDIRECT_RE = re.compile(r"\d?>{1,2}(\S*)")
# PowerShell ends a string at a curly quote too, and takes `\"` for a backslash and the end of the string
_CLOSERS = {"'": re.compile("['\u2018-\u201b]"), '"': re.compile("[\"\u201c-\u201e]")}
_OUTSIDE_RE = re.compile("[;&|<>(){}\\n\\r'\"`$@#\u2018-\u201e]")
# what an agent runs itself: `!` (a shell command), `$` (Python in omp), `/name` (its own command, which may end it)
_RUNS_RE = re.compile(r"[!$]|/[\w:-]+(?:\s|$)|(?:exit|quit|logout|bye|:q|:q!|:qa|:qa!|:wq|:x)\s*$", re.I)
_CLI = ("hc", "herdr-core")  # two names of one program
_TYPES = ("send", "keys", "connect")  # hc commands that can type: `connect` is the whole API over standard input
_STOP_KEYS = ("esc", "escape", "ctrl+c")  # keys that answer no dialog with yes
# in code: a string, and `"hc", ["keys", ...` or `["hc", "keys", ...` as arguments
_STRING_RE = re.compile(r"\"((?:[^\"\\\n]|\\.)*)\"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`")
_ARGV_RE = re.compile(r"([\"'`])[^\"'`\n]*?(?<![\w-])(?:hc|herdr-core)(?:\.exe)?\1\s*,\s*\[?([^\])]*)", re.I)
# another session of hc, or another machine, than the one that is asked here
_OTHER_HC_RE = re.compile(r"\bHC_\w+[\"']?\s*=|(?<![\w-])(?:ssh|plink|mosh|wsl)(?:\.exe)?\s|\s--on[\s=]", re.I)
# time passes before a later command of the line: what hc says now is not what is true then
_LATER_RE = re.compile(r"(?:^|[;&|(\n])\s*(?:sleep|start-sleep|wait|while|until|for|foreach|watch)\b|(?<![\w-])hc(?:\.exe)?[ \t]+(?:wait|run|interrupt)\b", re.I)


class Call(NamedTuple):
    verb: str        # one of _TYPES
    terminal: str    # "" when none is written
    rest: list[str]  # the text or the keys
    force: bool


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


@lru_cache(maxsize=32)
def _facts(terminal: str) -> dict[str, Any] | None:
    """What hc says about a terminal; None when it says nothing that can be read."""
    if not _TERMINAL_RE.fullmatch(terminal):
        return None
    try:
        facts = json.loads(terminal_facts(terminal) or "null")
    except ValueError:
        return None
    return facts if isinstance(facts, dict) and facts.get("state") in ("live", "finished") else None


def forget() -> None:
    """Ask hc again: an agent ends between two calls."""
    _facts.cache_clear()


def _front(facts: dict[str, Any]) -> dict[str, Any]:
    front = facts.get("foreground")
    return front if isinstance(front, dict) and isinstance(front.get("argv"), list) else {"argv": []}


def _in_front(facts: dict[str, Any], agent: re.Pattern[str]) -> bool:
    argv = _front(facts)["argv"]
    name = _program(_front(facts).get("name", "")).rsplit("/", 1)[-1]
    if name in _CLI:
        return argv[1:2] == ["__resume"]  # hc's own helper, there as long as the agent it brought back
    if name in _RUNTIMES:
        script = next((a for a in argv[1:] if not str(a).startswith("-")), "")
        return agent.search(_program(script)) is not None
    return agent.search(name) is not None


def _status(facts: dict[str, Any]) -> dict[str, Any]:
    status = facts.get("status")
    return status if isinstance(status, dict) else {}


def _is_agent(facts: dict[str, Any]) -> bool:
    """The program reports itself as a known agent and is still the one in front. The report alone is not enough: on
    Windows hc keeps it after the agent ended and the shell is back."""
    agent = AGENTS.get(str(_status(facts).get("app")))
    return agent is not None and _in_front(facts, agent)


def _folder(facts: dict[str, Any]) -> str:
    """The folder the program in front works in, else the one the terminal was started in; "" when neither is known."""
    folder = _front(facts).get("cwd") or facts.get("cwd")
    return folder if isinstance(folder, str) and os.path.isabs(folder) else ""


def _receives_messages(terminal: str, root: Path) -> bool:
    """A live agent of this project that is not waiting for an answer. A folder on another machine says nothing here."""
    facts = _facts(terminal)
    if facts is None or "/" in terminal or facts["state"] != "live" or not _is_agent(facts):
        return False
    return _status(facts).get("state") in STATES and bool(_folder(facts)) and in_repository(_folder(facts), str(root))


def _may_be_blocked(terminal: str) -> bool:
    """The program there waits for an answer, or hc cannot say that it does not. A program that never reports has no
    dialog hc knows of; a known agent that does not report may have one."""
    facts = _facts(terminal)
    if facts is None:
        return True
    if facts["state"] != "live":
        return False
    records = facts.get("records")
    states = [r.get("state") for r in (_status(facts), *(records.values() if isinstance(records, dict) else ())) if isinstance(r, dict)]
    return "blocked" in states or (not _status(facts) and any(_in_front(facts, agent) for agent in AGENTS.values()))


def _value(raw: str) -> str:
    """A word as a POSIX shell passes it on: quotes and escapes taken away, variables and substitutions left as written."""
    out: list[str] = []
    i = 0
    while i < len(raw):
        c = raw[i]
        if c == "$" and raw[i + 1 : i + 2] == "'":
            end = i + 2
            while end < len(raw) and raw[end] != "'":
                end += 2 if raw[end] == "\\" else 1
            body = raw[i + 2 : end]
            try:
                out.append(body.encode("latin-1", "backslashreplace").decode("unicode_escape"))
            except UnicodeDecodeError:
                out.append(body)
            i = end + 1
        elif c == "'":
            end = raw.find("'", i + 1)
            end = len(raw) if end < 0 else end
            out.append(raw[i + 1 : end])
            i = end + 1
        elif c == '"':
            i += 1
            while i < len(raw) and raw[i] != '"':
                if raw[i] == "\\" and raw[i + 1 : i + 2] in ('"', "\\", "$", "`", "\n"):
                    i += 1
                    if raw[i] == "\n":
                        i += 1
                        continue
                out.append(raw[i])
                i += 1
            i += 1
        elif c == "\\":
            out.append(raw[i + 1 : i + 2].replace("\n", ""))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def calls_of(texts: list[str], depth: int = 0) -> list[Call]:
    """Every `hc send|keys|connect` the command texts start, behind wrappers and other programs too, as in
    `hc exec hc keys t1 enter`."""
    out: list[Call] = []
    for text in texts if depth < 4 else ():
        if not _HC_RE.search(text) or not any(verb in text for verb in _TYPES):
            continue
        found = read(text)
        for command in found.commands:
            if program(command.words[0]) not in (*SKIP_FIRST, "git", "gh"):
                out += _calls_in(command.words, depth)
        for source in found.code:
            out += calls_of(code_commands(source), depth + 1)
    return out


def _calls_in(words: list[str], depth: int) -> list[Call]:
    for k, word in enumerate(words[:-1]):
        if program(word) not in _CLI:
            continue
        values = [_value(w) for w in words[k + 1 :]]
        verb = next((v for v in values if not v.startswith("-")), "")
        if verb in ("run", "exec"):  # a command line in one word
            inner = calls_of([v for v in values if re.search(r"\s", v)], depth + 1)
            if inner:
                return inner
        if verb not in _TYPES or "--help" in values or "-h" in values:
            continue
        plain: list[str] = []
        rest = iter(values[values.index(verb) + 1 :])
        literal = False
        for value in rest:
            if literal or not value.startswith("-") or value == "-":
                plain.append(value)
            elif value == "--":
                literal = True
            elif value in _VALUE_FLAGS:
                next(rest, None)
        return [Call(verb, plain[0] if plain else "", plain[1:], "--force" in values)]
    return []


def code_commands(source: str) -> list[str]:
    """The command texts with `hc` in code no view could be made of: its strings, its argument lists and the lines that
    are a command themselves (`!hc ...`, a `%%bash` cell)."""
    if not _HC_RE.search(source):
        return []

    def strings(text: str) -> list[str]:
        return [next((g for g in m.groups() if g is not None), "") for m in _STRING_RE.finditer(text)]

    out = [re.sub(r"\\([\"'`])", r"\1", s) for s in strings(source) if _HC_RE.search(s) and re.search(r"\s", s)]
    out += [shlex.join(["hc", *strings(m.group(2))]) for m in _ARGV_RE.finditer(source)]
    return out + [line.lstrip(" \t!") for line in source.splitlines() if re.match(r"\s*!*\s*(?:hc|herdr-core)(?:\.exe)?\s", line, re.I)]


def _bang(text: str) -> str:
    """What an agent runs in its shell of a text it is sent: from the first line that starts with `!` on."""
    lines = text.splitlines()
    for k, line in enumerate(lines):
        start = next((i for i, c in enumerate(line) if unicodedata.category(c)[0] not in "CZ"), len(line))
        if line[start : start + 1] == "!":
            return "\n".join([line[start:].lstrip("!"), *(re.sub(r"^\s*!+", "", x) for x in lines[k + 1 :])])
    return ""


def typed(calls: list[Call]) -> list[tuple[str, str, bool]]:
    """(command text, terminal, always) of every `hc send`: a text that a shell gets runs there (only `if` runs_in_shell
    says so), and what follows a `!` is run by an agent and changes nothing for a shell (always)."""
    out: list[tuple[str, str, bool]] = []
    for call in calls:
        message = " ".join(call.rest) if call.verb == "send" else ""
        bang = _bang(message)
        if bang:
            out.append((bang, call.terminal, True))
        if message:
            out.append((message, call.terminal, False))
    return out


def runs_in_shell(terminal: str) -> bool:
    """hc says that the terminal is live and no known agent is in front of it."""
    facts = _facts(terminal)
    return facts is not None and facts["state"] == "live" and not _is_agent(facts)


def folder_of(terminal: str) -> str:
    """The folder a command typed into the terminal starts in; "" when it is not known or on another machine."""
    facts = _facts(terminal)
    return _folder(facts) if facts and "/" not in terminal else ""


def same_terminal(one: str, other: str) -> bool:
    """Two words for one terminal: it has an address and may have a name."""
    addresses = [(_facts(t) or {}).get("address") for t in (one, other)] if one != other else [""]
    return None not in addresses and len(set(addresses)) == 1


def answers(calls: list[Call], text: str) -> list[Finding]:
    """The `ask` for keys, or a text sent with --force, that may answer a dialog in another terminal. An agent there may
    have come to a dialog by the time a later command of text types, so then it counts as waiting."""
    for k, call in enumerate(calls):
        if (call.verb == "send" and not call.force) or (call.verb == "keys" and call.rest and all(key.lower() in _STOP_KEYS for key in call.rest)):
            continue
        facts = _facts(call.terminal)
        later = facts is not None and facts["state"] == "live" and bool(_status(facts)) and (k > 0 or _LATER_RE.search(text, 0, text.rfind(call.verb)) is not None)
        if later or _OTHER_HC_RE.search(text) or _may_be_blocked(call.terminal):
            return [Finding(
                "ask", "hc-answers-dialog",
                f"`hc {call.verb}` types into terminal {call.terminal or '(not named)'}, whose program waits for an answer, may wait by then, or whose status cannot be read: "
                "it could answer a question another session asks the owner, which only the owner does",
            )]
    return []


def _is_message(word: str) -> bool:
    """The word is one text that no shell expands or ends early, and nothing in it is a command to the agent. Every line
    counts: a program that did not ask for bracketed paste gets each as an input of its own."""
    if re.fullmatch(r"[A-Za-z0-9][\w.-]*", word, re.A):
        return _RUNS_RE.match(word) is None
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


def without_agent_messages(text: str, root: Path) -> str:
    """text with the message of every `hc send` that a coding agent of the project in root receives emptied (its line
    breaks stay, so the lines keep their numbers); text itself when there is none. The line is read from its start up to
    the first command that could end the agent, change what `hc` means or hide where a text ends; nothing from there on
    is emptied, and of several sends to one terminal only the first is: it may have ended the agent."""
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
            if gap.strip() != "|" or k == len(commands) or raws[k][0] not in SKIP_FIRST | PRINTERS:
                return False

    out: list[str] = []
    done = 0
    sent: set[str] = set()
    for k, (spans, words) in enumerate(zip(commands, raws)):
        if words[0] == "timeout" and len(words) > 2 and _SECONDS_RE.fullmatch(words[1]):
            spans, words = spans[2:], words[2:]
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
        if UNSURE_RE.search(text[done:start]) or not _receives_messages(found[0], root):
            break
        address = str((_facts(found[0]) or {}).get("address"))  # a terminal has a name too
        if address in sent:
            break
        sent.add(address)
        out += [text[done:start], "'", "\n" * text.count("\n", start, end), "'"]
        done = end
        if "--wait" in words:  # the agent may have ended when the next command starts
            break
    return "".join(out) + text[done:] if out else text
