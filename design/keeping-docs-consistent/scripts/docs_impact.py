#!/usr/bin/env python3
"""Check that a change updates the documents it affects (Python 3.9+, standard library only).

The engine is generic; every project fact lives in a JSON map passed with --map. The map says which changed paths
make which documents due ("when this code changes, CHANGELOG.md must change too"), why, and which skill carries the
procedure for that document. This script only compares changed paths with the map; it never edits a document.

Map (JSON; unknown keys are errors):
  base_branch   optional, default "main": `session` without --base starts at the merge base with it
  trailer       optional, default "Docs-impact": the commit message trailer that waives rules
  rules         [{
                  "id": "changelog",                      unique; lowercase letters, digits, - and _; not "none"
                  "when": {"paths": ["**"],               globs on changed paths; a rule applies when one matches
                           "exclude": ["docs/**"],        optional; paths matching one never trigger the rule
                           "types": ["feat", "fix"]},     optional Conventional Commit types, commit-msg and range only
                  "require": ["CHANGELOG.md"],            satisfied when ANY changed path matches one of these
                  "require_all": ["docs/a.md"],           optional; every glob must match some changed path
                  "why": "...",                           shown to the author
                  "skill": "maintaining-changelog-roadmap"   optional; the skill whose procedure updates the document
                }]
  documents     optional; turns on the new-document question (and describes documents for `audit`)
                  "include": ["*.md"],                    globs of what counts as a document (default ["*.md"])
                  "records": ["docs/decisions/**"],       optional; documents that are never updated (decisions,
                                                          records, handoffs, generated, archives)
                  "acknowledged": {"path.md": "reason"}   optional; documents that need no rule, each with a reason
                                                          of at least 10 characters
Globs are posix paths relative to the repository root: `*` and `?` stay inside one path segment, `**` as a whole
segment spans folders, `[abc]` is a character class. A pattern without `/` matches the file name at any depth
(`*.md`); a leading `/` anchors it at the root (`/CHANGELOG.md`); a trailing `/` means everything below the folder.

Modes (global options first):
  commit-msg MSGFILE   staged paths against the message in MSGFILE (a commit-msg hook argument). Merge commits and
                       fixup!/squash!/amend! commits are skipped.
  range A..B           every commit in the range against its own message (pre-push, CI). Merge commits are skipped.
  session [--base SHA] [--snapshot FILE]
                       paths changed since SHA (default: merge base with base_branch) plus uncommitted work: tracked
                       edits, staged, untracked files that are not ignored. No type filter. Prints a short list.
                       With --snapshot (a file written from `snapshot` output, or `-` for stdin) a path that was already
                       uncommitted when the snapshot was taken and still has the same content is left out, so a session
                       is reminded only about what it changed itself, even if someone committed that path meanwhile. A
                       path edited further, a new path and a path deleted since are kept. A snapshot that cannot be read
                       is reported on stderr and every change is listed. Limit: a file another agent edits during the
                       session in the same working tree is still counted.
  snapshot             print the uncommitted paths now (tracked edits, staged, deleted, untracked and not ignored) as
                       JSON with a content identity per path, for `session --snapshot`. Takes two git calls.
  audit [--commits N] [--min-count N] [--min-waived N] [--limit N] [--json]
                       read-only look at where the map has gone out of date: rule globs that match no tracked file,
                       documents that cite code and have no rule, any-of rules with a document that stayed unchanged,
                       rules often waived, and document and code pairs committed together with no rule (a hint). One
                       `git log` over the last N commits (default 1000). Never a gate.
  check-map            validate the map only.
A rename counts as a delete of the old path plus an add of the new one.

The new-document question (only with `documents` in the map): a document added by the change (a rename is not new),
outside `records` and not acknowledged, that names a tracked file which is not a document, and that no rule's
`require` or `require_all` matches. A file is named by its path (from the root or the document's folder, or a unique
tail of it) or by a file name that only one tracked file has. `session` lists it with the unmet rules (exit 1);
`commit-msg` and `range` print it on stderr and never change the exit status.

Waiver trailers in a commit message (the reason needs at least 10 characters):
  Docs-impact: none (internal refactor, nothing a reader can see)       waives every rule
  Docs-impact: changelog n/a (test helper only, not user-visible)       waives one rule

Exit status: 0 nothing unmet (`audit`: always, also with findings), 1 unmet rules (listed on stdout; `session` also
for a new-document question), 2 usage, map or git error (stderr).

Example:
  python docs_impact.py --map .agents/docs-impact.json commit-msg .git/COMMIT_EDITMSG
"""

from __future__ import annotations

import argparse
import io
import json
import os
import posixpath
import re
import stat
import subprocess
import sys
from pathlib import Path

DEFAULT_TRAILER = "Docs-impact"
MIN_REASON = 10
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
TRAILER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*$")
MAP_KEYS = ("base_branch", "trailer", "rules", "documents")
DOCUMENT_KEYS = ("include", "records", "acknowledged")
DEFAULT_INCLUDE = ["*.md"]
RULE_KEYS = ("id", "when", "require", "require_all", "why", "skill")
WHEN_KEYS = ("paths", "exclude", "types")
SHOWN_PATHS = 5
TOKEN_RE = re.compile(r"[A-Za-z0-9_.@+~\-/\\]+")  # ASCII, so a path written against CJK text is still found
CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
LINK_RE = re.compile(r"\]\(<?([^)>\s]+)")
BULK_COMMIT = 30  # a commit with more paths says nothing about which files belong together
PAIR_SHARE = 0.5  # of the code file's commits, the part that also changed the document
BUSY_DOCUMENT = 0.1  # a document in more of all commits than this changes with everything (a changelog, a roadmap)


