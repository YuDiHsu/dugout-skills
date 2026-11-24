# Agent-ready repository principles

Shared principles for every skill in this repository. Skills cite sections by number (e.g. "PRINCIPLES §2.3"). Project-specific values (thresholds, languages, paths, commands) are never set here; each project declares them in its AGENTS.md or skill adapter.

## 1. Documentation structure
1. The folder is the document type. Each file has one type. Use Diátaxis types: reference (neutral, complete, describes the thing), explanation (why it is this way), how-to (procedures; put these in skills, not docs), and records (decisions, changelog). Skip tutorials unless real learners exist.
2. One fact, one home (single source of truth). A copy is allowed only when a test or generator keeps it in sync; whoever adds a copy adds the check in the same change.
3. Docs describe the current state only. History lives in CHANGELOG and git. The only append-only documents are decision records and explicitly named history logs.
4. Addresses are stable: IDs (decision numbers, formula IDs, section numbers) are never reused or renumbered. Retired IDs stay listed as retired. Moving a file means sweeping every reference to it.
5. Split files by who reads and changes them together, not by a fixed line count. When a split is needed, split by section and keep the section number in the file name. A size threshold, if any, is a project choice declared in the project's adapter.
6. Generated files live in a generated/ folder or at the path a harness requires; either way they are marked do-not-edit (a banner, or a lock-file entry with a content hash) and checked for freshness. Handwritten files never contain generator markers.
7. Paths are ASCII kebab-case. Put the human-language title inside the file. No version numbers in folder or file names; versions live in git and the changelog.
8. Decisions are ADRs: one file per decision, monotonically numbered, a short MADR-lite body (decision, consequences, how it is confirmed). An accepted ADR is not rewritten: a new ADR supersedes it, and the old one changes only its status, back-link, or a typo fix. Records cover decisions about the product or system the project builds. Test: if changing the choice would change what users experience, what the system does, or what it guarantees (security, reliability, compliance), it gets a record, even when it looks like tooling. Tooling and documentation-process choices (skills, install scope, doc structure, record format, lint and hook setup) live in AGENTS.md (the nearest file covering the path, §2.2), adapters, tool config and changelog, each with a one-line reason next to the rule. Each project states its record scope in its adapter.
9. Precedence is written down once (for example: owner's latest decision > decisions > specs > content docs > derived docs), and every conflict is resolved by it.

## 2. Agent instruction files (AGENTS.md)
1. Write only what an agent cannot infer from the code or docs: unusual commands, environment traps, path-scoped rules, decisions not visible in code. No overviews, folder indexes, or restated docs. Evidence (arXiv 2602.11988): context files did not generally raise task success and added over 20% inference cost; repo overviews did not help.
2. Nested AGENTS.md is only for rules that are (a) specific to that path, (b) not inferable, (c) not enforceable by a tool, and (d) short and stable. Otherwise the root file or a lint rule handles it.
3. A nested file narrows or adds to its parent; it never contradicts or repeats it. Keep the whole loaded chain under the smallest size cap among the harnesses the project targets.
4. Some harnesses load subfolder files lazily or only from the start folder, and some drop instruction files in subagents. Put cross-cutting hard rules as one line in the root file and generate them into each harness's always-loaded file (for omp, `.omp/RULES.md`).
5. AGENTS.md is the single hand-written instruction source; omp is the primary harness. A harness that needs its own file (for example CLAUDE.md or GEMINI.md) gets one generated from AGENTS.md that only imports it; generated targets are never edited by hand. Per-harness facts (file names, load rules, size caps) are declared outside this file.
6. Write the instruction files by hand and keep them short. A generated draft is only a starting point: cut it to what the agent cannot infer before committing. Review with the writing-agents-md skill, and again when the model changes; delete rules whose reason no longer holds.
7. Enforce rules that allow no exceptions with lint, tests, and hooks instead of stronger wording. Prose explains the reason; tools do the enforcing. Write each rule with its scope and reason; for actions the owner keeps, write "ask before X", not "never X".

## 3. Skills
1. Skills hold procedures (how-to). Each skill the project uses is listed, with its adapter path and the project-specific trigger, in the nearest AGENTS.md covering the paths the skill acts on (§2.2); only skills that act on the whole repository are listed in the root file, which also says where the other entries live. An entry does not restate the skill's description.
2. Skills are generic and portable: no project names, paths, commands, numbers, or languages hard-coded. Project facts come from the project's AGENTS.md and an adapter file (.agents/adapters/<skill>/adapter.md). Each skill ships an adapter template listing what the project must declare.
3. Follow the Agent Skills spec: the front-matter name equals the folder name (lowercase, hyphens); the description (1024 characters or fewer) says what the skill does and when to activate it; keep the body short (the spec recommends under 500 lines; aim well below); details go in references/, tools in scripts/, templates in assets/; references are only one level deep.
4. Keep skills in one shared repository. A project pins one copy in each skills folder its harnesses scan (default `.agents/skills/<name>/`), recorded in one lock file (repo URL, commit, skill list, hashes per target). Tools resolve a name present at both user and project level differently, so a pinned skill is not also installed at user level at a different version. An agent-readable INSTALL.md must let an agent install, verify, update, and remove skills without human steps.
5. Bundled scripts must be truly portable: Python standard library, `--help`, explicit UTF-8 for every text read, write and subprocess pipe, and forward slashes in paths written in skill files. Anything project-bound stays in the project.
6. Validate skills automatically: front matter, name equal to folder, size limits, references resolving, and a denylist of project-specific tokens.

## 4. Change workflow
1. In projects using these skills, every notable behavior, rule, data, or tooling change updates CHANGELOG in the same commit (Keep a Changelog 1.1.0, Unreleased section, standard types only; SemVer once releases start).
2. The roadmap uses Now / Next / Later. Each item has status, goal, deliverables, done-when, dependencies, and links. Finished items move to CHANGELOG. Open owner decisions are listed separately.
3. Before a commit: the project's full check suite passes (for example tests, type checks, generated-file freshness, doc and changelog lint).
4. Never change a rule the owner set without asking. Mark proposals as proposals until the owner confirms them.
5. Report with evidence: commands run, exit codes, key output lines, what was not verified and why.
