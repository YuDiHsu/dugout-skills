#!/usr/bin/env python3
"""Tests for the approval queue: enqueue, one-time grants bound to the exact call, expiry, the guards that keep an
agent from approving, the adapter keys and the CLI.

Run:  python test_dc_queue.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dc_testlib import DEMO, SCRIPT, classify, dc
from dc_rules import queue as dc_queue

DESTROY = "terraform destroy -auto-approve"  # a strong delete word in a tool the classifier does not model: ask
RUN = "python .agents/skills/reviewing-dangerous-commands/scripts/danger_classify.py"


class QueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-queue-"))
        self.ad = dc.validate_adapter(DEMO)
        self.path = dc.queue_path(self.root, self.ad)
        self.now = datetime(2026, 12, 19, 8, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def add(self, text: str = DESTROY, now: datetime | None = None, hours: int = 24, tool: str = "bash", language: str | None = None) -> dict:
        return dc_queue.enqueue(self.path, hours, {"session": "s1", "agent": "main:test"}, tool, language, text, ["why"], ["obj"], now or self.now)

    def test_an_entry_has_the_fields_the_owner_and_a_report_need(self) -> None:
        e = self.add("terraform destroy -auto-approve --token hunter2")
        self.assertEqual((e["id"], e["status"], e["tool"], e["session"], e["reasons"], e["objects"]), (1, "pending", "bash", "s1", ["why"], ["obj"]))
        self.assertEqual((e["queued_at"], e["expires"]), ("2026-12-19T08:00:00Z", "2026-12-20T08:00:00Z"))  # 24 hours by default
        self.assertEqual(e["hash"], dc_queue.call_hash("bash", None, "terraform destroy -auto-approve --token hunter2"))
        self.assertNotIn("hunter2", e["text"])  # the queue holds the redacted text, the hash is of the exact one
        self.assertEqual(self.add("terraform destroy -auto-approve --token hunter2")["id"], 1)  # the same call keeps its number
        self.assertEqual(self.add("redis-cli flushall")["id"], 2)

    def test_nothing_is_approved_until_the_owner_resolves_it(self) -> None:
        self.add()
        self.assertEqual(dc_queue.consume(self.path, self.root, self.ad, "bash", None, DESTROY, self.now)[0], None)
        self.assertEqual([e["id"] for e in dc_queue.pending(self.path, self.now)], [1])

    def test_an_approval_is_one_time_and_bound_to_the_exact_call(self) -> None:
        self.add()
        self.assertEqual(dc_queue.resolve(self.path, [1], [], self.now)["approved"], [1])
        for text, tool, language in ((DESTROY + " ", "bash", None), ("terraform destroy  -auto-approve", "bash", None), (DESTROY, "eval", None), (DESTROY, "bash", "py")):
            entry, why = dc_queue.consume(self.path, self.root, self.ad, tool, language, text, self.now)
            self.assertIsNone(entry, (text, tool, language))
            self.assertIn("no approved queued entry", why)
        entry, why = dc_queue.consume(self.path, self.root, self.ad, "bash", None, DESTROY, self.now)
        self.assertEqual((entry["id"], why), (1, ""))
        self.assertIsNone(dc_queue.consume(self.path, self.root, self.ad, "bash", None, DESTROY, self.now)[0])  # used once

    def test_the_verdict_is_checked_again_and_only_ask_consumes(self) -> None:
        self.add()
        dc_queue.resolve(self.path, [1], [], self.now)
        blocked = dc.validate_adapter({**DEMO, "rules": [*DEMO["rules"], {"id": "no-destroy", "pattern": r"terraform destroy", "decision": "block", "why": "never"}]})
        entry, why = dc_queue.consume(self.path, self.root, blocked, "bash", None, DESTROY, self.now)
        self.assertIsNone(entry)
        self.assertIn("now answers block, not ask", why)
        allowed = dc.validate_adapter({**DEMO, "unknown_tools": {"allow": ["terraform"], "deny": []}})
        self.assertEqual(classify(DESTROY, adapter=allowed, root=self.root)["decision"], "allow")
        self.assertIn("now answers allow", dc_queue.consume(self.path, self.root, allowed, "bash", None, DESTROY, self.now)[1])
        self.assertEqual([e["id"] for e in dc_queue.load_queue(self.path)["entries"]], [1])  # the approval stays; it is not spent by a verdict it does not apply to
        self.assertEqual(dc_queue.consume(self.path, self.root, self.ad, "bash", None, DESTROY, self.now)[0]["id"], 1)

    def test_an_expired_entry_is_dropped_and_never_consumed(self) -> None:
        self.add(hours=2)
        self.add("redis-cli flushall", hours=48)
        dc_queue.resolve(self.path, [1, 2], [], self.now)
        later = self.now + timedelta(hours=3)
        self.assertIsNone(dc_queue.consume(self.path, self.root, self.ad, "bash", None, DESTROY, later)[0])
        self.assertEqual([e["id"] for e in dc_queue.sweep(self.path, later)], [1])
        self.assertEqual([e["id"] for e in dc_queue.load_queue(self.path)["entries"]], [2])
        self.assertEqual(dc_queue.resolve(self.path, [1], [], later)["missing"], [1])  # an expired entry cannot be approved either

    def test_resolve_rejects_and_ignores_what_is_not_waiting(self) -> None:
        self.add()
        self.add("redis-cli flushall")
        done = dc_queue.resolve(self.path, [1], [2, 9], self.now)
        self.assertEqual(done, {"approved": [1], "rejected": [2], "missing": [9]})
        self.assertEqual([(e["id"], e["status"]) for e in dc_queue.load_queue(self.path)["entries"]], [(1, "approved")])
        self.assertEqual(dc_queue.resolve(self.path, [1], [], self.now)["missing"], [1])  # already approved: nothing to do twice

    def test_ids_are_never_reused(self) -> None:
        self.add()
        dc_queue.resolve(self.path, [], [1], self.now)
        self.assertEqual(self.add("redis-cli flushall")["id"], 2)

    def test_a_damaged_queue_file_is_empty_and_approves_nothing(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(dc_queue.pending(self.path, self.now), [])
        self.assertIsNone(dc_queue.consume(self.path, self.root, self.ad, "bash", None, DESTROY, self.now)[0])
        self.path.write_text(json.dumps({"next_id": 1, "entries": [{"id": 1, "status": "approved", "hash": dc_queue.call_hash("bash", None, DESTROY)}]}), encoding="utf-8")
        self.assertIsNone(dc_queue.consume(self.path, self.root, self.ad, "bash", None, DESTROY, self.now)[0])  # no expiry: never lives


class NoSelfApprovalTests(unittest.TestCase):
    """An agent cannot approve: every call that could write the queue's approval state is refused."""

    def setUp(self) -> None:
        self.ad = dc.validate_adapter(DEMO)

    def rules(self, text: str, tool: str = "bash", adapter: dict | None = None) -> list[str]:
        return classify(text, tool=tool, adapter=adapter or self.ad)["rules"]

    def test_a_text_that_names_the_queue_file_is_refused(self) -> None:
        for text in (
            "cat .omp/state/danger-review-queue.json",
            "python -c \"import json; d = json.load(open('.omp/state/danger-review-queue.json')); print(d)\"",
            "sed -i s/pending/approved/ .omp/state/DANGER-REVIEW-QUEUE.JSON",
            "echo {} > danger-review-queue.json",
        ):
            res = classify(text, adapter=self.ad)
            self.assertEqual((res["decision"], res["rules"]), ("block", ["queue-file"]), text)
        res = classify("x = open('.omp/state/danger-review-queue.json').read()", tool="eval", adapter=self.ad)
        self.assertEqual((res["decision"], res["rules"]), ("block", ["queue-file"]))

    def test_the_adapters_file_name_is_what_is_refused(self) -> None:
        custom = dc.validate_adapter({**DEMO, "queue": {"file": "state/pending-approvals.json"}})
        self.assertEqual(self.rules("cat state/pending-approvals.json", adapter=custom), ["queue-file"])
        self.assertEqual(self.rules("cat state/pending-approvals.json"), [])  # the default name is the one for the default adapter

    def test_every_queue_command_but_list_is_refused(self) -> None:
        for sub in ("add", "sweep", "resolve", "consume", "resolve --approve 1", "approve"):
            for prefix in (RUN, f"{RUN} --root .", f"uv run python {RUN.split(' ', 1)[1]} --no-log", f"cd /tmp && {RUN}"):
                self.assertEqual(self.rules(f"{prefix} queue {sub}"), ["queue-file"], f"{prefix} queue {sub}")
        self.assertEqual(self.rules(f"echo '{{\"approve\": [1]}}' | {RUN} queue resolve"), ["queue-file"])
        self.assertEqual(self.rules(f"{RUN} queue list && {RUN} queue resolve"), ["queue-file"])  # a list does not excuse the rest of the line

    def test_queue_list_only_reads_and_stays_allowed(self) -> None:
        for text in (f"{RUN} queue list", f"{RUN} queue list --json", f"{RUN} --root . queue list"):
            self.assertEqual(classify(text, adapter=self.ad)["decision"], "allow", text)

    def test_the_module_cannot_be_used_from_code(self) -> None:
        code = "import sys; sys.path.insert(0, '.agents/skills/reviewing-dangerous-commands/scripts')\nfrom dc_rules import queue\nqueue.resolve(p, [1], [])"
        self.assertEqual(self.rules(code, tool="eval"), ["queue-file"])
        self.assertEqual(self.rules("python -c \"from dc_rules.queue import resolve\""), ["queue-file"])
        self.assertEqual(self.rules("kubectl get pods -n demo-app | grep queue"), [])  # the word alone is nothing


