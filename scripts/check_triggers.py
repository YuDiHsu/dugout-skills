#!/usr/bin/env python3
"""Offline lexical check of skill descriptions against realistic requests (Python 3.9+, standard library only).

Every skill may ship `evals/triggers.json`:
    {"should_trigger": ["request the skill must be found for", ...],
     "should_not_trigger": ["near-miss request that belongs to a sibling skill", ...]}

For each request the script ranks ALL skills by a BM25 score of the request against the skill's name plus
description (lowercased, stopwords removed, simple suffix stripping; Chinese, Japanese and Korean text is split into
character bigrams). A should_trigger request passes when its skill is in the top N (default 3, ties count against the
skill); a should_not_trigger request passes when the skill is not ranked first (a tie for first counts as first).

This is a cheap, deterministic proxy for description quality. It finds descriptions that lack the words users
actually say and descriptions that are too close to a sibling. It is NOT the harness's matching, which reads the
descriptions with a model: a pass here does not prove a skill triggers, and a miss is a hint to read the
description, not proof it is wrong. No model is called.

Exit status: 0 no misses (or --report), 1 at least one miss, 2 usage error or a missing or malformed triggers.json.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate import read_front_matter, unquote  # noqa: E402

EVALS_FILE = "evals/triggers.json"
SKIP_DIRS = {"__pycache__", ".git"}
K1, B = 1.5, 0.75
CJK = r"\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af"
TOKEN_RE = re.compile(rf"[a-z0-9]+|[{CJK}]+")
STOPWORDS = frozenset(
    """a about after all also an and any are as at be been before but by can could do does for from had has have how i
    if in into is it its me my no not of on one only or our out so than that the their them then there these they this
    to up us use used using want was we were what when where which while who why will with without would you your
    please need needs just should shall let make get got""".split()
)


def stem(word: str) -> str:
    """Fold `rename`, `renames`, `renamed`, `renaming` and `commit`, `committing` together; not a full stemmer."""
    if not word.isascii() or len(word) <= 3:
        return word
    for suffix in ("ies", "ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            if suffix == "s" and word.endswith(("ss", "us", "is")):
                return word
            word = word[: -len(suffix)] + ("y" if suffix == "ies" else "")
            if suffix in ("ing", "ed") and len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeioulsz":
                word = word[:-1]
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for run in TOKEN_RE.findall(text.lower()):
        if run[0].isascii():
            if run not in STOPWORDS:
                tokens.append(stem(run))
        elif len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


class Index:
    """BM25 over a small set of documents; scores are only compared within one query."""

    def __init__(self, docs: dict[str, str]) -> None:
        self.names = sorted(docs)
        self.tf = {}
        for name in self.names:
            counts: dict[str, int] = {}
            for tok in tokenize(docs[name]):
                counts[tok] = counts.get(tok, 0) + 1
            self.tf[name] = counts
        self.length = {n: sum(c.values()) for n, c in self.tf.items()}
        self.avg = sum(self.length.values()) / max(len(self.names), 1)
        df: dict[str, int] = {}
        for counts in self.tf.values():
            for tok in counts:
                df[tok] = df.get(tok, 0) + 1
        total = len(self.names)
        self.idf = {t: math.log(1 + (total - n + 0.5) / (n + 0.5)) for t, n in df.items()}

    def scores(self, query: str) -> dict[str, float]:
        terms = set(tokenize(query))
        result = {}
        for name in self.names:
            counts, norm = self.tf[name], 1 - B + B * self.length[name] / self.avg
            result[name] = sum(
                self.idf[t] * counts[t] * (K1 + 1) / (counts[t] + K1 * norm) for t in terms if t in counts
            )
        return result


def rank_of(scores: dict[str, float], name: str) -> int:
    """1 + the number of other skills scoring at least as high; a score of 0 ranks last (nothing matched; callers
    treat it as a miss whatever the cutoff)."""
    if scores[name] <= 0:
        return len(scores)
    return 1 + sum(1 for other, s in scores.items() if other != name and s >= scores[name])


def is_first(scores: dict[str, float], name: str) -> bool:
    return scores[name] > 0 and scores[name] >= max(scores.values())


def top_names(scores: dict[str, float], n: int) -> list[str]:
    return [k for k, v in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:n] if v > 0]


def find_skills(root: Path) -> dict[str, Path]:
    skills: dict[str, Path] = {}
    bases = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "scripts")
    for base in bases:
        for md in sorted(base.rglob("SKILL.md")):
            if not any(part in SKIP_DIRS for part in md.parts):
                skills[md.parent.name] = md.parent
    return skills


def load_description(skill_dir: Path) -> tuple[str, str]:
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    meta, _, problems = read_front_matter(text)
    if problems:
        raise ValueError(f"{skill_dir.name}: SKILL.md front matter: {problems[0]}")
    name = unquote(meta.get("name", ""))[0] or skill_dir.name
    return name, unquote(meta.get("description", ""))[0]


def load_evals(skill_dir: Path) -> dict[str, list[str]]:
    path = skill_dir / EVALS_FILE
    if not path.is_file():
        raise ValueError(f"{skill_dir.name}: missing {EVALS_FILE}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{skill_dir.name}/{EVALS_FILE}: not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"should_trigger", "should_not_trigger"}:
        raise ValueError(f'{skill_dir.name}/{EVALS_FILE}: must be an object with exactly "should_trigger" and "should_not_trigger"')
    for key, items in data.items():
        if not isinstance(items, list) or not all(isinstance(i, str) and i.strip() for i in items):
            raise ValueError(f"{skill_dir.name}/{EVALS_FILE}: {key} must be a list of non-empty strings")
    if not data["should_trigger"]:
        raise ValueError(f"{skill_dir.name}/{EVALS_FILE}: should_trigger is empty")
    return data


def evaluate(root: Path, top: int) -> tuple[list[dict], list[str]]:
    """Return (one result row per skill, precondition errors)."""
    skills = find_skills(root)
    errors: list[str] = []
    docs: dict[str, str] = {}
    for dirname, path in skills.items():
        try:
            name, desc = load_description(path)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        docs[dirname] = f"{name.replace('-', ' ')} {desc}"
    if not docs:
        return [], errors or [f"no SKILL.md under {root}"]
    index = Index(docs)
    rows = []
    for dirname in sorted(docs):
        try:
            evals = load_evals(skills[dirname])
        except ValueError as exc:
            errors.append(str(exc))
            continue
        row = {"skill": dirname, "trigger_total": 0, "trigger_ok": 0, "not_total": 0, "not_ok": 0, "misses": []}
        for request in evals["should_trigger"]:
            scores = index.scores(request)
            rank = rank_of(scores, dirname)
            row["trigger_total"] += 1
            if scores[dirname] > 0 and rank <= top:
                row["trigger_ok"] += 1
            elif scores[dirname] <= 0:
                row["misses"].append(("should_trigger", request, f"no word of the request matches this skill; top: {', '.join(top_names(scores, top)) or 'nothing matched'}"))
            else:
                row["misses"].append(("should_trigger", request, f"rank {rank}, top: {', '.join(top_names(scores, top))}"))
        for request in evals["should_not_trigger"]:
            scores = index.scores(request)
            row["not_total"] += 1
            if not is_first(scores, dirname):
                row["not_ok"] += 1
            else:
                row["misses"].append(("should_not_trigger", request, "ranked first"))
        rows.append(row)
    return rows, errors


def render(rows: list[dict], top: int) -> str:
    width = max([len(r["skill"]) for r in rows] + [5])
    head = f"trigger (top {top})"

    def line(label: str, t: str, n: str, mark: str = "") -> str:
        return f"{label.ljust(width)}  {t.ljust(len(head))}  {n.ljust(9)}{mark}".rstrip()

    lines = [line("skill", head, "not first")]
    for r in rows:
        lines.append(line(r["skill"], f"{r['trigger_ok']}/{r['trigger_total']}", f"{r['not_ok']}/{r['not_total']}", "MISS" if r["misses"] else ""))
    t_ok, t_all = sum(r["trigger_ok"] for r in rows), sum(r["trigger_total"] for r in rows)
    n_ok, n_all = sum(r["not_ok"] for r in rows), sum(r["not_total"] for r in rows)
    lines.append(line("total", f"{t_ok}/{t_all}", f"{n_ok}/{n_all}"))
    for r in rows:
        if r["misses"]:
            lines.append(f"\n{r['skill']}:")
            lines += [f"  {kind}: {request!r} -> {detail}" for kind, request, detail in r["misses"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog="Exit status: 0 no misses or --report, 1 misses, 2 usage or evals error.")
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent, help="repository root (default: the folder above scripts/)")
    p.add_argument("--top", type=int, default=3, help="a should_trigger request must rank its skill within this many (default 3)")
    p.add_argument("--report", action="store_true", help="print the table and misses but exit 0 when there are only misses")
    opts = p.parse_args(argv)
    if opts.top < 1:
        print("error: --top must be at least 1", file=sys.stderr)
        return 2
    rows, errors = evaluate(opts.root.resolve(), opts.top)
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    if errors:
        return 2
    print(render(rows, opts.top))
    misses = sum(len(r["misses"]) for r in rows)
    print(f"\n{misses} miss(es). Lexical proxy only; the harness matches descriptions with a model.")
    return 0 if opts.report or not misses else 1


if __name__ == "__main__":
    sys.exit(main())
