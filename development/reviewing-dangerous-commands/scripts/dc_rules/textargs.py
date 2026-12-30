"""Arguments that are text to the program they are given to: what `grep`, `rg`, `git grep` and `ast-grep` search for, and the
texts of a replacement made by `sd` or a plain perl `s///`. They are emptied before a rule, a project rule or the project
hook reads the call, like the message of a commit.

Everything here is an allow list: a program, an option or a neighbour in the call that is not named keeps the text as it
is, so nothing depends on knowing every way to run a string. Read for bash only (see `classify`, `other_shell`): in
PowerShell and cmd a quoted text ends elsewhere."""

from __future__ import annotations

import re
from typing import NamedTuple

from .shell import CD_WORDS, REDIRECT_WORD_RE, UNSURE_RE, plain_quoted, shell_words


class Tool(NamedTuple):
    switches: str               # one-letter options without a value
    values: str                 # one-letter options that take one
    long_switches: frozenset[str]
    long_values: frozenset[str]
    texts: tuple[str, ...]      # the options whose value is text
    files: tuple[str, ...]      # the options that read the texts from a file
    plain: int                  # how many plain words are text when none of `texts` and `files` is given


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


_CONTEXT = "after-context before-context context max-count"
_GREP = Tool(
    "abcEFGHhIiLlnoPqRrsTUVvwxyZz0123456789", "ABCDdefm",
    _names("extended-regexp fixed-strings basic-regexp perl-regexp ignore-case no-ignore-case word-regexp line-regexp no-messages invert-match line-number with-filename no-filename"
           " only-matching quiet silent text recursive dereference-recursive files-without-match files-with-matches count initial-tab null color colour"),
    _names(f"{_CONTEXT} regexp file include exclude exclude-from exclude-dir label binary-files devices directories color colour"),
    ("-e", "--regexp"), ("-f", "--file"), 1,
)
_RG = Tool(
    "aFhHiIlLnNopPqsSuUvVwxc0.", "ABCEMTdefgjmrt",  # not -z, which starts another program
    _names("text fixed-strings with-filename no-filename ignore-case case-sensitive smart-case files-with-matches files-without-match line-number no-line-number only-matching"
           " pcre2 quiet follow unrestricted multiline multiline-dotall invert-match word-regexp line-regexp count count-matches null hidden no-ignore no-ignore-vcs no-ignore-parent"
           " no-messages no-heading heading no-config json stats trim vimgrep pretty column no-column crlf passthru"),
    _names(f"{_CONTEXT} regexp file glob iglob type type-not max-depth max-columns max-filesize sort sortr replace threads encoding color"),
    ("-e", "--regexp"), ("-f", "--file"), 1,
)
_GIT_GREP = Tool(
    "aIiwvhHEGPFnlLzcorpqW0123456789", "ABCefm",  # not -O, which starts a pager
    _names("cached untracked no-index no-exclude-standard exclude-standard text ignore-case word-regexp invert-match full-name extended-regexp basic-regexp perl-regexp fixed-strings"
           " line-number column files-with-matches name-only files-without-match null count only-matching show-function function-context quiet heading break all-match and or not color no-color"),
    _names(f"{_CONTEXT} max-depth threads color"),
    ("-e",), ("-f",), 1,
)
_AST_GREP = Tool("", "plCAB", _names("json"), _names("pattern lang globs strictness selector json color after before context"), ("-p", "--pattern"), (), 0)
_SD = Tool("FspA", "fn", _names("fixed-strings string-mode preview across"), _names("flags max-replacements"), (), (), 2)
SEARCHES = {"grep": _GREP, "egrep": _GREP, "fgrep": _GREP, "rg": _RG, "ast-grep": _AST_GREP}

# what may read the output of a search: programs that only print, with options that write no file
_PRINTERS = frozenset(("head", "tail", "wc", "cut", "tr", "cat", "nl"))
_SORTERS = ("sort", "uniq")
_SORT_FLAG_RE = re.compile(r"-[bcdfghinruVkt0-9,.]+")
# what may run before a search: it cannot change what the name `grep` means in this shell
_BEFORE = _PRINTERS | _names("ls echo printf sed awk which where date true pwd git gh sort uniq") | frozenset(CD_WORDS)
# what else may be in a call that edits a file: nothing here can run what was written
_BESIDE = _PRINTERS | _names("ls echo date true pwd") | frozenset(CD_WORDS)

