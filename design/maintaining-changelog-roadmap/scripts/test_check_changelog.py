#!/usr/bin/env python3
"""Tests for check_changelog.py (Python 3.9+, standard library only).

Run:  python test_check_changelog.py [-v]
Every test writes crafted CHANGELOG and ROADMAP files into a temporary folder. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check_changelog.py"

CHANGELOG = """# Changelog

All notable changes are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- A new thing.

## [1.1.0] - 2026-02-01

### Added
- Another thing.

### Fixed
- A bug.

## [1.0.0] - 2026-01-01

### Added
- First release.

[Unreleased]: https://example.com/compare/v1.1.0...HEAD
[1.1.0]: https://example.com/compare/v1.0.0...v1.1.0
[1.0.0]: https://example.com/releases/v1.0.0
"""

ROADMAP = """# Roadmap

## Now

### Item one
- Status: In progress
- Goal: do it
- Deliverables: a thing
- Done when: finished
- Depends on: nothing
- Docs: [spec](spec.md)

## Next

### Item two
- Status: Not started
- Goal: later
- Deliverables: b
- Done when: c
- Depends on: Item one
- Docs: `spec.md`

## Later

### Item three
- Status: Blocked (waiting)
- Goal: g
- Deliverables: d
- Done when: e
- Depends on: x
- Docs: [spec](spec.md)
"""


class CheckChangelogTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        (self.dir / "spec.md").write_text("# spec\n", encoding="utf-8")

    def run_cl(self, text: str, *extra: str):
        f = self.dir / "CHANGELOG.md"
        f.write_text(text, encoding="utf-8")
        return subprocess.run([sys.executable, str(SCRIPT), "--changelog", str(f), *extra],
                              capture_output=True, text=True, encoding="utf-8")

    def run_rm(self, text: str, *extra: str):
        f = self.dir / "ROADMAP.md"
        f.write_text(text, encoding="utf-8")
        return subprocess.run([sys.executable, str(SCRIPT), "--roadmap", str(f), *extra],
                              capture_output=True, text=True, encoding="utf-8")

    def assertFails(self, r, needle: str) -> None:
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(needle, r.stderr)

    def test_help(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--changelog", r.stdout)

    # --- changelog ---
    def test_clean_changelog_passes(self) -> None:
        r = self.run_cl(CHANGELOG)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("lint passed", r.stdout)

    def test_default_files_in_cwd(self) -> None:
        (self.dir / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
        (self.dir / "ROADMAP.md").write_text(ROADMAP, encoding="utf-8")
        r = subprocess.run([sys.executable, str(SCRIPT)], cwd=self.dir, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_missing_title(self) -> None:
        self.assertFails(self.run_cl(CHANGELOG.replace("# Changelog", "Changelog", 1)), "must be a `# ` title")

    def test_intro_links_required(self) -> None:
        text = CHANGELOG.replace("https://keepachangelog.com/en/1.1.0/", "https://example.com/").replace(
            "https://semver.org/spec/v2.0.0.html", "https://example.com/s")
        r = self.run_cl(text)
        self.assertFails(r, "Keep a Changelog 1.1.0")
        self.assertIn("Semantic Versioning 2.0.0", r.stderr)
        self.assertEqual(self.run_cl(text, "--no-intro-links").returncode, 0)

    def test_unreleased_missing_or_not_first(self) -> None:
        self.assertFails(self.run_cl(CHANGELOG.replace("## [Unreleased]\n", "", 1).replace("### Added\n- A new thing.\n\n", "", 1)),
                         "exactly one `## [Unreleased]`")
        swapped = CHANGELOG.replace("## [Unreleased]", "## [9.9.9] - 2026-03-01", 1)
        self.assertFails(self.run_cl(swapped), "exactly one `## [Unreleased]`")

    def test_bad_release_heading_and_date(self) -> None:
        self.assertFails(self.run_cl(CHANGELOG.replace("## [1.0.0] - 2026-01-01", "## [1.0.0] 2026-01-01")), "release heading must be")
        self.assertFails(self.run_cl(CHANGELOG.replace("2026-01-01", "2026-13-45")), "invalid ISO 8601 date")

    def test_release_order_and_dates(self) -> None:
        swapped = CHANGELOG.replace("[1.1.0] - 2026-02-01", "[0.9.0] - 2026-02-01")
        self.assertFails(self.run_cl(swapped), "newest first")
        self.assertFails(self.run_cl(CHANGELOG.replace("2026-01-01", "2026-03-01")), "dates must not go back up")

    def test_duplicate_release(self) -> None:
        r = self.run_cl(CHANGELOG.replace("[1.0.0] - 2026-01-01", "[1.1.0] - 2026-01-01"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("1.1.0", r.stderr)

    def test_link_refs(self) -> None:
        text = CHANGELOG.replace("[1.0.0]: https://example.com/releases/v1.0.0\n", "")
        self.assertFails(self.run_cl(text), "no link reference `[1.0.0]")
        self.assertEqual(self.run_cl(text, "--no-link-refs").returncode, 0)
        self.assertFails(self.run_cl(CHANGELOG.replace("https://example.com/releases", "http://example.com/releases"),
                                     "--no-link-refs"), "must be an https URL")

    def test_link_refs_must_be_at_bottom(self) -> None:
        self.assertFails(self.run_cl(CHANGELOG + "\nstray text\n"), "belong together at the bottom")

    def test_change_type_rules(self) -> None:
        self.assertFails(self.run_cl(CHANGELOG.replace("### Fixed", "### Misc")), "not one of")
        self.assertFails(self.run_cl(CHANGELOG.replace("### Added\n- A new thing.", "### Added\n")), "empty section")
        self.assertFails(self.run_cl(CHANGELOG.replace("### Added\n- Another thing.\n\n### Fixed\n- A bug.",
                                                       "### Fixed\n- A bug.\n\n### Added\n- Another thing.")), "must follow the order")
        dup = CHANGELOG.replace("### Fixed\n- A bug.", "### Added\n- Dup.")
        self.assertFails(self.run_cl(dup), "duplicate `### Added`")

    def test_one_entry_per_line(self) -> None:
        self.assertFails(self.run_cl(CHANGELOG.replace("- A new thing.", "- A new thing\n  continued here.")), "one entry per line")
        self.assertFails(self.run_cl(CHANGELOG.replace("### Added\n- A new thing.", "Loose text.\n\n### Added\n- A new thing.")),
                         "must sit in a `### <type>` section")

    def test_entry_length_limit_is_off_by_default_and_counts_the_text_after_the_bullet(self) -> None:
        long_entry = "x" * 600
        text = CHANGELOG.replace("- A new thing.", f"- {long_entry}")
        self.assertEqual(self.run_cl(text).returncode, 0)
        self.assertEqual(self.run_cl(text, "--max-entry-chars", "600").returncode, 0)  # exactly the limit is allowed
        r = self.run_cl(text, "--max-entry-chars", "599")
        self.assertFails(r, "entry is 600 characters, more than --max-entry-chars 599")
        self.assertIn("CHANGELOG.md:", r.stderr)
        self.assertEqual(self.run_cl(CHANGELOG, "--max-entry-chars", "599").returncode, 0)  # short entries pass

    def test_entry_script_and_group_prefixes(self) -> None:
        self.assertFails(self.run_cl(CHANGELOG, "--entry-script", "cjk"), "project's language")
        self.assertEqual(self.run_cl(CHANGELOG, "--entry-script", "latin").returncode, 0)
        self.assertFails(self.run_cl(CHANGELOG, "--group-prefixes", "api,cli"), "group prefix")
        prefixed = CHANGELOG.replace("\n- ", "\n- api: ")
        self.assertEqual(self.run_cl(prefixed, "--group-prefixes", "api,cli").returncode, 0)

    # --- roadmap ---
    def test_clean_roadmap_passes(self) -> None:
        r = self.run_rm(ROADMAP)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_roadmap_missing_and_misordered_sections(self) -> None:
        self.assertFails(self.run_rm(ROADMAP.replace("## Later", "## Someday")), "missing `## Later`")
        r = self.run_rm(ROADMAP.replace("## Now", "## TMP").replace("## Next", "## Now").replace("## TMP", "## Next"))
        self.assertFails(r, "sections must appear in this order")

    def test_owner_section(self) -> None:
        self.assertFails(self.run_rm(ROADMAP, "--owner-section", "Owner decisions"), "missing `## Owner decisions`")
        self.assertEqual(self.run_rm(ROADMAP + "\n## Owner decisions\n\n- ask\n", "--owner-section", "Owner decisions").returncode, 0)
        before = ROADMAP.replace("## Later", "## Owner decisions\n\n## Later")
        self.assertFails(self.run_rm(before, "--owner-section", "Owner decisions"), "goes after the last")

    def test_roadmap_item_fields(self) -> None:
        self.assertFails(self.run_rm(ROADMAP.replace("- Goal: do it\n", "")), "lacks a `- Goal:` line")
        self.assertEqual(self.run_rm(ROADMAP.replace("- Goal: do it\n", "- Goal： do it\n")).returncode, 0)

    def test_roadmap_status_docs_duplicates_links(self) -> None:
        self.assertFails(self.run_rm(ROADMAP.replace("In progress", "Cooking")), "status 'Cooking' must be one of")
        self.assertEqual(self.run_rm(ROADMAP.replace("In progress", "Cooking"), "--statuses", "Cooking,Not started,Blocked").returncode, 0)
        self.assertFails(self.run_rm(ROADMAP.replace("- Docs: `spec.md`", "- Docs: somewhere")), "must link or name a file")
        self.assertFails(self.run_rm(ROADMAP.replace("Item three", "Item one")), "duplicate item title")
        self.assertFails(self.run_rm(ROADMAP.replace("(spec.md)", "(nope.md)", 1)), "does not exist")

    def test_custom_sections_and_fields(self) -> None:
        text = "# R\n\n## Doing\n\n### X\n- State: Go\n\n## Todo\n\n### Y\n- State: Go\n"
        r = self.run_rm(text, "--roadmap-sections", "Doing,Todo", "--roadmap-fields", "State", "--statuses", "Go", "--docs-field", "")
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- usage ---
    def test_missing_file_exits_2(self) -> None:
        r = subprocess.run([sys.executable, str(SCRIPT), "--changelog", str(self.dir / "none.md")], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 2)
        self.assertIn("file not found", r.stderr)
        r = subprocess.run([sys.executable, str(SCRIPT)], cwd=self.dir, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 2)

    def test_bad_choice_exits_2(self) -> None:
        r = self.run_cl(CHANGELOG, "--entry-script", "klingon")
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
