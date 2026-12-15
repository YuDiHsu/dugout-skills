# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| Four reader needs: tutorial, how-to, reference, explanation (SKILL.md Types; references/folders-and-types.md) | [Diátaxis, start here](https://diataxis.fr/start-here/) | 2026-12-16 |
| Reference is neutral, factual and complete (references/folders-and-types.md) | [Diátaxis, start here](https://diataxis.fr/start-here/) | 2026-12-16 |
| Mixing the types makes documents unreadable; a document that spans two types is two documents (SKILL.md Types) | [Diátaxis, start here](https://diataxis.fr/start-here/) | 2026-12-16 |
| Repository overviews do not help agents find files; context files help for non-standard practices (SKILL.md Folder-level AGENTS.md; references/nested-agents-md.md) | [Gloaguen et al., Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988) | 2026-12-16 |
| Context files did not generally improve task success and raised inference cost by over 20 percent (references/nested-agents-md.md) | [Gloaguen et al., Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988) | 2026-12-16 |
| Developer-written context files gave a marginal, not significant, gain while adding steps (references/nested-agents-md.md) | [Gloaguen et al., Evaluating AGENTS.md, full text](https://arxiv.org/html/2602.11988) | 2026-12-16 |
| Some tools load a subfolder instruction file only on demand (references/nested-agents-md.md, How tools combine the files) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| Some tools drop AGENTS.md in subagents, so cross-cutting rules also go to a root file (references/nested-agents-md.md) | [omp, context files](https://github.com/can1357/oh-my-pi/blob/main/docs/context-files.md) | 2026-12-16 |
| Claude Code reads AGENTS.md only when no CLAUDE.md exists in or above the working directory, so a tool-specific file imports it (references/nested-agents-md.md) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| Instruction-file size: target under 200 lines per file (SKILL.md Folder-level AGENTS.md, chain cap) | [Claude Code, How Claude remembers your project](https://code.claude.com/docs/en/memory) | 2026-12-16 |
| README lives in the top-level folder of the code, not in the docs folder (references/readme-and-contributing.md) | [Google style guide, READMEs](https://google.github.io/styleguide/docguide/READMEs.html) | 2026-12-16 |
| README short description is under 120 characters (references/readme-and-contributing.md) | [standard-readme spec](https://github.com/RichardLitt/standard-readme/blob/main/spec.md) | 2026-12-16 |
| A table of contents is optional for READMEs shorter than 100 lines (references/readme-and-contributing.md) | [standard-readme spec](https://github.com/RichardLitt/standard-readme/blob/main/spec.md) | 2026-12-16 |
| Install and usage are code blocks (references/readme-and-contributing.md; assets/readme-skeleton.md) | [standard-readme spec](https://github.com/RichardLitt/standard-readme/blob/main/spec.md) | 2026-12-16 |
| CONTRIBUTING.md is recognised in the root, docs or .github folder (references/readme-and-contributing.md) | [GitHub Docs, Setting guidelines for repository contributors](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/setting-guidelines-for-repository-contributors) | 2026-12-16 |
| Split by who reads and changes things together, not by line count; keep section numbers in file names (SKILL.md Rules) | house convention (PRINCIPLES §1.5) | 2026-12-16 |
| Paths are ASCII kebab-case and carry no version numbers (SKILL.md Rules) | house convention (PRINCIPLES §1.7) | 2026-12-16 |
| Generated files live in the generated folder under a fixed banner (SKILL.md Rules) | house convention (PRINCIPLES §1.6) | 2026-12-16 |