_BARE_RE = re.compile(r"[\w./:,@%+^=-]+")
_PERL_FLAG_RE = re.compile(r"-(?:0[0-7]*|[pnlw])*(?:i(?:\.\w+)?)?")
_PERL_SCRIPT_FLAG_RE = re.compile(r"-(?:0[0-7]*|[pnlw])*e")
# `$1` and an end anchor are text; any other `$` or `@` may be an expression, which perl runs
_PERL_PART = r"(?:[^\\$@%(d)s]|\\.|\$(?=\d(?![\d\[{-]))|\$(?=\d\d(?![\d\[{-]))|\$(?=[)|%(d)s]))*"
_PERL_STATEMENT = "|".join(
    rf"s{d}{part}{d}{part}{d}[gimsxroaul]*|(?:tr|y){d}{part}{d}{part}{d}[cdsr]*"
    for d, part in ((d, _PERL_PART % {"d": d}) for d in ("/", "#", "!", ","))
)
_PERL_TEXT_RE = re.compile(rf"\s*(?:{_PERL_STATEMENT})(?:\s*;\s*(?:{_PERL_STATEMENT}))*\s*;?\s*", re.S)
_PERL_CODE_RE = re.compile(r"\([?*]+\{")  # `(?{ code })` in a pattern

_TRIGGER_RE = re.compile(r"(?<![\w./\\-])(?:[ef]?grep|rg|ast-grep|sd|perl)(?![\w-])")


def _commands(text: str) -> list[tuple[list[tuple[int, int]], str]]:
    """(the spans of a command's words, the operator after it) of every command of text."""
    out: list[tuple[list[tuple[int, int]], str]] = []
    spans: list[tuple[int, int]] = []
    for start, end, operator in shell_words(re.sub(r"(?<=[<>])&|&(?=>)", "_", text)):  # `2>&1` is one word
        if not operator:
            spans.append((start, end))
            continue
        if spans:
            out.append((spans, ""))
            spans = []
        if out:
            out[-1] = (out[-1][0], out[-1][1] + text[start])
    if spans:
        out.append((spans, ""))
    return out


def _texts(words: list[str], tool: Tool) -> list[int] | None:
    """The indexes of the words that are text to the program words[0]; None when an option, or a word that may turn into
    one, is not known."""
    plain: list[int] = []
    given: list[int] = []
    named = ended = False
    i = 1
    while i < len(words):
        w = words[i]
        redirect = REDIRECT_WORD_RE.fullmatch(w)
        if redirect:
            i += 1 if redirect.group(1) else 2
            continue
        open_part = re.sub(r"'[^']*'", "", w)
        if (
            re.search(r"[$`]", open_part) or "{" in re.sub(r"\"[^\"]*\"", "", open_part)
            or w[0] == "\\" or (w[0] != "-" and re.sub(r"[\"']", "", w)[:1] == "-")
        ):
            return None  # the shell may make an option of it
        if ended or not w.startswith("-") or w == "-":
            plain.append(i)
            i += 1
            continue
        name, eq, _ = w.partition("=")
        if w == "--":
            ended = True
        elif w.startswith("--"):
            if eq or name[2:] not in tool.long_switches:
                if name[2:] not in tool.long_values:
                    return None
                named = named or name in tool.texts or name in tool.files
                if not eq:
                    i += 1
                    given += [i] if name in tool.texts else []
        else:
            letters = w[1:]
            at = next((k for k, c in enumerate(letters) if c not in tool.switches), None)
            if at is not None:
                if letters[at] not in tool.values:
                    return None
                text = f"-{letters[at]}" in tool.texts
                named = named or text or f"-{letters[at]}" in tool.files
                if at == len(letters) - 1:
                    i += 1
                    given += [i] if text else []
        i += 1
    found = given if named else plain[: tool.plain]
    return [k for k in found if k < len(words) and (plain_quoted(words[k]) or _BARE_RE.fullmatch(words[k]))]


def _search(words: list[str]) -> list[int] | None:
    """The words a search program looks for, None when words is no search that is understood."""
    name = re.sub(r"\.exe$", "", words[0])
    if name == "git":
        k = 1
        while k < len(words) and words[k] in ("-C", "--no-pager"):
            k += 2 if words[k] == "-C" else 1
        found = _texts(words[k:], _GIT_GREP) if words[k : k + 1] == ["grep"] else None
        return None if found is None else [k + f for f in found]
    if name not in SEARCHES:
        return None
    if name == "ast-grep" and words[1:2] == ["run"]:
        found = _texts(words[1:], SEARCHES[name])
        return None if found is None else [1 + f for f in found]
    return _texts(words, SEARCHES[name])


def _perl_texts(words: list[str]) -> list[int] | None:
    """The script of `perl -pi -e '<script>' files` when it is nothing but substitutions that run no code."""
    script = 0
    for i, w in enumerate(words[1:], 1):
        if i == script:
            continue
        if script and w[0] != "-":
            if re.search(r"[|<>$`]", w):
                return None  # perl starts a program for a file name with a `|`
            continue
        if not script and _PERL_SCRIPT_FLAG_RE.fullmatch(w) and i + 1 < len(words):
            script = i + 1
        elif not _PERL_FLAG_RE.fullmatch(w):
            return None
    body = words[script][1:-1] if script else ""
    if not script or words[script][0] != "'" or not plain_quoted(words[script]) or _PERL_CODE_RE.search(body) or not _PERL_TEXT_RE.fullmatch(body):
        return None
    return [script]


