# Versioning a project that is not a library

Semantic Versioning needs a declared public interface. For design, data and tooling projects the adapter lists what consumers depend on, for example: schemas and data shapes, stable ids, formula or rule registries, command-line flags, documented rules. Anything outside that list never forces a MAJOR bump.

## Deciding the bump
Walk the changes since the last release; the highest applicable level wins.

| Level | Typical changes (examples, not a fixed list) |
| :--- | :--- |
| MAJOR | Existing data, saves or integrations stop loading or change meaning; an id is renamed or removed; a core rule is replaced; a formula re-prices existing content. |
| MINOR | New content kind, system, check or schema field with a default; a new rule or threshold that existing data still satisfies. |
| PATCH | Numbers retuned inside the existing rules; text, documentation and inconsistency fixes; tooling that does not change outputs consumers read. |

## Before 1.0.0
Many projects stay 0.y.z until a public baseline exists. The adapter states the rule; the usual one is that MINOR may break the interface and MAJOR is reserved for 1.0.0, the baseline itself.

## Pre-release and build metadata
`0.9.0-beta.1` sorts below `0.9.0`; build metadata after `+` is ignored for ordering. The linter orders releases by these rules.

## When unsure
Choose the higher level and say why in the release commit message. A project that cannot name its public interface asks the owner once and records the answer in the adapter.
