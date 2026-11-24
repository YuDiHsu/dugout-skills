# package-skills

## 繁體中文
可攜、通用的「設計用」代理 skill（Agent Skills 規格）。專案細節不寫在 skill 裡，由使用專案的 `AGENTS.md` 與 `.agents/adapters/<skill>/adapter.md` 提供。

- `design/`：一般設計工作 — `maintaining-changelog-roadmap`、`recording-decisions`、`keeping-docs-consistent`、`structuring-docs`
- `design/game/`：遊戲設計 — `tuning-balance-with-simulation`、`designing-data-driven-content`、`writing-game-copy`
- `design/PRINCIPLES.md`：所有 skill 共用的原則（安裝時複製到各 skill 的 `references/PRINCIPLES.md`）

安裝、驗證、更新、移除：請代理依 [INSTALL.md](INSTALL.md) 執行（也可直接用 `python scripts/install.py`）。撰寫規則見 [AGENTS.md](AGENTS.md)；檢查：`python scripts/validate.py`。

## English
Portable, generic design skills for coding agents (Agent Skills specification). Skills carry no project facts; the using project supplies them through its `AGENTS.md` and `.agents/adapters/<skill>/adapter.md`.

- `design/`: general design work: `maintaining-changelog-roadmap`, `recording-decisions`, `keeping-docs-consistent`, `structuring-docs`
- `design/game/`: game design: `tuning-balance-with-simulation`, `designing-data-driven-content`, `writing-game-copy`
- `design/PRINCIPLES.md`: shared principles every skill cites (the installer copies it into each skill as `references/PRINCIPLES.md`)

Install, verify, update and uninstall: an agent follows [INSTALL.md](INSTALL.md) (or runs `python scripts/install.py`). Authoring rules: [AGENTS.md](AGENTS.md); check with `python scripts/validate.py`.
