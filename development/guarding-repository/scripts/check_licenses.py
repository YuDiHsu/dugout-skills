#!/usr/bin/env python3
"""pre-commit hook: check dependency licences against an allow-list and a project exceptions file (Python 3.9+, standard library only).

Packages come from pinned requirement files (`name==version` lines) and --package names. Licences are read from the
metadata of the packages installed in the running environment (License-Expression, then License classifiers, then
License). A licence passes when it matches --allow and nothing in --deny; otherwise the package must be listed in the
JSON exceptions file `{"exceptions": {"<package>": "<reason>"}}`. Packages not installed are reported as not checked.

Exit status: 0 clean, 1 findings, 2 usage error.

Example:
  python check_licenses.py --requirements requirements.txt --exceptions license-exceptions.json
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import io
import json
import re
import sys
from pathlib import Path


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def license_text(meta) -> str:
    expr = meta.get("License-Expression") or ""
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in (meta.get_all("Classifier") or []) if c.startswith("License ::")]
    classifiers = [c for c in classifiers if c != "OSI Approved"]
    if classifiers:
        return "; ".join(classifiers)
    raw = (meta.get("License") or "").strip()
    return raw.splitlines()[0][:80] if raw else ""


def verdict(text: str, allow: re.Pattern, deny: re.Pattern) -> str:
    if not text:
        return "unknown"
    return "ok" if allow.search(text) and not deny.search(text) else "other"


def check(names, lookup, exceptions, allow, deny):
    """Return (failures, exceptions in use, not installed)."""
    failures, used, missing = [], [], []
    for name in sorted(names):
        text = lookup(name)
        if text is None:
            missing.append(name)
        elif verdict(text, allow, deny) != "ok":
            (used if name in exceptions else failures).append(f"{name}: {text or '(no licence metadata)'}")
    return failures, used, missing


def installed_license(name: str) -> str | None:
    try:
        return license_text(md.metadata(name))
    except md.PackageNotFoundError:
        return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--requirements", action="append", default=[], metavar="FILE", help="pinned requirement file (repeatable)")
    p.add_argument("--package", action="append", default=[], metavar="NAME", help="extra package name (repeatable)")
    p.add_argument("--exceptions", metavar="JSON", help="JSON file with approved exceptions")
    p.add_argument("--allow", default=r"\b(MIT|BSD|Apache)\b", help="regex a permitted licence matches")
    p.add_argument("--deny", default=r"GPL|MPL|Mozilla|PSF|Python Software|EUPL|SSPL|Commons Clause|CC-BY", help="regex that overrides --allow")
    a = p.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    names = {normalize(n) for n in a.package}
    for f in a.requirements:
        for line in Path(f).read_text(encoding="utf-8").splitlines():
            m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==", line)
            if m:
                names.add(normalize(m[1]))
    listed = json.loads(Path(a.exceptions).read_text(encoding="utf-8")).get("exceptions", {}) if a.exceptions else {}
    failures, used, missing = check(names, installed_license, {normalize(k) for k in listed}, re.compile(a.allow, re.I), re.compile(a.deny, re.I))
    for line in used:
        print(f"EXCEPTION {line}")
    for name in missing:
        print(f"WARN not installed, not checked: {name}")
    for line in failures:
        print(f"FAIL {line}")
    print(f"LICENSES checked={len(names) - len(missing)} exceptions={len(used)} not_installed={len(missing)} fail={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
