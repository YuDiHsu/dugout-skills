#!/usr/bin/env python3
"""Check skill descriptions against realistic requests: offline lexical proxy (default) or a model (Python 3.9+, standard library only).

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
description, not proof it is wrong. No model is called in this default mode (it is what CI runs).

Model mode (--model-cmd "<command>") measures the discrimination the way harnesses pick skills. Agent Skills use
progressive disclosure: at startup the agent sees only each skill's `name` and `description`, and loads a skill's body
when the request matches that description (https://agentskills.io/what-are-skills; Anthropic, "Agent Skills" overview,
https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview, level 1: metadata). For each distinct
request the script builds ONE prompt that lists every skill as `- name: description` (exactly the front-matter text,
sorted by name), quotes the request and asks which skills the agent would load, answering with one JSON object
`{"skills": ["name", ...]}`. The command receives the prompt on stdin, or as an argument when the command contains the
literal `{prompt}` (substituted inside the argument after splitting, so no quoting is needed); it runs without a shell, in
an empty temporary directory, and must print the answer on stdout. The first JSON object with a "skills" list in the
output is the answer; anything else is "unparseable" and counts as a miss (shown). The answer depends only on the prompt,
so use a command that loads no project context, tools or skills of its own. The model is a sampled, non-deterministic
judge: read a miss as a hint, rerun before changing a description, and keep `--cache` to make reruns cheap.

Scoring: a should_trigger request is a hit when its skill is among the chosen skills; a should_not_trigger request is a
hit when its skill is not chosen. Recall = should_trigger hits / should_trigger requests. Precision = of the chosen
(request, skill) pairs that the evals label, the share that is right: a pair is right when the request is in that
skill's should_trigger, wrong when it is in that skill's should_not_trigger or when it is in another skill's
should_trigger and not in this one's; pairs the evals say nothing about are not counted.

Working local command with omp (print mode; no tools, skills, rules, context files, extensions or session; a neutral
system prompt; the fast model of the "tiny" role, run `omp models` to list others):
    python scripts/check_triggers.py --jobs 4 --cache "$TMPDIR/trigger-cache.json" --model-cmd \\
      "omp -p --model anthropic/claude-haiku-5-5 --thinking off --no-tools --no-skills --no-rules --no-context-files \\
       --no-extensions --no-session --no-title --system-prompt 'Answer only in the requested format.'"
Other CLIs follow the same shape (prompt on stdin or via {prompt}); these forms are NOT tested here, check each CLI's
`--help` for the flags that turn off tools and project context: `claude -p`, `gemini -p`, `codex exec`. Use forward
slashes in paths inside --model-cmd (it is split with POSIX shlex rules, so backslashes would be eaten).

Exit status: 0 no misses (or --report), 1 at least one miss (model mode: recall or precision below its threshold, or
any unparseable answer), 2 usage error or a missing or malformed triggers.json.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import io
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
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


def load_catalog(root: Path) -> tuple[dict[str, Path], dict[str, tuple[str, str]], list[str]]:
    """Return (skill folders by folder name, (front-matter name, description) by folder name, errors)."""
    skills = find_skills(root)
    errors: list[str] = []
    descriptions: dict[str, tuple[str, str]] = {}
    for dirname, path in skills.items():
        try:
            descriptions[dirname] = load_description(path)
        except ValueError as exc:
            errors.append(str(exc))
    return skills, descriptions, errors


def evaluate(root: Path, top: int) -> tuple[list[dict], list[str]]:
    """Return (one result row per skill, precondition errors)."""
    skills, descriptions, errors = load_catalog(root)
    docs = {dirname: f"{name.replace('-', ' ')} {desc}" for dirname, (name, desc) in descriptions.items()}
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


# ---- model mode -------------------------------------------------------------------------------------------------

PROMPT_PLACEHOLDER = "{prompt}"
RAW_TAIL = 160


def build_prompt(catalog: dict[str, str], request: str) -> str:
    """One prompt: every skill as `- name: description` (sorted by name), the request, a strict answer format."""
    listing = "\n".join(f"- {name}: {catalog[name]}" for name in sorted(catalog))
    return (
        "You are the skill selector of a coding agent. The agent can see only the name and description of each skill "
        "below; it loads a skill's full instructions only when the user's request matches that description.\n\n"
        f"Available skills:\n{listing}\n\n"
        f"User request:\n<request>\n{request}\n</request>\n\n"
        "Which skills, if any, would the agent load for this request? Choose a skill only when its description says it "
        "applies; choose none when no description fits. Answer with exactly one JSON object and nothing else: "
        '{"skills": ["skill-name", ...]}, using the names exactly as listed, or {"skills": []} when none applies.'
    )


def parse_answer(output: str) -> list[str] | None:
    """The "skills" list of the first JSON object in the output that has one (code fences and chatter around it are
    ignored), or None when there is none."""
    decoder = json.JSONDecoder()
    start = output.find("{")
    while start != -1:
        try:
            value, end = decoder.raw_decode(output, start)
        except ValueError:
            start = output.find("{", start + 1)
            continue
        if isinstance(value, dict) and isinstance(value.get("skills"), list) and all(isinstance(s, str) for s in value["skills"]):
            return [s.strip() for s in value["skills"]]
        start = output.find("{", end if isinstance(value, dict) else start + 1)
    return None


def command_argv(command: str, prompt: str) -> tuple[list[str], str | None]:
    """Split the command; return (argv, stdin text). `{prompt}` inside an argument is replaced and stdin stays empty."""
    argv = shlex.split(command)
    if not argv:
        raise ValueError("--model-cmd is empty")
    exe = shutil.which(argv[0])
    if exe:
        argv[0] = exe
    if any(PROMPT_PLACEHOLDER in arg for arg in argv):
        return [arg.replace(PROMPT_PLACEHOLDER, prompt) for arg in argv], None
    return argv, prompt


def cache_key(command: str, prompt: str) -> str:
    return hashlib.sha256(f"{command}\0{prompt}".encode("utf-8")).hexdigest()


def run_model(command: str, prompt: str, timeout: float, cwd: str) -> tuple[str | None, str]:
    """Run the command once; return (stdout, "") on success or (None, reason)."""
    try:
        argv, stdin = command_argv(command, prompt)
        done = subprocess.run(argv, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout:g}s"
    except (OSError, ValueError) as exc:
        return None, f"cannot run the command: {exc}"
    if done.returncode != 0:
        tail = " ".join((done.stderr or done.stdout or "").split())[-RAW_TAIL:]
        return None, f"command exited {done.returncode}: {tail}"
    return done.stdout, ""


def load_cache(path: Path | None) -> dict[str, str]:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"cache {path}: not valid JSON ({exc}); delete it or point --cache elsewhere") from exc
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError(f"cache {path}: not a cache written by this script; delete it or point --cache elsewhere")
    return data


def save_cache(path: Path, cache: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def ask_models(command: str, prompts: dict[str, str], cache: dict[str, str], jobs: int, timeout: float) -> dict[str, tuple[str | None, str]]:
    """Answer every prompt (request -> prompt): from the cache, else by running the command with `jobs` in parallel.
    New successful answers are added to `cache`. Return request -> (output or None, failure reason)."""
    results: dict[str, tuple[str | None, str]] = {}
    todo: list[str] = []
    for request, prompt in prompts.items():
        cached = cache.get(cache_key(command, prompt))
        if cached is None:
            todo.append(request)
        else:
            results[request] = (cached, "")
    if todo:
        with tempfile.TemporaryDirectory(prefix="check-triggers-") as cwd, concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(run_model, command, prompts[r], timeout, cwd): r for r in todo}
            for future in concurrent.futures.as_completed(futures):
                request = futures[future]
                results[request] = future.result()
                output = results[request][0]
                if output is not None:
                    cache[cache_key(command, prompts[request])] = output
    return results


def evaluate_model(root: Path, command: str, only: list[str], limit: int | None, jobs: int, timeout: float, cache_path: Path | None) -> tuple[list[dict], dict, list[str]]:
    """Return (one row per skill, overall numbers, precondition errors) for the model mode."""
    skills, descriptions, errors = load_catalog(root)
    if not descriptions:
        return [], {}, errors or [f"no SKILL.md under {root}"]
    unknown = [s for s in only if s not in descriptions]
    if unknown:
        return [], {}, errors + [f"--skill: no such skill: {', '.join(unknown)} (known: {', '.join(sorted(descriptions))})"]
    evals: dict[str, dict[str, list[str]]] = {}
    for dirname in sorted(descriptions):
        try:
            evals[dirname] = load_evals(skills[dirname])
        except ValueError as exc:
            errors.append(str(exc))
    try:
        cache = load_cache(cache_path)
    except ValueError as exc:
        errors.append(str(exc))
    if errors:
        return [], {}, errors
    name_of = {d: descriptions[d][0] for d in descriptions}
    catalog = {name_of[d]: descriptions[d][1] for d in descriptions}
    selected = [d for d in sorted(descriptions) if not only or d in only or name_of[d] in only]
    chosen_evals = {d: {k: (v[:limit] if limit else v) for k, v in evals[d].items()} for d in selected}
    requests = list(dict.fromkeys(r for d in selected for k in chosen_evals[d] for r in chosen_evals[d][k]))
    prompts = {r: build_prompt(catalog, r) for r in requests}
    fresh = sum(1 for r in requests if cache_key(command, prompts[r]) not in cache)
    try:
        results = ask_models(command, prompts, cache, jobs, timeout)
    finally:
        if cache_path is not None and cache:
            save_cache(cache_path, cache)
    answers: dict[str, tuple[list[str] | None, str]] = {}
    for request, (output, reason) in results.items():
        if output is None:
            answers[request] = (None, reason)
            continue
        chosen = parse_answer(output)
        answers[request] = (chosen, "" if chosen is not None else "unparseable answer: " + (" ".join(output.split())[-RAW_TAIL:] or "(empty output)"))
    # Labels come from every skill's evals (not only the selected or limited ones), so a chosen pair is judged fairly.
    positive: dict[str, set[str]] = {}
    negative: dict[str, set[str]] = {}
    for d in evals:
        for r in evals[d]["should_trigger"]:
            positive.setdefault(r, set()).add(name_of[d])
        for r in evals[d]["should_not_trigger"]:
            negative.setdefault(r, set()).add(name_of[d])
    rows = []
    for d in selected:
        me = name_of[d]
        row = {"skill": d, "trigger_total": 0, "trigger_ok": 0, "not_total": 0, "not_ok": 0, "right": 0, "wrong": 0, "misses": []}
        for kind in ("should_trigger", "should_not_trigger"):
            for request in chosen_evals[d][kind]:
                chosen, reason = answers[request]
                row["trigger_total" if kind == "should_trigger" else "not_total"] += 1
                if chosen is None:
                    row["misses"].append((kind, request, reason))
                    continue
                picked = ", ".join(chosen) or "nothing"
                if kind == "should_trigger":
                    if me in chosen:
                        row["trigger_ok"] += 1
                    else:
                        row["misses"].append((kind, request, f"model chose: {picked}"))
                elif me not in chosen:
                    row["not_ok"] += 1
                else:
                    row["misses"].append((kind, request, f"model chose: {picked}"))
        for request, (chosen, _) in answers.items():
            if chosen is None or me not in chosen:
                continue
            if me in positive.get(request, set()):
                row["right"] += 1
            elif me in negative.get(request, set()) or positive.get(request):
                row["wrong"] += 1
                if request not in chosen_evals[d]["should_not_trigger"]:
                    expected = ", ".join(sorted(positive.get(request, set()))) or "none of the skills that list it"
                    row["misses"].append(("unexpected_choice", request, f"expected {expected}; model chose: {', '.join(chosen)}"))
        rows.append(row)
    totals = {k: sum(r[k] for r in rows) for k in ("trigger_total", "trigger_ok", "not_total", "not_ok", "right", "wrong")}
    totals["unparseable"] = sum(1 for chosen, _ in answers.values() if chosen is None)
    totals["requests"] = len(requests)
    totals["fresh"] = fresh
    return rows, totals, []


def ratio(num: int, den: int) -> float:
    return num / den if den else 1.0


def render_model(rows: list[dict], totals: dict) -> str:
    width = max([len(r["skill"]) for r in rows] + [5])
    cols = ("chosen when expected", "not chosen when not", "precision")

    def line(label: str, a: str, b: str, c: str, mark: str = "") -> str:
        return f"{label.ljust(width)}  {a.ljust(len(cols[0]))}  {b.ljust(len(cols[1]))}  {c.ljust(len(cols[2]))}  {mark}".rstrip()

    def prec(right: int, wrong: int) -> str:
        return f"{right}/{right + wrong}" if right + wrong else "-"

    lines = [line("skill", *cols)]
    for r in rows:
        lines.append(line(r["skill"], f"{r['trigger_ok']}/{r['trigger_total']}", f"{r['not_ok']}/{r['not_total']}", prec(r["right"], r["wrong"]), "MISS" if r["misses"] else ""))
    lines.append(line("total", f"{totals['trigger_ok']}/{totals['trigger_total']}", f"{totals['not_ok']}/{totals['not_total']}", prec(totals["right"], totals["wrong"])))
    lines.append(f"\n{totals['requests']} distinct request(s), {totals['fresh']} sent to the model, {totals['requests'] - totals['fresh']} from the cache")
    lines.append(f"recall {ratio(totals['trigger_ok'], totals['trigger_total']):.3f} ({totals['trigger_ok']}/{totals['trigger_total']}), precision {ratio(totals['right'], totals['right'] + totals['wrong']):.3f} ({totals['right']}/{totals['right'] + totals['wrong']}), unparseable {totals['unparseable']}")
    for r in rows:
        if r["misses"]:
            lines.append(f"\n{r['skill']}:")
            lines += [f"  {kind}: {request!r} -> {detail}" for kind, request, detail in r["misses"]]
    return "\n".join(lines)


def run_model_mode(opts: argparse.Namespace) -> int:
    rows, totals, errors = evaluate_model(opts.root.resolve(), opts.model_cmd, opts.skill or [], opts.limit, opts.jobs, opts.timeout, opts.cache)
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    if errors:
        return 2
    print(render_model(rows, totals))
    misses = sum(len(r["misses"]) for r in rows)
    recall = ratio(totals["trigger_ok"], totals["trigger_total"])
    precision = ratio(totals["right"], totals["right"] + totals["wrong"])
    failed = []
    if recall < opts.min_recall:
        failed.append(f"recall {recall:.3f} < --min-recall {opts.min_recall:g}")
    if precision < opts.min_precision:
        failed.append(f"precision {precision:.3f} < --min-precision {opts.min_precision:g}")
    if totals["unparseable"]:
        failed.append(f"{totals['unparseable']} request(s) got no usable answer")
    print(f"\n{misses} miss(es), model mode. " + ("; ".join(failed) if failed else "Thresholds met."))
    return 0 if opts.report or not failed else 1


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog="Exit status: 0 no misses or --report (model mode: thresholds met), 1 misses, 2 usage or evals error.")
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent, help="repository root (default: the folder above scripts/)")
    p.add_argument("--top", type=int, default=3, help="lexical mode: a should_trigger request must rank its skill within this many (default 3)")
    p.add_argument("--report", action="store_true", help="print the table and misses but exit 0 when there are only misses")
    model = p.add_argument_group("model mode", "ask a model which skills it would load; see the module docstring for a working omp command")
    model.add_argument("--model-cmd", metavar="COMMAND", help="command that reads the prompt on stdin (or takes it where `{prompt}` appears) and prints the answer on stdout")
    model.add_argument("--skill", action="append", metavar="NAME", help="only score this skill's requests (repeatable); the prompt still lists every skill")
    model.add_argument("--limit", type=int, metavar="N", help="at most N requests from each list of each skill")
    model.add_argument("--jobs", type=int, default=4, help="parallel model commands (default 4)")
    model.add_argument("--timeout", type=float, default=180, help="seconds per model command (default 180)")
    model.add_argument("--cache", type=Path, metavar="FILE", help="JSON file of answers keyed by a hash of command and prompt; reruns of unchanged prompts cost nothing")
    model.add_argument("--min-recall", type=float, default=0.9, help="exit 1 when should_trigger recall is below this (default 0.9)")
    model.add_argument("--min-precision", type=float, default=0.9, help="exit 1 when precision is below this (default 0.9)")
    opts = p.parse_args(argv)
    if opts.model_cmd is None:
        stray = [flag for flag, value in (("--skill", opts.skill), ("--limit", opts.limit), ("--cache", opts.cache)) if value is not None]
        if stray:
            print(f"error: {', '.join(stray)} need --model-cmd", file=sys.stderr)
            return 2
    else:
        if not opts.model_cmd.strip():
            print("error: --model-cmd is empty", file=sys.stderr)
            return 2
        if opts.jobs < 1 or opts.timeout <= 0 or (opts.limit is not None and opts.limit < 1):
            print("error: --jobs and --limit must be at least 1 and --timeout positive", file=sys.stderr)
            return 2
        if not (0 <= opts.min_recall <= 1 and 0 <= opts.min_precision <= 1):
            print("error: --min-recall and --min-precision must be between 0 and 1", file=sys.stderr)
            return 2
        return run_model_mode(opts)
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