def _edit(words: list[str]) -> list[int] | None:
    name = re.sub(r"\.exe$", "", words[0])
    return _texts(words, _SD) if name == "sd" else _perl_texts(words) if name == "perl" else None


def _writes_nothing(words: list[str]) -> bool:
    """No redirection but one that silences."""
    return not any(">" in re.sub(r"\"[^\"]*\"|'[^']*'", "", w) and not re.fullmatch(r"[12&]?>/dev/null|2>&1", w) for w in words)


def _only_prints(words: list[str]) -> bool:
    if not _writes_nothing(words):
        return False
    if words[0] in _SORTERS:
        return all(_SORT_FLAG_RE.fullmatch(w) or REDIRECT_WORD_RE.fullmatch(w) for w in words[1:])
    return words[0] in _PRINTERS or _search(words) is not None


def _masked(text: str, commands: list[tuple[list[tuple[int, int]], str]]) -> str:
    """text with every word that is one plain quoted string blanked."""
    out = list(text)
    for spans, _ in commands:
        for a, b in spans:
            if plain_quoted(text[a:b]):
                out[a:b] = "_" * (b - a)
    return "".join(out)


_GIT_LOOKS = ("status", "log", "show", "diff", "rev-parse", "ls-files")
_LOOKERS = _PRINTERS | _names("ls echo stat du date true pwd test [") | frozenset(CD_WORDS)


def _makes_nothing(words: list[str]) -> bool:
    """The command puts nothing into any folder: it prints, moves the shell, deletes, or has git forget a worktree."""
    if not _writes_nothing(words):
        return False
    if words[0] == "git":
        k = 3 if words[1:2] == ["-C"] else 1
        sub = words[k : k + 1]
        if sub == ["worktree"]:
            return words[k + 1 : k + 2] in (["remove"], ["prune"], ["list"])
        if sub and sub[0] in _GIT_LOOKS:
            return not any(re.sub(r"[\"'\\]", "", w).startswith(("-o", "--o", "--ext")) or "$" in w for w in words)
    return words[0] == "rm" or words[0] in _LOOKERS or _only_prints(words)


def makes_nothing(text: str) -> bool:
    """No command of the call can put something into a folder that a delete in it names, not one after another nor beside it."""
    commands = _commands(text)
    if UNSURE_RE.search(re.sub(r"(?<=\S)\{[\w.,-]+\}", "_", _masked(text, commands))):
        return False
    return all(after.strip(";\n \t\r") in ("", "|", "||", "&&") and _makes_nothing([text[a:b] for a, b in spans]) for spans, after in commands)


def is_literal(command: str) -> bool:
    """Every word of the command is read as it is written: no variable, glob, brace, `~`, escape, joined quotes or URL,
    which a harness may turn into a path of its own."""
    words = [command[a:b] for a, b, _ in shell_words(command)]
    return "://" not in command and all(re.fullmatch(r"[\w./:,@+=-]+", w) or (plain_quoted(w) and re.fullmatch(r"[\w./:,@+= -]+", w[1:-1])) for w in words)


def without_text_arguments(text: str) -> str:
    """text with the arguments that are only text emptied (line breaks stay, so the lines keep their numbers)."""
    if not _TRIGGER_RE.search(text):
        return text
    commands = _commands(text)
    raws = [[text[a:b] for a, b in spans] for spans, _ in commands]
    unsure = UNSURE_RE.search(_masked(text, commands))
    sure = unsure.start() if unsure else len(text)  # up to here a quoted text starts and ends where shell_words says

    def seen_through(k: int) -> bool:
        """The output of command k reaches nothing but programs that print it."""
        while _only_prints(raws[k]):
            after = commands[k][1].strip()
            if after[:1] != "|" or after[:2] == "||":
                return True
            if after != "|":
                return False
            k += 1
            if k == len(commands):
                return False
        return False

    edits = [_edit(words) for words in raws]
    still = any(edits) and not unsure and all(
        e is not None or words[0] in _BESIDE or _search(words) is not None for e, words in zip(edits, raws)
    )
    empty: list[tuple[int, int]] = []
    for k, (spans, _) in enumerate(commands):
        words = raws[k]
        found = _search(words)
        if found and spans[found[-1]][0] <= sure and seen_through(k):
            empty += [spans[f] for f in found]
        elif still:
            empty += [spans[f] for f in edits[k] or ()]
        sets_a_name = words[0] == "printf" and re.match(r"[\"']?-", " ".join(words[1:2]))
        if found is None and not still and (sets_a_name or words[0].removesuffix(".exe") not in _BEFORE):
            break  # from here on the shell may read a name in another way
    out: list[str] = []
    done = 0
    for a, b in empty:
        out += [text[done:a], "'", "\n" * text.count("\n", a, b), "'"]
        done = b
    return "".join(out) + text[done:]
