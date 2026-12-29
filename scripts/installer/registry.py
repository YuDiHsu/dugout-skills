"""The harness registry (scripts/harnesses.json): its checks, and the facts of the harnesses it lists."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path

from . import source
from .core import LOCK_FOLDER, fail
from .files import file_hash, safe_rel

REGISTRY_VERSION = 1
HARNESS_ID = re.compile(r"[a-z][a-z0-9-]*")
RESERVED_IDS = {"all"}
VERSION_TEXT = re.compile(r"\d+(\.\d+)*")
IMPORT_SYNTAX = re.compile(r"[^\s{}\x00-\x1f\x7f]+\{path\}")  # one word, then {path}
INSTRUCTION_SOURCE = "AGENTS.md"  # the hand-written file every generated instruction file imports (PRINCIPLES §2.5)


def _whole(value: object) -> bool:
    return type(value) is int and value >= 1


def _is_cap(value: object) -> bool:
    return value is None or _whole(value)


def _clean(text: str) -> bool:
    return not any(ord(c) < 32 or ord(c) == 127 for c in text)


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and _clean(value)


def _part_ok(part: str) -> bool:
    """A path part that names the same folder on every system: no control character or `:`, no leading or trailing
    space and no trailing dot (Windows drops those, so `.agents.` would be `.agents`)."""
    return bool(part) and part not in (".", "..") and part == part.strip() and not part.endswith(".") and ":" not in part and _clean(part)


def plain_name(value: object) -> bool:
    return isinstance(value, str) and "/" not in value and "\\" not in value and _part_ok(value)


def _rel_ok(value: object) -> bool:
    try:
        return isinstance(value, str) and safe_rel(value, "path") == value and all(_part_ok(p) for p in value.split("/"))
    except ValueError:
        return False


def _overlap(a: str, b: str) -> bool:
    """Two relative folders are the same or one is inside the other (compared without case: a registry is used on
    every system)."""
    pa, pb = a.lower().split("/"), b.lower().split("/")
    n = min(len(pa), len(pb))
    return pa[:n] == pb[:n]


def parse_registry(text: str) -> object:
    """The registry document; ValueError for invalid JSON and for a key written twice in one object (the second would
    silently win)."""
    def pairs(items: list) -> dict:
        seen: dict = {}
        for key, value in items:
            if key in seen:
                raise ValueError(f"the key {key!r} is written twice in one object")
            seen[key] = value
        return seen

    return json.loads(text, object_pairs_hook=pairs)


def _source_ok(value: object) -> bool:
    return isinstance(value, str) and (re.match(r"^https?://\S+$", value) is not None or (value.startswith("house convention (") and value.endswith(")")))


def _date_ok(value: object) -> bool:
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _object(value: object, where: str, required: set[str], problems: list[str], optional: frozenset = frozenset()) -> dict | None:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected an object")
        return None
    missing, extra = sorted(required - set(value)), sorted(set(value) - required - optional)
    if missing or extra:
        problems.append(f"{where}: " + "; ".join(p for p in (f"missing {', '.join(missing)}" if missing else "", f"unknown {', '.join(extra)}" if extra else "") if p))
        return None
    return value


def check_harness(h: object, where: str) -> list[str]:
    """Problems with one registry entry (an empty list when it is valid)."""
    problems: list[str] = []
    top = _object(h, where, {"name", "min_version", "skills", "instructions", "always_loaded", "rules", "sources"}, problems, frozenset({"primary"}))
    if top is None:
        return problems

    def need(ok: bool, key: str, expected: str) -> None:
        if not ok:
            problems.append(f"{where}.{key}: {expected}")

    need(_is_text(top["name"]), "name", "expected a non-empty text")
    need("primary" not in top or isinstance(top["primary"], bool), "primary", "expected true or false")
    need(top["min_version"] is None or (isinstance(top["min_version"], str) and VERSION_TEXT.fullmatch(top["min_version"]) is not None), "min_version", "expected null or a version such as 2.1.277")
    skills = _object(top["skills"], f"{where}.skills", {"project", "user", "link_allowed"}, problems, frozenset({"shared_with"}))
    if skills is not None:
        need(_rel_ok(skills["project"]), "skills.project", "expected a folder relative to the project, with `/`, no `..`, drive, `:`, control character, or a part that ends in a dot or space")
        need(not (_rel_ok(skills["project"]) and skills["project"].lower() == LOCK_FOLDER), "skills.project", f"`{LOCK_FOLDER}` itself holds the lock and the adapters; name a folder below it")
        need(isinstance(skills["user"], str) and skills["user"].startswith("~/") and _rel_ok(skills["user"][2:]), "skills.user", "expected `~/...` below the home folder")
        need(isinstance(skills["link_allowed"], bool), "skills.link_allowed", "expected true or false")
        need("shared_with" not in skills or isinstance(skills["shared_with"], str), "skills.shared_with", "expected the id of another harness")
    ins = _object(top["instructions"], f"{where}.instructions", {"file", "generate", "import", "agents_md"}, problems, frozenset({"override"}))
    if ins is not None:
        need(plain_name(ins["file"]), "instructions.file", "expected a plain file name")
        need(ins["generate"] in ("none", "import-only"), "instructions.generate", 'expected "none" or "import-only"')
        need(not (ins["generate"] == "import-only" and isinstance(ins["file"], str) and ins["file"].lower() == INSTRUCTION_SOURCE.lower()), "instructions.file", "an import-only file cannot be named AGENTS.md (in any case), the source it imports")
        need("override" not in ins or plain_name(ins["override"]), "instructions.override", "expected a plain file name")
        need(not (ins["import"] is None and ins["generate"] != "none"), "instructions.import", "null only with generate: none; an import-only file needs a syntax")
        imp = None if ins["import"] is None else _object(ins["import"], f"{where}.instructions.import", {"syntax", "max_depth"}, problems)
        if imp is not None:
            need(isinstance(imp["syntax"], str) and IMPORT_SYNTAX.fullmatch(imp["syntax"]) is not None, "instructions.import.syntax", "expected a prefix without spaces, line breaks or braces followed by {path}, such as @{path}")
            need(_whole(imp["max_depth"]), "instructions.import.max_depth", "expected a whole number of at least 1")
        amd = _object(ins["agents_md"], f"{where}.instructions.agents_md", {"native", "since"}, problems)
        if amd is not None:
            need(isinstance(amd["native"], bool), "instructions.agents_md.native", "expected true or false")
            need(amd["since"] is None or (isinstance(amd["since"], str) and VERSION_TEXT.fullmatch(amd["since"]) is not None), "instructions.agents_md.since", "expected null or a version")
            need(amd["since"] is None or amd["native"] is True, "instructions.agents_md.since", "a version needs native: true")
    loaded = _object(top["always_loaded"], f"{where}.always_loaded", {"file", "max_lines", "max_bytes"}, problems, frozenset({"chain", "setting"}))
    if loaded is not None:
        need(_rel_ok(loaded["file"]), "always_loaded.file", "expected a file path relative to the project")
        need(_is_cap(loaded["max_lines"]) and _is_cap(loaded["max_bytes"]), "always_loaded", "max_lines and max_bytes are null or a whole number of at least 1")
        need(isinstance(loaded.get("chain", False), bool), "always_loaded.chain", "expected true or false")
        need(not loaded.get("chain") or (loaded["max_bytes"] is not None and loaded["max_lines"] is None), "always_loaded.chain", "a cap on the whole chain of instruction files is a max_bytes, with max_lines null")
        need("setting" not in loaded or _is_text(loaded["setting"]), "always_loaded.setting", "expected the name of the harness setting that changes the cap")
    if top["rules"] is not None:
        rules = _object(top["rules"], f"{where}.rules", {"folder", "format"}, problems)
        if rules is not None:
            need(_rel_ok(rules["folder"]), "rules.folder", "expected a folder relative to the project")
            need(_is_text(rules["format"]), "rules.format", "expected a non-empty text")
    sources = top["sources"]
    if not isinstance(sources, list) or not sources:
        problems.append(f"{where}.sources: expected a non-empty list of {{claim, source, checked}}")
    else:
        for i, item in enumerate(sources):
            src = _object(item, f"{where}.sources[{i}]", {"claim", "source", "checked"}, problems)
            if src is not None:
                need(_is_text(src["claim"]), f"sources[{i}].claim", "expected a non-empty text")
                need(_source_ok(src["source"]), f"sources[{i}].source", 'expected a URL or "house convention (PRINCIPLES §x.y)"')
                need(_date_ok(src["checked"]), f"sources[{i}].checked", "expected a date YYYY-MM-DD")
    return problems


def check_registry(data: object) -> list[str]:
    """Problems with a whole registry document (an empty list when it is valid)."""
    problems: list[str] = []
    top = _object(data, "harnesses.json", {"version", "harnesses"}, problems)
    if top is None:
        return problems
    if type(top["version"]) is not int or top["version"] != REGISTRY_VERSION:
        problems.append(f"version: this installer reads version {REGISTRY_VERSION} (a whole number), the file says {top['version']!r}")
    items = top["harnesses"]
    if not isinstance(items, dict) or not items:
        return problems + ["harnesses: expected a non-empty object of id to entry"]
    primaries: list[str] = []
    valid: dict[str, dict] = {}
    for hid, entry in items.items():
        where = f"harnesses.{hid!r}" if not HARNESS_ID.fullmatch(hid) else f"harnesses.{hid}"
        if not HARNESS_ID.fullmatch(hid) or hid in RESERVED_IDS:
            problems.append(f"{where}: the id must be lowercase letters, digits and `-`, start with a letter, and not be one of {', '.join(sorted(RESERVED_IDS))}")
        found = check_harness(entry, where)
        problems += found
        if found:
            continue
        if entry.get("primary"):
            primaries.append(hid)
        shared = entry["skills"].get("shared_with")
        if shared is not None:
            base = valid.get(shared)
            if base is None or "shared_with" in base["skills"] or any(base["skills"][k] != entry["skills"][k] for k in ("project", "user", "link_allowed")):
                problems.append(f"{where}.skills.shared_with: {shared!r} must be an earlier harness with its own folders, and project, user and link_allowed must equal its values exactly")
        for other, earlier in valid.items():  # every harness needs folders of its own (or says whose it shares) and a generated file of its own
            sharing = shared is not None and (other == shared or earlier["skills"].get("shared_with") == shared)
            for key, label in (("project", "the same folder as, or nested with,"), ("user", "the same user folder as, or nested with,")):
                if not sharing and _overlap(entry["skills"][key], earlier["skills"][key]):
                    problems.append(f"{where}.skills.{key}: {entry['skills'][key]!r} is {label} {earlier['skills'][key]!r} of {other}; every harness needs its own")
            mine, theirs = entry["instructions"], earlier["instructions"]
            if mine["generate"] == theirs["generate"] == "import-only" and mine["file"].lower() == theirs["file"].lower():
                problems.append(f"{where}.instructions.file: {mine['file']!r} is already the generated file of {other}; two harnesses cannot write one file")
        valid[hid] = entry
    if len(primaries) != 1:
        problems.append(f"harnesses: exactly one entry must have primary: true (the default of --agent and the owner of the lock's older entry form), found {len(primaries)}")
    return problems


_registry_cache: dict[tuple, dict] = {}


def registry() -> dict:
    """The validated registry: {"version", "sha256", "primary", "harnesses": {id: facts}}, ids in file order. Exits 2 when
    the file is missing or invalid. Read again when the file changes."""
    try:
        st = source.REGISTRY.stat()
    except OSError:
        fail(f"{source.REGISTRY} is missing; it holds the facts of every harness this installer can target")
    key = (str(source.REGISTRY), st.st_mtime_ns, st.st_size)
    if key not in _registry_cache:
        try:
            data = parse_registry(source.REGISTRY.read_text(encoding="utf-8"))
        except ValueError as exc:
            fail(f"{source.REGISTRY} is not valid JSON ({exc})")
        problems = check_registry(data)
        if problems:
            fail(f"{source.REGISTRY} is invalid:\n  " + "\n  ".join(problems))
        assert isinstance(data, dict)  # check_registry reports anything else
        _registry_cache.clear()
        _registry_cache[key] = {
            "version": data["version"],
            "sha256": file_hash(source.REGISTRY),
            "primary": next(h for h, e in data["harnesses"].items() if e.get("primary")),
            "harnesses": data["harnesses"],
        }
    return _registry_cache[key]


def harness_ids() -> list[str]:
    return list(registry()["harnesses"])


def primary_id() -> str:
    """The harness whose folder holds the lock at user level and which an entry without `targets` means (v0.4.0 locks)."""
    return registry()["primary"]


def facts(agent: str) -> dict:
    return registry()["harnesses"][agent]


def project_dest(agent: str) -> str:
    return facts(agent)["skills"]["project"]


def user_default(agent: str) -> Path:
    return Path(facts(agent)["skills"]["user"]).expanduser()


def parse_agents(choice: str | None) -> list[str]:
    """`--agent` text (comma-separated ids, or `all`) to the harness ids it names, in registry order; the primary one
    when nothing is given. ValueError for an unknown id."""
    ids = harness_ids()
    if not choice:
        return [primary_id()]
    wanted: set[str] = set()
    for part in re.split(r"[,\s]+", choice.strip()):
        if part == "all":
            wanted.update(ids)
        elif part in ids:
            wanted.add(part)
        elif part:
            raise ValueError(f"unknown harness {part!r}; choose from {', '.join(ids)} or all (comma-separated for several)")
    if not wanted:
        raise ValueError(f"no harness named; choose from {', '.join(ids)} or all")
    return [a for a in ids if a in wanted]


def wanted_agents(choice: str | None) -> list[str]:
    """`--agent` value to the harness ids it names (exit 2 for an unknown one); the primary harness when not given."""
    try:
        return parse_agents(choice)
    except ValueError as exc:
        fail(str(exc))
        return []
