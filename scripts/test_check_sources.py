"""Tests for scripts/check_sources.py (standard library unittest; run: python scripts/test_check_sources.py)."""
import datetime
import http.server
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_sources as cs  # noqa: E402

SCRIPT = Path(__file__).resolve().parent / "check_sources.py"
TODAY = datetime.date(2026, 12, 16)

TABLE = """\
# Sources

| Claim | Source | Checked |
| :--- | :--- | :--- |
| Keep the body short (SKILL.md) | [Spec](https://example.org/spec) | 2026-12-01 |
| Ids are never reused (SKILL.md) | house convention (PRINCIPLES §1.4) | 2026-12-16 |
| Something not re-read | [Blog](https://example.org/blog) (secondary) | unverified |
"""


def table(*rows: str) -> str:
    return "# Sources\n\n| Claim | Source | Checked |\n| :--- | :--- | :--- |\n" + "".join(r + "\n" for r in rows)


class Handler(http.server.BaseHTTPRequestHandler):
    def _answer(self, with_body: bool):
        status = {"/ok": 200, "/gone": 404, "/head-refused": 200}.get(self.path, 404)
        if self.command == "HEAD" and self.path == "/head-refused":
            status = 405
        self.send_response(status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        if with_body:
            self.wfile.write(b"ok")

    def do_HEAD(self):
        self._answer(False)

    def do_GET(self):
        self._answer(True)

    def log_message(self, *args):
        pass


class ParseSources(unittest.TestCase):
    def test_rows_are_read_with_line_numbers(self):
        rows, problems = cs.parse_sources(TABLE)
        self.assertEqual(problems, [])
        self.assertEqual([(r["line"], r["checked"]) for r in rows], [(5, "2026-12-01"), (6, "2026-12-16"), (7, "unverified")])
        self.assertEqual(rows[1]["source"], "house convention (PRINCIPLES §1.4)")

    def test_header_is_case_insensitive_and_pipes_can_be_escaped(self):
        text = "| claim | SOURCE | Checked |\n|---|---|---|\n| a \\| b | https://example.org/x | 2026-01-01 |\n"
        rows, problems = cs.parse_sources(text)
        self.assertEqual(problems, [])
        self.assertEqual(rows[0]["claim"], "a | b")

    def test_no_table_and_empty_table_are_problems(self):
        self.assertEqual(cs.parse_sources("# Sources\n\nNothing here.\n")[1], ["no table with the columns `Claim | Source | Checked`"])
        self.assertEqual(cs.parse_sources(table())[1], ["the table has no rows"])

    def test_table_with_other_columns_is_not_the_sources_table(self):
        rows, problems = cs.parse_sources("| Claim | URL |\n| --- | --- |\n| a | https://example.org |\n")
        self.assertEqual(rows, [])
        self.assertTrue(problems)

    def test_row_with_wrong_cell_count_is_reported_and_skipped(self):
        rows, problems = cs.parse_sources(table("| only one claim | https://example.org/x |", "| a | https://example.org/x | 2026-01-01 |"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(problems, ["line 5: expected 3 cells (Claim | Source | Checked), found 2"])


class LatestToday(unittest.TestCase):
    def test_a_row_dated_today_east_of_utc_is_not_in_the_future(self):
        # A row checked today at UTC+14 (the latest calendar date on Earth) must pass anywhere.
        east = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=14)).date()
        self.assertGreaterEqual(cs.latest_today(), east)
        self.assertLessEqual(cs.latest_today() - datetime.date.today(), datetime.timedelta(days=2))


class RowProblems(unittest.TestCase):
    def check(self, source: str, checked: str, claim: str = "a claim"):
        return cs.row_problems({"line": 9, "claim": claim, "source": source, "checked": checked}, TODAY)

    def test_valid_rows(self):
        self.assertEqual(self.check("[x](https://example.org/a)", "2026-12-16"), [])
        self.assertEqual(self.check("https://example.org/a", "unverified"), [])
        self.assertEqual(self.check("House Convention (PRINCIPLES §2.1)", "2025-01-31"), [])

    def test_source_needs_a_url_or_house_convention(self):
        for source in ("", "the vendor docs", "www.example.org/a", "ftp://example.org/a"):
            with self.subTest(source):
                self.assertEqual(len(self.check(source, "2026-12-16")), 1)

    def test_checked_must_be_a_real_past_date_or_unverified(self):
        for checked in ("", "yesterday", "2026-12-1", "2026-13-01", "2026-02-30", "Unverified ", "2026/12/01", "n/a"):
            with self.subTest(checked):
                self.assertEqual(len(self.check("house convention", checked)), 1, checked)
        self.assertIn("future", self.check("house convention", "2026-12-17")[0])

    def test_claim_must_not_be_empty(self):
        self.assertEqual(len(self.check("house convention", "2026-12-16", claim="")), 1)


class StaleRows(unittest.TestCase):
    def test_old_and_unverified_rows_are_listed(self):
        rows, _ = cs.parse_sources(TABLE)
        self.assertEqual([(r["line"], why) for r, why in cs.stale_rows(rows, TODAY, 365)], [(7, "unverified")])
        got = cs.stale_rows(rows, TODAY, 10)
        self.assertEqual([(r["line"], why) for r, why in got], [(5, "checked 15 days ago"), (7, "unverified")])

    def test_limit_is_exclusive(self):
        rows = [{"line": 1, "claim": "c", "source": "house convention", "checked": "2026-12-01"}]
        self.assertEqual(cs.stale_rows(rows, TODAY, 15), [])
        self.assertEqual(len(cs.stale_rows(rows, TODAY, 14)), 1)


class LoadSkill(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.skill = Path(self.tmp.name) / "demo"
        (self.skill / "references").mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("---\nname: demo\n---\n# Demo\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_file_has_no_errors(self):
        (self.skill / "references" / "sources.md").write_text(TABLE, encoding="utf-8")
        rows, errors = cs.load_skill(self.skill, TODAY)
        self.assertEqual((len(rows), errors), (3, []))

    def test_missing_file_is_an_error(self):
        rows, errors = cs.load_skill(self.skill, TODAY)
        self.assertEqual(rows, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("missing references/sources.md", errors[0])

    def test_bad_rows_are_reported_with_the_file_and_line(self):
        (self.skill / "references" / "sources.md").write_text(table("| a | the docs | 2026-12-16 |", "| b | house convention | soon |"), encoding="utf-8")
        _, errors = cs.load_skill(self.skill, TODAY)
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith("references/sources.md: line 5: Source has neither a URL"))
        self.assertTrue(errors[1].startswith("references/sources.md: line 6: Checked must be"))

    def test_skill_md_must_not_mention_sources_md(self):
        (self.skill / "references" / "sources.md").write_text(TABLE, encoding="utf-8")
        (self.skill / "SKILL.md").write_text("---\nname: demo\n---\nSee [sources](references/sources.md).\n", encoding="utf-8")
        _, errors = cs.load_skill(self.skill, TODAY)
        self.assertEqual(len(errors), 1)
        self.assertIn("must not mention sources.md", errors[0])

    def test_similar_names_in_skill_md_are_fine(self):
        (self.skill / "references" / "sources.md").write_text(TABLE, encoding="utf-8")
        (self.skill / "SKILL.md").write_text("---\nname: demo\n---\nSee references/sources-and-mirrors.md and open sources.\n", encoding="utf-8")
        self.assertEqual(cs.load_skill(self.skill, TODAY)[1], [])


class Online(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_probe_accepts_2xx_and_falls_back_to_get_when_head_is_refused(self):
        self.assertEqual(cs.probe(self.url("/ok"), 5), "")
        self.assertEqual(cs.probe(self.url("/head-refused"), 5), "")

    def test_probe_reports_http_errors_and_no_answer(self):
        self.assertEqual(cs.probe(self.url("/gone"), 5), "HTTP 404")
        self.assertTrue(cs.probe("http://127.0.0.1:1/x", 2).startswith("no answer"))

    def test_urls_are_collected_once_without_trailing_punctuation(self):
        rows = [{"source": "[a](https://example.org/a) and https://example.org/b."}, {"source": "[a](https://example.org/a)"}, {"source": "house convention"}]
        self.assertEqual(cs.urls_of(rows), ["https://example.org/a", "https://example.org/b"])


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.skill = self.make("cat/demo", TABLE)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, rel: str, sources: str = "") -> Path:
        skill = self.root / rel
        (skill / "references").mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_text(f"---\nname: {skill.name}\n---\n# {skill.name}\n", encoding="utf-8")
        if sources:
            (skill / "references" / "sources.md").write_text(sources, encoding="utf-8")
        return skill

    def run_cli(self, *args: str):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--today", "2026-12-16", *args],
            capture_output=True, text=True, encoding="utf-8",
        )

    def test_valid_repository_exits_0_and_warns_about_unverified_rows(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ok   cat/demo: 3 row(s), 2 verified, 1 unverified, 1 house convention", r.stdout)
        self.assertIn("total: 3 row(s), 2 verified, 1 unverified, 1 skill(s)", r.stdout)
        self.assertIn("references/sources.md:7: unverified", r.stdout)

    def test_strict_turns_warnings_into_failure(self):
        r = self.run_cli("--strict")
        self.assertEqual(r.returncode, 1)
        self.assertIn("warnings are errors with --strict", r.stderr)

    def test_stale_days_lists_old_rows(self):
        r = self.run_cli("--stale-days", "10")
        self.assertEqual(r.returncode, 0)
        self.assertIn("references/sources.md:5: checked 15 days ago", r.stdout)

    def test_clean_repository_passes_strict(self):
        self.make("cat/clean", table("| a | https://example.org/a | 2026-12-16 |"))
        (self.skill / "references" / "sources.md").write_text(table("| a | house convention | 2026-12-16 |"), encoding="utf-8")
        r = self.run_cli("--strict")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("sources check passed", r.stdout)

    def test_a_skill_without_the_file_fails_and_names_it(self):
        self.make("cat/bare")
        r = self.run_cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL cat/bare", r.stdout)
        self.assertIn("cat/bare: missing references/sources.md", r.stderr)

    def test_malformed_rows_fail(self):
        self.make("cat/bad", table("| a | nothing | 2026-12-16 |"))
        r = self.run_cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("cat/bad: references/sources.md: line 5", r.stderr)

    def test_nested_category_folders_are_found(self):
        self.make("cat/sub/deep", table("| a | house convention | 2026-12-16 |"))
        r = self.run_cli()
        self.assertIn("ok   cat/sub/deep", r.stdout)

    def test_usage_errors_exit_2(self):
        self.assertEqual(self.run_cli("--today", "tomorrow").returncode, 2)
        self.assertEqual(self.run_cli("--stale-days", "-1").returncode, 2)
        empty = tempfile.TemporaryDirectory()
        try:
            r = subprocess.run([sys.executable, str(SCRIPT), "--root", empty.name], capture_output=True, text=True, encoding="utf-8")
        finally:
            empty.cleanup()
        self.assertEqual(r.returncode, 2)

    def test_online_reports_unreachable_urls_as_warnings(self):
        self.make("cat/net", table("| a | https://127.0.0.1:1/never | 2026-12-16 |"))
        r = self.run_cli("--online", "--timeout", "2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("https://127.0.0.1:1/never: no answer", r.stdout)
        self.assertEqual(self.run_cli("--online", "--timeout", "2", "--strict").returncode, 1)


if __name__ == "__main__":
    unittest.main()
