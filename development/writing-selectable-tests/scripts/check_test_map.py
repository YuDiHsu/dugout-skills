#!/usr/bin/env python3
"""Check the test map and ratchet what makes selection wide (Python 3.9+, standard library only).

The selector decides from what the recorder saw, so the map holds few declarations. This check keeps them honest and
keeps new tests from silently selecting more than they need:

  1. The map loads (schema errors exit 2) and its globs match something: `test_roots` are folders, and every glob in
     `always_all`, `test_exclude`, `external_reads`, `groups` and the `tests` and `sources` of an `untraced` rule matches at least one
     file (`**/conftest.py` is exempt: it guards files that may not exist yet). A glob that matches nothing is a finding
     (exit 1): a typo there would silently declare nothing. `always_all` must also cover `conftest.py` files: a new or
     changed conftest reaches every test below it and no test records it as a dependency until it exists.
  2. With a store (the recorded run), it lists the tests that are selected on almost every change because of a program
     the map does not describe (a program with no `external_reads` entry and no "*" entry: it may read the whole
     repository) or because a process could not be traced (an untraced Python process, a fork: per test, also when an
     `untraced` rule says where the code lives). Each entry names the test and the program, and what to do: describe the
     program in `external_reads` (globs it reads, `[]` for none), make the test start only traced Python, or declare it
     in an `untraced` rule. A test file with no record in the store is a finding too: run it once with the recorder
     (the selector lists it as unrecorded) before it is committed.
  3. `--opaque-baseline FILE` makes (2) a ratchet. The baseline records the current pairs (test or test file, program or
     cause), the current `untraced` rules and the programs the map claims read nothing (`external_reads` `[]`: a claim
     nobody verifies, and the cheapest way to make a wide test pass). The check fails (exit 1) when a pair, an `untraced`
     rule or an empty-reads claim is not in the baseline, prints the fix, and passes when entries disappear (a partial
     run records fewer tests, so it says nothing about shrinking). The count of tests per entry is compared too: a further test that starts an untraced process, or one more test
     in a file that already has one, needs the flag. `--update-baseline` rewrites the file: shrinking is always allowed, growing needs the flag, so the growth shows
     in review.
  4. Without a store (a fresh clone, CI) the part that needs no recorded run is still checked: (1), that the baseline
     loads (a missing or malformed one is exit 2), and the baseline's `untraced` rules and empty-reads claims against the
     map (a new one fails as above). What is skipped is said in a note: the wide-test pairs of the ratchet and the
     unrecorded-test finding, which only a store can show. `--update-baseline` without a store is refused (exit 2):
     it would write a baseline with no wide pairs. A baseline pair whose test file is gone is a note in both cases.

Exit status: 0 nothing to fix, 1 findings or a ratchet violation, 2 usage error or bad map.
Usage: python check_test_map.py --map tests/test-map.json [--root DIR] [--json] [--opaque-baseline FILE [--update-baseline]]
Put it beside select_tests.py: it imports that file.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import select_tests as st  # noqa: E402

BASELINE_VERSION = 3
UNTRACED_CAUSE = "untraced process"
GUARD_GLOBS = {"**/conftest.py", "conftest.py"}  # kept in always_all for files that may appear later

FIX_PROGRAM = (
    "describe the program in the map's external_reads ({\"%s\": [globs it may read]}, [] when it reads nothing in the "
    "repository, \"*\" for all programs), or run it only through traced Python"
)
FIX_UNTRACED = (
    "make the test start only Python that the recorder can trace (no -S/-I, no explicit env without PYTHONPATH, no fork), or "
    "declare the code it runs elsewhere in an `untraced` rule of the map"
)


class Finding:
    def __init__(self, kind: str, text: str, fix: str = "") -> None:
        self.kind, self.text, self.fix = kind, text, fix

    def as_dict(self) -> dict:
        return {"kind": self.kind, "text": self.text, "fix": self.fix}


def glob_findings(cfg: dict, root: Path) -> List[Finding]:
    files = st.list_files(root, cfg["exclude"])
    out: List[Finding] = []

    def nothing(globs: Sequence[str], where: str, pool: Sequence[str] = files) -> None:
        for g in globs:
            if g in GUARD_GLOBS and where == "always_all":
                continue
            if not any(st.matches(f, [g]) for f in pool):
                out.append(Finding("glob-matches-nothing", f"{where}: '{g}' matches no file", "fix the glob or remove it"))

    for r in cfg["test_roots"]:
        if r and not (root / r).is_dir():
            out.append(Finding("glob-matches-nothing", f"test_roots: '{r}' is not a folder", "fix the folder name"))
    nothing(cfg["always_all"], "always_all")
    if not st.matches("conftest.py", cfg["always_all"]) or not st.matches("tests/sub/conftest.py", cfg["always_all"]):
        out.append(Finding(
            "conftest-not-always-all", "always_all does not cover conftest.py files at every depth",
            "add \"**/conftest.py\" to always_all: a conftest reaches every test below it, and a new one is recorded by no test",
        ))
    nothing(cfg["test_exclude"], "test_exclude")
    tests = [f for f in files if st.is_test_file(f, cfg)]
    for name, globs in cfg["groups"].items():
        nothing(globs, f"groups.{name}", tests)
    for program, globs in cfg["external_reads"].items():
        nothing(globs, f"external_reads.{program}")
    for n, rule in enumerate(cfg["untraced"]):
        nothing(rule["tests"], f"untraced[{n}].tests", tests)
        nothing(rule["sources"], f"untraced[{n}].sources")
    return out


def wide_pairs(cfg: dict, store: dict) -> Dict[Tuple[str, str], int]:
    """(test file, program or cause) -> how many recorded tests of the file are selected on almost every change because of it."""
    ext = cfg["external_reads"]
    pairs: Dict[Tuple[str, str], int] = {}
    for nodeid, rec in store["tests"].items():
        f = rec.get("file", "")
        for program in rec.get("programs", ()):
            if program not in ext and "*" not in ext:
                pairs[(f, program)] = pairs.get((f, program), 0) + 1
        if rec.get("incomplete") or any(str(w.get("why", "")).startswith("an untraced process") for w in rec.get("watches", ())):
            key = (f, UNTRACED_CAUSE)  # counted whether or not an untraced rule covers the file: a second such test is growth
            pairs[key] = pairs.get(key, 0) + 1
    return pairs


def unrecorded_tests(cfg: dict, store: dict, root: Path) -> List[str]:
    """Test files on disk that no record in the store belongs to."""
    recorded = {rec.get("file") for rec in store["tests"].values()}
    return [f for f in st.list_files(root, cfg["exclude"]) if st.is_test_file(f, cfg) and f not in recorded]


def load_baseline(path: Path) -> Tuple[Dict[Tuple[str, str], int], List[dict], Set[str]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise st.MapError(f"cannot read the baseline {path}: {e}; create it with --update-baseline") from None
    except ValueError as e:
        raise st.MapError(f"the baseline {path} is not valid JSON: {e}") from None
    if not isinstance(raw, dict) or raw.get("version") != BASELINE_VERSION:
        raise st.MapError(f"the baseline {path} is not a version {BASELINE_VERSION} baseline; rewrite it with --update-baseline")
    try:
        wide = {(e["test"], e["cause"]): int(e.get("count", 1)) for e in raw.get("wide", [])}
        rules = [r for r in raw.get("untraced_rules", [])]
        empty = {str(p) for p in raw.get("empty_reads", [])}
    except (KeyError, TypeError):
        raise st.MapError(f"the baseline {path} has an entry of the wrong shape; rewrite it with --update-baseline") from None
    return wide, rules, empty


def empty_reads(cfg: dict) -> List[str]:
    return sorted(p for p, globs in cfg["external_reads"].items() if not globs)


def baseline_state(pairs: Dict[Tuple[str, str], int], cfg: dict) -> dict:
    return {
        "version": BASELINE_VERSION,
        "wide": [{"test": t, "cause": c, "count": n} for (t, c), n in sorted(pairs.items())],
        "untraced_rules": [{"tests": r["tests"], "sources": r["sources"]} for r in cfg["untraced"]],
        "empty_reads": empty_reads(cfg),
    }


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n")[0], epilog="The head of this file is the full reference.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--map", required=True, type=Path, help="map file (JSON), relative to --root or absolute")
    ap.add_argument("--root", type=Path, default=Path("."), help="repository folder (default: current folder)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--opaque-baseline", type=Path, metavar="FILE", help="ratchet: fail when a test or untraced rule outside this baseline makes selection wide")
    ap.add_argument("--update-baseline", action="store_true", help="write the current pairs and untraced rules to the baseline (needed to grow it)")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    map_path = args.map if args.map.is_absolute() else root / args.map
    if args.update_baseline and args.opaque_baseline is None:
        print("check_test_map: --update-baseline needs --opaque-baseline FILE", file=sys.stderr)
        return 2
    try:
        cfg = st.load_map(map_path)
    except st.MapError as e:
        print(f"check_test_map: {e}", file=sys.stderr)
        return 2
    findings = glob_findings(cfg, root)
    notes: List[str] = []
    store = st.load_store(root / cfg["store"])
    pairs: Dict[Tuple[str, str], int] = {}
    violations: List[Finding] = []
    baseline_path = None
    if args.opaque_baseline is not None:
        baseline_path = args.opaque_baseline if args.opaque_baseline.is_absolute() else root / args.opaque_baseline
    if store is None and args.update_baseline:
        print(
            f"check_test_map: --update-baseline needs the store ({cfg['store']} is missing): without a recorded run the baseline would "
            "lose its wide pairs; record a full run with the recorder first", file=sys.stderr,
        )
        return 2
    baseline: Optional[Tuple[Dict[Tuple[str, str], int], List[dict], Set[str]]] = None
    if baseline_path is not None and not args.update_baseline:
        try:
            baseline = load_baseline(baseline_path)
        except st.MapError as e:
            print(f"check_test_map: {e}", file=sys.stderr)
            return 2
    if store is None:
        skipped = "which tests make selection wide" + (
            f" (the {len(baseline[0])} wide pair(s) of the baseline were not compared)" if baseline is not None else ""
        ) + " and which test files have no record"
        checked = "the map" + (", and the baseline's untraced rules and empty-reads claims against it" if baseline is not None else "")
        notes.append(f"no store at {cfg['store']}: checked {checked}; skipped {skipped}. Record a full run with the recorder to check those")
    else:
        pairs = wide_pairs(cfg, store)
        for f in unrecorded_tests(cfg, store, root):
            findings.append(Finding(
                "unrecorded-test", f"{f} has no record in the store",
                "run it once with the recorder (it is selected as unrecorded: `select_tests.py --map <map> --pytest-args`), then commit",
            ))
        if baseline_path is not None and args.update_baseline:
            old_wide: Dict[Tuple[str, str], int] = {}
            try:
                old_wide, _, _ = load_baseline(baseline_path)
            except st.MapError:
                pass
            baseline_path.parent.mkdir(parents=True, exist_ok=True)
            baseline_path.write_bytes((json.dumps(baseline_state(pairs, cfg), indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            grew = sum(1 for k, n in pairs.items() if n > old_wide.get(k, 0))
            notes.append(
                f"baseline {args.opaque_baseline} written: {len(pairs)} wide test/cause pair(s), {len(cfg['untraced'])} untraced rule(s)"
                + (f"; {grew} entr{'y' if grew == 1 else 'ies'} added: review them" if grew else "")
            )
        elif baseline is None and pairs:
            notes.append(f"{len(pairs)} test/cause pair(s) select on almost every change (see --json); record them with --opaque-baseline to stop new ones")
    if baseline is not None:
        wide, rules, empty = baseline
        for prog in sorted(set(empty_reads(cfg)) - empty):  # the map against the baseline: needs no store
            violations.append(Finding(
                "new-empty-reads", f"external_reads says {prog} reads nothing in the repository ([]), and the baseline has no such claim",
                f"verify the claim: run {prog} as the tests do and check that it opens no repository file (name the files it may read "
                "in the map instead when it does); only then rerun with --update-baseline and let the claim be reviewed",
            ))
        for (t, cause), n in sorted(pairs.items()):  # empty without a store
            allowed = wide.get((t, cause), 0)
            if n <= allowed:
                continue
            fix = FIX_UNTRACED if cause == UNTRACED_CAUSE else FIX_PROGRAM % cause
            what = "an untraced process" if cause == UNTRACED_CAUSE else "the program " + cause
            violations.append(Finding(
                "new-wide-test",
                f"{t} has {n} test(s) selected on almost every change because of {what}, and the baseline allows {allowed}",
                fix + "; only when the cost is accepted, rerun with --update-baseline and let the growth be reviewed",
            ))
        known = [json.dumps(r, sort_keys=True) for r in rules]
        for r in cfg["untraced"]:
            if json.dumps({"tests": r["tests"], "sources": r["sources"]}, sort_keys=True) not in known:
                violations.append(Finding(
                    "new-untraced-rule", f"untraced rule {r['tests']} -> {r['sources']} is not in the baseline",
                    "narrow the rule to the sources the test really runs, or accept it with --update-baseline so the growth is reviewed",
                ))
        gone = sorted({t for t, _cause in wide if t and not (root / t).is_file()})
        if gone:
            notes.append(
                f"the baseline lists {len(gone)} test file(s) that no longer exist ({', '.join(gone)}): "
                "--update-baseline after a recorded run removes them"
            )
    failed = bool(findings) or bool(violations)
    if args.json:
        print(json.dumps({
            "findings": [f.as_dict() for f in findings + violations], "notes": notes, "store": store is not None,
            "wide": [{"test": t, "cause": c, "tests": n} for (t, c), n in sorted(pairs.items())],
        }, indent=2, ensure_ascii=False))
        return 1 if failed else 0
    for f in findings + violations:
        print(f"{f.text}")
        if f.fix:
            print(f"    fix: {f.fix}")
    for n in notes:
        print(f"note: {n}")
    for (t, c), n in sorted(pairs.items()):
        print(f"  wide  {t} ({n} test(s)): {c}")
    print(f"check_test_map: {len(findings) + len(violations)} finding(s), {len(notes)} note(s), {len(pairs)} wide pair(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
