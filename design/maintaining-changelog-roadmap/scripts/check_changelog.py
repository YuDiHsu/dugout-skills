#!/usr/bin/env python3
"""Lint a Keep a Changelog 1.1.0 CHANGELOG and a Now/Next/Later ROADMAP (Python 3.9+, standard library only).

CHANGELOG: a `# ` title; an intro that links Keep a Changelog 1.1.0 and Semantic Versioning 2.0.0; then release
headings newest first: exactly one `## [Unreleased]` at the top, then `## [x.y.z] - YYYY-MM-DD` (optional ` [YANKED]`)
in strictly descending version and date order. Under a release only the standard change types, once each, in the
standard order (Added, Changed, Deprecated, Removed, Fixed, Security), none empty. One entry per line (`- ` bullets),
optionally at most --max-entry-chars characters long (default: no limit).
Every release heading, `[Unreleased]` included, has an https link reference at the bottom of the file (skip with
--no-link-refs for a repository that has no remote to link to).

ROADMAP: the section headings (default Now, Next, Later) in order, then the optional owner-decision section. Every
`###` item under the sections carries the configured field bullets (`- Field: text`, ASCII or full-width colon), the
status field holds a configured status word, the docs field links or names a file, item titles are unique, and every
relative link resolves.

Exit status: 0 clean, 1 problems found (listed on stderr), 2 usage error or missing file.

Examples:
  python check_changelog.py                                  # ./CHANGELOG.md and ./ROADMAP.md, English defaults
  python check_changelog.py --changelog docs/CHANGELOG.md --roadmap docs/ROADMAP.md \\
      --entry-script cjk --roadmap-fields "Status,Goal,Done when" --statuses "Doing,Todo" --owner-section "Owner decisions"
"""

from __future__ import annotations

import argparse
import io
import re
import sys
from datetime import date
from pathlib import Path

CHANGE_TYPES = ["Added", "Changed", "Deprecated", "Removed", "Fixed", "Security"]
KEEP_A_CHANGELOG = re.compile(r"https://keepachangelog\.com/(?:[\w-]+/)?1\.1\.0/?$")
SEMVER_SPEC = re.compile(r"https://semver\.org/(?:lang/[\w-]+/)?spec/v2\.0\.0(?:\.html)?/?$")
SEMVER = r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
RELEASE_HEADING = re.compile(rf"^## \[({SEMVER})\] - (\d{{4}}-\d{{2}}-\d{{2}})(?: \[YANKED\])?$")
LINK_DEF = re.compile(r"^\[([^\]]+)\]:\s*(\S+)\s*$")
INLINE_LINK = re.compile(r"\]\(([^)\s]+)\)")
REF_LINK = re.compile(r"\[[^\]]*\]\[([^\]]+)\]")
FIELD_LINE = re.compile(r"^- ([^:：]+)[:：]\s*(.*)$")
SCRIPTS = {
    "cjk": re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"),
    "latin": re.compile(r"[A-Za-z]"),
}


def semver_key(version: str) -> tuple:
    """Sort key per SemVer 2.0.0 precedence (build metadata ignored; a pre-release sorts below its release)."""
    core, _, pre = version.split("+")[0].partition("-")
    nums = tuple(int(n) for n in core.split("."))
    if not pre:
        return (*nums, 1, ())
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return (*nums, 0, parts)


