# package-skills

## 繁體中文
可攜、通用的代理 skill（Agent Skills 規格），依用途分成頂層類別資料夾。專案細節不寫在 skill 裡，由使用專案的 `AGENTS.md` 與 `.agents/adapters/<skill>/adapter.md` 提供。

- `PRINCIPLES.md`：全 repo 共用的原則，設計與開發皆適用（安裝時複製到各 skill 的 `references/PRINCIPLES.md`）
- `design/`：一般設計工作 — `maintaining-changelog-roadmap`、`recording-decisions`、`keeping-docs-consistent`、`structuring-docs`
- `design/game/`：遊戲設計 — `tuning-balance-with-simulation`、`designing-data-driven-content`、`writing-game-copy`
- `development/`：軟體開發 — `guarding-repository`、`writing-engineering-records`、`working-on-windows`、`writing-agents-md`、`writing-skills`、`setting-up-project-env`、`posting-issues-and-prs`、`reviewing-dangerous-commands`, `writing-session-handoffs`, `starting-agent-ready-project`, `writing-weekly-reports`

安裝、驗證、更新、移除：請代理依 [INSTALL.md](INSTALL.md) 執行（也可直接用 `python scripts/install.py`）。撰寫規則見 [AGENTS.md](AGENTS.md)；檢查：`python scripts/validate.py`。

## English
Portable, generic skills for coding agents (Agent Skills specification), grouped in top-level category folders. Skills carry no project facts; the using project supplies them through its `AGENTS.md` and `.agents/adapters/<skill>/adapter.md`.

- `PRINCIPLES.md`: repository-wide principles for design and development work (the installer copies it into each skill as `references/PRINCIPLES.md`)
- `design/`: general design work: `maintaining-changelog-roadmap`, `recording-decisions`, `keeping-docs-consistent`, `structuring-docs`
- `design/game/`: game design: `tuning-balance-with-simulation`, `designing-data-driven-content`, `writing-game-copy`
- `development/`: software development: `guarding-repository`, `writing-engineering-records`, `working-on-windows`, `writing-agents-md`, `writing-skills`, `setting-up-project-env`, `posting-issues-and-prs`, `reviewing-dangerous-commands`, `writing-session-handoffs`, `starting-agent-ready-project`, `writing-weekly-reports`

Install, verify, update and uninstall: an agent follows [INSTALL.md](INSTALL.md) (or runs `python scripts/install.py`). Authoring rules: [AGENTS.md](AGENTS.md); check with `python scripts/validate.py`.
