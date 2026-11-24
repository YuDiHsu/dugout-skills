#!/usr/bin/env python3
"""pre-commit hook: block staged environment files, secret-looking added lines and disabled TLS verification (Python 3.9+, standard library only).

Reads the staged diff (`git diff --cached`). Fails on: staged `.env` files (`*.example` allowed), added lines that
assign a non-placeholder value to a password/secret/token/key name, AWS access keys, private-key blocks, and in Python
files `verify=False`, unverified SSL contexts or `CERT_NONE`. These are heuristics; a hit that is a false positive
needs the owner's agreement, never a bypass.

Exit status: 0 clean, 1 findings, 2 usage error.

Example:
  python check_secrets.py --exclude "tools/hooks/*"
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import re
import subprocess
import sys

WORDS = r"(password|passwd|secret|token|api_key|apikey|access_key|private_key)"
KEY_VALUE = re.compile(r"^\s*(?:export\s+)?([A-Za-z0-9_]+)=([^\s\"'#]+)")
QUOTED = re.compile(WORDS + r"[a-z0-9_]*[\"']?\s*[:=]\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
PLACEHOLDER = re.compile(
    r"^(change_?me|replace_?me|todo|x{3,}|\*+|<.*>|\$\{.*\}|\$[a-z_][a-z0-9_]*|your[_-].*|placeholder|example|dummy|none|null|false|true)$",
    re.IGNORECASE,
)
AWS_KEY = re.compile(r"AKIA[0-9A-Z]{16}")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
UNVERIFIED_SSL = re.compile(r"verify\s*=\s*False|verify[\"']\s*:\s*False|_create_unverified_context|CERT_NONE|check_hostname\s*=\s*False")

def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")


def added_lines(diff: str):
    """Yield (path, added line) from a unified diff."""
    path = ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and path:
            yield path, line[1:]


def is_env_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return not name.endswith(".example") and (name == ".env" or name.startswith(".env.") or name.endswith(".env"))


def secret_value(line: str) -> str | None:
    m = KEY_VALUE.match(line)
    if m and re.search(WORDS, m.group(1), re.IGNORECASE):
        return m.group(2)
    m = QUOTED.search(line)
    return m.group(2) if m else None


def scan(diff: str, exclude: list[str]) -> list[str]:
    hits = []
    for path, text in added_lines(diff):
        if any(fnmatch.fnmatch(path, pat) for pat in exclude):
            continue
        if PRIVATE_KEY.search(text):
            hits.append(f"{path}: private key")
        elif AWS_KEY.search(text):
            hits.append(f"{path}: AWS access key")
        elif path.endswith(".py") and UNVERIFIED_SSL.search(text):
            hits.append(f"{path}: TLS verification disabled")
        else:
            value = secret_value(text)
            if value and not re.search(r"[(\[]", value) and not PLACEHOLDER.match(value):
                hits.append(f"{path}: {text[: text.index(value)]}***")
    return hits


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="path glob not scanned (repeatable), e.g. the hook folder")
    a = p.parse_args()
    utf8_streams()
    staged = git("diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines()
    hits = [f"{f}: environment file" for f in staged if is_env_file(f)]
    hits += scan(git("diff", "--cached", "-U0", "--no-color", "--diff-filter=ACMR"), a.exclude)
    for h in hits:
        print(f"blocked: {h}", file=sys.stderr)
    if hits:
        print("Keep secrets in the environment file and read them from code; do not bypass the hook.", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