class MapError(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class GitError(Exception):
    pass


# ---------------------------------------------------------------- globs

def compile_glob(pattern: str) -> re.Pattern:
    """Translate a path glob to a regex; raise ValueError with the reason when it is not a valid glob."""
    if not isinstance(pattern, str) or not pattern:
        raise ValueError("empty pattern")
    if pattern != pattern.strip():
        raise ValueError("leading or trailing white space")
    if "\\" in pattern:
        raise ValueError("use '/' as the separator, not a backslash")
    anchored = pattern.startswith("/")
    body = pattern[1:] if anchored else pattern
    if body.endswith("/"):
        body += "**"
    if not body:
        raise ValueError("empty pattern")
    segments = body.split("/")
    if any(s == "" for s in segments):
        raise ValueError("empty path segment ('//')")
    if any(s in (".", "..") for s in segments):
        raise ValueError("'.' and '..' segments are not allowed")
    floating = not anchored and len(segments) == 1
    parts = []
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        if seg == "**":
            parts.append(".*" if last else "(?:[^/]+/)*")
            continue
        if "**" in seg:
            raise ValueError("'**' must be a whole path segment")
        parts.append(_segment_regex(seg) + ("" if last else "/"))
    try:
        return re.compile("^" + ("(?:.*/)?" if floating else "") + "".join(parts) + "$", re.DOTALL)
    except re.error as exc:
        raise ValueError(f"not a valid glob ({exc})") from exc


def _segment_regex(seg: str) -> str:
    out = []
    i, n = 0, len(seg)
    while i < n:
        c = seg[i]
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = i + 1
            negate = j < n and seg[j] in "!^"
            if negate:
                j += 1
            k = j + 1 if j < n and seg[j] == "]" else j
            while k < n and seg[k] != "]":
                k += 1
            if k >= n:
                raise ValueError("unclosed '['")
            content = re.sub(r"([\[\]^])", r"\\\1", seg[j:k])
            if not content:
                raise ValueError("empty '[]'")
            out.append("[" + ("^" if negate else "") + content + "]")
            i = k
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def matches(regexes: list[re.Pattern], path: str) -> bool:
    return any(rx.match(path) for rx in regexes)


# ---------------------------------------------------------------- map

class Rule:
    def __init__(self, data: dict) -> None:
        self.id: str = data["id"]
        self.why: str = data["why"]
        self.skill: str = data.get("skill", "")
        when = data["when"]
        self.paths: list[str] = when["paths"]
        self.exclude: list[str] = when.get("exclude", [])
        self.types: list[str] = when.get("types", [])
        self.require: list[str] = data.get("require", [])
        self.require_all: list[str] = data.get("require_all", [])
        self.paths_rx = [compile_glob(g) for g in self.paths]
        self.exclude_rx = [compile_glob(g) for g in self.exclude]
        self.require_rx = [compile_glob(g) for g in self.require]
        self.require_all_rx = [compile_glob(g) for g in self.require_all]

    def triggered_by(self, paths: list[str]) -> list[str]:
        return [p for p in paths if matches(self.paths_rx, p) and not matches(self.exclude_rx, p)]

    def satisfied_by(self, paths: list[str]) -> bool:
        if self.require_rx and not any(matches(self.require_rx, p) for p in paths):
            return False
        return all(any(rx.match(p) for p in paths) for rx in self.require_all_rx)

    def needs(self) -> str:
        parts = []
        if self.require:
            parts.append(("any of " if len(self.require) > 1 else "") + ", ".join(self.require))
        if self.require_all:
            parts.append(("all of " if len(self.require_all) > 1 else "") + ", ".join(self.require_all))
        return " and ".join(parts)


class Documents:
    def __init__(self, data: dict) -> None:
        self.include_rx = [compile_glob(g) for g in data.get("include", DEFAULT_INCLUDE)]
        self.records_rx = [compile_glob(g) for g in data.get("records", [])]
        self.acknowledged: dict[str, str] = data.get("acknowledged", {})

    def is_document(self, path: str) -> bool:
        return matches(self.include_rx, path)

    def is_live(self, path: str) -> bool:
        """A document somebody has to keep current: not a record, not acknowledged."""
        return self.is_document(path) and not matches(self.records_rx, path) and path not in self.acknowledged


class DocsMap:
    def __init__(self, base_branch: str, trailer: str, rules: list[Rule], documents: Documents | None = None) -> None:
        self.base_branch = base_branch
        self.trailer = trailer
        self.rules = rules
        self.documents = documents

    def covers(self, path: str) -> bool:
        """Some rule requires this path."""
        return any(matches(r.require_rx, path) or matches(r.require_all_rx, path) for r in self.rules)


def _globs(container: dict, key: str, where: str, problems: list[str], required: bool) -> None:
    if key not in container:
        if required:
            problems.append(f"{where}: missing")
        return
    value = container[key]
    if not isinstance(value, list) or (required and not value):
        problems.append(f"{where}: must be a non-empty list of glob strings" if required else f"{where}: must be a list of glob strings")
        return
    for g in value:
        try:
            compile_glob(g)
        except ValueError as exc:
            problems.append(f"{where}: bad glob {g!r}: {exc}")


def _validate_documents(data: object, problems: list[str]) -> None:
    if not isinstance(data, dict):
        problems.append("documents: must be an object")
        return
    for key in data:
        if key not in DOCUMENT_KEYS:
            problems.append(f"documents: unknown key {key!r} (allowed: {', '.join(DOCUMENT_KEYS)})")
    if "include" in data:
        _globs(data, "include", "documents.include", problems, True)
    _globs(data, "records", "documents.records", problems, False)
    acknowledged = data.get("acknowledged", {})
    if not isinstance(acknowledged, dict):
        problems.append('documents.acknowledged: must be an object of "path": "reason"')
        return
    for path, reason in acknowledged.items():
        if not path or path.startswith(("/", "./")) or "\\" in path:
            problems.append(f"documents.acknowledged: {path!r} must be a path from the repository root with '/'")
        if not isinstance(reason, str) or len(reason.strip()) < MIN_REASON:
            problems.append(f"documents.acknowledged: {path!r} needs a reason of at least {MIN_REASON} characters")


def validate_map(data: object) -> list[str]:
    """Every problem in a loaded map (empty list when valid)."""
    problems: list[str] = []
    if not isinstance(data, dict):
        return ["the map must be a JSON object"]
    for key in data:
        if key not in MAP_KEYS:
            problems.append(f"unknown key {key!r} (allowed: {', '.join(MAP_KEYS)})")
    for key in ("base_branch", "trailer"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            problems.append(f"{key}: must be a non-empty string")
    if isinstance(data.get("trailer"), str) and not TRAILER_RE.match(data["trailer"]):
        problems.append("trailer: letters, digits and '-' only, starting with a letter")
    if "documents" in data:
        _validate_documents(data["documents"], problems)
    rules = data.get("rules")
    if not isinstance(rules, list) or not rules:
        problems.append("rules: must be a non-empty list")
        return problems
    seen: set[str] = set()
    for i, rule in enumerate(rules):
        name = f"rules[{i}]"
        if not isinstance(rule, dict):
            problems.append(f"{name}: must be an object")
            continue
        rid = rule.get("id")
        if not isinstance(rid, str) or not ID_RE.match(rid) or rid == "none":
            problems.append(f"{name}: id must be lowercase letters, digits, '-' or '_' (and not 'none')")
        else:
            name = f"rules[{i}] ({rid})"
            if rid in seen:
                problems.append(f"{name}: duplicate id")
            seen.add(rid)
        for key in rule:
            if key not in RULE_KEYS:
                problems.append(f"{name}: unknown key {key!r} (allowed: {', '.join(RULE_KEYS)})")
        if not isinstance(rule.get("why"), str) or not rule["why"].strip():
            problems.append(f"{name}: why is required (say why the document must follow)")
        if "skill" in rule and (not isinstance(rule["skill"], str) or not rule["skill"].strip()):
            problems.append(f"{name}: skill must be a non-empty string")
        when = rule.get("when")
        if not isinstance(when, dict):
            problems.append(f"{name}: when is required and must be an object with paths")
        else:
            for key in when:
                if key not in WHEN_KEYS:
                    problems.append(f"{name}.when: unknown key {key!r} (allowed: {', '.join(WHEN_KEYS)})")
            _globs(when, "paths", f"{name}.when.paths", problems, True)
            _globs(when, "exclude", f"{name}.when.exclude", problems, False)
            types = when.get("types")
            if types is not None and (not isinstance(types, list) or not types or not all(isinstance(t, str) and re.fullmatch(r"[a-z]+", t) for t in types)):
                problems.append(f"{name}.when.types: must be a non-empty list of lowercase type words such as 'feat'")
        _globs(rule, "require", f"{name}.require", problems, False)
        _globs(rule, "require_all", f"{name}.require_all", problems, False)
        if not rule.get("require") and not rule.get("require_all"):
            problems.append(f"{name}: needs require or require_all (the documents that must change)")
    return problems


def load_map(path: Path) -> DocsMap:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise MapError([f"cannot read the map {path}: {exc.strerror or exc}"]) from exc
    except ValueError as exc:
        raise MapError([f"the map {path} is not valid JSON: {exc}"]) from exc
    problems = validate_map(data)
    if problems:
        raise MapError(problems)
    documents = Documents(data["documents"]) if "documents" in data else None
    return DocsMap(data.get("base_branch", "main"), data.get("trailer", DEFAULT_TRAILER), [Rule(r) for r in data["rules"]], documents)


# ---------------------------------------------------------------- messages

TYPE_RE = re.compile(r"^([A-Za-z]+)(?:\([^)\n]*\))?!?:")
WAIVER_RE = re.compile(r"^(?P<target>[A-Za-z0-9_-]+)(?P<na>\s+n/a)?\s*\((?P<reason>.*)\)$")


def clean_message(text: str) -> str:
    """The message without git comment lines (a leading '#')."""
    return "\n".join(line for line in text.splitlines() if not line.startswith("#"))


def commit_type(message: str) -> str:
    for line in message.splitlines():
        if line.strip():
            m = TYPE_RE.match(line.strip())
            return m.group(1).lower() if m else ""
    return ""


def is_skipped_subject(message: str) -> bool:
    first = next((ln for ln in message.splitlines() if ln.strip()), "")
    return first.startswith(("fixup!", "squash!", "amend!"))


class Waivers:
    def __init__(self) -> None:
        self.all = False
        self.rules: set[str] = set()
        self.notes: list[str] = []

    def merge(self, other: "Waivers") -> None:
        self.all = self.all or other.all
        self.rules |= other.rules
        for n in other.notes:
            if n not in self.notes:
                self.notes.append(n)


def parse_waivers(message: str, trailer: str, rule_ids: set[str]) -> Waivers:
    out = Waivers()
    rx = re.compile(r"^\s*" + re.escape(trailer) + r"\s*:\s*(.*?)\s*$", re.IGNORECASE)
    for line in clean_message(message).splitlines():
        m = rx.match(line)
        if not m:
            continue
        w = WAIVER_RE.match(m.group(1))
        shown = f"{trailer}: {m.group(1)}"
        if not w:
            out.notes.append(f"ignored `{shown}`: expected `{trailer}: none (<reason>)` or `{trailer}: <rule-id> n/a (<reason>)`")
            continue
        target, reason = w.group("target"), w.group("reason").strip()
        if target != "none" and not w.group("na"):
            out.notes.append(f"ignored `{shown}`: a single rule is waived as `{trailer}: {target} n/a (<reason>)`")
        elif len(reason) < MIN_REASON:
            out.notes.append(f"ignored `{shown}`: the reason needs at least {MIN_REASON} characters ({len(reason)} given)")
        elif target == "none":
            out.all = True
        elif target in rule_ids:
            out.rules.add(target)
        else:
            out.notes.append(f"ignored `{shown}`: no rule with id {target!r} (rules: {', '.join(sorted(rule_ids))})")
    return out


# ---------------------------------------------------------------- evaluation

class Unmet:
    def __init__(self, rule: Rule, triggered: list[str]) -> None:
        self.rule = rule
        self.triggered = triggered


def unmet_rules(dm: DocsMap, paths: list[str], ctype: str, waivers: Waivers, use_types: bool) -> list[Unmet]:
    if waivers.all:
        return []
    out = []
    for rule in dm.rules:
        if rule.id in waivers.rules:
            continue
        if use_types and rule.types and ctype not in rule.types:
            continue
        triggered = rule.triggered_by(paths)
        if triggered and not rule.satisfied_by(paths):
            out.append(Unmet(rule, triggered))
    return out


def _shown(paths: list[str]) -> str:
    head = ", ".join(paths[:SHOWN_PATHS])
    return head + (f" (+{len(paths) - SHOWN_PATHS} more)" if len(paths) > SHOWN_PATHS else "")


def waiver_hint(dm: DocsMap) -> str:
    return (f"Waive one rule with a trailer line `{dm.trailer}: <rule-id> n/a (<reason>)`, all rules with "
            f"`{dm.trailer}: none (<reason>)`; the reason needs at least {MIN_REASON} characters.")


def format_detail(dm: DocsMap, unmet: list[Unmet], notes: list[str], indent: str = "") -> list[str]:
    lines = [f"{indent}docs-impact: {len(unmet)} document rule(s) unmet. Update the documents below or waive the rule."]
    for u in unmet:
        r = u.rule
        lines.append(f"{indent}  [{r.id}] triggered by: {_shown(u.triggered)}")
        lines.append(f"{indent}      requires: {r.needs()} (none of these changed)")
        lines.append(f"{indent}      why: {r.why}")
        if r.skill:
            lines.append(f"{indent}      skill: {r.skill} (load it and follow its procedure for this document)")
    lines.extend(f"{indent}  note: {n}" for n in notes)
    lines.append(f"{indent}  {waiver_hint(dm)}")
    return lines


def format_short(dm: DocsMap, unmet: list[Unmet], notes: list[str]) -> list[str]:
    lines = []
    for u in unmet:
        r = u.rule
        skill = f" Skill: {r.skill}." if r.skill else ""
        lines.append(f"- [{r.id}] changed {_shown(u.triggered)}; none of {r.needs()} changed. Why: {r.why}.{skill}")
    lines.extend(f"- note: {n}" for n in notes)
    return lines


# ---------------------------------------------------------------- documents and what they name

class Tracked:
    """The tracked files, indexed by file name, to resolve the files a document names."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = set(paths)
        self.by_name: dict[str, list[str]] = {}
        for p in paths:
            self.by_name.setdefault(p.rsplit("/", 1)[-1], []).append(p)

    def resolve(self, word: str, folder: str, explicit: bool) -> str:
        """The tracked path `word` names, or "". `explicit`: a code span or link, so a name without '.' counts."""
        word = word.split("#", 1)[0].replace("\\", "/").rstrip("./")
        while word.startswith("./"):
            word = word[2:]
        if not word:
            return ""
        if "/" not in word:
            if "." not in word and not explicit:
                return ""  # an ordinary word
            found = self.by_name.get(word, [])
            beside = posixpath.join(folder, word)
            if explicit and beside in found:
                return beside
            return found[0] if len(found) == 1 else ""
        for candidate in (posixpath.normpath(posixpath.join(folder, word)), word.lstrip("/")):
            if candidate in self.paths:
                return candidate
        tail = "/" + word.lstrip("/")
        found = [p for p in self.by_name.get(word.rsplit("/", 1)[-1], []) if p.endswith(tail)]
        return found[0] if len(found) == 1 else ""

    def cited(self, doc: str, text: str, documents: Documents) -> list[str]:
        """The tracked files a document names that are not documents, in the order first found."""
        folder = posixpath.dirname(doc)
        words: dict[str, bool] = dict.fromkeys(TOKEN_RE.findall(text), False)
        for rx in (CODE_SPAN_RE, LINK_RE):
            for word in rx.findall(text):
                words[word] = True
        found: dict[str, None] = {}
        for word, explicit in words.items():
            path = self.resolve(word, folder, explicit)
            if path and not documents.is_document(path):
                found[path] = None
        return list(found)


def new_document_questions(dm: DocsMap, added: list[str], read, tracked) -> list[str]:
    """One sentence per added document that names code and that no rule requires. `read(path)` gives its text,
    `tracked()` the tracked paths; neither is called unless a candidate exists."""
    documents = dm.documents
    if documents is None:
        return []
    candidates = sorted(p for p in added if documents.is_live(p) and not dm.covers(p))
    if not candidates:
        return []
    index = Tracked(tracked())
    out = []
    for doc in candidates:
        cited = index.cited(doc, read(doc), documents)
        if cited:
            out.append(f"new document {doc} cites {_shown(cited)} and no rule requires it. Add a rule that requires it, "
                       f"or acknowledge it under `documents.acknowledged` in the map with a reason of at least "
                       f"{MIN_REASON} characters.")
    return out


def print_questions(questions: list[str]) -> None:
    """The gate modes: on stderr, and never part of the exit status."""
    for q in questions:
        print(f"docs-impact question (not a failure): {q}", file=sys.stderr)


# ---------------------------------------------------------------- git

def git(root: Path, *args: str, allow_fail: bool = False, stdin: bytes | None = None) -> str:
    try:
        res = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=str(root), capture_output=True, input=stdin)
    except FileNotFoundError as exc:
        raise GitError("git is not on PATH") from exc
    except OSError as exc:
        raise GitError(f"cannot run git: {exc}") from exc
    if res.returncode != 0 and not allow_fail:
        err = res.stderr.decode("utf-8", "replace").strip() or f"exit status {res.returncode}"
        raise GitError(f"git {' '.join(args[:3])} failed: {err}")
    return res.stdout.decode("utf-8", "replace") if res.returncode == 0 else ""


def paths_z(text: str) -> list[str]:
    return sorted({p for p in text.split("\0") if p})


def toplevel(root: Path) -> Path:
    return Path(git(root, "rev-parse", "--show-toplevel").strip())


def staged_paths(root: Path) -> list[str]:
    return paths_z(git(root, "diff", "--cached", "--name-only", "--no-renames", "-z"))


def commit_paths(root: Path, sha: str) -> list[str]:
    return paths_z(git(root, "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "--no-renames", "-z", sha))


def tracked_paths(root: Path) -> list[str]:
    return paths_z(git(root, "ls-files", "-z"))


def added_between(root: Path, *args: str) -> list[str]:
    """Paths a diff adds; rename detection is on, so a moved file is not among them."""
    return paths_z(git(root, *args, "-M", "--diff-filter=A", "--name-only", "-z"))


def moved_untracked(root: Path, sha: str, untracked: list[str]) -> set[str]:
    """The untracked paths that are a file deleted since `sha` under a new name (moved without `git mv`)."""
    gone = paths_z(git(root, "diff", "--no-renames", "--diff-filter=D", "--name-only", "-z", sha))
    if not gone:
        return set()
    listing = git(root, "ls-tree", "-z", sha, "--", *gone)
    old = {entry.split("\t", 1)[0].split()[2] for entry in listing.split("\0") if entry}
    return {p for p, ident in working_identities(root, untracked).items() if ident in old}


def read_working(root: Path, path: str) -> str:
    try:
        return (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


SNAPSHOT_VERSION = 1
UNKNOWN = "unknown"  # an identity that never equals another: the path cannot be hashed, so it is always reported
DELETED = "deleted"


def working_identities(root: Path, paths: list[str]) -> dict[str, str]:
    """A content identity per path as the working tree has it now: the blob id git would store (one `git hash-object
    --stdin-paths` call for all of them), DELETED for a path that is gone, UNKNOWN for what cannot be hashed."""
    ids: dict[str, str] = {}
    hashable: list[str] = []
    for path in paths:
        try:
            st = os.lstat(str(root / path))
        except OSError:
            ids[path] = DELETED
            continue
        if stat.S_ISLNK(st.st_mode):
            try:
                ids[path] = "link:" + os.readlink(str(root / path))
            except OSError:
                ids[path] = UNKNOWN
        elif stat.S_ISREG(st.st_mode) and "\n" not in path and not path.startswith('"'):
            hashable.append(path)  # --stdin-paths reads one path per line and unquotes a leading quote
        else:
            ids[path] = UNKNOWN  # a folder (nested repository, submodule), a special file, an unusual name
    if hashable:
        out = git(root, "hash-object", "--stdin-paths", stdin=("\n".join(hashable) + "\n").encode("utf-8")).split()
        if len(out) != len(hashable):
            raise GitError("git hash-object returned an unexpected number of ids")
        ids.update(zip(hashable, out))
    return ids


def snapshot_files(root: Path) -> dict[str, str]:
    """The uncommitted paths now (tracked edits, staged, deleted, untracked and not ignored) with their identities."""
    out = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    paths = sorted({entry[3:] for entry in out.split("\0") if len(entry) > 3})
    return working_identities(root, paths)


def load_snapshot(spec: str) -> dict[str, str] | None:
    """The `files` of a snapshot read from a file (or stdin for `-`), or None, with the reason on stderr."""
    try:
        raw = sys.stdin.buffer.read() if spec == "-" else Path(spec).read_bytes()
        data = json.loads(raw.decode("utf-8"))
        files = data.get("files") if isinstance(data, dict) and data.get("version") == SNAPSHOT_VERSION else None
        if not isinstance(files, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
            raise ValueError("not a version 1 snapshot")
    except (OSError, ValueError) as exc:
        print(f"docs-impact: the session snapshot cannot be used ({exc}); every change since the base is listed", file=sys.stderr)
        return None
    return files


def default_base(root: Path, branch: str) -> str:
    for ref in (f"origin/{branch}", branch):
        sha = git(root, "merge-base", "HEAD", ref, allow_fail=True).strip()
        if sha:
            return sha
    raise GitError(f"cannot find a merge base with {branch!r} or 'origin/{branch}'; pass --base SHA")


# ---------------------------------------------------------------- modes

def run_commit_msg(dm: DocsMap, root: Path, msgfile: Path) -> int:
    try:
        raw = msgfile.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise GitError(f"cannot read the message file {msgfile}: {exc.strerror or exc}") from exc
    message = clean_message(raw)
    if is_skipped_subject(message) or git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD", allow_fail=True).strip():
        return 0
    waivers = parse_waivers(message, dm.trailer, {r.id for r in dm.rules})
    if dm.documents:
        print_questions(new_document_questions(
            dm, added_between(root, "diff", "--cached"),
            lambda p: git(root, "show", f":{p}", allow_fail=True), lambda: tracked_paths(root)))
    unmet = unmet_rules(dm, staged_paths(root), commit_type(message), waivers, True)
    if not unmet:
        return 0
    print("\n".join(format_detail(dm, unmet, waivers.notes)))
    return 1


def run_range(dm: DocsMap, root: Path, spec: str) -> int:
    shas = git(root, "rev-list", "--reverse", spec).split()
    ids = {r.id for r in dm.rules}
    failed = 0
    for sha in shas:
        if len(git(root, "rev-list", "--parents", "-n", "1", sha).split()) > 2:
            continue  # merge commit
        message = git(root, "log", "-1", "--format=%B", sha)
        if is_skipped_subject(message):
            continue
        if dm.documents:
            questions = new_document_questions(
                dm, added_between(root, "diff-tree", "--root", "--no-commit-id", "-r", sha),
                lambda p: git(root, "show", f"{sha}:{p}", allow_fail=True),
                lambda: paths_z(git(root, "ls-tree", "-r", "--name-only", "-z", sha)))
            print_questions([f"commit {sha[:9]}: {q}" for q in questions])
        waivers = parse_waivers(message, dm.trailer, ids)
        unmet = unmet_rules(dm, commit_paths(root, sha), commit_type(message), waivers, True)
        if not unmet:
            continue
        failed += 1
        subject = next((ln for ln in message.splitlines() if ln.strip()), "")
        print(f"commit {sha[:9]} {subject}")
        print("\n".join(format_detail(dm, unmet, waivers.notes, indent="  ")))
    if failed:
        print(f"docs-impact: {failed} of {len(shas)} commit(s) in {spec} leave documents out of date.")
        return 1
    return 0


def run_snapshot(root: Path) -> int:
    print(json.dumps({"version": SNAPSHOT_VERSION, "files": snapshot_files(root)}))
    return 0


def run_session(dm: DocsMap, root: Path, base: str, snapshot: dict[str, str] | None = None) -> int:
    base = base or default_base(root, dm.base_branch)
    sha = git(root, "rev-parse", "--verify", "-q", f"{base}^{{commit}}", allow_fail=True).strip()
    if not sha:
        raise GitError(f"{base!r} is not a commit in this repository")
    paths = set(paths_z(git(root, "diff", "--name-only", "--no-renames", "-z", sha)))
    untracked = paths_z(git(root, "ls-files", "--others", "--exclude-standard", "-z"))
    paths.update(untracked)
    if snapshot:
        # uncommitted when the session started and unchanged since (maybe committed meanwhile): not this session's work
        now = working_identities(root, sorted(p for p in paths if p in snapshot))
        paths = {p for p in paths if p not in now or snapshot[p] == UNKNOWN or snapshot[p] != now[p]}
    ids = {r.id for r in dm.rules}
    waivers = Waivers()
    for message in git(root, "log", "--format=%B%x00", f"{sha}..HEAD").split("\0"):
        if message.strip():
            waivers.merge(parse_waivers(message, dm.trailer, ids))
    unmet = unmet_rules(dm, sorted(paths), "", waivers, False)
    questions = []
    if dm.documents:
        new = [p for p in untracked if p in paths and dm.documents.is_document(p)]
        moved = moved_untracked(root, sha, new) if new else set()
        added = [p for p in added_between(root, "diff", sha) if p in paths] + [p for p in new if p not in moved]
        questions = new_document_questions(dm, added, lambda p: read_working(root, p), lambda: tracked_paths(root))
    if not unmet and not questions:
        return 0
    lines = format_short(dm, unmet, waivers.notes) if unmet else []
    lines.extend(f"- [new-document] {q}" for q in questions)
    print("\n".join(lines))
    return 1


# ---------------------------------------------------------------- audit

def history(root: Path, commits: int) -> list[tuple[str, list[str]]]:
    """(message, changed paths) of the last commits, newest first, from one `git log`; a rename gives both paths."""
    out = git(root, "log", "--no-merges", "-M", "--name-status", f"--max-count={commits}", "--format=%x01%B%x02")
    result = []
    for chunk in out.split("\x01")[1:]:
        message, _, listing = chunk.partition("\x02")
        paths = [p for line in listing.splitlines() if "\t" in line for p in line.split("\t")[1:]]
        result.append((message, paths))
    return result


def dead_globs(dm: DocsMap, files: list[str]) -> list[dict]:
    out = []
    seen: dict[str, bool] = {}
    for rule in dm.rules:
        for key, globs in (("when.paths", rule.paths), ("when.exclude", rule.exclude),
                           ("require", rule.require), ("require_all", rule.require_all)):
            for glob in globs:
                if glob not in seen:
                    rx = compile_glob(glob)
                    seen[glob] = any(rx.match(f) for f in files)
                if not seen[glob]:
                    out.append({"rule": rule.id, "key": key, "glob": glob})
    if dm.documents:
        present = set(files)
        out.extend({"rule": "", "key": "documents.acknowledged", "glob": p}
                   for p in dm.documents.acknowledged if p not in present)
    return out


def uncovered_documents(dm: DocsMap, documents: Documents, root: Path, files: list[str]) -> list[dict]:
    index = Tracked(files)
    out = []
    for doc in files:
        if documents.is_live(doc) and not dm.covers(doc):
            cited = index.cited(doc, read_working(root, doc), documents)
            if cited:
                out.append({"document": doc, "citations": len(cited), "cites": cited[:SHOWN_PATHS]})
    return sorted(out, key=lambda f: (-f["citations"], f["document"]))


def rule_history(dm: DocsMap, commits: list[tuple[str, list[str]]], files: list[str],
                 min_count: int, min_waived: int) -> tuple[list[dict], list[dict]]:
    """(any-of documents that stayed unchanged, rules often waived), from one walk, newest commit first."""
    ids = {r.id for r in dm.rules}
    # one entry per glob of an any-of rule that names something that exists: how often the rule fired, going back
    # in time, before the first commit that changed it
    pending = {(r.id, g): rx for r in dm.rules if len(r.require) > 1
               for g, rx in zip(r.require, r.require_rx) if any(rx.match(f) for f in files)}
    fired_since = dict.fromkeys(pending, 0)
    changed: set[tuple[str, str]] = set()
    fired = dict.fromkeys(ids, 0)
    waived = dict.fromkeys(ids, 0)
    for message, paths in commits:
        waivers = parse_waivers(message, dm.trailer, ids)
        ctype = commit_type(message)
        for key, rx in pending.items():
            if key not in changed and any(rx.match(p) for p in paths):
                changed.add(key)
        for rule in dm.rules:
            if (rule.types and ctype not in rule.types) or not rule.triggered_by(paths):
                continue
            fired[rule.id] += 1
            if waivers.all or rule.id in waivers.rules:
                waived[rule.id] += 1
                continue
            for key in pending:
                if key[0] == rule.id and key not in changed:
                    fired_since[key] += 1
    stale = [{"rule": rid, "document": glob, "fired": n, "changed_in_history": (rid, glob) in changed}
             for (rid, glob), n in fired_since.items() if n >= min_count]
    often = [{"rule": rid, "waived": n, "fired": fired[rid]} for rid, n in waived.items() if n >= min_waived]
    return sorted(stale, key=lambda f: -f["fired"]), sorted(often, key=lambda f: (-f["waived"], f["rule"]))


def unlinked_pairs(dm: DocsMap, documents: Documents, commits: list[tuple[str, list[str]]], files: list[str],
                   min_count: int) -> list[dict]:
    live = {f for f in files if documents.is_live(f)}
    code = {f for f in files if not documents.is_document(f)}
    totals: dict[str, int] = {}
    together: dict[tuple[str, str], int] = {}
    busy: dict[str, int] = {}
    for _, paths in commits:
        for p in paths:
            if p in live:
                busy[p] = busy.get(p, 0) + 1
    quiet = {p for p, n in busy.items() if n <= BUSY_DOCUMENT * len(commits)}
    for _, paths in commits:
        if len(paths) > BULK_COMMIT:
            continue
        docs = [p for p in paths if p in quiet]
        for c in paths:
            if c in code:
                totals[c] = totals.get(c, 0) + 1
                for d in docs:
                    together[d, c] = together.get((d, c), 0) + 1
    out = []
    for (doc, path), n in together.items():
        if n < min_count or n < PAIR_SHARE * totals[path]:
            continue
        if any(r.triggered_by([path]) and (matches(r.require_rx, doc) or matches(r.require_all_rx, doc))
               for r in dm.rules):
            continue
        out.append({"document": doc, "file": path, "together": n, "file_commits": totals[path]})
    return sorted(out, key=lambda f: (-f["together"], f["document"], f["file"]))


AUDIT_KINDS = (
    ("dead_globs", "map entries that match no tracked file"),
    ("uncovered_documents", "documents that cite code and have no rule"),
    ("unchanged_any_of", "any-of documents unchanged while their rule kept firing"),
    ("often_waived", "rules often waived"),
    ("unlinked_pairs", "hint only: often committed together, no rule links them"),
)


def audit_line(kind: str, f: dict) -> str:
    if kind == "dead_globs":
        return f"[{f['rule']}] {f['key']}: {f['glob']}" if f["rule"] else f"{f['key']}: {f['glob']}"
    if kind == "uncovered_documents":
        more = ", ..." if f["citations"] > len(f["cites"]) else ""
        return f"{f['document']}: cites {f['citations']} file(s): {', '.join(f['cites'])}{more}"
    if kind == "unchanged_any_of":
        since = "since it last changed" if f["changed_in_history"] else "and it did not change in the commits read"
        return f"[{f['rule']}] {f['document']}: rule fired {f['fired']} time(s) {since}"
    if kind == "often_waived":
        return f"[{f['rule']}] waived {f['waived']} of {f['fired']} time(s) it fired"
    return f"{f['document']} <-> {f['file']}: together in {f['together']} of the file's {f['file_commits']} commit(s)"


def run_audit(dm: DocsMap, root: Path, commits: int, min_count: int, min_waived: int, limit: int, as_json: bool) -> int:
    documents = dm.documents or Documents({})
    files = tracked_paths(root)
    log = history(root, commits)
    stale, often = rule_history(dm, log, files, min_count, min_waived)
    found = {
        "dead_globs": dead_globs(dm, files),
        "uncovered_documents": uncovered_documents(dm, documents, root, files),
        "unchanged_any_of": stale,
        "often_waived": often,
        "unlinked_pairs": unlinked_pairs(dm, documents, log, files, min_count),
    }
    shown = {k: {"total": len(f), "omitted": max(len(f) - limit, 0), "items": f[:limit]} for k, f in found.items()}
    if as_json:
        print(json.dumps({"commits_read": len(log), "findings": shown}, ensure_ascii=False, indent=1))
        return 0
    print(f"docs-impact audit: {len(files)} tracked file(s), {len(log)} commit(s) read. Findings are not failures.")
    for kind, title in AUDIT_KINDS:
        part = shown[kind]
        print(f"{title}: {part['total']}")
        for f in part["items"]:
            print(f"  {audit_line(kind, f)}")
        if part["omitted"]:
            print(f"  (+{part['omitted']} more; raise --limit to see them)")
    return 0


# ---------------------------------------------------------------- cli

def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Check that a change updates the documents it affects.", epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", required=True, help="the project's docs-impact map (JSON)")
    ap.add_argument("--root", default=".", help="a folder inside the repository (default: the current folder)")
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("commit-msg", help="staged paths against a commit message file")
    p.add_argument("msgfile")
    p = sub.add_parser("range", help="every commit of A..B against its own message")
    p.add_argument("spec", metavar="A..B")
    p = sub.add_parser("session", help="paths changed since a commit plus uncommitted work")
    p.add_argument("--base", default="", help="start commit (default: merge base with the map's base_branch)")
    p.add_argument("--snapshot", metavar="FILE", default=None, help="uncommitted paths at session start (output of `snapshot`; `-` reads stdin); unchanged ones are left out")
    sub.add_parser("snapshot", help="print the uncommitted paths now with a content identity each")
    p = sub.add_parser("audit", help="read-only: where the map has gone out of date (never a gate)")
    p.add_argument("--commits", type=_positive, default=1000, help="commits of history to read (default 1000)")
    p.add_argument("--min-count", type=_positive, default=5, help="firings, or commits together, before a finding (default 5)")
    p.add_argument("--min-waived", type=_positive, default=3, help="waivers before a rule is listed (default 3)")
    p.add_argument("--limit", type=_positive, default=10, help="findings shown per kind (default 10)")
    p.add_argument("--json", action="store_true", help="print the findings as JSON")
    sub.add_parser("check-map", help="validate the map only")
    args = ap.parse_args(argv)
    try:
        if args.mode == "snapshot":  # reads no map: the caller passes --map only because the option is global
            return run_snapshot(toplevel(Path(args.root)))
        dm = load_map(Path(args.map))
        if args.mode == "check-map":
            print(f"docs-impact map ok: {len(dm.rules)} rule(s), trailer {dm.trailer!r}, base branch {dm.base_branch!r}")
            return 0
        root = toplevel(Path(args.root))
        if args.mode == "commit-msg":
            return run_commit_msg(dm, root, Path(args.msgfile))
        if args.mode == "range":
            return run_range(dm, root, args.spec)
        if args.mode == "audit":
            return run_audit(dm, root, args.commits, args.min_count, args.min_waived, args.limit, args.json)
        return run_session(dm, root, args.base, load_snapshot(args.snapshot) if args.snapshot else None)
    except MapError as exc:
        print("docs-impact: the map is not valid:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2
    except GitError as exc:
        print(f"docs-impact: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
