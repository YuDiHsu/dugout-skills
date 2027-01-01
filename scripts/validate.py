#!/usr/bin/env python3
"""Validate every skill in this repository (Python 3.9+, standard library only).

For each folder under a top-level category folder (every visible folder except `scripts/`, e.g. `design/`) that holds
a SKILL.md it checks:
  - the folder sits at `<category>/<skill>` or `<category>/<sub>/<skill>`; skill names are unique across the repo
    (installers flatten the tree);
  - front matter: starts with `---`, only known keys, `name` is lowercase-hyphen, at most 64 characters and equal
    to the folder name, `description` is 1..1024 characters and (plain scalar) safe for strict YAML parsers;
  - body length at most --max-body-lines (default 150);
  - no forbidden project-specific token (denylist file plus --deny) in any text file of the skill;
  - references resolve: relative markdown links and backticked `references/`, `scripts/`, `assets/` paths exist;
  - the skill documents its adapter: a `## Project adapter` section whose first paragraph names the adapter path
    `.agents/adapters/<name>/adapter.md` and tells the agent to read each AGENTS.md not in context yet from the project root down to the
    folders it will change (PRINCIPLES §3.2), `Needs from the adapter`, and `assets/adapter-template.md`;
  - principles: the root PRINCIPLES.md exists; each SKILL.md links `references/PRINCIPLES.md`, a
    generated copy equal to the root file (`--sync-principles` writes every copy and exits), and cites the sections it relies on as §N.M, all of which must exist;
  - every `scripts/*.py` compiles and answers `--help` with exit status 0 (skip with --no-run-scripts) and is
    mentioned in SKILL.md;
  - every bundled `*.py` (a skill's `scripts/` and `assets/`, and this repository's `scripts/`) names its text encoding
    (PRINCIPLES §3.5): `open()` / `io.open()` in text mode, `Path.read_text()` / `write_text()`, `io.TextIOWrapper()`,
    and `subprocess.run/call/check_call/check_output/Popen` in text mode (`text=True`, `universal_newlines=True` or
    `errors=`) need `encoding=`; an explicit `encoding=None` is the locale default and counts as missing. A call with
    `*args`/`**kwargs`, or with a mode that is not a string literal, is not judged (the runtime check in AGENTS.md
    covers it).
  - `evals/` (trigger requests, checked by scripts/check_triggers.py) is an allowed top-level folder of a skill;
  - `vendor.json`, when present, lists files the using project must copy (`{"files": [...]}`): safe relative paths that
    exist inside the skill, no two with the same file name in one skill or across skills (installs may share a folder);
  - `references/sources.md` exists with a `Claim | Source | Checked` table whose rows each have a URL or `house
    convention` and a date or `unverified` (PRINCIPLES §5, same check as scripts/check_sources.py), and SKILL.md does
    not mention sources.md. The stale and unreachable-URL report is `scripts/check_sources.py`, not this script.

It also checks `scripts/harnesses.json`, the harness registry that `install.py` and every project-side script take
their per-harness facts from (the checks are `check_registry` in installer/registry.py: exactly one primary harness, a folder of its own
per harness, safe paths, the import syntax, caps, sources with a URL or `house convention` and a date).

Exit status: 0 all skills valid (warnings may print), 1 problems found, 2 usage error.

Denylist file: one token per line, `#` starts a comment, matching is case-insensitive substring; a line starting with
`re:` is a regular expression.
"""

from __future__ import annotations
import argparse
import ast
import io
import py_compile
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_sources  # noqa: E402
from installer import source
from installer.registry import check_registry, parse_registry
from installer.vendor import VENDOR_MANIFEST, read_vendor_manifest

