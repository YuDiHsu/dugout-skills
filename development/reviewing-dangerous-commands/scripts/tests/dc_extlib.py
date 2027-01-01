"""Shared fixtures of the omp extension tests (test_dc_extension*.py): the node probe, and the case class that runs
the extension with its marker lines against the real classifier."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

from dc_cases import PROJECT
from dc_testlib import SCRIPT, SCRIPTS, SKILL_DIR, dc, remove_tree


NODE_FLAGS = ["--input-type=module"]  # how every test here starts node; the capability probe uses the same flags
NODE_NEEDED = (
    "node with TypeScript type stripping (default from Node 23.6 and 22.18, "
    "https://nodejs.org/api/typescript.html): install Node 22.18+ or 24+"
)


@lru_cache(maxsize=None)
def node_cannot_strip_types(node: str) -> str:
    """Probe the environment, never the extension: load a one-line .mts with a type annotation through the
    same flags and loader path the tests use. Returns "" when node can run TypeScript, else why it cannot."""
    with tempfile.TemporaryDirectory(prefix="dr-probe-") as tmp:
        probe = Path(tmp) / "probe.mts"
        probe.write_text("const x: number = 1; console.log(x)\n", encoding="utf-8")
        js = "import { pathToFileURL } from 'node:url'; await import(pathToFileURL(process.argv[1]).href);"
        try:
            res = subprocess.run([node, *NODE_FLAGS, "-e", js, str(probe)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        except (OSError, subprocess.SubprocessError) as err:
            return f"node did not start ({err}); {NODE_NEEDED}"
    if res.returncode == 0 and res.stdout.strip() == "1":
        return ""
    return f"node cannot run a TypeScript file ({(res.stderr.strip().splitlines() or ['exit %d' % res.returncode])[0][:120]}); {NODE_NEEDED}"


class ExtensionCase(unittest.TestCase):
    """Runs assets/omp-extension/danger-review.ts in node (type stripping) against the classifier with fake omp
    events: an owner's Yes must come back as an input the generated judge rule does not match."""

    def setUp(self) -> None:
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("node is not installed; " + NODE_NEEDED)
        cannot = node_cannot_strip_types(self.node)  # only the environment can skip; a broken extension must fail below
        if cannot:
            self.skipTest(cannot)
        if " " in sys.executable:
            self.skipTest("DANGER_REVIEW_PYTHON cannot name a Python path with spaces")
        self.tmp = Path(tempfile.mkdtemp(prefix="dr-ext-"))
        scripts = self.tmp / ".agents" / "skills" / "reviewing-dangerous-commands" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy(SCRIPT, scripts / SCRIPT.name)
        shutil.copytree(SCRIPTS / "dc_rules", scripts / "dc_rules", ignore=shutil.ignore_patterns("__pycache__"))  # what an install copies
        self.adapter = self.tmp / ".agents" / "adapters" / "reviewing-dangerous-commands" / "adapter.md"
        self.adapter.parent.mkdir(parents=True)
        self.use({})
        self.ext = self.tmp / "danger-review.mts"
        shutil.copy(SKILL_DIR / "assets" / "omp-extension" / "danger-review.ts", self.ext)

    def use(self, extra: dict) -> None:
        """Write the project adapter: PROJECT plus a throwaway-pod allow rule, plus extra keys."""
        data = {**PROJECT, "rules": [*PROJECT["rules"], {"id": "tmp-pods-ok", "pattern": r"delete\s+pod\s+tmp-", "decision": "allow", "why": "throwaway pods"}], **extra}
        self.adapter.write_text("```json\n" + json.dumps(data) + "\n```\n", encoding="utf-8")
        self.judge = re.compile(dc.judge_pattern(dc.validate_adapter(data)), re.I)

    def tearDown(self) -> None:
        remove_tree(self.tmp)

    def run_ext(self, cases: list[dict]) -> list:
        """Run the cases, in order, in one node process (one extension load). A case is a tool call
        ({"id", "tool", "input"} plus how the owner answers), or one of the steps
          {"event": "session_start"|"input", ...}   the owner is there (a session starts, a prompt is submitted)
          {"write": {"file": rel, "text": ...}}       a file of the project changes between two calls
          {"tamper": {field: value}}                  every line of the queue file gets these fields
          {"away": "8", "pick": true}                 the owner types `/away 8` and picks "start" (false: cancel, absent: Esc)
          {"clock": hours}                            that much time passes for everything that reads the clock
        The owner's answers: "yes" (true or false), "answer" ("defer", "none" = Esc, "hang" = nobody answers,
        "throw" = the dialog fails), "batch" for the batch dialog ("all", "choose", "defer", "esc", "hang") and
        "each" (a list of "approve"|"reject"|"defer") for choosing one by one. "ui": false is a session without
        dialogs; "child": true runs the case in a second session of the same extension (its own factory call).
        {"event": "context", "messages": [...]} is what omp hands the extension before a model request. The answers
        are picked by their place in the dialog, so they work in every language. "model" is what the explanation's
        fake model does when this case asks it: an object or a string is its answer, "hang" never answers, anything
        else (or none) fails; every request lands in self.asked. "judge" is the same for the judge in the owner's place:
        "pass" (0 to every question), an object {question id: probability} over that ("nan" is NaN, null leaves the answer
        out), "hang", "late" (passes after the abort), "throw" (before the request), "first refused" (the run's first request is refused, later ones pass); anything else fails; every request
        lands in self.judged. {"together": [calls]} starts the calls at once, without waiting for one before the next;
        its result is the list of theirs."""
        js = (
            "import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'; import { dirname, join } from 'node:path'; import { pathToFileURL } from 'node:url';"
            "const { default: ext } = await import(pathToFileURL(process.env.DR_EXT).href);"
            "let cur = {}; const asked = [];"
            "const model = (request, ctx, signal, used) => { used.model = 'fake/model';"
            "  const entry = { id: cur.id, request, aborted: false }; asked.push(entry);"
            "  if (cur.model === 'hang') return new Promise(() => signal.addEventListener('abort', () => { entry.aborted = true; }));"
            "  if (cur.model === undefined || cur.model === 'throw') return Promise.reject(new Error('no model'));"
            "  return Promise.resolve(typeof cur.model === 'string' ? cur.model : JSON.stringify(cur.model)); };"
            "const judged = [];"
            "const judge = (request, ctx, signal, used) => { const cur = ctx.case; if (cur.judge === 'throw') throw new Error('sk-secret-key');"
            "  used.model = 'fake/judge'; judged.push({ id: cur.id, request });"
            "  const zero = Object.fromEntries(Object.keys(request.questions).map((q) => [q, 0]));"
            "  if (cur.judge === 'hang') return new Promise(() => {});"
            "  if (cur.judge === 'late') return new Promise((resolve) => signal.addEventListener('abort', () => resolve(zero)));"
            "  if (cur.judge === 'pass') return Promise.resolve(zero);"
            "  if (cur.judge === 'first refused') return Promise.resolve(judged.length === 1 ? { ...zero, 'data-loss': 1 } : zero);"
            "  if (!cur.judge || typeof cur.judge !== 'object') return Promise.reject(new Error('sk-secret-key'));"
            "  const said = { ...zero }; for (const [q, p] of Object.entries(cur.judge)) { if (p === null) delete said[q]; else said[q] = p === 'nan' ? NaN : p; }"
            "  return Promise.resolve(said); };"
            "const session = () => { const h = {}; ext({ setLabel() {}, on(n, f) { h[n] = f; }, registerCommand(n, c) { h['/' + n] = c.handler; }, pi: { settings: {} } }, model, judge); return h; };"
            "const realNow = Date.now; let passed = 0; Date.now = () => realNow() + passed; const status = [];"
            "const main = session(); const child = session();"
            "const realSet = globalThis.setTimeout; const timers = [];"  # a dialog timer (a minute or more) fires after 30 ms; the others are real
            "globalThis.setTimeout = (f, ms, ...a) => { if (ms >= 60000) timers.push(ms); return realSet(f, ms >= 60000 ? 30 : ms, ...a); };"
            "const out = []; const dialogs = []; const dismissed = []; const notices = [];"
            "const starts = (options, ...words) => options.find((o) => words.some((w) => o.startsWith(w)));"
            "const choose1 = ['Choose one by one', '\u9010\u4e00\u6c7a\u5b9a'];"
            "const answer = (c, options) => {"
            "  if (c.away !== undefined) return c.pick === undefined ? undefined : options[c.pick ? 1 : 0];"
            "  if (starts(options, ...choose1)) return c.batch === 'all' ? starts(options, 'Approve all', '\u5168\u90e8\u6838\u53ef') : c.batch === 'choose' ? starts(options, ...choose1) : c.batch === 'esc' ? undefined : options[0];"
            "  if (['Approve this call', '\u6838\u53ef'].includes(options[1])) return options[{ approve: 1, reject: 2 }[(c.each || []).shift()] || 0];"
            "  if (c.answer === 'defer') return options[0]; if (c.answer === 'none') return undefined;"
            "  return c.yes ? options[1] : options[2]; };"
            "const root = process.env.DR_ROOT;"
            "const context = (c) => ({ case: c, cwd: root, hasUI: c.ui !== false && !c.child,"
            "    ui: { select: (title, options, opts) => { const batch = !!starts(options, ...choose1);"
            "      dialogs.push({ id: c.id, title, message: title, options, batch, signal: !!(opts && opts.signal) });"
            "      if (c.answer === 'throw' && !batch) return Promise.reject(new Error('no terminal'));"
            "      if ((c.answer === 'hang' && !batch) || (c.batch === 'hang' && batch)) return new Promise((resolve) => opts.signal.addEventListener('abort', () => { dismissed.push(c.id); resolve(undefined); }));"  # nobody answers
            "      return Promise.resolve(answer(c, options)); }, notify: (m) => notices.push(m), setStatus: (k, t) => status.push(t ?? null) },"
            "    agent: { kind: c.child ? 'sub' : 'main', name: 'test' }, sessionManager: { getSessionId: () => (c.child ? 's2' : 's1') } });"
            "const toolCall = async (c) => (await (c.child ? child : main).tool_call({ toolName: c.tool, toolCallId: c.id, input: c.input }, context(c))) ?? null;"
            "for (const c of JSON.parse(readFileSync(0, 'utf8'))) {"
            "  cur = c;"
            "  if (c.together) { out.push(await Promise.all(c.together.map(toolCall))); continue; }"
            "  if (c.write) { mkdirSync(dirname(join(root, c.write.file)), { recursive: true }); writeFileSync(join(root, c.write.file), c.write.text); out.push(null); continue; }"
            "  if (c.tamper) { const f = join(root, process.env.DR_QUEUE); const d = JSON.parse(readFileSync(f, 'utf8'));"
            "    for (const e of d.entries) Object.assign(e, c.tamper); writeFileSync(f, JSON.stringify(d)); out.push(null); continue; }"
            "  const ctx = context(c); const h = c.child ? child : main;"
            "  if (c.clock) { passed += c.clock * 3600000; out.push(null); continue; }"
            "  if (c.away !== undefined) { await h['/away'](c.away, ctx); out.push(null); continue; }"
            "  if (c.event) { await h[c.event]({ source: 'interactive', text: 'go on', messages: c.messages }, ctx); out.push(null); continue; }"
            "  out.push(await toolCall(c));"
            "  if (c.ran) await h.tool_result({ toolName: c.tool, toolCallId: c.id, isError: false }, ctx);"  # the call ran: it has a result
            "}"
            "writeFileSync(process.env.DR_DIALOGS, JSON.stringify({ dialogs, dismissed, notices, timers, asked, judged, status }));"
            "console.log(JSON.stringify(out));"
        )
        dialogs = self.tmp / "dialogs.json"
        env = {**os.environ, "DR_EXT": str(self.ext), "DR_ROOT": str(self.tmp), "DR_DIALOGS": str(dialogs), "DR_QUEUE": dc.QUEUE_REL, "DANGER_REVIEW_PYTHON": sys.executable}
        assert self.node is not None  # setUp skips without node
        res = subprocess.run([self.node, *NODE_FLAGS, "-e", js], input=json.dumps(cases), capture_output=True, text=True, encoding="utf-8", env=env, timeout=180)
        self.assertEqual(res.returncode, 0, res.stderr)
        seen = json.loads(dialogs.read_text(encoding="utf-8"))
        self.dialogs, self.dismissed, self.notices, self.timers, self.asked = seen["dialogs"], seen["dismissed"], seen["notices"], seen["timers"], seen["asked"]
        self.judged, self.status = seen["judged"], seen["status"]
        return json.loads(res.stdout.strip().splitlines()[-1])

    def handler_timeout(self, ms: int) -> None:
        """What omp's setting extensionHandlers.toolCallTimeoutMs answers in the next runs."""
        package = self.tmp / "node_modules" / "@oh-my-pi" / "pi-coding-agent"
        package.mkdir(parents=True, exist_ok=True)
        (package / "package.json").write_text(json.dumps({"name": "@oh-my-pi/pi-coding-agent", "type": "module", "exports": {"./config/registry": "./registry.js"}}), encoding="utf-8")
        (package / "registry.js").write_text(f"export const lookup = (id) => (id === 'extensionHandlers.toolCallTimeoutMs' ? {{ get: () => {ms} }} : undefined);\n", encoding="utf-8")

    ZH_ANSWERS = ["暫緩，等我回來", "執行這一次", "拒絕"]

    def refusal(self, call_id: str, text: str, error: bool = True) -> dict:
        return {"role": "toolResult", "toolCallId": call_id, "toolName": "bash", "content": [{"type": "text", "text": text}], "isError": error}

    ANSWER = {"title": "移除基礎設施", "does": "刪除 terraform 管理的資源。", "why": "無法復原的刪除。", "undo": "無法判斷。", "check": "確認目標環境。"}

    def labels(self, language: str = "zh-TW") -> dict:
        return json.loads((SCRIPTS / "dc_rules" / "texts" / f"{language}.json").read_text(encoding="utf-8"))

    def break_adapter(self, text: str = "{ not json") -> dict:
        """A step that leaves an adapter the classifier cannot load."""
        return {"write": {"file": dc.ADAPTER_REL, "text": f"```json\n{text}\n```\n"}}

    def log_events(self, *events: str) -> list[dict]:
        log = [json.loads(x) for x in (self.tmp / ".omp" / "logs" / "danger-review.jsonl").read_text(encoding="utf-8").splitlines()]
        return [x for x in log if x["event"] in events]

    def queue_entries(self) -> list[dict]:
        return dc.load_queue(self.tmp / dc.QUEUE_REL)["entries"]

    def adapter_step(self, extra: dict) -> dict:
        """A step that changes the project adapter between two calls of one run (the classifier reads it every call)."""
        data = {**PROJECT, "rules": [*PROJECT["rules"], *extra.get("rules", [])]}
        return {"write": {"file": dc.ADAPTER_REL, "text": "```json\n" + json.dumps(data) + "\n```\n"}}

    def assert_pending(self, result: dict) -> None:
        self.assertTrue(result["block"])
        for words in ("pending, not refused", "Do not route around it", "Continue independent work"):
            self.assertIn(words, result["reason"])
        self.assertNotIn("declined", result["reason"])

    def run_context(self, messages: list) -> object:
        js = (
            "import { readFileSync } from 'node:fs'; import { pathToFileURL } from 'node:url';"
            "const { default: ext } = await import(pathToFileURL(process.env.DR_EXT).href);"
            "const h = {}; ext({ setLabel() {}, on(n, f) { h[n] = f; }, registerCommand() {} });"
            "const messages = JSON.parse(readFileSync(0, 'utf8'));"
            "const before = JSON.stringify(messages);"
            "const r = await h.context({ messages }, { cwd: process.env.DR_ROOT });"
            "if (JSON.stringify(messages) !== before) throw new Error('the persisted messages were mutated');"
            "console.log(JSON.stringify(r ?? null));"
        )
        env = {**os.environ, "DR_EXT": str(self.ext), "DR_ROOT": str(self.tmp)}
        assert self.node is not None  # setUp skips without node
        res = subprocess.run([self.node, *NODE_FLAGS, "-e", js], input=json.dumps(messages), capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])
