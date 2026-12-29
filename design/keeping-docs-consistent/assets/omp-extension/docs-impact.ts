// Docs-impact reminder for omp: before the main agent reports done, list the documents its changes leave out of date.
// Copy to <project>/.omp/extensions/docs-impact.ts (a pinned copy of the skill must sit at
// .agents/skills/keeping-docs-consistent/) and edit the two constants below. No project facts live here: the list
// comes from scripts/docs_impact.py, which reads the project's map (see the skill's "Docs impact" section).
//
// session_start  remembers the repository HEAD of this session and a snapshot of the uncommitted paths with a content
//                identity each (`docs_impact.py snapshot`), once; a new session after /new or a switch remembers its own
//                and forgets the list already sent. The snapshot stays in memory, so no temporary file is written.
// session_stop   (main session only, before the agent settles)
//                runs `docs_impact.py --map <MAP> session --base <HEAD at start> --snapshot -` with the snapshot on
//                stdin, so only what this session changed counts: a path that was uncommitted at the start and has the
//                same content is left out, even if it was committed meanwhile. Known limit: a file that was clean at
//                the start and that another agent edits in the same working tree is still counted. When the snapshot
//                could not be taken (for example a pinned script that predates the `snapshot` mode), the old
//                behaviour applies (every uncommitted change counts) and one line is
//                logged. Exit 1 means rules are unmet: the
//                handler asks the agent to continue ({ continue: true, additionalContext }) with the list, naming the
//                skill for each document. It never blocks: a change the agent decides needs no document is
//                explained in its final reply, and the same list is not sent twice in one session. Exit 0 (nothing
//                due, nothing changed) returns nothing. Any other outcome (no git, no script, bad map, a timeout of
//                20 s) returns nothing too and is logged once: the reminder fails open.
// The commit-msg hook is the gate; this is only the reminder before the agent says it is done.
//
// Documented API only: pi.on, the session_start / session_switch / session_clear / session_stop events,
// returning { continue, additionalContext } from session_stop, ctx.cwd, pi.logger. Not type-checked by omp at load
// time. The subprocess calls use node:child_process (stdin included) like the sibling danger-review extension.
import { execFile } from "node:child_process";
import { join } from "node:path";
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent";

// The project edits these two (paths relative to the project root, which is ctx.cwd).
const MAP = join(".agents", "docs-impact.json");
const SCRIPT = join(".agents", "skills", "keeping-docs-consistent", "scripts", "docs_impact.py");

const TIMEOUT_MS = 20_000;
// DOCS_IMPACT_PYTHON overrides the launcher (for example "uv run --no-project python"); otherwise the first
// launcher that starts wins. A Windows "python" can be the Microsoft Store stub, so it comes last.
const LAUNCHERS: string[][] = process.env.DOCS_IMPACT_PYTHON
	? [process.env.DOCS_IMPACT_PYTHON.split(/\s+/)]
	: process.platform === "win32"
		? [["py", "-3"], ["uv", "run", "--no-project", "python"], ["python"]]
		: [["python3"], ["python"]];

const FOOTER =
	"Update these documents with the named skill, or explain in the final reply why a rule does not apply.";

interface Outcome {
	code: number;
	stdout: string;
}

// Runs a command (with `input` on its stdin when given); resolves with its exit code, rejects when it cannot start or
// is killed by the timeout.
function exec(cmd: string, args: string[], cwd: string, input?: string): Promise<Outcome> {
	const { promise, resolve, reject } = Promise.withResolvers<Outcome>();
	const child = execFile(cmd, args, { cwd, timeout: TIMEOUT_MS, windowsHide: true, maxBuffer: 1 << 20, encoding: "utf8" }, (err, stdout) => {
		if (!err) return resolve({ code: 0, stdout: String(stdout) });
		// a non-zero exit carries a numeric code; a missing program carries "ENOENT"; a timeout kills the child
		if (typeof err.code === "number" && !err.killed) return resolve({ code: err.code, stdout: String(stdout) });
		reject(err);
	});
	// a child that exits before reading its stdin must not crash the session; its exit code tells what happened
	child.stdin?.on("error", () => {});
	child.stdin?.end(input ?? "");
	return promise;
}