ALLOWED_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
TEXT_SUFFIXES = {".md", ".py", ".json", ".txt", ".yaml", ".yml", ".toml", ".sh", ".ps1", ".js", ".ts", ".csv"}
MD_LINK = re.compile(r"\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
TICK_PATH = re.compile(r"`((?:references|scripts|assets)/[A-Za-z0-9._/-]+)`")
SKIP_DIRS = {"__pycache__", ".git"}
PRINCIPLES_COPY = "references/PRINCIPLES.md"


def read_front_matter(text: str) -> tuple[dict[str, str], int, list[str]]:
    """Return (top-level scalar keys, line index where the body starts, problems). Nested maps are kept as ''."""
    problems: list[str] = []
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, 0, ["file must start with a `---` front-matter line"]
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, 0, ["front matter is not closed by a `---` line"]
    data: dict[str, str] = {}
    key = None
    block: list[str] | None = None
    for line in lines[1:end]:
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m and not line.startswith(" "):
            key, value = m.group(1), m.group(2).strip()
            block = None
            if value in (">", "|", ">-", "|-"):
                block = []
                data[key] = ""
                data["__block__" + key] = value
            else:
                data[key] = value
        elif key and line.startswith((" ", "\t")):
            if block is not None:
                block.append(line.strip())
                data[key] = (" " if data["__block__" + key].startswith(">") else "\n").join(block)
        elif line.strip():
            problems.append(f"cannot parse front-matter line {line!r}")
    return data, end + 1, problems


def unquote(value: str) -> tuple[str, bool]:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1], True
    return value, False


def load_denylist(path: Path | None, extra: list[str]) -> list[tuple[str, re.Pattern[str]]]:
    tokens = list(extra)
    if path is not None and path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if raw and not raw.startswith("#"):
                tokens.append(raw)
    compiled = []
    for tok in tokens:
        pattern = tok[3:] if tok.startswith("re:") else re.escape(tok)
        compiled.append((tok, re.compile(pattern, re.IGNORECASE)))
    return compiled


def parse_principles(path: Path) -> dict[int, int] | None:
    """Return {section number: number of numbered items} for the root PRINCIPLES.md, or None when it is missing."""
    if not path.is_file():
        return None
    sections: dict[int, int] = {}
    current = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        head = re.match(r"^## (\d+)\.", line)
        if head:
            current = int(head.group(1))
            sections[current] = 0
        elif current and re.match(r"^\d+\. ", line):
            sections[current] += 1
    return sections


SUBPROCESS_FUNCS = {"run", "call", "check_call", "check_output", "Popen"}


def _kwarg(call: ast.Call, name: str) -> ast.keyword | None:
    return next((k for k in call.keywords if k.arg == name), None)


def _has_encoding(call: ast.Call, position: int | None) -> bool:
    """True when the call passes a non-None encoding by keyword or at `position` (None: keyword only)."""
    kw = _kwarg(call, "encoding")
    if kw is not None:
        return not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
    if position is not None and len(call.args) > position:
        arg = call.args[position]
        return not (isinstance(arg, ast.Constant) and arg.value is None)
    return False


def _truthy_flag(call: ast.Call, name: str) -> bool:
    kw = _kwarg(call, name)
    return kw is not None and not (isinstance(kw.value, ast.Constant) and not kw.value.value)


def _text_mode(call: ast.Call) -> bool:
    """True when the open() mode is a string literal without `b`; the default mode is text."""
    mode = _kwarg(call, "mode")
    node = mode.value if mode is not None else (call.args[1] if len(call.args) > 1 else None)
    if node is None:
        return True
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and "b" not in node.value