class QueueAdapterTests(unittest.TestCase):
    def test_defaults(self) -> None:
        ad = dc.validate_adapter(DEMO)
        self.assertEqual(ad["queue"], {"file": ".omp/state/danger-review-queue.json", "expiry_hours": 24})
        self.assertEqual(ad["owner_dialog"], {"timeout_minutes": 60})

    def test_values_are_taken_and_checked(self) -> None:
        ad = dc.validate_adapter({**DEMO, "queue": {"file": "./.omp/state/q-pending.json", "expiry_hours": 6}, "owner_dialog": {"timeout_minutes": 15}})
        self.assertEqual((ad["queue"], ad["owner_dialog"]), ({"file": ".omp/state/q-pending.json", "expiry_hours": 6}, {"timeout_minutes": 15}))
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

    def test_patterns_carry_what_the_extension_needs(self) -> None:
        ad = dc.validate_adapter({**DEMO, "queue": {"file": "state/pending-approvals.json"}, "owner_dialog": {"timeout_minutes": 5}})
        from dc_rules.judge import prefilter_pattern
        import re
        rx = re.compile(prefilter_pattern(ad), re.I)
        for text in ("cat state/pending-approvals.json", f"{RUN} queue resolve", "import dc_rules"):
            self.assertTrue(rx.search(text), text)  # every call the queue guard refuses reaches the classifier


class QueueCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dr-queue-cli-"))
        adapter = self.root / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        adapter.parent.mkdir(parents=True)
        adapter.write_text("```json\n" + json.dumps(DEMO) + "\n```\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def cli(self, *args: str, stdin: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args], input=json.dumps(stdin) if stdin is not None else "",
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_add_resolve_consume_and_list_through_the_cli(self) -> None:
        self.assertIn("nothing waits", self.cli("queue", "list").stdout)
        added = json.loads(self.cli("queue", "add", stdin={"tool": "bash", "text": DESTROY, "reasons": ["a strong delete word"], "objects": ["terraform destroy"], "session": "s1"}).stdout)
        self.assertEqual(added["id"], 1)
        listing = self.cli("queue", "list").stdout
        self.assertIn("#1", listing)
        self.assertIn("a strong delete word", listing)
        self.assertEqual(json.loads(self.cli("queue", "list", "--json").stdout)["pending"][0]["id"], 1)
        none = json.loads(self.cli("queue", "consume", stdin={"tool": "bash", "text": DESTROY}).stdout)
        self.assertIsNone(none["consumed"])
        self.assertEqual(json.loads(self.cli("queue", "resolve", stdin={"approve": [1]}).stdout)["approved"], [1])
        self.assertEqual(json.loads(self.cli("queue", "list", "--json").stdout)["pending"], [])  # approved: no longer waiting
        self.assertEqual(json.loads(self.cli("queue", "consume", stdin={"tool": "bash", "text": DESTROY}).stdout)["consumed"], 1)
        self.assertIsNone(json.loads(self.cli("queue", "consume", stdin={"tool": "bash", "text": DESTROY}).stdout)["consumed"])
        events = [json.loads(x)["event"] for x in (self.root / ".omp" / "logs" / "danger-review.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(events, ["queue-enqueued", "queue-approved", "queue-consumed"])

    def test_sweep_drops_expired_entries_and_logs_them(self) -> None:
        self.cli("queue", "add", stdin={"tool": "bash", "text": DESTROY})
        path = self.root / ".omp" / "state" / "danger-review-queue.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["entries"][0]["expires"] = "2020-01-01T00:00:00Z"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(json.loads(self.cli("queue", "list", "--json").stdout)["pending"], [])  # read-only, but expired is not shown
        swept = json.loads(self.cli("queue", "sweep").stdout)
        self.assertEqual((swept["dropped"], swept["pending"]), ([1], []))
        self.assertIn("queue-expired", (self.root / ".omp" / "logs" / "danger-review.jsonl").read_text(encoding="utf-8"))

    def test_usage_errors(self) -> None:
        self.assertEqual(self.cli("queue").returncode, 2)
        self.assertEqual(self.cli("queue", "list", "--bogus").returncode, 2)
        self.assertEqual(self.cli("queue", "add", stdin={"tool": "bash"}).returncode, 2)
        self.assertEqual(self.cli("queue", "consume", stdin={"tool": "x", "text": "y"}).returncode, 2)

    def test_patterns_settings(self) -> None:
        settings = json.loads(self.cli("patterns").stdout)["settings"]
        self.assertEqual(settings["dialog_timeout_minutes"], 60)
        self.assertEqual(settings["queue_file"], ".omp/state/danger-review-queue.json")
        self.assertIn("danger-review-queue.json", settings["protected_files"])
        self.assertIn("danger-review-grants.json", settings["protected_files"])


if __name__ == "__main__":
    unittest.main()
