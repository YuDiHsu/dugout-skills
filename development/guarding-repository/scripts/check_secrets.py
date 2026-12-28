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

# The staged diff in one fixed form, whatever the user's git configuration and the attributes say (diff.mnemonicPrefix,
# diff.noprefix, an external diff or `*.py -diff` all change what a parser sees).
DIFF = ("diff", "--cached", "-U0", "-M", "--text", "--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short",
        "--src-prefix=a/", "--dst-prefix=b/", "--diff-filter=ACMRT")
C_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def git(*args: str) -> str:
    out = subprocess.run(["git", "-c", "core.quotepath=false", "-c", "diff.relative=false", *args], capture_output=True, check=True).stdout
    return out.decode("utf-8", "replace")  # one file in another encoding must not stop the check of the others


def utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")


def header_path(line: str) -> str:
    """The path of a `+++ b/<path>` header. git ends a name with spaces with a tab and quotes one with special characters."""
    name = line[4:].split("\t", 1)[0]
    if name.startswith('"'):
        name = re.sub(r"\\([0-7]{3}|.)", lambda m: chr(int(m[1], 8)) if len(m[1]) == 3 else C_ESCAPES.get(m[1], m[1]), name[1:-1])
    return name[2:] if name.startswith("b/") else ""  # /dev/null: the old half of a changed file type


def added_lines(diff: str):
    """Yield (path, added line) from a unified diff. `+++` is a header only between `diff --git` and the first `@@`;
    after that it is an added line that starts with `++`. A file with a NUL byte is binary and is left out."""
    path, header, lines = "", False, []
    for line in [*diff.split("\n"), "diff --git "]:  # not splitlines: a form feed inside a line does not end it
        if line.startswith("diff --git "):
            if not any("\0" in t for t in lines):
                yield from ((path, t) for t in lines)
            path, header, lines = "", True, []
        elif header:
            if line.startswith("@@"):
                header = False
            elif line.startswith("+++ "):
                path = header_path(line)
        elif line.startswith("+"):
            lines.append(line[1:])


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
    staged = [f for f in git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT").split("\0") if f]
    hits = [f"{f}: environment file" for f in staged if is_env_file(f)]
    hits += scan(git(*DIFF), a.exclude)
    for h in hits:
        print(f"blocked: {h}", file=sys.stderr)
    if hits:
        print("Keep secrets in the environment file and read them from code; do not bypass the hook.", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
