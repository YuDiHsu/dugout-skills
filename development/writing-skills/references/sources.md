# Sources

Maintainer file, not linked from SKILL.md (PRINCIPLES §5). When a source changes, update the claim and its date together; remove or rewrite a claim its source no longer supports. `Checked` is the date the claim was last verified against the source, or `unverified`.

| Claim | Source | Checked |
| :--- | :--- | :--- |
| `name` is at most 64 characters of lowercase letters, digits and single hyphens and equals the folder name (SKILL.md Write it 1; PRINCIPLES §3.3) | [Agent Skills specification](https://agentskills.io/specification) | 2026-12-16 |
| `description` is at most 1024 characters and says what the skill does and when to use it (SKILL.md Write it 2; PRINCIPLES §3.3) | [Agent Skills specification](https://agentskills.io/specification) | 2026-12-16 |
| Keep the SKILL.md body under 500 lines and move detail to separate files (SKILL.md Write it 4; PRINCIPLES §3.3) | [Agent Skills specification](https://agentskills.io/specification) | 2026-12-16 |
| References are one level deep from SKILL.md (SKILL.md Write it 4; references/skill-anatomy.md) | [Agent Skills specification](https://agentskills.io/specification) | 2026-12-16 |
| Progressive loading: name and description always, body on activation, other files on demand (SKILL.md intro) | [Agent Skills specification](https://agentskills.io/specification) | 2026-12-16 |
| Progressive disclosure keeps only relevant content in the context window (SKILL.md intro) | [Anthropic, Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) | 2026-12-16 |
| Nested references can be read only partly, so keep them one level deep (references/skill-anatomy.md) | [Anthropic, Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 2026-12-16 |
| Write the description in the third person, with what and when (SKILL.md Write it 2; references/skill-anatomy.md Description) | [Anthropic, Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 2026-12-16 |
| Name a skill with a gerund phrase (SKILL.md Write it 1) | [Anthropic, Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 2026-12-16 |
| Build evaluations before extensive documentation and test the skill on real tasks (SKILL.md Check it 3 and 4) | [Anthropic, Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 2026-12-16 |
| Project-level skills override user-level skills of the same name; `.agents/skills/` is the cross-client project path (PRINCIPLES §3.4; INSTALL.md) | [Agent Skills, Adding skills support](https://agentskills.io/client-implementation/adding-skills-support) | 2026-12-16 |
| Bundled scripts name their text encoding because Python's default is the locale encoding until 3.15 (SKILL.md Write it 6; PRINCIPLES §3.5) | [PEP 597, Add optional EncodingWarning](https://peps.python.org/pep-0597/) | 2026-12-16 |
| Claude Code skills follow the Agent Skills open standard (SKILL.md intro) | [Claude Code, Skills](https://code.claude.com/docs/en/skills) | 2026-12-16 |
| Evaluate a skill by running the agent on representative tasks without the skill, measuring that baseline, then running with it and comparing (references/skill-anatomy.md, Task evals) | [Anthropic, Skill authoring best practices, Build evaluations first](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 2026-12-19 |
| A task eval uses a small fixture, a harmless prompt, deterministic checks of the result and a solution that proves the checks can fail and pass (references/skill-anatomy.md, Task evals) | house convention (PRINCIPLES §3.6) | 2026-12-19 |
| Trigger evals (5-8 should-trigger and 3-5 near-miss requests) ranked lexically are a cheap proxy for description quality (SKILL.md Check it 3; references/skill-anatomy.md) | house convention (PRINCIPLES §3.6) | 2026-12-16 |
| Assume the model is already capable and add only context it does not have (SKILL.md Decide first; PRINCIPLES §3.7) | [Anthropic, Skill authoring best practices, Concise is key](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 2026-12-29 |
| Give exact steps where a task is fragile or must be consistent, and only direction where many ways work (SKILL.md Write it 3; PRINCIPLES §3.7) | [Anthropic, Skill authoring best practices, Set appropriate degrees of freedom](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 2026-12-29 |
| A skill is generic by default; one with nothing left after its project's names are removed stays in that project (SKILL.md Decide first) | house convention (PRINCIPLES §3.2) | 2026-12-29 |
| Project facts move to an adapter; a pinned copy is never edited in the project (SKILL.md Write it, Revise it) | house convention (PRINCIPLES §3.2) | 2026-12-16 |
| A file list for the project's own copies cannot go in the front matter, whose only fields are name, description, license, compatibility, metadata (string keys to string values) and allowed-tools; a skill folder may hold any other files, so the list is a separate `vendor.json` (references/skill-anatomy.md, Scripts) | [Agent Skills, Specification](https://agentskills.io/specification) | 2026-12-19 |
