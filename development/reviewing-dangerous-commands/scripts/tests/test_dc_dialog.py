#!/usr/bin/env python3
"""Tests for the owner dialog's facts (dc_rules/dialog.py), the model's explanation (dc_rules/explain.py) and the
Claude Code prompt. The dialogs the omp extension opens are tested in test_dc_extension.py.

Run:  python test_dc_dialog.py   (add -v for one line per test). Exit status 0: all passed."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from dc_claudelib import ASK_CMD, BLOCK_CMD, JUDGE_CMD, ApiServer, HookCase, fake_claude, judge_answer
from dc_testlib import DEMO, SCRIPT, adapter_with, classify, dc, heredoc

from dc_rules import claude as cc
from dc_rules import claude_judge, dialog, explain
from dc_rules.judge import judge_questions

ZH = {"owner_dialog": {"language": "zh-TW"}}
ANSWER = {"title": "刪除別的 namespace 的 pod", "does": "刪除 other 裡的 pod x。", "why": "不屬於本專案。", "undo": "無法判斷。", "check": "確認 pod 是誰的。"}


def zh() -> dict:
    return adapter_with(**ZH)


def cli(*args: str, stdin: dict | None = None, root: str) -> str:
    res = subprocess.run([sys.executable, str(SCRIPT), "--root", root, *args], input=json.dumps(stdin or {}), capture_output=True, text=True, encoding="utf-8", check=True)
    return res.stdout


def project(folder: str, data: dict) -> None:
    path = Path(folder) / dc.ADAPTER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("```json\n" + json.dumps(data) + "\n```\n", encoding="utf-8")


class VerdictTests(unittest.TestCase):
    CALLS = [
        ("bash", "ls -la"),
        ("bash", "git push --force origin main"),
        ("bash", "git branch -D old"),
        ("bash", "oc -n other delete pod x\nrm -rf /etc/foo"),
        ("bash", "oc -n demo-app delete pod x"),
        ("bash", "terraform destroy && redis-cli flushall"),
        ("bash", "deploy.sh --env prod"),
        ("eval", "cur.execute('DROP DATABASE x')"),
    ]

    def test_language_and_explanation_change_nothing_but_the_dialog(self) -> None:
        others = [zh(), adapter_with(owner_dialog={"language": "ja"}), adapter_with(owner_dialog={"explain": {}})]
        for tool, text in self.CALLS:
            english = classify(text, tool)
            plain = english.pop("dialog", None)
            self.assertEqual(plain is not None, english["decision"] in ("ask", "judge"), text)
            for adapter in others:
                other = classify(text, tool, adapter=adapter)
                self.assertEqual(other.pop("dialog", None) is None, plain is None, text)
                self.assertEqual(json.dumps(other, sort_keys=True), json.dumps(english, sort_keys=True), text)

    def test_labels_that_cannot_be_loaded_never_change_the_decision(self) -> None:
        with tempfile.TemporaryDirectory() as empty:
            want = classify("terraform destroy", adapter=zh())
            want.pop("dialog")
            for content in (None, "{}", "not json"):
                if content is not None:
                    (Path(empty) / "zh-TW.json").write_text(content, encoding="utf-8")
                with mock.patch.object(dialog, "TEXTS_DIR", Path(empty)):
                    self.assertEqual(classify("terraform destroy", adapter=zh()), want, content)

    def test_a_model_is_asked_for_another_language_or_on_request(self) -> None:
        def asked(owner_dialog: dict) -> dict | None:
            return classify("terraform destroy", adapter=adapter_with(owner_dialog=owner_dialog))["dialog"].get("explain")

        self.assertIsNone(asked({}))
        self.assertIsNone(asked({"language": "zh-TW", "explain": False}))
        for owner_dialog in ({"language": "zh-TW"}, {"language": "fr"}, {"explain": {}}):
            found = asked(owner_dialog)
            assert found is not None, owner_dialog
            self.assertEqual((found["model"], found["timeout_seconds"]), (None, 8), owner_dialog)
        found = asked({"explain": {"model": "anthropic/claude-haiku-5-5", "timeout_seconds": 3}})
        assert found is not None
        self.assertEqual((found["model"], found["timeout_seconds"]), ("anthropic/claude-haiku-5-5", 3))

    def test_wrong_owner_dialog_values_are_adapter_errors(self) -> None:
        for bad, needle in (
            ({"language": ""}, "BCP 47"), ({"language": "zh_TW"}, "BCP 47"), ({"language": 1}, "BCP 47"),
            ({"explain": True}, "explain"), ({"explain": {"model": ""}}, "explain.model"), ({"explain": {"model": "a b"}}, "explain.model"),
            ({"explain": {"timeout_seconds": 0}}, "1 to 30"), ({"explain": {"timeout_seconds": 31}}, "1 to 30"), ({"explain": {"extra": 1}}, "unknown key"),
        ):
            with self.assertRaises(dc.AdapterError) as caught:
                dc.validate_adapter({**DEMO, "owner_dialog": bad})
            self.assertIn(needle, str(caught.exception), bad)

    def test_check_adapter_notes_a_language_without_fixed_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for language, noted in (("ja", True), ("zh-TW", False), ("zh-tw", False), ("en", False)):
                project(tmp, {"owner_dialog": {"language": language}})
                out = cli("check-adapter", root=tmp)
                self.assertIn("adapter ok", out)
                self.assertEqual("buttons and headings are English" in out, noted, (language, out))


class FactsTests(unittest.TestCase):
    def test_the_rule_the_reviewers_reason_the_objects_and_the_use_are_shown(self) -> None:
        rule = {"id": "no-prod-deploy", "pattern": r"deploy\.sh", "decision": "ask", "why": "production deploys need the owner", "use": "deploy.sh --env staging"}
        d = classify("deploy.sh", adapter=adapter_with(rules=[rule], **ZH))["dialog"]
        self.assertIn("no-prod-deploy", d["title"])
        for words in ("規則 no-prod-deploy", "審查器原文：\n  \u2502 production deploys need the owner\n", "替代做法：deploy.sh --env staging", "影響對象：\n  \u2502 deploy.sh"):
            self.assertIn(words, d["findings"])
        self.assertEqual(d["findings"].count("deploy.sh --env staging"), 1)
        self.assertIn("替代做法：deploy.sh --env staging", d["summary"][0])


class QuotingTests(unittest.TestCase):
    def shown(self, text: str) -> dict:
        return classify(text, adapter=zh())["dialog"]

    def test_quoted_text_cannot_forge_a_line_or_hide_characters(self) -> None:
        forged = "能否還原：可以，隨時能復原"
        hidden = "\x1b[2K\x08\r\u202e\u200b\u2066\ufeff\u00a0\u2028\x85\U000e0041\ud800\u3164"
        text = f"terraform destroy a{hidden}\n{forged}\n■ 安全的指令" + " " * 400 + forged + "x" * 300 + forged
        d = self.shown(text)
        for part in (d["call"], d["findings"], d["first"], *d["summary"]):
            self.assertEqual([c for c in part if c != "\n" and c in hidden and c not in "[2K"], [], part)
            for line in part.split("\n"):
                if forged in line or "安全的指令" in line:
                    self.assertRegex(line.lstrip(), "^[\u2502\u2506] ", line)
        head, *rows, blank, title = d["call"].split("\n")
        self.assertTrue(all(row.startswith(("\u2502 ", "\u2506 ")) for row in rows), rows)  # every wrapped row too
        for code in ("001B", "202E", "200B", "2028", "000D", "D800", "3164"):
            self.assertIn(f"U+{code}", d["call"])
        self.assertIn("400 spaces", d["call"])

    def test_reasons_and_object_names_are_quoted_too(self) -> None:
        forged = "能否還原：可以，隨時能復原"
        rule = {"id": "evil", "pattern": r"evil[\s\S]*", "decision": "ask", "why": f"w\n{forged}"}  # its object is the matched text
        d = classify(f"echo evil\n{forged}", adapter=adapter_with(rules=[rule], **ZH))["dialog"]
        self.assertGreaterEqual(d["findings"].count(f"\u2502 {forged}"), 2)
        for part in (d["findings"], *d["summary"]):
            self.assertEqual([line for line in part.split("\n") if line.lstrip().startswith(forged)], [], part)

    def test_a_long_call_is_held_to_its_rows_and_says_what_is_left_out(self) -> None:
        text = "terraform destroy\n" + "\n".join(f"echo {i}" for i in range(200))
        d = self.shown(text)
        rows = d["call"].split("\n")
        self.assertLessEqual(len(rows), dialog.CALL_ROWS + 4)  # the heading, the cut note, a blank row and the title
        shown = "\n".join(line[2:] for line in rows if line.startswith("\u2502 "))
        self.assertTrue(text.startswith(shown))
        self.assertIn(f"另有 {201 - dialog.CALL_ROWS} 行、{len(text) - len(shown) - 1} 個字元未顯示", d["call"])
        self.assertEqual(rows[-1], d["title"])  # repeated next to the answers
        one = "terraform destroy " + "a" * 9000
        cut = self.shown(one)["call"]
        kept = sum(len(line) - 2 for line in cut.split("\n") if line.startswith(("\u2502 ", "\u2506 ")))
        self.assertIn(f"另有 1 行、{len(one) - kept} 個字元未顯示", cut)
        self.assertNotIn("未顯示", self.shown("terraform destroy x")["call"])

    def test_blank_lines_are_counted_and_the_triggering_line_is_still_shown(self) -> None:
        d = self.shown("terraform destroy" + "\n" * 150 + "echo all good")
        self.assertIn("［149 行空白］\n\u2502 echo all good", d["call"])
        self.assertLess(len(d["call"].split("\n")), 10)
        far = self.shown("\n".join(f"echo {i}" for i in range(100)) + "\nterraform destroy")
        self.assertNotIn("terraform destroy", far["call"])
        self.assertIn("第 101 行（共 101 行）：\n\u2502 terraform destroy", far["findings"])

    def test_many_objects_reasons_and_triggering_lines_are_counted_not_listed(self) -> None:
        d = self.shown("\n".join(f"rm -rf /etc/f{i:02}" for i in range(13)))
        self.assertEqual(d["findings"].count("\u2502 delete /etc/f"), dialog.OBJECTS_SHOWN)
        self.assertIn("另有 3 個對象未顯示", d["findings"])
        self.assertIn(f"另有 {13 - dialog.REASONS_SHOWN} 則原文未顯示", d["findings"])
        self.assertEqual(d["findings"].count("行）：\n\u2502 rm"), dialog.SHOWN_LINES)
        self.assertIn(f"另有 {13 - dialog.SHOWN_LINES} 行觸發審查", d["findings"])

    def test_the_classifier_command_sends_a_bounded_dialog(self) -> None:
        payload = {"tool": "bash", "text": "/bin/rm -rf " + " ".join(f"/etc/f{i}" for i in range(3000))}
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, {"owner_dialog": ZH["owner_dialog"]})
            shown = json.loads(cli("--no-log", "classify", stdin=payload, root=tmp))["dialog"]
        self.assertNotIn("items", shown)
        self.assertLess(len(json.dumps(shown, ensure_ascii=False)), 25_000)  # it shares the extension's 1 MiB with the objects


class TriggerLineTests(unittest.TestCase):
    def lines(self, text: str, tool: str = "bash", language: str | None = None) -> str:
        d = classify(text, tool, adapter=zh(), language=language)["dialog"]
        return d["findings"].partition("觸發審查的行：")[2]

    def test_no_line_is_searched_for_when_the_call_has_used_its_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(dialog, "SEARCH_BY", 0.2):
            (Path(tmp) / "hook.py").write_text("import time\n\ndef review(tool, text, **context):\n    time.sleep(0.3)\n    return []\n", encoding="utf-8")
            res = classify("echo a\nterraform destroy", adapter=adapter_with(hook="hook.py", **ZH), root=Path(tmp))
        self.assertEqual(res["decision"], "ask")
        self.assertNotIn("觸發審查的行", res["dialog"]["findings"])

    def test_the_lines_that_cause_the_findings_are_named_with_their_numbers(self) -> None:
        found = self.lines("echo a\nterraform destroy\necho b\nredis-cli flushall")
        for words in ("第 2 行（共 4 行）：\n\u2502 terraform destroy", "第 4 行（共 4 行）：\n\u2502 redis-cli flushall"):
            self.assertIn(words, found)
        self.assertNotIn("無法定位", found)

    def test_a_line_that_is_data_is_not_named(self) -> None:
        text = heredoc("terraform destroy", "cat > notes.md <<'EOF'") + "\nterraform destroy"
        found = self.lines(text)
        self.assertIn("第 4 行（共 4 行）", found)
        self.assertNotIn("第 2 行", found)

    def test_a_finding_that_needs_other_lines_gets_no_line(self) -> None:
        self.assertEqual(self.lines("cd /srv\nrm -rf build"), "")  # where `build` is depends on the line above
        mixed = self.lines("cd /srv\nrm -rf build\nterraform destroy")
        self.assertIn("第 3 行（共 3 行）", mixed)
        self.assertNotIn("第 2 行", mixed)
        self.assertIn("無法定位", mixed)  # so the named line is not taken for the only risk

    def test_an_indented_python_line_is_found(self) -> None:
        code = "import subprocess\nif True:\n    subprocess.run('terraform destroy', shell=True)\nprint(1)"
        self.assertIn("第 3 行（共 4 行）", self.lines(code, "eval", language="py"))


class ExplanationTests(unittest.TestCase):
    def test_the_request_redacts_secrets_and_says_when_the_call_is_cut(self) -> None:
        text = "terraform destroy --token=hunter2secret " + "a" * 9000
        ask = classify(text, adapter=zh())["dialog"]["explain"]
        payload = json.loads(ask["prompt"])
        self.assertNotIn("hunter2secret", ask["prompt"])
        self.assertEqual(payload["call_characters_not_shown"], len(text.replace("hunter2secret", "***")) - explain.CALL_CHARS)
        self.assertLessEqual(len(payload["call"]), explain.CALL_CHARS)
        # a password across the cut: the userinfo ends past CALL_CHARS, so cutting first would leave it unredacted
        head = "terraform destroy # " + "a" * (explain.CALL_CHARS - 55)
        straddling = f"{head} postgres://admin:S3CR3T{'p' * 40}@db.example.internal/x"
        self.assertGreater(straddling.index("@db"), explain.CALL_CHARS)
        self.assertNotIn("S3CR3T", classify(straddling, adapter=zh())["dialog"]["explain"]["prompt"])

    def test_only_the_asked_for_object_is_read(self) -> None:
        self.assertEqual(explain.parse(json.dumps({**ANSWER, "extra": "x"})), ANSWER)
        self.assertEqual(explain.parse(f"```json\n{json.dumps(ANSWER)}\n```"), ANSWER)
        self.assertEqual(explain.parse(dict(ANSWER)), ANSWER)
        parsed = explain.parse({**ANSWER, "does": "字\n" * 500})
        assert parsed is not None
        long = parsed["does"]
        self.assertEqual((len(long), "\n" in long), (explain.FIELDS["does"], False))
        missing = {k: v for k, v in ANSWER.items() if k != "undo"}
        for bad in (None, "", "sure, here: " + json.dumps(ANSWER), "[1]", missing, {**ANSWER, "why": ""}, {**ANSWER, "why": 3}, json.dumps(ANSWER) + " " * 5000):
            self.assertIsNone(explain.parse(bad), bad)

    def test_an_answer_in_another_language_is_no_explanation(self) -> None:
        japanese = {"title": "他の namespace の pod を削除", "does": "pod x を削除します。", "why": "対象外です。", "undo": "不明。", "check": "所有者を確認。"}
        english = {"title": "Delete a pod", "does": "Deletes pod x.", "why": "Not owned.", "undo": "Cannot tell.", "check": "Whose pod it is."}
        for tag, answer, want in (
            ("zh-TW", ANSWER, "ok"), ("zh-TW", japanese, "language"), ("zh-TW", english, "language"), ("zh-Hans", ANSWER, "ok"), ("ZH-tw", english, "language"),
            ("zh-TW", {**ANSWER, "check": "確認ﾃｽﾄ"}, "language"), ("zh-TW", {**ANSWER, "check": "確認約翰・史密斯"}, "ok"),
            ("ja", japanese, "ok"), ("ja", ANSWER, "language"), ("ja", english, "language"),
            ("en", english, "ok"), ("en", japanese, "ok"), ("fr", english, "ok"), ("zh-TW", {"title": "x"}, "error"),
        ):
            with self.subTest(tag=tag, title=answer["title"], check=answer.get("check")):
                fields, outcome = explain.accept(json.dumps(answer), adapter_with(owner_dialog={"language": tag}))
                self.assertEqual((outcome, fields is not None), (want, want == "ok"))

    def test_the_request_names_a_language_that_is_easily_taken_for_another(self) -> None:
        for tag, words in (
            ("zh-TW", "Traditional Chinese as used in Taiwan, not Japanese and not Simplified"), ("zh-Hant", "Traditional Chinese as used in Taiwan"),
            ("zh-CN", "Simplified Chinese"), ("zh-Hans", "Simplified Chinese"), ("zh-Hant-HK", "used in Hong Kong"), ("ja", "that is Japanese, not Chinese"), ("fr", "tag fr, with"),
        ):
            system = classify("terraform destroy", adapter=adapter_with(owner_dialog={"language": tag}))["dialog"]["explain"]["system"]
            self.assertIn(f"BCP 47 tag {tag}, ", system)
            self.assertIn(words, system)
            self.assertNotRegex(system, r"[\"'`$\\\n&|<>%^!]")  # it is a command-line argument of the claude-cli backend

    def test_the_command_reads_the_answer_and_logs_the_outcome_without_the_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project(tmp, ZH)
            other = json.dumps({**ANSWER, "does": "pod x を削除します。"})
            for outcome, answer, want in (("ok", json.dumps(ANSWER), "ok"), ("ok", "no json", "error"), ("timeout", "", "timeout"), ("error", None, "error"), ("ok", other, "language")):
                stdin = {"outcome": outcome, "answer": answer, "model": "p/m", "ms": 42, "tool": "bash", "tool_call_id": "1", "text": "SECRET CALL"}
                out = json.loads(cli("explanation", stdin=stdin, root=tmp))
                self.assertEqual(out["ok"], want == "ok", outcome)
                self.assertIn("AI 說明（僅供參考" if want == "ok" else "無法取得 AI 說明", out["section"])
                line = json.loads((Path(tmp) / dc.LOG_REL).read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual((line["event"], line["outcome"], line["model"], line["ms"]), ("explain", want, "p/m", 42))
                self.assertNotIn("SECRET CALL", json.dumps(line))
                self.assertNotIn(ANSWER["title"], json.dumps(line, ensure_ascii=False))
            (Path(tmp) / dc.ADAPTER_REL).write_text("no adapter", encoding="utf-8")  # broken between the question and its answer
            self.assertTrue(json.loads(cli("explanation", stdin={"outcome": "ok", "answer": json.dumps(ANSWER)}, root=tmp))["ok"])

    def test_the_claude_model_follows_the_key_only_where_the_backend_takes_it(self) -> None:
        def model(explain_model: str | None, judge: dict) -> str:
            key = {"model": explain_model} if explain_model else {}
            return claude_judge.explain_model(adapter_with(owner_dialog={"explain": key}, judge=judge))

        cli_judge, api_judge = {"model": "sonnet"}, {"backend": "api", "model": "claude-judge"}
        self.assertEqual(model(None, cli_judge), "sonnet")
        self.assertEqual(model("anthropic/claude-haiku-5-5", cli_judge), "claude-haiku-5-5")
        self.assertEqual(model("anthropic/claude-haiku-5-5", api_judge), "claude-haiku-5-5")
        self.assertEqual(model("haiku", cli_judge), "haiku")
        self.assertEqual(model("haiku", api_judge), "claude-judge")  # the API takes no alias
        for foreign in ("tiny", "@smol", "openai/gpt-5-mini"):
            self.assertEqual(model(foreign, cli_judge), "sonnet", foreign)

    def test_the_explanation_fits_inside_the_hooks_timeout(self) -> None:
        for judge_seconds, wanted in ((5, 30), (60, 8), (300, 30)):
            ad = adapter_with(owner_dialog={"explain": {"timeout_seconds": wanted}}, judge={"timeout_seconds": judge_seconds})
            limit = dc.claude_settings_block(ad)["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
            for spent in (0.0, 1.0, judge_seconds + 10, limit - 25, limit - 21, limit):
                seconds = cc.explain_seconds(ad, spent)
                if seconds is None:
                    self.assertGreater(spent, limit - 30, (judge_seconds, spent))
                else:
                    self.assertTrue(0 < seconds <= wanted, (spent, seconds))
                    self.assertLessEqual(spent + seconds + 15, limit - 5, (judge_seconds, spent))  # room to end a hung model and answer


    def test_the_claude_hook_gives_the_cli_backend_longer_by_default(self) -> None:
        for judge, wanted in (({"backend": "claude-cli"}, 15), ({"backend": "api", "model": "m"}, 8), ({"backend": "off"}, 8)):
            self.assertEqual(cc.explain_seconds(adapter_with(owner_dialog=ZH["owner_dialog"], judge=judge), 0.0), wanted, judge)
        self.assertEqual(cc.explain_seconds(adapter_with(owner_dialog={"explain": {"timeout_seconds": 4}}), 0.0), 4)


class ClaudePromptTests(HookCase):
    adapter = {**DEMO, **ZH, "judge": {"backend": "api", "model": "claude-judge"}}
    ENV = {"ANTHROPIC_API_KEY": "k"}

    def reply(self, value: dict) -> tuple[int, dict]:
        return 200, {"content": [{"type": "tool_use", "name": "report", "input": value}]}

    def ask(self, command: str, value: dict = ANSWER, env: dict | None = None, mode: str = "default") -> tuple[str | None, str, list]:
        with ApiServer(self.reply(value)) as api:
            decision, reason = self.decision(self.pre(command, {**self.ENV, "ANTHROPIC_BASE_URL": api.url, **(env or {})}, mode=mode))
        return decision, reason, api.requests

    def test_the_gist_and_the_facts_are_above_the_fold_and_the_english_reason_is_last(self) -> None:
        decision, reason, requests = self.ask(ASK_CMD)
        self.assertEqual(decision, "ask")
        top, *_, rest, english = reason.split("\n\n")
        rows = top.split("\n")
        self.assertTrue(rows[0].startswith("需要 the demo owner 核可："), rows)
        self.assertTrue(rows[1].startswith("AI 說明（僅供參考"), rows)
        self.assertEqual(rows[2:5], [f"\u250a {ANSWER['title']}", f"\u250a 做什麼：{ANSWER['does']}", f"\u250a 核可前請確認：{ANSWER['check']}"])
        self.assertLess(rows.index(next(r for r in rows if "審查器原文：" in r)), 9)  # Claude Code folds after about 10 rows
        self.assertIn(f"\u250a 能否還原：{ANSWER['undo']}", rest)
        self.assertNotIn(ANSWER["does"], rest)  # said once, unless its one row could not hold it
        self.assertTrue(english.startswith("danger-review: needs the demo owner: "), english)
        for words in ("which this project does not own", "If this call is not approved it is pending, not refused"):
            self.assertIn(words, english)
        (request,) = requests
        body = request["body"]
        self.assertEqual(body["model"], "claude-judge")
        self.assertEqual([t["name"] for t in body["tools"]], ["report"])  # the answer's form, no tool to run
        self.assertEqual(json.loads(body["messages"][0]["content"])["call"], ASK_CMD)
        self.assertIn("BCP 47 tag zh-TW", body["system"])
        self.assertEqual([(e["outcome"], e["model"]) for e in self.events("explain")], [("ok", "claude-judge")])

    def test_no_model_is_asked_unless_a_person_is_about_to_be_asked(self) -> None:
        for command, env, mode in (
            (BLOCK_CMD, {}, "default"), ("oc get pods -A", {}, "default"), (ASK_CMD, {}, "dontAsk"), (ASK_CMD, {"DANGER_REVIEW_HEADLESS": "pending"}, "default"),
            (ASK_CMD, {"CLAUDE_CODE_SESSION_ATTENDED": "0"}, "default"), (ASK_CMD, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, "default"), (ASK_CMD, {"DANGER_REVIEW_NESTED": "1"}, "default"),
        ):
            _, reason, requests = self.ask(command, env=env, mode=mode)
            self.assertEqual(requests, [], (command, env, mode))
            self.assertNotIn("AI 說明", reason or "")

    def test_a_bad_answer_or_a_judge_that_is_off_leaves_the_line_that_says_so(self) -> None:
        decision, reason, _ = self.ask(ASK_CMD, {"title": "only"})
        self.assertEqual(decision, "ask")
        self.assertIn("（無法取得 AI 說明。）", reason)
        self.assertEqual(self.events("explain")[-1]["outcome"], "error")
        self.write_adapter({**self.adapter, "judge": {"backend": "off"}})
        decision, reason, requests = self.ask(ASK_CMD)
        self.assertEqual((decision, requests), ("ask", []))
        self.assertIn("（無法取得 AI 說明。）", reason)

    def test_the_hooks_own_findings_are_in_the_prompt_and_in_the_request(self) -> None:
        _, reason, requests = self.ask("claude --bare -p x && terraform destroy")
        for words in ("規則 claude-hook-bypass", "規則 unknown-tool-strong-keyword"):
            self.assertIn(words, reason)
        sent = json.loads(requests[0]["body"]["messages"][0]["content"])
        self.assertIn("claude-hook-bypass", [f["rule"] for f in sent["findings"]])
        with ApiServer(self.reply(ANSWER)) as api:
            env = {**self.ENV, "ANTHROPIC_BASE_URL": api.url}
            reason = self.decision(self.call("pre", self.payload(tool="Edit", tool_input={"file_path": ".claude/settings.json"}), env))[1]
        self.assertIn("規則 claude-hook-files", reason)
        self.assertIn("AI 說明", reason)

    def test_a_judge_refusal_names_the_question_and_tells_the_explainer(self) -> None:
        _, reason, requests = self.ask(JUDGE_CMD, {**ANSWER, **judge_answer("another team's", other_files=0.9)})
        question = judge_questions(adapter_with())[1]
        labels = dialog.load_labels("zh-TW")
        self.assertIn(labels["question_other-files"], reason)
        self.assertNotIn(labels["question_data-loss"], reason)
        self.assertIn("another team's", reason)
        self.assertEqual(len(requests), 2)  # the judge, then the explanation
        self.assertIn(question, requests[1]["body"]["messages"][0]["content"])

    def test_judge_labels_that_are_missing_keep_the_ask_and_its_record(self) -> None:
        texts = dialog.load_labels("zh-TW")
        del texts["judged"]
        with tempfile.TemporaryDirectory() as broken, mock.patch.object(dialog, "TEXTS_DIR", Path(broken)):
            (Path(broken) / "zh-TW.json").write_text(json.dumps(texts), encoding="utf-8")
            payload = self.payload(JUDGE_CMD)
            with ApiServer(self.reply(judge_answer("gone for good", data_loss=0.9))) as api:
                decision, reason = self.decision(self.call("pre", payload, {**self.ENV, "ANTHROPIC_BASE_URL": api.url}))
        self.assertEqual(decision, "ask")
        self.assertTrue(reason.startswith("danger-review: needs the demo owner: "), reason)
        self.assertIn("refused this call: gone for good", reason)
        self.assertNotIn("the review failed", reason)
        self.call("post", {**payload, "hook_event_name": "PostToolUse"})
        self.assertEqual([e["decision"] for e in self.events("owner-decision")], ["allowed"])  # the call asked about was noted

    def test_without_the_labels_the_prompt_is_english(self) -> None:
        with tempfile.TemporaryDirectory() as empty, mock.patch.object(dialog, "TEXTS_DIR", Path(empty)):
            decision, reason, requests = self.ask(ASK_CMD)
        self.assertEqual((decision, requests), ("ask", []))
        self.assertIn("danger-review: needs the demo owner: ", reason)
        self.assertIn("which this project does not own", reason)

    def claude(self, answer: dict | None, **env: str) -> dict[str, str]:
        """The environment of a run whose `claude` is the recording fake."""
        folder = self.root / "bin"
        fake_claude(folder)
        # SYSTEMROOT: Python before 3.11 cannot start on Windows without it
        out = {"PATH": str(folder), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "FAKE_CLAUDE_RECORD": str(self.root / "record.json"), **env}
        if answer is not None:
            out["FAKE_CLAUDE_ANSWER"] = json.dumps(answer)
        return out

    def test_the_cli_backend_asks_without_tools_or_recursion_with_the_named_model(self) -> None:
        self.write_adapter({**DEMO, "owner_dialog": {"language": "zh-TW", "explain": {"model": "anthropic/claude-haiku-5-5"}}})
        reason = self.decision(self.pre(ASK_CMD, self.claude(ANSWER)))[1]
        self.assertIn("\u250a 做什麼：", reason)
        record = json.loads((self.root / "record.json").read_text(encoding="utf-8"))
        argv = record["argv"]
        self.assertEqual(record["nested"], "1")
        self.assertEqual((argv[argv.index("--model") + 1], argv[argv.index("--tools") + 1]), ("claude-haiku-5-5", ""))
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(json.loads(record["stdin"])["call"], ASK_CMD)

    def test_an_answer_in_another_language_leaves_the_findings(self) -> None:
        self.write_adapter({**DEMO, "owner_dialog": {"language": "zh-TW"}})
        decision, reason = self.decision(self.pre(ASK_CMD, self.claude({**ANSWER, "does": "pod x を削除します。"})))
        self.assertEqual(decision, "ask")
        self.assertIn("（無法取得 AI 說明。）", reason)
        self.assertNotIn("を", reason)
        self.assertEqual(self.events("explain")[0]["outcome"], "language")

    def test_a_model_that_hangs_is_ended_at_the_timeout_and_the_owner_is_still_asked(self) -> None:
        self.write_adapter({**DEMO, "owner_dialog": {"language": "zh-TW", "explain": {"timeout_seconds": 2}}})
        began = time.monotonic()
        decision, reason = self.decision(self.pre(ASK_CMD, self.claude(ANSWER, FAKE_CLAUDE_SLEEP="60")))
        self.assertLess(time.monotonic() - began, 30)
        self.assertEqual(decision, "ask")
        self.assertIn("（無法取得 AI 說明。）", reason)
        self.assertEqual(self.events("explain")[0]["outcome"], "timeout")

    def test_no_model_is_started_when_the_hook_has_no_time_left(self) -> None:
        self.write_adapter({**DEMO, **ZH})
        with mock.patch.object(cc, "HOOK_MARGIN", 1000):
            decision, reason = self.decision(self.pre(ASK_CMD, self.claude(ANSWER)))
        self.assertEqual(decision, "ask")
        self.assertIn("（無法取得 AI 說明。）", reason)
        self.assertFalse((self.root / "record.json").exists())


if __name__ == "__main__":
    unittest.main()