def split_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def lint_changelog(text: str, name: str, opts: argparse.Namespace) -> list[str]:
    problems: list[str] = []
    lines = text.splitlines()

    def err(no: int, msg: str) -> None:
        problems.append(f"{name}:{no}: {msg}")

    defs: dict[str, str] = {}
    first_def = None
    for no, line in enumerate(lines, 1):
        m = LINK_DEF.match(line)
        if m:
            defs[m.group(1).lower()] = m.group(2)
            first_def = first_def or no

    headings = [(no, line) for no, line in enumerate(lines, 1) if line.startswith("## ")]
    first_h2 = headings[0][0] if headings else len(lines) + 1

    first_text = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first_text is None or not lines[first_text].startswith("# "):
        err(1, "the first line must be a `# ` title")
    if opts.intro_links:
        intro = "\n".join(lines[: first_h2 - 1])
        urls = INLINE_LINK.findall(intro) + [
            defs[ref.lower()] for ref in REF_LINK.findall(intro) if ref.lower() in defs
        ]
        if not any(KEEP_A_CHANGELOG.match(u) for u in urls):
            err(1, "intro must link Keep a Changelog 1.1.0 (https://keepachangelog.com/<lang>/1.1.0/)")
        if not any(SEMVER_SPEC.match(u) for u in urls):
            err(1, "intro must link Semantic Versioning 2.0.0 (https://semver.org/spec/v2.0.0.html)")

    if not headings:
        err(1, "no `## [Unreleased]` heading")
        return problems
    unreleased = [no for no, line in headings if line == "## [Unreleased]"]
    if len(unreleased) != 1:
        err(unreleased[1] if len(unreleased) > 1 else headings[0][0], "exactly one `## [Unreleased]` heading required")
    elif unreleased[0] != headings[0][0]:
        err(unreleased[0], "`## [Unreleased]` must be the first release heading")

    releases: list[tuple[int, str, str]] = []
    for no, line in headings:
        if line == "## [Unreleased]":
            continue
        m = RELEASE_HEADING.match(line)
        if not m:
            err(no, f"release heading must be `## [x.y.z] - YYYY-MM-DD` (optional ` [YANKED]`): {line!r}")
            continue
        try:
            date.fromisoformat(m.group(5))
        except ValueError:
            err(no, f"invalid ISO 8601 date {m.group(5)!r}")
            continue
        releases.append((no, m.group(1), m.group(5)))
    for (_, v1, d1), (no2, v2, d2) in zip(releases, releases[1:]):
        if semver_key(v1) <= semver_key(v2):
            err(no2, f"releases must be newest first: {v2} after {v1}")
        if d1 < d2:
            err(no2, f"release dates must not go back up the file: {d2} after {d1}")
    seen: set[str] = set()
    for no, version, _ in releases:
        if version in seen:
            err(no, f"duplicate release {version}")
        seen.add(version)

    for no, line in headings:
        if line == "## [Unreleased]":
            label = "Unreleased"
        else:
            m = RELEASE_HEADING.match(line)
            if not m:
                continue
            label = m.group(1)
        url = defs.get(label.lower())
        if url is None:
            if opts.link_refs:
                err(no, f"no link reference `[{label}]: <url>` for this heading")
        elif not url.startswith("https://"):
            err(no, f"link reference for [{label}] must be an https URL")
    if first_def is not None:
        for no in range(first_def, len(lines) + 1):
            line = lines[no - 1]
            if line.strip() and not LINK_DEF.match(line):
                err(no, "link references belong together at the bottom of the file")

    script = SCRIPTS.get(opts.entry_script)
    prefixes = split_csv(opts.group_prefixes)
    limit = first_def or len(lines) + 1
    bounds = [no for no, _ in headings] + [limit]
    for (start, heading), end in zip(headings, bounds[1:]):
        types: list[tuple[int, str, list[int]]] = []
        for no in range(start + 1, min(end, limit)):
            line = lines[no - 1]
            if line.startswith("### "):
                types.append((no, line[4:].strip(), []))
            elif line.strip():
                if not types:
                    err(no, f"text under {heading!r} must sit in a `### <type>` section")
                elif not line.startswith("- "):
                    err(no, "one entry per line: start with `- `, no wrapped lines or nested bullets")
                else:
                    types[-1][2].append(no)
        names = [t for _, t, _ in types]
        for no, tname, entries in types:
            if tname not in CHANGE_TYPES:
                err(no, f"change type {tname!r} is not one of {', '.join(CHANGE_TYPES)}")
            if not entries:
                err(no, f"empty section `### {tname}`: delete it")
            for e in entries:
                body = lines[e - 1][2:]
                if script and not script.search(body):
                    err(e, f"entries are written in the project's language (script check: {opts.entry_script})")
                if opts.max_entry_chars and len(body) > opts.max_entry_chars:
                    err(e, f"entry is {len(body)} characters, more than --max-entry-chars {opts.max_entry_chars}: keep the entry short and put the detail in the docs it links")
                if prefixes and not any(re.match(rf"{re.escape(p)}\s*[:：]", body) for p in prefixes):
                    err(e, f"entry must start with a group prefix and a colon: {', '.join(prefixes)}")
        for tname in set(names):
            if tname in CHANGE_TYPES and names.count(tname) > 1:
                err([no for no, n, _ in types if n == tname][1], f"duplicate `### {tname}`")
        order = [CHANGE_TYPES.index(n) for n in names if n in CHANGE_TYPES]
        if order != sorted(order):
            err(start, f"change types must follow the order {', '.join(CHANGE_TYPES)}")
    return problems


