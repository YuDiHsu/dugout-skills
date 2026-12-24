#!/usr/bin/env python3
"""Tests for the pending queue (a report, never approval state): entries, expiry, the call hash, the files an
approval is bound to, the rule that keeps a call from writing the report, the adapter keys and the CLI.

The approval itself lives in the extension's memory and is tested in test_dc_extension.py.

Run:  python test_dc_queue.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dc_testlib import DEMO, SCRIPT, classify, dc
from dc_rules import queue as dc_queue
from dc_rules.judge import prefilter_pattern

DESTROY = "terraform destroy -auto-approve"  # a strong delete word in a tool the classifier does not model: ask
RUN = "python .agents/skills/reviewing-dangerous-commands/scripts/danger_classify.py"
QUEUE_FILE = ".omp/state/danger-review-queue.json"


class QueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-queue-"))
        self.ad = dc.validate_adapter(DEMO)
        self.path = dc.queue_path(self.root, self.ad)
        self.now = datetime(2026, 12, 19, 8, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def add(self, text: str = DESTROY, now: datetime | None = None, hours: int = 24, tool: str = "bash", language: str | None = None) -> dict:
        return dc_queue.enqueue(self.path, hours, {"session": "s1", "agent": "main:test"}, tool, language, text, ["why"], ["a-rule"], ["obj"], now or self.now)

    def ids(self, now: datetime | None = None) -> list[int]:
        return [e["id"] for e in dc_queue.pending(self.path, now or self.now)]

    def test_an_entry_has_the_fields_the_owner_and_a_report_need(self) -> None:
        e = self.add("terraform destroy -auto-approve --token hunter2\necho done")
        self.assertEqual((e["id"], e["tool"], e["session"], e["reasons"], e["rules"], e["objects"], e["lines"]), (1, "bash", "s1", ["why"], ["a-rule"], ["obj"], 2))
        self.assertEqual((e["queued_at"], e["expires"]), ("2026-12-19T08:00:00Z", "2026-12-20T08:00:00Z"))  # 24 hours by default
        self.assertEqual(e["hash"], dc_queue.call_hash("bash", None, "terraform destroy -auto-approve --token hunter2\necho done"))
        self.assertNotIn("hunter2", e["text"])  # the report holds the redacted text, the hash is of the exact call
        self.assertEqual(self.add("terraform destroy -auto-approve --token hunter2\necho done")["id"], 1)  # the same call keeps its number
        self.assertEqual(self.add("redis-cli flushall")["id"], 2)

    def test_the_call_hash_tells_apart_calls_that_differ_only_in_where_a_part_ends(self) -> None:
        # the reviewer's probe: with parts joined by a line end these two were one hash
        self.assertNotEqual(dc_queue.call_hash("eval", "py", "A\nB"), dc_queue.call_hash("eval", "py\nA", "B"))
        self.assertNotEqual(dc_queue.call_hash("bash", None, "x"), dc_queue.call_hash("eval", None, "x"))
        self.assertNotEqual(dc_queue.call_hash("eval", "py", "x"), dc_queue.call_hash("eval", "js", "x"))
        self.assertNotEqual(dc_queue.call_hash("bash", None, DESTROY), dc_queue.call_hash("bash", None, DESTROY + " "))
        self.assertEqual(dc_queue.call_hash("bash", None, "x"), dc_queue.call_hash("bash", "", "x"))  # no language is one thing

    def test_the_file_has_no_approved_state_whatever_is_written_into_it(self) -> None:
        self.add()
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data["entries"][0].update({"status": "approved", "approved_at": "2026-12-19T08:00:00Z", "approved": True})
        self.path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.ids(), [1])  # still listed as waiting: nothing reads a status
        self.assertEqual(self.add()["id"], 1)  # and still the same pending call

    def test_an_expired_entry_is_dropped(self) -> None:
        self.add(hours=2)
        self.add("redis-cli flushall", hours=48)
        later = self.now + timedelta(hours=3)
        self.assertEqual(self.ids(later), [2])
        self.assertEqual([e["id"] for e in dc_queue.sweep(self.path, later)], [1])
        self.assertEqual([e["id"] for e in dc_queue.load_queue(self.path)["entries"]], [2])

    def test_remove_drops_by_id_or_by_call_and_ignores_the_rest(self) -> None:
        self.add()
        self.add("redis-cli flushall")
        self.add("redis-cli flushdb")
        gone = dc_queue.remove(self.path, [1, 9], [dc_queue.call_hash("bash", None, "redis-cli flushdb"), "no-such-hash"])
        self.assertEqual([e["id"] for e in gone], [1, 3])
        self.assertEqual(self.ids(), [2])
        self.assertEqual(dc_queue.remove(self.path, [], []), [])

    def test_ids_are_never_reused(self) -> None:
        self.add()
        dc_queue.remove(self.path, [1], [])
        self.assertEqual(self.add("redis-cli flushall")["id"], 2)

    def test_a_damaged_queue_file_is_an_empty_report(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.ids(), [])
        self.path.write_text(json.dumps({"next_id": 1, "entries": [{"id": 1, "hash": "x"}, {"id": "2"}, "junk"]}), encoding="utf-8")
        self.assertEqual(self.ids(), [])  # no readable expiry: never lives
        self.assertEqual(self.add()["id"], 2)  # the next number is above every id seen


class BoundFilesTests(unittest.TestCase):
    """An approval is bound to the content of the files a call names: `%load`, a script, a manifest."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-bound-"))
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "job.py").write_text("print(1)\n", encoding="utf-8")
        (self.root / "jobs.yaml").write_text("a: 1\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_the_files_a_call_names_are_found(self) -> None:
        self.assertEqual(list(dc_queue.bound_files("%load scripts/job.py", self.root)), ["scripts/job.py"])
        self.assertEqual(sorted(dc_queue.bound_files("uv run python scripts/job.py --config=jobs.yaml -- vec-drop", self.root)), ["jobs.yaml", "scripts/job.py"])
        self.assertEqual(sorted(dc_queue.bound_files("subprocess.run(['python', 'scripts/job.py', \"jobs.yaml\"])", self.root)), ["jobs.yaml", "scripts/job.py"])
        self.assertEqual(list(dc_queue.bound_files(f"python {self.root / 'scripts' / 'job.py'}", self.root)), [(self.root / "scripts" / "job.py").as_posix()])
        self.assertEqual(dc_queue.bound_files("terraform destroy . .. / scripts missing.py ~/x", self.root), {})  # folders and missing files bind nothing

    def test_the_digest_follows_the_content(self) -> None:
        call = "%load scripts/job.py"
        before = dc_queue.bound_digest(call, self.root)
        self.assertEqual(before, dc_queue.bound_digest(call, self.root))
        (self.root / "scripts" / "job.py").write_text("print(2)\n", encoding="utf-8")
        changed = dc_queue.bound_digest(call, self.root)
        self.assertNotEqual(before, changed)
        (self.root / "scripts" / "job.py").unlink()
        self.assertNotIn(dc_queue.bound_digest(call, self.root), (before, changed))  # a file that went away is a change too
        self.assertEqual(dc_queue.bound_digest("terraform destroy", self.root), dc_queue.bound_digest("redis-cli flushall", self.root))  # no file: nothing to bind


class QueueFileRuleTests(unittest.TestCase):
    """Rule `queue-file` keeps a call from writing the report. Reading, staging and searching pass: the file
    approves nothing, so there is nothing to protect from a reader."""

    def setUp(self) -> None:
        self.ad = dc.validate_adapter(DEMO)

    def rules(self, text: str, tool: str = "bash", adapter: dict | None = None) -> list[str]:
        return classify(text, tool=tool, adapter=adapter or self.ad)["rules"]

    def test_reading_staging_and_searching_pass(self) -> None:
        # the reviewer's probes, and the plain readers
        for text in (
            f"cat {QUEUE_FILE}",
            f"cat {QUEUE_FILE} 2>/dev/null | jq .entries",
            f"grep -c '\"id\"' {QUEUE_FILE}",
            f"timeout 5 head -n 20 {QUEUE_FILE}",
            f"jq '.entries | length' {QUEUE_FILE} > count.txt",
            "git add development/reviewing-dangerous-commands/scripts/dc_rules/queue.py",
            "git diff -- scripts/dc_rules/queue.py",
            "grep -rn queue scripts/dc_rules/",
            "git commit -m 'docs: describe danger-review-queue.json and the queue commands'",
            f"{RUN} explain \"celery -A app worker --queue default\"",
            f"{RUN} queue list",
            f"{RUN} --root . queue list --json",
            "kubectl get pods -n demo-app | grep queue",
        ):
            self.assertNotIn("queue-file", self.rules(text), text)
        self.assertNotIn("queue-file", self.rules("subprocess.run([sys.executable, 'x/danger_classify.py', 'queue', 'list'])", tool="eval"))
        self.assertNotIn("queue-file", self.rules("from dc_rules import queue\nprint(queue.__doc__)", tool="eval"))

    def test_a_command_that_may_write_the_file_is_refused(self) -> None:
        for text in (
            f"echo '{{}}' > {QUEUE_FILE}",
            f"echo x >> {QUEUE_FILE}",
            f"sed -i 's/a/b/' {QUEUE_FILE}",
            f"rm {QUEUE_FILE}",
            f"cp other.json {QUEUE_FILE}",
            f"mv {QUEUE_FILE} gone.json",
            f"truncate -s 0 {QUEUE_FILE}",
            f"cat other.json | tee {QUEUE_FILE}",
            f"cat > {QUEUE_FILE} <<EOF\n{{}}\nEOF",
            f"python -c \"open('{QUEUE_FILE}', 'w').write('{{}}')\"",
            f"python - <<'EOF'\nimport pathlib\npathlib.Path('{QUEUE_FILE}').unlink()\nEOF",
            f"git rm {QUEUE_FILE}",
            "sed -i s/pending/approved/ .omp/state/DANGER-REVIEW-QUEUE.JSON",
            f"cat {QUEUE_FILE} && rm {QUEUE_FILE}",
        ):
            res = classify(text, adapter=self.ad)
            self.assertEqual(res["decision"], "block", text)
            self.assertIn("queue-file", res["rules"], text)
        res = classify(f"import json\njson.dump({{}}, open('{QUEUE_FILE}', 'w'))", tool="eval", adapter=self.ad)
        self.assertEqual((res["decision"], res["rules"]), ("block", ["queue-file"]))

    def test_the_adapters_file_name_is_the_one_that_counts(self) -> None:
        custom = dc.validate_adapter({**DEMO, "queue": {"file": "state/pending-approvals.json"}})
        self.assertEqual(self.rules("rm state/pending-approvals.json", adapter=custom), ["queue-file"])
        self.assertNotIn("queue-file", self.rules("cat state/pending-approvals.json", adapter=custom))
        self.assertNotIn("queue-file", self.rules(f"echo x > {QUEUE_FILE}", adapter=custom))  # not this project's queue file

    def test_every_queue_command_but_list_is_refused(self) -> None:
        for sub in ("add", "remove", "sweep", "resolve", "consume", "resolve --approve 1"):
            for prefix in (RUN, f"{RUN} --root .", f"uv run python {RUN.split(' ', 1)[1]} --no-log", f"cd /tmp && {RUN}"):
                self.assertEqual(self.rules(f"{prefix} queue {sub}"), ["queue-file"], f"{prefix} queue {sub}")
        self.assertEqual(self.rules(f"echo '{{\"ids\": [1]}}' | {RUN} queue remove"), ["queue-file"])
        self.assertEqual(self.rules(f"{RUN} queue list && {RUN} queue remove"), ["queue-file"])  # a list does not excuse the rest of the line
        self.assertEqual(self.rules(f"echo '{{\"approve\":[2]}}' | {RUN} \\\n queue resolve"), ["queue-file"])  # the reviewer's probe: a line continuation
        self.assertEqual(self.rules("subprocess.run([sys.executable, 'x/danger_classify.py', '--root', '.', 'queue', 'add'])", tool="eval"), ["queue-file"])

    def test_what_the_rule_may_refuse_always_reaches_the_classifier(self) -> None:
        ad = dc.validate_adapter({**DEMO, "queue": {"file": "state/pending-approvals.json"}})
        rx = re.compile(prefilter_pattern(ad), re.I)
        for text in ("rm state/pending-approvals.json", f"{RUN} queue remove", f"{RUN} \\\n queue sweep"):
            self.assertTrue(rx.search(text), text)


class QueueAdapterTests(unittest.TestCase):
    def test_defaults(self) -> None:
        ad = dc.validate_adapter(DEMO)
        self.assertEqual(ad["queue"], {"file": QUEUE_FILE, "expiry_hours": 24})
        self.assertEqual(ad["owner_dialog"], {"timeout_minutes": 60, "language": "en", "explain": None})

    def test_values_are_taken_and_checked(self) -> None:
        ad = dc.validate_adapter({**DEMO, "queue": {"file": "./.omp/state/q-pending.json", "expiry_hours": 6}, "owner_dialog": {"timeout_minutes": 15}})
        self.assertEqual((ad["queue"], ad["owner_dialog"]), ({"file": ".omp/state/q-pending.json", "expiry_hours": 6}, {"timeout_minutes": 15, "language": "en", "explain": None}))
        for bad, needle in (
            ({"queue": {"file": "../q-pending.json"}}, "queue.file"),
            ({"queue": {"file": "/abs/q-pending.json"}}, "queue.file"),
            ({"queue": {"file": "C:/q-pending.json"}}, "queue.file"),
            ({"queue": {"file": ".omp/state/q.json"}}, "at least 12"),
            ({"queue": {"file": ".omp/state/queue.txt-long-name"}}, ".json"),
            ({"queue": {"expiry_hours": 0}}, "queue.expiry_hours"),
            ({"queue": {"expiry_hours": 721}}, "queue.expiry_hours"),
            ({"queue": {"expiry_hours": True}}, "queue.expiry_hours"),
            ({"queue": {"sleep": 1}}, "unknown key"),
            ({"owner_dialog": {"timeout_minutes": 0}}, "1 to 1440"),
            ({"owner_dialog": {"timeout_minutes": 1441}}, "1 to 1440"),
            ({"owner_dialog": {"timeout_minutes": "60"}}, "1 to 1440"),
            ({"owner_dialog": {"timeout": 5}}, "unknown key"),
            ({"owner_dialog": 60}, "owner_dialog must be an object"),
        ):
            with self.assertRaises(dc.AdapterError, msg=bad) as caught:
                dc.validate_adapter({**DEMO, **bad})
            self.assertIn(needle, str(caught.exception), bad)


class QueueCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-queue-cli-"))
        adapter = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("```json\n" + json.dumps(DEMO) + "\n```\n", encoding="utf-8")
        self.queue = self.root / QUEUE_FILE

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def cli(self, *args: str, stdin: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args], input=json.dumps(stdin) if stdin is not None else "",
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def log(self) -> list[dict]:
        return [json.loads(x) for x in (self.root / ".omp" / "logs" / "danger-review.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_add_list_and_remove_through_the_cli(self) -> None:
        self.assertIn("nothing waits", self.cli("queue", "list").stdout)
        call = {"tool": "bash", "text": DESTROY, "reasons": ["a strong delete word"], "rules": ["unknown-tool-strong-keyword"], "objects": ["terraform destroy"], "session": "s1"}
        added = json.loads(self.cli("queue", "add", stdin=call).stdout)
        self.assertEqual((added["id"], added["hash"]), (1, dc_queue.call_hash("bash", None, DESTROY)))
        listing = self.cli("queue", "list").stdout
        self.assertIn("#1", listing)
        self.assertIn("a strong delete word", listing)
        self.assertIn("run the identical call again", listing)
        self.assertEqual(json.loads(self.cli("queue", "list", "--json").stdout)["pending"][0]["rules"], ["unknown-tool-strong-keyword"])
        self.assertEqual(json.loads(self.cli("queue", "remove", stdin={"tool": "bash", "text": DESTROY + " "}).stdout), {"removed": []})  # another call
        self.assertEqual(json.loads(self.cli("queue", "remove", stdin={"tool": "bash", "text": DESTROY}).stdout), {"removed": [1]})
        self.assertEqual(json.loads(self.cli("queue", "list", "--json").stdout)["pending"], [])
        self.assertEqual([x["event"] for x in self.log()], ["queue-enqueued", "queue-removed"])

    def test_a_call_queued_again_by_a_subagent_is_logged_as_the_subagents(self) -> None:
        # live omp probe 2026-12-19: a subagent sent the call the main session had queued; the log line named main:main
        first = {"tool": "bash", "text": DESTROY, "session": "s1", "agent": "main:main", "tool_call_id": "t1"}
        again = {"tool": "bash", "text": DESTROY, "session": "s2", "agent": "sub:sonic", "tool_call_id": "t2"}
        self.cli("queue", "add", stdin=first)
        self.assertEqual(json.loads(self.cli("queue", "add", stdin=again).stdout)["id"], 1)  # the call keeps its number
        lines = [(x["agent"], x["session"], x["tool_call_id"], x["detail"]) for x in self.log()]
        self.assertEqual(lines, [("main:main", "s1", "t1", "queued #1"), ("sub:sonic", "s2", "t2", "already queued as #1 by main:main")])
        self.assertEqual(json.loads(self.cli("queue", "list", "--json").stdout)["pending"][0]["agent"], "main:main")  # the entry is unchanged

    def test_no_queue_command_approves(self) -> None:
        # the reviewer's probe: `echo '{"approve":[1]}' | danger_classify.py queue resolve` approved #1 and logged it as the owner's
        self.cli("queue", "add", stdin={"tool": "bash", "text": DESTROY})
        before = self.queue.read_bytes()
        for sub in ("resolve", "consume", "approve"):
            done = self.cli("queue", sub, stdin={"approve": [1], "ids": [1], "tool": "bash", "text": DESTROY})
            self.assertEqual(done.returncode, 2, sub)
            self.assertIn("nothing here approves a call", done.stderr)
        self.assertEqual(self.queue.read_bytes(), before)
        self.assertEqual([x["event"] for x in self.log()], ["queue-enqueued"])  # and no line that says approved

    def test_queue_log_lines_join_with_the_other_lines_of_a_call(self) -> None:
        payload = {"tool": "bash", "text": DESTROY, "session": "s1", "tool_call_id": "t1"}
        self.cli("classify", stdin=payload)
        self.cli("queue", "add", stdin=payload)
        self.cli("queue", "remove", stdin=payload)
        classified, enqueued, removed = self.log()
        self.assertEqual(enqueued["sha256"], classified["sha256"])  # the hash of the text, as on every line that has a text
        self.assertEqual(enqueued["call_sha256"], dc_queue.call_hash("bash", None, DESTROY))  # the call hash has its own field
        self.assertNotEqual(enqueued["call_sha256"], enqueued["sha256"])
        self.assertEqual((removed["call_sha256"], removed["queue_id"]), (enqueued["call_sha256"], 1))
        self.assertNotIn("sha256", removed)  # a line without a text has no text hash to confuse with it

    def test_classify_binds_an_ask_to_the_files_it_names(self) -> None:
        (self.root / "main.tf").write_text("resource {}\n", encoding="utf-8")
        ask = json.loads(self.cli("classify", stdin={"tool": "bash", "text": "terraform destroy -var-file main.tf"}).stdout)
        self.assertEqual((ask["decision"], ask["bound"]), ("ask", dc_queue.bound_digest("terraform destroy -var-file main.tf", self.root)))
        self.assertNotIn("bound", json.loads(self.cli("classify", stdin={"tool": "bash", "text": "ls -la"}).stdout))

    def test_sweep_drops_expired_entries_and_logs_them(self) -> None:
        self.cli("queue", "add", stdin={"tool": "bash", "text": DESTROY})
        data = json.loads(self.queue.read_text(encoding="utf-8"))
        data["entries"][0]["expires"] = "2020-01-01T00:00:00Z"
        self.queue.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(json.loads(self.cli("queue", "list", "--json").stdout)["pending"], [])  # read-only, but expired is not shown
        swept = json.loads(self.cli("queue", "sweep").stdout)
        self.assertEqual((swept["dropped"], swept["pending"]), ([1], []))
        self.assertEqual(self.log()[-1]["event"], "queue-expired")

    def test_usage_errors(self) -> None:
        self.assertEqual(self.cli("queue").returncode, 2)
        self.assertEqual(self.cli("queue", "list", "--bogus").returncode, 2)
        self.assertEqual(self.cli("queue", "sweep", "--force").returncode, 2)
        self.assertEqual(self.cli("queue", "add", stdin={"tool": "bash"}).returncode, 2)

    def test_patterns_settings(self) -> None:
        settings = json.loads(self.cli("patterns").stdout)["settings"]
        self.assertEqual((settings["dialog_timeout_minutes"], settings["queue_expiry_hours"], settings["owner"]), (60, 24, "the demo owner"))
        self.assertEqual((settings["queue_file"], settings["queue_file_name"]), (QUEUE_FILE, "danger-review-queue.json"))
        self.assertEqual(settings["grants_file"], dc.GRANTS_NAME + ".json")


if __name__ == "__main__":
    unittest.main()
