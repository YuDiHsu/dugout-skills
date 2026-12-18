# package-skills

[![CI](https://github.com/YuDiHsu/package-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/YuDiHsu/package-skills/actions/workflows/ci.yml)

## 繁體中文
可攜、通用的代理 skill（Agent Skills 規格），依用途分成頂層類別資料夾。專案細節不寫在 skill 裡，由使用專案的 `AGENTS.md` 與 `.agents/adapters/<skill>/adapter.md` 提供。

- `PRINCIPLES.md`：全 repo 共用的原則，設計與開發皆適用（安裝時複製到各 skill 的 `references/PRINCIPLES.md`）
- `design/`：一般設計工作 — `maintaining-changelog-roadmap`、`recording-decisions`、`keeping-docs-consistent`、`structuring-docs`
- `design/game/`：遊戲設計 — `tuning-balance-with-simulation`、`designing-data-driven-content`、`writing-game-copy`
- `development/`：軟體開發 — `guarding-repository`、`writing-engineering-records`、`working-on-windows`、`writing-agents-md`、`writing-skills`、`setting-up-project-env`、`posting-issues-and-prs`、`reviewing-dangerous-commands`, `writing-session-handoffs`, `starting-agent-ready-project`, `writing-weekly-reports`, `writing-selectable-tests`

安裝、驗證、更新、移除：請代理依 [INSTALL.md](INSTALL.md) 執行（也可直接用 `python scripts/install.py`）。撰寫規則見 [AGENTS.md](AGENTS.md)；檢查：`python scripts/validate.py`。

### 結構與選擇性安裝
- 核心層：`design/`（一般設計）與 `development/`（軟體開發）是通用技能，與任何領域無關，多數專案只需要這一層。
- 領域包：`design/game/` 是遊戲設計專用，只在做遊戲專案時才裝。
- 用 `--select` 只裝一層（群組名稱，或直接列技能名稱）：

```sh
python scripts/install.py project <專案路徑> --select design development   # 只裝核心層
python scripts/install.py project <專案路徑> --select design/game          # 只裝遊戲領域包
python scripts/install.py user --select writing-skills recording-decisions  # 只裝指定的技能
```

`--select design` 只含直接在 `design/` 下的技能，不含 `design/game/`；`python scripts/install.py list` 列出所有群組與技能。完整步驟見 [INSTALL.md](INSTALL.md)。

### 授權
MIT，見 [LICENSE](LICENSE)。

## English
Portable, generic skills for coding agents (Agent Skills specification), grouped in top-level category folders. Skills carry no project facts; the using project supplies them through its `AGENTS.md` and `.agents/adapters/<skill>/adapter.md`.

- `PRINCIPLES.md`: repository-wide principles for design and development work (the installer copies it into each skill as `references/PRINCIPLES.md`)
- `design/`: general design work: `maintaining-changelog-roadmap`, `recording-decisions`, `keeping-docs-consistent`, `structuring-docs`
- `design/game/`: game design: `tuning-balance-with-simulation`, `designing-data-driven-content`, `writing-game-copy`
- `development/`: software development: `guarding-repository`, `writing-engineering-records`, `working-on-windows`, `writing-agents-md`, `writing-skills`, `setting-up-project-env`, `posting-issues-and-prs`, `reviewing-dangerous-commands`, `writing-session-handoffs`, `starting-agent-ready-project`, `writing-weekly-reports`, `writing-selectable-tests`

Install, verify, update and uninstall: an agent follows [INSTALL.md](INSTALL.md) (or runs `python scripts/install.py`). Authoring rules: [AGENTS.md](AGENTS.md); check with `python scripts/validate.py`.

### Layout and installing one layer
- Core layer: `design/` (general design) and `development/` (software development) hold general-purpose skills that do not depend on any domain; most projects need only these.
- Domain pack: `design/game/` is for game design; install it only for a game project.
- Install one layer with `--select` (group names, or skill names directly):

```sh
python scripts/install.py project <project path> --select design development   # core layer only
python scripts/install.py project <project path> --select design/game           # game pack only
python scripts/install.py user --select writing-skills recording-decisions      # named skills only
```

`--select design` means the skills directly in `design/`, not those in `design/game/`; `python scripts/install.py list` shows every group and skill. All steps: [INSTALL.md](INSTALL.md).

### Licence
MIT, see [LICENSE](LICENSE).