def lint_roadmap(text: str, doc: Path, opts: argparse.Namespace) -> list[str]:
    problems: list[str] = []
    lines = text.splitlines()
    sections = split_csv(opts.roadmap_sections)
    fields = split_csv(opts.roadmap_fields)
    statuses = set(split_csv(opts.statuses))
    status_field = opts.status_field or (fields[0] if fields else "")
    owner = opts.owner_section

    def err(no: int, msg: str) -> None:
        problems.append(f"{doc.name}:{no}: {msg}")

    first_text = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first_text is None or not lines[first_text].startswith("# "):
        err(1, "the first line must be a `# ` title")

    h2 = [(no, line[3:].strip()) for no, line in enumerate(lines, 1) if line.startswith("## ")]
    names = [n for _, n in h2]
    for required in [*sections, *([owner] if owner else [])]:
        if required not in names:
            err(1, f"missing `## {required}` heading")
    present = [n for n in sections if n in names]
    if [n for n in names if n in sections] != present:
        err(1, f"sections must appear in this order: {', '.join(sections)}")
    if owner and owner in names and names.index(owner) < max((names.index(n) for n in present), default=-1):
        err(1, f"`## {owner}` goes after the last of {', '.join(sections)}")

    titles: dict[str, int] = {}
    for i, (start, name) in enumerate(h2):
        if name not in sections:
            continue
        end = h2[i + 1][0] if i + 1 < len(h2) else len(lines) + 1
        items: list[tuple[int, str, dict[str, tuple[int, str]]]] = []
        for no in range(start + 1, end):
            line = lines[no - 1]
            if line.startswith("### "):
                title = line[4:].strip()
                if title in titles:
                    err(no, f"duplicate item title {title!r} (first at line {titles[title]})")
                titles[title] = no
                items.append((no, title, {}))
            elif line.startswith("- ") and items:
                m = FIELD_LINE.match(line)
                if m:
                    items[-1][2][m.group(1).strip()] = (no, m.group(2))
        for no, title, found in items:
            for field in fields:
                if field not in found:
                    err(no, f"item {title!r} lacks a `- {field}:` line")
            if status_field in found and statuses:
                value = re.split(r"[（(]", found[status_field][1])[0].strip()
                if value not in statuses:
                    err(found[status_field][0], f"status {value!r} must be one of {', '.join(sorted(statuses))}")
            docs = opts.docs_field
            if docs and docs in found and not (INLINE_LINK.search(found[docs][1]) or "`" in found[docs][1]):
                err(found[docs][0], f"item {title!r}: {docs} must link or name a file")

    for no, line in enumerate(lines, 1):
        for ref in INLINE_LINK.findall(line):
            if ref.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path = ref.split("#", 1)[0].split("?", 1)[0]
            if path and not (doc.parent / path).exists():
                err(no, f"link target {ref!r} does not exist")
    return problems


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n")[0],
        epilog="Exit status: 0 clean, 1 problems found, 2 usage error or missing file.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--changelog", type=Path, help="CHANGELOG file to lint (default ./CHANGELOG.md when neither file flag is given)")
    p.add_argument("--roadmap", type=Path, help="ROADMAP file to lint (default ./ROADMAP.md when neither file flag is given)")
    p.add_argument("--entry-script", choices=["none", "cjk", "latin"], default="none",
                   help="every changelog entry must contain characters of this script (default none: no check)")
    p.add_argument("--group-prefixes", default="",
                   help="comma-separated group prefixes; each entry must start with one followed by ':' or '：' (default: no check)")
    p.add_argument("--max-entry-chars", type=int, default=0, metavar="N",
                   help="an entry (the text after `- `) may have at most N characters; 0 turns the check off (default 0)")
    p.add_argument("--no-intro-links", dest="intro_links", action="store_false",
                   help="do not require Keep a Changelog 1.1.0 and SemVer 2.0.0 links in the changelog intro")
    p.add_argument("--no-link-refs", dest="link_refs", action="store_false",
                   help="do not require a link reference per release heading (for a repository with no remote); references that exist must still be https")
    p.add_argument("--roadmap-sections", default="Now,Next,Later", help="comma-separated section headings in order (default Now,Next,Later)")
    p.add_argument("--owner-section", default="",
                   help="heading of the owner-decision section that must follow the last section (default: not required)")
    p.add_argument("--roadmap-fields", default="Status,Goal,Deliverables,Done when,Depends on,Docs",
                   help="comma-separated bullet names every roadmap item must carry (default 'Status,Goal,Deliverables,Done when,Depends on,Docs')")
    p.add_argument("--status-field", default="", help="field holding the status word (default: first of --roadmap-fields)")
    p.add_argument("--statuses", default="In progress,Not started,Blocked",
                   help="comma-separated allowed status words; empty disables the check (default 'In progress,Not started,Blocked')")
    p.add_argument("--docs-field", default="Docs", help="field that must contain a link or a `file` name; empty disables (default Docs)")
    return p


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    opts = build_parser().parse_args()
    changelog, roadmap = opts.changelog, opts.roadmap
    if changelog is None and roadmap is None:
        changelog, roadmap = Path("CHANGELOG.md"), Path("ROADMAP.md")

    problems: list[str] = []
    missing = [path for path in (changelog, roadmap) if path is not None and not path.is_file()]
    if missing:
        for path in missing:
            print(f"error: file not found: {path} (pass --changelog / --roadmap with the right path)", file=sys.stderr)
        return 2
    if changelog is not None:
        problems += lint_changelog(changelog.read_text(encoding="utf-8"), changelog.name, opts)
    if roadmap is not None:
        problems += lint_roadmap(roadmap.read_text(encoding="utf-8"), roadmap, opts)
    if problems:
        print("changelog/roadmap lint failed:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    print("changelog/roadmap lint passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
