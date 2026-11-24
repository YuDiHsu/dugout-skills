---
name: writing-game-copy
description: Drafts or reviews in-game text (quests, NPC lines, item, skill and title descriptions, UI strings) so it is tied to the game's lore, concrete, free of numbers, gender-neutral toward the player, culturally reviewed and not machine-sounding. Use before writing copy, when reviewing text that will land in game data or a copy folder, when a text lint fails, or when folklore, religion or a real-world source appears in a text.
---

# Writing game copy

Copy is tied to a concrete subject from the game's own lore, carries no numbers, addresses the player without assuming who they are, and survives the project's text lint and cultural review.

Principles relied on: [PRINCIPLES](references/PRINCIPLES.md) §1.2, §1.6, §4.4, §3.2.

## Project adapter
First read the adapter (default `.agents/adapters/writing-game-copy/adapter.md`, or the path this skill's AGENTS.md entry names) and every AGENTS.md from the project root down to the folders you will change; a harness that loads nested files lazily may not have loaded them yet. The adapter supplies the items under "Needs from the adapter". If an item is missing, discover it from the repository (manifests, scripts, existing docs); if it is still unknown, ask the user once and offer to record the answer in the adapter. Never invent a path or a command.

Needs from the adapter (template: `assets/adapter-template.md`):
- The language, register and voice; how the player is addressed.
- The sources of names and lore (data files, lore documents) and where copy lives.
- The anti-stock-phrase list (banned phrases and patterns), or where it is kept.
- Placeholder syntax and the rule for what a placeholder may contain.
- Words that imply mechanics the game does not have, and words reserved for specific mechanics.
- Cultural review: the topics that need review (religion, folklore, real places and people, gender, age) and the file where sourcing doubts are recorded.
- The lint and test commands that check text, and which rules they enforce.

## Steps
1. Gather the subject from the data and lore files. List at least two concrete images (an object, a place, a habit, a sound) that a sentence can be built on. No images, no sentence.
2. Draft: each line carries one concrete image tied to this subject. Numbers, levels and values never appear; they come from data at run time. Placeholders never contain numbers. Never describe behaviour the effects do not have.
3. Review ([references/review-checklist.md](references/review-checklist.md)): remove stock phrases from the adapter's list and any sentence that would fit another subject unchanged. When in doubt, cut. Read it aloud once; stiff or padded lines go.
4. Cultural pass ([references/cultural-review.md](references/cultural-review.md)): flag religion, folklore, real people and places, and gendered or aged wording. Record doubts in the sourcing file; do not hide them in the copy.
5. When the copy lands in data, run the adapter's lint and tests. Fix the text, not the lint.
6. Report: files changed, sentences cut and why, flags raised.

## Principles
Detail: [references/copy-principles.md](references/copy-principles.md).
- Concrete over general: an object, a place, a habit, not a mood word.
- Tied to lore: a line should not be movable to another character, item or skill unchanged.
- No numbers or units in text (digits, percentages, "two times"); numbers belong to data. Say what the thing does, not how much.
- No promises the effects do not keep; no behaviour the game cannot produce (position, blocking, hiding) unless the mechanic exists.
- Short. A line that survives deletion of its last clause should lose it.
- Consistent terms: one name per thing, as in the data; no synonyms for mechanics.

## Addressing the player
Neutral by default: no gendered pronouns or titles for the player, no age words in titles or names unless the lore demands and the adapter allows. Titles and class names describe a function or an identity in the world, not a body. Use the adapter's neutral forms (a role noun, a second-person form that has no gender in the language, or the player's name placeholder). Non-player characters may have gender when the lore does.

## Anti-stock-phrase
The adapter supplies the list of banned phrases and patterns (clichés, filler openers, machine-sounding rhythms). Machine-sounding signs: triple lists, balanced "not X but Y" lines, abstract nouns piled up, every line the same length, generic atmosphere with no object. Replace by naming the object. Do not add phrases to the list yourself; propose them to the owner.

## Cultural review flags
Raise a flag, in the sourcing file, for: real or lightly disguised religion and deities; folk beliefs and customs taken from a real culture; real people, places, institutions; ethnic or regional stereotypes; wording that reads differently across regional variants of the language. A flag asks the owner or reviewer; it does not block drafting. Details and the entry format: [references/cultural-review.md](references/cultural-review.md); example entry in `assets/sourcing-flag-entry.md`.

## Report back
Files changed, sentences cut and why, cultural flags raised (with their file and entry), lint and test commands with exit status, and anything the owner must decide.
