# Agent-ready repository principles

Shared principles for every skill in this repository. Skills cite sections by number (e.g. "PRINCIPLES §2.3"). Project-specific values (thresholds, languages, paths, commands) are never set here; each project declares them in its AGENTS.md or skill adapter.

## 1. Documentation structure
1. The folder is the document type. Each file has one type. Use Diátaxis types: reference (neutral, complete, describes the thing), explanation (why it is this way), how-to (procedures; put these in skills, not docs), and records (decisions, changelog). Skip tutorials unless real learners exist.
2. One fact, one home (single source of truth). A copy is allowed only when a test or generator keeps it in sync; whoever adds a copy adds the check in the same change.
3. Docs describe the current state only. History lives in CHANGELOG and git. The only append-only documents are decision records and explicitly named history logs.
4. Addresses are stable: IDs (decision numbers, formula IDs, section numbers) are never reused or renumbered. Retired IDs stay listed as retired. Moving a file means sweeping every reference to it.
5. Split files by who reads and changes them together, not by a fixed line count. When a split is needed, split by section and keep the section number in the file name. A size threshold, if any, is a project choice declared in the project's adapter.
6. Generated files live only in a generated/ folder, carry a "do not edit" banner and a content hash, and are checked for freshness. Handwritten files never contain generator markers.
7. Paths are ASCII kebab-case. Put the human-language title inside the file. No version numbers in folder or file names; versions live in git and the changelog.
8. Decisions are ADRs: one file per decision, monotonically numbered, a short MADR-lite body (decision, consequences, how it is confirmed). An accepted ADR is never edited; a new ADR supersedes it and the two link to each other. Records cover decisions about the product or system the project builds. Test: if changing the choice would change what users experience or what the system does, it gets a record, even when it looks like tooling. Tooling and documentation-process choices (skills, install scope, doc structure, record format, lint and hook setup) live in the instruction file, adapters and changelog, each with a one-line reason next to the rule. Each project states its record scope in its adapter.
9. Precedence is written down once (for example: owner's latest decision > decisions > specs > content docs > derived docs), and every conflict is resolved by it.

## 2. Agent instruction files (AGENTS.md)
1. Write only what an agent cannot infer from the code or docs: unusual commands, environment traps, path-scoped rules, decisions not visible in code. No overviews, folder indexes, or restated docs. Evidence: repo overviews do not help agents find files, and LLM-generated context files lower success while raising cost (ETH Zurich, arXiv 2602.11988).
2. Nested AGENTS.md is only for rules that are (a) specific to that path, (b) not inferable, (c) not enforceable by a tool, and (d) short and stable. Otherwise the root file or a lint rule handles it.
3. A nested file narrows or adds to its parent; it never contradicts or repeats it. Keep the whole loaded chain small (Codex stops adding files at 32 KiB by default).
4. Some tools load subfolder files lazily. Put cross-cutting hard rules (for example "never hand-edit generated files") as one line in the root file as well.
5. Do not add CLAUDE.md alongside AGENTS.md. Claude Code reads AGENTS.md only when no CLAUDE.md exists, so adding one silently disables it.
6. Write the instruction files by hand and keep them short. Do not auto-generate them; review with the writing-agents-md skill.
7. Enforce rules with lint, tests, and hooks instead of stronger wording. Prose explains the reason; tools do the enforcing.

## 3. Skills
1. Skills hold procedures (how-to). AGENTS.md only names the skill and when to use it.
2. Skills are generic and portable: no project names, paths, commands, numbers, or languages hard-coded. Project facts come from the project's AGENTS.md and an adapter file (.agents/adapters/<skill>/adapter.md). Each skill ships an adapter template listing what the project must declare.
3. Follow the Agent Skills spec: the front-matter name equals the folder name (lowercase, hyphens); the description (1024 characters or fewer) says what the skill does and when to activate it; keep the body short (the spec caps it near 500 lines; aim well below); details go in references/, tools in scripts/, templates in assets/; references are only one level deep.
4. Keep skills in one shared repository and install them flattened at user level (~/.agents/skills/<name>/). Each project pins a copy plus a lock file (repo URL, commit, skill list). An agent-readable INSTALL.md must let an agent install, verify, update, and remove skills without human steps.
5. Bundled scripts must be truly portable (Python standard library, with --help). Anything project-bound stays in the project.
6. Validate skills automatically: front matter, name equal to folder, size limits, references resolving, and a denylist of project-specific tokens.

## 4. Change workflow
1. Every behavior, rule, data, or tooling change updates CHANGELOG in the same commit (Keep a Changelog 1.1.0, Unreleased section, standard types only; SemVer once releases start).
2. The roadmap uses Now / Next / Later. Each item has status, goal, deliverables, done-when, dependencies, and links. Finished items move to CHANGELOG. Open owner decisions are listed separately.
3. Before a commit: the full check suite passes (types, tests, generated-file freshness, doc and changelog lint, data-change logs).
4. Never change a rule the owner set without asking. Mark proposals as proposals until the owner confirms them.
5. Report with evidence: commands run, exit codes, key output lines, what was not verified and why.
