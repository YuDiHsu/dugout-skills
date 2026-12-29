#!/usr/bin/env bash
# Run this repository's checks inside WSL, on a copy of the working tree in the WSL file system (CONTRIBUTING.md, Checks).
#   wsl bash scripts/wsl_checks.sh              the full checks
#   wsl bash scripts/wsl_checks.sh <command>    one command at the root of the copy
# Behaviour that differs on Windows (paths, the omp extension, wall-clock limits) still needs a native run.
set -euo pipefail
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
src=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
dest="$HOME/work/$(basename "$src")-check"
mkdir -p "$dest"
cd "$dest"
rsync -a --delete --exclude .git --exclude __pycache__ --exclude .select-tests "$src/" ./
[ -d .git ] || git init -q .
git add -A
git -c user.name=t -c user.email=t@example.invalid commit -qm snapshot || true
[ $# -gt 0 ] || set -- uv run --no-project --python 3.13 --with-requirements .github/requirements/lint.txt python scripts/run_checks.py --jobs 6 --require-lint
"$@"