let launcher = 0;

// Try each launcher until one starts; remember the one that did.
async function python(cwd: string, args: string[], input?: string): Promise<Outcome> {
	let last: unknown;
	for (let i = launcher; i < LAUNCHERS.length; i++) {
		const [cmd, ...pre] = LAUNCHERS[i];
		try {
			const out = await exec(cmd, [...pre, ...args], cwd, input);
			launcher = i;
			return out;
		} catch (e) {
			if (!(e instanceof Error) || !("code" in e) || e.code !== "ENOENT") throw e;
			last = e;
		}
	}
	throw last;
}

export default function docsImpact(pi: ExtensionAPI) {
	pi.setLabel("Docs impact");

	let base: string | undefined; // HEAD when this session started
	let snapshot: string | undefined; // the uncommitted paths with content identities when it started (JSON)
	let lastList: string | undefined; // the list already sent in this session
	let logged = false;

	const fail = (what: string, e?: unknown) => {
		if (logged) return;
		logged = true;
		const why = e instanceof Error ? `: ${e.message}` : "";
		try {
			pi.logger?.warn?.(`docs-impact: ${what}${why}`);
		} catch {
			// logging must never break the session
		}
	};

	// `withSnapshot` is false when the session is already running (session_stop without a start): a snapshot taken
	// then would hide the session's own edits.
	const remember = async (cwd: string, force: boolean, withSnapshot = true) => {
		if (base && !force) return;
		snapshot = undefined;
		try {
			const out = await exec("git", ["rev-parse", "HEAD"], cwd);
			base = out.code === 0 && out.stdout.trim() ? out.stdout.trim() : undefined;
			if (!base) fail("could not read HEAD at session start");
		} catch (e) {
			base = undefined;
			fail("could not read HEAD at session start", e);
		}
		lastList = undefined;
		if (!base || !withSnapshot) return;
		try {
			const out = await python(cwd, [join(cwd, SCRIPT), "--map", join(cwd, MAP), "--root", cwd, "snapshot"]);
			snapshot = out.code === 0 && out.stdout.trim() ? out.stdout.trim() : undefined;
			if (!snapshot) fail(`could not take the snapshot of the uncommitted paths (exit status ${out.code}); every uncommitted change will be reported`);
		} catch (e) {
			fail("could not take the snapshot of the uncommitted paths; every uncommitted change will be reported", e);
		}
	};

	pi.on("session_start", async (_event, ctx) => remember(ctx.cwd, false));
	// A new conversation in the same process starts from the code as it is now.
	pi.on("session_switch", async (_event, ctx) => remember(ctx.cwd, true));
	pi.on("session_clear", async (_event, ctx) => remember(ctx.cwd, true));

	pi.on("session_stop", async (_event, ctx) => {
		try {
			if (!base) await remember(ctx.cwd, false, false);
			if (!base) return;
			const args = [join(ctx.cwd, SCRIPT), "--map", join(ctx.cwd, MAP), "--root", ctx.cwd, "session", "--base", base];
			const out = await python(ctx.cwd, snapshot ? [...args, "--snapshot", "-"] : args, snapshot);
			const list = out.stdout.trim();
			if (out.code === 0) return;
			if (out.code !== 1 || !list) {
				fail(`the check ended with exit status ${out.code}`);
				return;
			}
			if (list === lastList) return;
			lastList = list;
			return {
				continue: true,
				additionalContext: `The changes in this session leave documents out of date (docs-impact check):\n${list}\n${FOOTER}`,
			};
		} catch (e) {
			fail("the check could not run", e);
		}
	});
}
