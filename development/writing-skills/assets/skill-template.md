---
name: <gerund-phrase-in-lowercase-hyphens>
description: "<What the skill does, starting with a verb>. Use when <situations, requests and files that should trigger it>."
---

# <Title>

<One or two lines: what this achieves and what an agent gets wrong without it.>

Principles relied on: <link to references/PRINCIPLES.md, written as a Markdown link> §<n.n>, §<n.n>.

## Project adapter
First read the adapter (default `.agents/adapters/<name>/adapter.md`, or the path this skill's AGENTS.md entry names) and each AGENTS.md from the project root down to the folders you will change that is not in your context yet (a harness may load nested files only later). If an item is missing, discover it from the repository; if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- <project fact this skill reads>

## Results
<Number these only when the order matters.>
- <What must be true when done>. Check: <how to see it>.

## What is easy to miss
- <The check, risk or later step an agent skips, and what happens then.>

## Rules
- <Boundary, with scope and reason.>

## Report back
<Evidence the agent returns: commands, exit status, files changed, what was not verified.>