def check_encoding(path: Path, root: Path) -> list[str]:
    """Return `path:line: <call> without encoding=` for every text I/O call in one Python file that omits the encoding."""
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except (SyntaxError, ValueError):
        return []  # compile errors are reported by the script check
    rel = path.relative_to(root).as_posix()
    sub_modules: set[str] = set()  # names bound to the subprocess module
    sub_funcs: dict[str, str] = {}  # local name -> subprocess function
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sub_modules.update((a.asname or a.name) for a in node.names if a.name == "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            sub_funcs.update({(a.asname or a.name): a.name for a in node.names if a.name in SUBPROCESS_FUNCS})
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            continue
        func = node.func
        attr = func.attr if isinstance(func, ast.Attribute) else None
        base = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else None
        label = ""
        if (isinstance(func, ast.Name) and func.id == "open") or (attr == "open" and base == "io"):
            if _text_mode(node) and not _has_encoding(node, 3):
                label = "open(...)"
        elif attr in ("read_text", "write_text"):
            if not _has_encoding(node, 0 if attr == "read_text" else 1):
                label = f"{attr}()"
        elif (isinstance(func, ast.Name) and func.id == "TextIOWrapper") or attr == "TextIOWrapper":
            if not _has_encoding(node, 1):
                label = "TextIOWrapper(...)"
        else:
            name = sub_funcs.get(func.id) if isinstance(func, ast.Name) else (attr if base in sub_modules and attr in SUBPROCESS_FUNCS else None)
            if name and not _has_encoding(node, None):
                errors_kw = _kwarg(node, "errors")
                text_mode = _truthy_flag(node, "text") or _truthy_flag(node, "universal_newlines") or errors_kw is not None
                if text_mode:
                    label = f"subprocess.{name}(...)"
        if label:
            problems.append(f"{rel}:{node.lineno}: {label} without encoding=")
    return sorted(problems, key=lambda p: int(p.split(":")[1]))


def check_encoding_tree(folder: Path, root: Path) -> list[str]:
    problems: list[str] = []
    if folder.is_dir():
        for path in sorted(folder.rglob("*.py")):
            if not any(part in SKIP_DIRS for part in path.parts):
                problems += check_encoding(path, root)
    return problems


README_SKILL_LINK = re.compile(r"\]\(([^)\s]+)/SKILL\.md\)")


def check_readme_guide(root: Path, skills: list[Path]) -> list[str]:
    """README.md links every skill's SKILL.md exactly once and links no skill that does not exist."""
    readme = root / "README.md"
    if not readme.is_file():
        return []
    linked = README_SKILL_LINK.findall(readme.read_text(encoding="utf-8"))
    present = {s.parent.relative_to(root).as_posix() for s in skills}
    errors = [f"README.md: skill guide lacks {p} (add a row linking {p}/SKILL.md)" for p in sorted(present - set(linked))]
    errors += [f"README.md: skill guide links {p}/SKILL.md, which does not exist" for p in sorted(set(linked) - present)]
    errors += [f"README.md: skill guide links {p}/SKILL.md more than once" for p in sorted({p for p in linked if linked.count(p) > 1})]
    return errors


QUESTIONNAIRE = Path("development/starting-agent-ready-project/references/questionnaire.md")
QUESTION_ROW = re.compile(r"^\| (\d+) \|", re.M)
QUESTION_HEADING = re.compile(r"^#{3,4} Q(\d+)\b", re.M)


def check_getting_started(root: Path) -> list[str]:
    """GETTING-STARTED.md explains exactly the questionnaire's questions (`#### Q<n>` headings), in each language section."""
    guide, questionnaire = root / "GETTING-STARTED.md", root / QUESTIONNAIRE
    if not guide.is_file() or not questionnaire.is_file():
        return []
    want = {int(n) for n in QUESTION_ROW.findall(questionnaire.read_text(encoding="utf-8"))}
    head, sep, english = guide.read_text(encoding="utf-8").partition("\n## English")
    errors = []
    if not sep:
        errors.append("GETTING-STARTED.md: no '## English' section")
    for label, part in (("繁體中文", head), ("English", english)):
        found = [int(n) for n in QUESTION_HEADING.findall(part)]
        errors += [f"GETTING-STARTED.md ({label}): lacks a '#### Q{n}' section for questionnaire question {n}" for n in sorted(want - set(found))]
        errors += [f"GETTING-STARTED.md ({label}): '#### Q{n}' has no question {n} in {QUESTIONNAIRE.as_posix()}" for n in sorted(set(found) - want)]
        errors += [f"GETTING-STARTED.md ({label}): '#### Q{n}' appears more than once" for n in sorted({n for n in found if found.count(n) > 1})]
    return errors


def check_vendor_names(root: Path, skills: list[Path]) -> list[str]:
    """Two skills may vendor into one project folder, so their vendored file names must differ."""
    owner: dict[str, str] = {}
    errors = []
    for skill_md in skills:
        try:
            names = read_vendor_manifest(skill_md.parent)
        except ValueError:
            continue  # reported by validate_skill
        rel = skill_md.parent.relative_to(root).as_posix()
        for name in names:
            if name in owner:
                errors.append(f"{rel}/{VENDOR_MANIFEST}: {name!r} is also vendored by {owner[name]}; use another file name")
            owner[name] = rel
    return errors


def check_registry_file() -> list[str]:
    """Problems with the harness registry next to install.py, which every installer and project-side script takes its
    facts from (not under --root: the registry belongs to the installer that is running)."""
    path = source.REGISTRY
    if not path.is_file():
        return ["scripts/harnesses.json is missing; it is the one home of per-harness facts (PRINCIPLES §2.5)"]
    try:
        data = parse_registry(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return [f"scripts/harnesses.json is not valid JSON ({exc})"]
    return [f"scripts/harnesses.json: {p}" for p in check_registry(data)]


def validate_skill(skill_md: Path, root: Path, opts: argparse.Namespace, deny: list, seen: dict[str, Path], principles: dict[int, int]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warns: list[str] = []
    skill_dir = skill_md.parent
    rel = skill_dir.relative_to(root).as_posix()

    def err(msg: str) -> None:
        errors.append(f"{rel}: {msg}")

    parts = skill_dir.relative_to(root).parts
    if len(parts) not in (2, 3):
        err(f"skills live at <category>/<skill> or <category>/<sub>/<skill>, not {rel}")

    text = skill_md.read_text(encoding="utf-8")
    meta, body_start, problems = read_front_matter(text)
    for p in problems:
        err(f"SKILL.md: {p}")
    body_lines = text.replace("\r\n", "\n").split("\n")[body_start:]
    while body_lines and not body_lines[-1].strip():
        body_lines.pop()
    if not problems:
        unknown = sorted(k for k in meta if not k.startswith("__block__") and k not in ALLOWED_KEYS)
        if unknown:
            err(f"SKILL.md: unknown front-matter keys: {', '.join(unknown)}")
        name, _ = unquote(meta.get("name", ""))
        if not name:
            err("SKILL.md: missing `name`")
        else:
            if len(name) > 64 or not NAME_RE.match(name):
                err(f"SKILL.md: name {name!r} must be 1-64 chars of lowercase letters, digits and single hyphens")
            if name != skill_dir.name:
                err(f"SKILL.md: name {name!r} must equal the folder name {skill_dir.name!r}")
            if name in seen:
                err(f"name {name!r} is also used by {seen[name].relative_to(root).as_posix()}; installed names must be unique")
            seen.setdefault(name, skill_dir)
        raw_desc = meta.get("description", "")
        desc, quoted = unquote(raw_desc)
        if not desc:
            err("SKILL.md: missing or empty `description`")
        else:
            if len(desc) > opts.max_description:
                err(f"SKILL.md: description is {len(desc)} chars, limit {opts.max_description}")
            if not quoted and "__block__description" not in meta:
                if ": " in desc or " #" in desc or desc[0] in "[{&*!|>%@`":
                    err("SKILL.md: plain description contains `: `, ` #` or starts with a YAML indicator; quote it or rephrase")
            if not re.search(r"\bwhen\b", desc, re.I):
                warns.append(f"{rel}: description should say when to activate the skill (no 'when' found)")
        if "compatibility" in meta and len(unquote(meta["compatibility"])[0]) > 500:
            err("SKILL.md: compatibility is longer than 500 chars")
    if len(body_lines) > opts.max_body_lines:
        err(f"SKILL.md: body is {len(body_lines)} lines, limit {opts.max_body_lines}; move detail into references/")

    # Principles: every skill carries a copy, so it is complete however it is installed; each cited section number must exist.
    copy = skill_dir / PRINCIPLES_COPY
    if not copy.is_file() or copy.read_text(encoding="utf-8") != (root / "PRINCIPLES.md").read_text(encoding="utf-8"):
        err(f"{PRINCIPLES_COPY} is missing or differs from the root PRINCIPLES.md; run `python scripts/validate.py --sync-principles`")
    if "](references/PRINCIPLES.md" not in text:
        err("SKILL.md: must link [PRINCIPLES](references/PRINCIPLES.md) and cite the sections it relies on (§N.M)")
    cited = re.findall(r"§(\d+)\.(\d+)", "\n".join(body_lines))
    if not cited:
        err("SKILL.md: cites no PRINCIPLES section (expected e.g. §1.2)")
    for sec, item in cited:
        if int(item) > principles.get(int(sec), 0) or int(item) < 1:
            err(f"SKILL.md: cites §{sec}.{item}, which does not exist in PRINCIPLES.md")

    # Adapter contract.
    section = re.search(r"^## Project adapter\s*\n+(.+?)(?:\n\s*\n|\Z)", text, re.M | re.S)
    if not section:
        err("SKILL.md: missing `## Project adapter` section")
    else:
        first = section.group(1)
        if f".agents/adapters/{skill_dir.name}/adapter.md" not in first:
            err(f"SKILL.md: `## Project adapter` must first name `.agents/adapters/{skill_dir.name}/adapter.md`")
        if not re.search(r"each AGENTS\.md from the project root down to the folders .{0,20}change that is not in", first):
            err("SKILL.md: `## Project adapter` must say to read each AGENTS.md from the project root down to the folders it will change that is not in context yet (PRINCIPLES §3.2)")
    if "Needs from the adapter" not in text:
        err("SKILL.md: missing `Needs from the adapter` list")
    if not (skill_dir / "assets" / "adapter-template.md").is_file():
        err("missing assets/adapter-template.md")

    # Sources: references/sources.md lists every claim's source (PRINCIPLES §5); the stale report is `scripts/check_sources.py`.
    errors += [f"{rel}: {problem}" for problem in check_sources.load_skill(skill_dir, check_sources.latest_today())[1]]

    # Vendored files: the manifest is a separate file because the front matter has no field for a file list.
    try:
        read_vendor_manifest(skill_dir)
    except ValueError as exc:
        errors.append(f"{rel}: {exc}")

    # Files: top-level layout, denylist, references.
    if (skill_dir / "evals" / "tasks").exists():
        err("evals/tasks/ would be installed with the skill; task evals live in scripts/task-evals/<skill>/")
    allowed_top = {"SKILL.md", "references", "scripts", "assets", "evals", VENDOR_MANIFEST}
    for child in sorted(skill_dir.iterdir()):
        if child.name in SKIP_DIRS:
            continue
        if child.name not in allowed_top:
            warns.append(f"{rel}: unexpected top-level entry {child.name!r} (expected SKILL.md, references/, scripts/, assets/, evals/)")
    for path in sorted(skill_dir.rglob("*")):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts) or path.suffix not in TEXT_SUFFIXES:
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        for no, line in enumerate(content.splitlines(), 1):
            for token, rx in deny:
                if rx.search(line):
                    errors.append(f"{path.relative_to(root).as_posix()}:{no}: forbidden project-specific token {token!r}")
        if path.suffix == ".md" and path != copy:  # the copy names scripts of this repository, not of the skill
            for no, line in enumerate(content.splitlines(), 1):
                for target in MD_LINK.findall(line):
                    if target.startswith(("http://", "https://", "mailto:", "#")):
                        continue
                    clean = target.split("#", 1)[0]
                    if clean and not (path.parent / clean).exists():
                        errors.append(f"{path.relative_to(root).as_posix()}:{no}: link target {target!r} does not exist")
                for target in TICK_PATH.findall(line):
                    if not (skill_dir / target).exists():
                        errors.append(f"{path.relative_to(root).as_posix()}:{no}: referenced path `{target}` does not exist in the skill")

    # Scripts.
    for sub in ("scripts", "assets"):
        errors += check_encoding_tree(skill_dir / sub, root)
    for script in sorted((skill_dir / "scripts").glob("*.py")) if (skill_dir / "scripts").is_dir() else []:
        srel = script.relative_to(root).as_posix()
        if f"scripts/{script.name}" not in text:
            err(f"scripts/{script.name} is not mentioned in SKILL.md")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                py_compile.compile(str(script), cfile=str(Path(tmp) / "x.pyc"), doraise=True)
        except py_compile.PyCompileError as exc:
            errors.append(f"{srel}: does not compile: {exc.msg}")
            continue
        if opts.run_scripts:
            try:
                res = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True, encoding="utf-8", timeout=30)
            except subprocess.TimeoutExpired:
                errors.append(f"{srel}: --help timed out")
                continue
            if res.returncode != 0 or not res.stdout.strip():
                errors.append(f"{srel}: `--help` must exit 0 and print usage (exit {res.returncode})")
    return errors, warns


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n")[0],
        epilog="Exit status: 0 valid, 1 problems found, 2 usage error.",
    )
    p.add_argument("--root", type=Path, default=here.parent, help="repository root (default: the folder above scripts/)")
    p.add_argument("--skills-dir", action="append", metavar="DIR", help="category folder to scan (repeatable; default: every visible top-level folder except scripts/)")
    p.add_argument("--denylist", type=Path, default=here / "denylist.txt", help="forbidden-token file (default scripts/denylist.txt)")
    p.add_argument("--deny", action="append", default=[], metavar="TOKEN", help="extra forbidden token (repeatable; `re:` prefix for a regex)")
    p.add_argument("--max-body-lines", type=int, default=150, help="maximum SKILL.md body lines (default 150)")
    p.add_argument("--max-description", type=int, default=1024, help="maximum description characters (default 1024)")
    p.add_argument("--no-run-scripts", dest="run_scripts", action="store_false", help="compile scripts but do not run `--help`")
    p.add_argument("--sync-principles", action="store_true", help=f"copy the root PRINCIPLES.md to every skill's {PRINCIPLES_COPY} and exit")
    opts = p.parse_args()

    root = opts.root.resolve()
    bases = [root / d for d in opts.skills_dir] if opts.skills_dir else sorted(
        p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "scripts"
    )
    missing = [b for b in bases if not b.is_dir()]
    if missing:
        print(f"error: {missing[0]} is not a directory", file=sys.stderr)
        return 2
    skills = sorted(
        path for base in bases for path in base.rglob("SKILL.md") if not any(part in SKIP_DIRS for part in path.parts)
    )
    if not skills:
        print(f"error: no SKILL.md under {', '.join(str(b) for b in bases)}", file=sys.stderr)
        return 2
    deny = load_denylist(opts.denylist, opts.deny)
    if not deny:
        print(
            f"warning: no forbidden tokens ({opts.denylist} missing and no --deny); copy scripts/denylist.example.txt "
            "to scripts/denylist.txt and list your project names so they cannot leak into skills",
            file=sys.stderr,
        )
    principles_path = root / "PRINCIPLES.md"
    principles = parse_principles(principles_path)
    if principles is None:
        print(f"error: {principles_path} is missing; every skill cites it as references/PRINCIPLES.md", file=sys.stderr)
        return 2
    if opts.sync_principles:
        for skill_md in skills:
            target = skill_md.parent / PRINCIPLES_COPY
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(principles_path.read_bytes())
        print(f"wrote {PRINCIPLES_COPY} in {len(skills)} skill(s)")
        return 0
    seen: dict[str, Path] = {}
    all_errors: list[str] = []
    all_warns: list[str] = []
    for skill_md in skills:
        errors, warns = validate_skill(skill_md, root, opts, deny, seen, principles)
        label = skill_md.parent.relative_to(root).as_posix()
        print(f"{'FAIL' if errors else 'ok  '} {label}")
        all_errors += errors
        all_warns += warns
    vendor_problems = check_vendor_names(root, skills)
    if vendor_problems:
        print("FAIL vendor.json (file names across skills)")
        all_errors += vendor_problems
    guide = check_readme_guide(root, skills)
    print(f"{'FAIL' if guide else 'ok  '} README.md (skill guide)")
    all_errors += guide
    started = check_getting_started(root)
    print(f"{'FAIL' if started else 'ok  '} GETTING-STARTED.md (questionnaire coverage)")
    all_errors += started
    registry_problems = check_registry_file()
    print(f"{'FAIL' if registry_problems else 'ok  '} scripts/harnesses.json (harness registry)")
    all_errors += registry_problems
    repo_scripts = check_encoding_tree(root / "scripts", root)
    print(f"{'FAIL' if repo_scripts else 'ok  '} scripts (encoding)")
    all_errors += repo_scripts
    for w in all_warns:
        print(f"warning: {w}", file=sys.stderr)
    if all_errors:
        print(f"\nvalidation failed ({len(all_errors)} problem(s)):\n  " + "\n  ".join(all_errors), file=sys.stderr)
        return 1
    print(f"\nvalidation passed: {len(skills)} skill(s), {len(deny)} denylist token(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
