"""Check that every skill lists the sources behind its recommendations (PRINCIPLES §5).

Each skill has `references/sources.md` with one table whose columns are `Claim | Source | Checked`:
Claim is the recommendation the row supports; Source is a primary URL or `house convention`; Checked is the
date (YYYY-MM-DD) the claim was last verified against the source, or `unverified`. The file is for maintainers
and is never linked from SKILL.md, so it is not loaded while the skill is used.

Errors (exit 1): a skill without the file, a missing or empty table, a row without a URL or `house convention`,
a Checked cell that is neither a real past date nor `unverified`, or a SKILL.md that mentions sources.md.
Warnings (exit 0 unless --strict): rows older than --stale-days and `unverified` rows; with --online, URLs
that answer with anything but 2xx/3xx or do not answer. A per-skill summary is always printed.

Exit status: 0 valid, 1 problems found (or warnings with --strict), 2 usage error.
"""
from __future__ import annotations

import argparse
import datetime
import io
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "venv"}
SOURCES_PATH = Path("references") / "sources.md"
HEADER = ("claim", "source", "checked")
URL_RE = re.compile(r"https?://[^\s)>\]|`]+")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HOUSE = "house convention"
UNVERIFIED = "unverified"


def split_row(line: str) -> list[str]:
    """Cells of one table row; `\\|` is a literal pipe inside a cell."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells = re.split(r"(?<!\\)\|", body)
    return [c.replace("\\|", "|").strip() for c in cells]


def is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c) for c in cells)


def parse_sources(text: str) -> tuple[list[dict], list[str]]:
    """Return (rows, problems). A row is {line, claim, source, checked}; problems are `line N: message` strings."""
    rows: list[dict] = []
    problems: list[str] = []
    in_table = False
    found_header = False
    for no, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if not line.lstrip().startswith("|"):
            in_table = False
            continue
        cells = split_row(line)
        if not in_table:
            if tuple(c.lower() for c in cells) == HEADER:
                in_table = found_header = True
            continue
        if is_separator(cells):
            continue
        if len(cells) != 3:
            problems.append(f"line {no}: expected 3 cells (Claim | Source | Checked), found {len(cells)}")
            continue
        rows.append({"line": no, "claim": cells[0], "source": cells[1], "checked": cells[2]})
    if not found_header:
        problems.append("no table with the columns `Claim | Source | Checked`")
    elif not rows and not problems:
        problems.append("the table has no rows")
    return rows, problems


def row_problems(row: dict, today: datetime.date) -> list[str]:
    out: list[str] = []
    where = f"line {row['line']}"
    if not row["claim"]:
        out.append(f"{where}: empty Claim")
    if not URL_RE.search(row["source"]) and HOUSE not in row["source"].lower():
        out.append(f"{where}: Source has neither a URL nor `{HOUSE}`: {row['source']!r}")
    checked = row["checked"]
    if checked != UNVERIFIED:
        if not DATE_RE.match(checked):
            out.append(f"{where}: Checked must be YYYY-MM-DD or `{UNVERIFIED}`, not {checked!r}")
        else:
            try:
                when = datetime.date.fromisoformat(checked)
            except ValueError:
                out.append(f"{where}: Checked {checked!r} is not a real date")
            else:
                if when > today:
                    out.append(f"{where}: Checked {checked} is in the future")
    return out


def latest_today() -> datetime.date:
    """The latest calendar date anywhere on Earth now (UTC+14), so a row dated in the author's
    time zone is never "in the future" on a machine or CI runner west of it."""
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=14)).date()


def load_skill(skill_dir: Path, today: datetime.date) -> tuple[list[dict], list[str]]:
    """Rows and errors (without the skill prefix) for one skill folder."""
    errors: list[str] = []
    path = skill_dir / SOURCES_PATH
    skill_md = skill_dir / "SKILL.md"
    if skill_md.is_file() and re.search(r"sources\.md", skill_md.read_text(encoding="utf-8", errors="replace"), re.I):
        errors.append("SKILL.md must not mention sources.md: it is a maintainer file and must not be loaded while the skill is used")
    if not path.is_file():
        errors.append(f"missing {SOURCES_PATH.as_posix()} (table `Claim | Source | Checked`, PRINCIPLES §5)")
        return [], errors
    rows, problems = parse_sources(path.read_text(encoding="utf-8"))
    errors += [f"{SOURCES_PATH.as_posix()}: {p}" for p in problems]
    for row in rows:
        errors += [f"{SOURCES_PATH.as_posix()}: {p}" for p in row_problems(row, today)]
    return rows, errors


def find_skills(root: Path, skills_dirs: list[str] | None) -> list[Path]:
    bases = [root / d for d in skills_dirs] if skills_dirs else sorted(
        p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "scripts"
    )
    return sorted(
        path.parent for base in bases if base.is_dir() for path in base.rglob("SKILL.md")
        if not any(part in SKIP_DIRS for part in path.parts)
    )


def stale_rows(rows: list[dict], today: datetime.date, stale_days: int) -> list[tuple[dict, str]]:
    """Rows that need a re-check: `unverified` or older than stale_days (only rows with a valid date or `unverified`)."""
    out: list[tuple[dict, str]] = []
    for row in rows:
        if row["checked"] == UNVERIFIED:
            out.append((row, UNVERIFIED))
        elif DATE_RE.match(row["checked"]):
            try:
                age = (today - datetime.date.fromisoformat(row["checked"])).days
            except ValueError:
                continue
            if age > stale_days:
                out.append((row, f"checked {age} days ago"))
    return out


def urls_of(rows: list[dict]) -> list[str]:
    seen: list[str] = []
    for row in rows:
        for url in URL_RE.findall(row["source"]):
            url = url.rstrip(".,;:")
            if url not in seen:
                seen.append(url)
    return seen


def probe(url: str, timeout: float) -> str:
    """'' when the URL answers 2xx/3xx (redirects are followed), otherwise a short reason. HEAD first, GET when HEAD fails."""
    headers = {"User-Agent": "dugout-skills-check-sources/1"}
    reason = ""
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if 200 <= resp.status < 400:
                    return ""
                reason = f"HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            reason = f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = f"no answer ({getattr(exc, 'reason', exc)})"
    return reason


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n")[0],
        epilog="Exit status: 0 valid, 1 problems found (or warnings with --strict), 2 usage error. Details: PRINCIPLES §5.",
    )
    p.add_argument("--root", type=Path, default=here.parent, help="repository root (default: the folder above scripts/)")
    p.add_argument("--skills-dir", action="append", metavar="DIR", help="category folder to scan (repeatable; default: every visible top-level folder except scripts/)")
    p.add_argument("--stale-days", type=int, default=365, metavar="N", help="warn about rows checked more than N days ago and about `unverified` rows (default 365)")
    p.add_argument("--strict", action="store_true", help="exit 1 when there are warnings (stale, unverified, unreachable URLs)")
    p.add_argument("--online", action="store_true", help="request every URL (HEAD, then GET) and warn about answers other than 2xx/3xx")
    p.add_argument("--timeout", type=float, default=15.0, metavar="SECONDS", help="per-request timeout with --online (default 15)")
    p.add_argument("--today", metavar="YYYY-MM-DD", help="date used for age and future-date checks (default: today)")
    opts = p.parse_args(argv)
    if opts.stale_days < 0:
        p.error("--stale-days must not be negative")
    try:
        today = datetime.date.fromisoformat(opts.today) if opts.today else latest_today()
    except ValueError:
        p.error(f"--today {opts.today!r} is not a YYYY-MM-DD date")
    root = opts.root.resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2
    skills = find_skills(root, opts.skills_dir)
    if not skills:
        print(f"error: no SKILL.md under {root}", file=sys.stderr)
        return 2

    errors: list[str] = []
    warnings: list[str] = []
    summary: list[str] = []
    all_rows: list[dict] = []
    for skill in skills:
        label = skill.relative_to(root).as_posix()
        rows, errs = load_skill(skill, today)
        errors += [f"{label}: {e}" for e in errs]
        for row, why in stale_rows(rows, today, opts.stale_days):
            warnings.append(f"{label}/{SOURCES_PATH.as_posix()}:{row['line']}: {why}: {row['claim'][:90]}")
        verified = sum(1 for r in rows if DATE_RE.match(r["checked"]))
        unverified = sum(1 for r in rows if r["checked"] == UNVERIFIED)
        house = sum(1 for r in rows if HOUSE in r["source"].lower() and not URL_RE.search(r["source"]))
        summary.append(f"{'FAIL' if errs else 'ok  '} {label}: {len(rows)} row(s), {verified} verified, {unverified} unverified, {house} house convention")
        all_rows += rows

    if opts.online:
        for url in urls_of(all_rows):
            reason = probe(url, opts.timeout)
            if reason:
                warnings.append(f"{url}: {reason}")

    print("\n".join(summary))
    total_v = sum(1 for r in all_rows if DATE_RE.match(r["checked"]))
    total_u = sum(1 for r in all_rows if r["checked"] == UNVERIFIED)
    print(f"total: {len(all_rows)} row(s), {total_v} verified, {total_u} unverified, {len(skills)} skill(s)")
    if warnings:
        print(f"\nwarnings ({len(warnings)}; rows older than {opts.stale_days} days, unverified rows, unreachable URLs):")
        for w in warnings:
            print(f"  {w}")
    if errors:
        print(f"\nsources check failed ({len(errors)} problem(s)):\n  " + "\n  ".join(errors), file=sys.stderr)
        return 1
    if warnings and opts.strict:
        print("\nwarnings are errors with --strict", file=sys.stderr)
        return 1
    print("\nsources check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
