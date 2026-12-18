# README and CONTRIBUTING

Two entry documents, two readers. Sources: [Google README guide](https://google.github.io/styleguide/docguide/READMEs.html), [standard-readme spec](https://github.com/RichardLitt/standard-readme/blob/main/spec.md), [GitHub contributor guidelines](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/setting-guidelines-for-repository-contributors).

## README: someone opening the repository
Short. It answers: what is this, what state is it in, who do I ask, how do I try it, where is more.
- Title and a one-line description (standard-readme: under 120 characters).
- Status: stage (experimental, in use, retired) and the date or version it was last true.
- Contacts: owner or team and the channel; the adapter names them.
- Quick start: copyable command blocks (install, run, one example). Standard-readme asks for install and usage as code blocks.
- Links: to CONTRIBUTING, to the docs root, to the changelog, to the licence. Licence goes last.
- Place it in the code's top folder, not inside `docs/` (Google). Past about 100 lines add a table of contents (standard-readme), or better, move content out.

## CONTRIBUTING.md: a developer or agent changing the code
GitHub recognises it in the root, `docs/` or `.github/`; use the root unless the project has a reason.
- Setup: runtime versions, install, one block.
- The one check command, with what runs before a commit (the fast checks only), before a push (the tests the change needs) and where the whole suite runs (the layers are defined once, in `writing-selectable-tests`).
- Hooks: what they enforce, how they are installed, that they are never bypassed.
- Commit and branch rules, in one list.
- How to add the usual things (a module, a skill, a record, a migration): one short section each, linking the detail.

## Goes to docs/ instead
Background and design rationale, troubleshooting, explanations of why, long procedures, reference tables, anything that changes faster than the front door. README and CONTRIBUTING link to them.

## Never in a README
Rationale history ("we first tried..."), long prose steps, a file index, generated output, rules for agents.

## Step rule
Each step is one line of prose plus a command block; details are linked, not inlined. A step needing a paragraph belongs in docs/.

## Agents
Agent instructions stay in AGENTS.md (PRINCIPLES §2), not in README or CONTRIBUTING. AGENTS.md may point to CONTRIBUTING for the check command so the command lives in one place. Skeletons: `assets/readme-skeleton.md`, `assets/contributing-skeleton.md`.
