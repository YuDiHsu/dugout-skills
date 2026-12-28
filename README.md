# Dugout

*Where coding agents gear up, get the signs and hand off.* Repository `dugout-skills` (called `package-skills` before 0.8.6).

[![CI](https://github.com/YuDiHsu/dugout-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/YuDiHsu/dugout-skills/actions/workflows/ci.yml)

## 繁體中文
可攜、通用的代理 skill（Agent Skills 規格），依用途分成頂層類別資料夾。專案細節不寫在 skill 裡，由使用專案的 `AGENTS.md` 與 `.agents/adapters/<skill>/adapter.md` 提供。

- `PRINCIPLES.md`：全 repo 共用的原則，設計與開發皆適用（各 skill 的 `references/PRINCIPLES.md` 是它的副本）
- `design/`（一般設計）、`design/game/`（遊戲設計）、`development/`（軟體開發）：每個技能做什麼、何時用，見文末「技能導覽 / Skill guide」

安裝、驗證、更新、移除：請代理依 [INSTALL.md](INSTALL.md) 執行（也可直接用 `python scripts/install.py`）。參與貢獻見 [CONTRIBUTING.md](CONTRIBUTING.md)，撰寫規則見 [AGENTS.md](AGENTS.md)；檢查：`python scripts/run_checks.py`。

### 快速開始
想先試用一個技能（需要 Node.js，在專案資料夾執行）：
```sh
npx skills add YuDiHsu/dugout-skills --skill <技能名稱>
```
正式專案請用安裝程式：它會釘選版本、管理 hook 腳本的副本，並能用 `verify` 檢查是否被改動。
```sh
git clone https://github.com/YuDiHsu/dugout-skills.git <REPO>
python <REPO>/scripts/install.py project <專案路徑>
```
對代理說：新專案「用 starting-agent-ready-project 幫這個新專案設定好，讓代理能安全工作」；既有專案「用 starting-agent-ready-project 稽核這個專案，只列落差，先不要改」。完整的步驟、問卷與範例：[GETTING-STARTED.md](GETTING-STARTED.md)。

#### 輕量版與完整版
設定專案時，代理會問你要哪一種，並依專案大小給建議；直接說「用輕量版設定」也可以。

| | 輕量版 | 完整版 |
|---|---|---|
| 適合 | 還沒有測試，或整套測試約 5 分鐘內跑完的小專案 | 整套測試要 5 分鐘以上，或較大的專案 |
| 單一檢查命令、提交前的快速檢查、AGENTS.md | ✓ | ✓ |
| 測試價值檢查、危險指令審查 | ✓ | ✓ |
| 推送前 | 跑整套測試 | 只跑受影響的測試，另外安排完整測試 |
| 測試選擇（`writing-selectable-tests`） | 不裝 | ✓ |
| 文件影響地圖（改了什麼就提醒更新哪份文件） | 不裝，仍檢查連結與用詞 | ✓ |

兩者用的是同一套技能，差別只在裝多少；之後隨時可以從輕量版補成完整版。只想用一兩個技能時不必做這些設定，用上面的 `npx` 指令即可。

### 可攜性的現況
技能格式（Agent Skills 規格）是可攜的，自動化以 omp 與 Claude Code 為目標：`install.py --agent <id>|all`（可用的代理環境 id 來自登錄檔 `scripts/harnesses.json`，目前是 omp、claude 與 codex；Claude Code 的技能資料夾是 `.claude/skills`）、專案宣告後才由 AGENTS.md 產生的 import-only `CLAUDE.md`、`.claude/rules/` 規則，以及文件影響提醒的 Stop hook。`reviewing-dangerous-commands` 的 danger review 兩邊都有（omp 擴充、Claude Code hook）；例外是由 AGENTS.md 編譯出 `.omp/RULES.md` 的流程，以及用模型驗證觸發的 `scripts/check_triggers.py --model-cmd`（範例指令為 omp）也以 omp 為準。Claude Code 的做法見 [INSTALL.md](INSTALL.md) 第 7 節；Claude Code 的部分已在真實的 Claude Code 2.1.353（Windows，2026-12-21）上檢查過，尚未驗證的三點列在 [claude-code.md](development/reviewing-dangerous-commands/references/claude-code.md)；新增代理環境只需在登錄檔加一筆（第 7 節）；Gemini CLI 的項目尚未做，列在 [ROADMAP.md](ROADMAP.md)。

Codex CLI 會讀取預設的 `.agents/skills/`（需 0.95.0 以上）：用 `install.py ... --agent codex` 安裝，也會記錄在 lock 裡並檢查指示檔大小上限（做法見 [INSTALL.md](INSTALL.md) 第 7 節）。Codex 0.176.0 起預設只把技能名稱與位置交給模型，不指名時較不容易被選到。本版沒有實際跑過 Codex。外部使用者以 v0.8.7 在小型測試專案實測（2026-12-24）：20 個技能都能載入，實際執行的三個（`checking-test-value`、`keeping-docs-consistent`、`starting-agent-ready-project`）都完成工作，其餘尚未執行。**Codex 上沒有危險指令審查，也沒有文件影響提醒**：兩者依賴的 hook 目前只有 omp 與 Claude Code 版本；git hook 的用法相同。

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

- `PRINCIPLES.md`: repository-wide principles for design and development work (each skill carries a copy as `references/PRINCIPLES.md`)
- `design/` (general design), `design/game/` (game design), `development/` (software development): what each skill does and when to use it is in "技能導覽 / Skill guide" at the end

Install, verify, update and uninstall: an agent follows [INSTALL.md](INSTALL.md) (or runs `python scripts/install.py`). Contributing: [CONTRIBUTING.md](CONTRIBUTING.md); authoring rules: [AGENTS.md](AGENTS.md); check with `python scripts/run_checks.py`.

### Getting started
To try one skill (needs Node.js; run it in the project folder):
```sh
npx skills add YuDiHsu/dugout-skills --skill <skill name>
```
For a project you keep, use the installer: it pins the version, manages the copies of hook scripts and can `verify` that nothing was changed.
```sh
git clone https://github.com/YuDiHsu/dugout-skills.git <REPO>
python <REPO>/scripts/install.py project <project path>
```
Then tell the agent: for a new project "Use starting-agent-ready-project to set this new project up so agents can work in it safely"; for an existing one "Use starting-agent-ready-project to audit this project; list the gaps and change nothing yet". Steps, questionnaire and an example: [GETTING-STARTED.md](GETTING-STARTED.md).

#### Light and full setup
During setup the agent asks which one you want and recommends one from the size of the project; you can also just say "set it up light".

| | Light | Full |
|---|---|---|
| Fits | no tests yet, or a small project whose whole suite runs in under about 5 minutes | a suite of 5 minutes or more, or a larger project |
| One check command, fast pre-commit checks, AGENTS.md | yes | yes |
| Test-value check, danger review | yes | yes |
| Before a push | the whole suite | only the affected tests, with a full run elsewhere |
| Test selection (`writing-selectable-tests`) | no | yes |
| Docs-impact map (which documents a change must update) | no; links and terms are still checked | yes |

Both use the same skills; only how much is applied differs, and a light project can become full later. To use only one or two skills you need neither: the `npx` command above is enough.

### How portable it is today
The skill format (the Agent Skills specification) is portable, and the automation targets omp and Claude Code: `install.py --agent <id>|all` (the ids are the entries of the harness registry `scripts/harnesses.json`, today omp, claude and codex; Claude Code's skills folder is `.claude/skills`), import-only `CLAUDE.md` files generated from AGENTS.md only when the project declares Claude Code, `.claude/rules/` rules, and a Stop hook for the docs-impact reminder. The danger review of `reviewing-dangerous-commands` exists for both (an omp extension and a Claude Code hook); the compile step from AGENTS.md to `.omp/RULES.md` and the model trigger evals (`scripts/check_triggers.py --model-cmd`, whose documented command is omp) stay omp. How to use Claude Code is in [INSTALL.md](INSTALL.md), section 7; a new harness is a registry entry (section 7); the Gemini CLI entry is not built yet and is in [ROADMAP.md](ROADMAP.md). The Claude Code parts were checked on a live Claude Code 2.1.353 (Windows, 2026-12-21); the three points still unverified are listed in [claude-code.md](development/reviewing-dangerous-commands/references/claude-code.md).

Codex CLI (0.95.0 or later) reads the default `.agents/skills/` folder: `install.py ... --agent codex` installs there, records it in the lock and lets `check_targets.py` hold the instruction files to Codex's size cap ([INSTALL.md](INSTALL.md), section 7). Since 0.176.0 Codex gives the model only skill names and locations by default, so a skill is less likely to be picked unless you name it. No live Codex session was run for this version. An outside user tried v0.8.7 in a small test project (2026-12-24): all 20 skills loaded and the three that were run (`checking-test-value`, `keeping-docs-consistent`, `starting-agent-ready-project`) did their job; the others were not run. **There is no danger review and no docs-impact reminder in Codex**: both need hooks that exist only for omp and Claude Code; git hooks work the same.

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

## 技能導覽 / Skill guide
每個技能一列：用途與使用時機（中文、English）。代理依各 `SKILL.md` 的 `description` 決定何時載入；本表給人瀏覽，`scripts/validate.py` 檢查表中技能與 repo 一致。
One row per skill: what it does and when to use it. Agents load a skill by its `SKILL.md` `description`; this table is for people, and `scripts/validate.py` checks that it lists exactly the skills in the repository.

| 技能 Skill | 用途與時機 | Purpose and when |
| :-- | :-- | :-- |
| **`design/`** | | |
| [`keeping-docs-consistent`](design/keeping-docs-consistent/SKILL.md) | 同一規則、數字或名稱寫在多份文件時，一次改齊不留矛盾，安全淘汰舊詞；改名、搬檔或改多份文件時用 | Change a rule, number or name written in several documents without contradictions, and retire old terms; use for edits that touch more than one document, renames and moves |
| [`maintaining-changelog-roadmap`](design/maintaining-changelog-roadmap/SKILL.md) | 讓 CHANGELOG 與 ROADMAP 跟上工作並檢查格式；改變行為的 commit 前、規劃與發版時用 | Keep CHANGELOG and ROADMAP in step with the work and lint both; use before a behaviour-changing commit, when planning, and when cutting a release |
| [`recording-decisions`](design/recording-decisions/SKILL.md) | 把負責人對產品或系統的決定寫成不可變的決策紀錄，並更新受影響之處；負責人做出或改變決定時用 | Record an owner's decision about the product as an immutable decision record and update what it affects; use when a decision is made, changed or asked about |
| [`structuring-docs`](design/structuring-docs/SKILL.md) | 決定文件放哪、怎麼拆分與命名，README 與 CONTRIBUTING 怎麼寫；新主題要安家或文件混雜時用 | Decide where a document lives, how the tree is split and named, and what goes in README and CONTRIBUTING; use when a topic needs a home or a file mixes readers |
| **`design/game/`** | | |
| [`designing-data-driven-content`](design/game/designing-data-driven-content/SKILL.md) | 修改由規則文件、資料檔、公式與產生器共同定義的遊戲內容，各層保持一致；改遊戲資料或 schema 時用 | Change game content defined across rule documents, data files, formulas and generators, keeping all layers in agreement |
| [`tuning-balance-with-simulation`](design/game/tuning-balance-with-simulation/SKILL.md) | 用模擬器而非手算檢查與調整平衡；改任何平衡數值或讀平衡報告時用 | Check and tune game balance with a simulator instead of hand calculation; use when any balance number changes |
| [`writing-game-copy`](design/game/writing-game-copy/SKILL.md) | 撰寫或審查遊戲內文字，貼合世界觀、具體、性別中立並經文化審查；寫或審文案時用 | Draft or review in-game text that fits the lore, is concrete, gender-neutral and culturally reviewed |
| **`development/`** | | |
| [`checking-test-value`](development/checking-test-value/SKILL.md) | 找出無法失敗、護不住行為的測試（斷言常數、搜尋原始碼文字），附只會變小的基準檔；審查或撰寫測試、接進 pre-commit 時用 | Find tests that cannot fail (an assert on a constant, a literal searched in source text) with a baseline that only shrinks; use when reviewing or writing tests |
| [`guarding-repository`](development/guarding-repository/SKILL.md) | 用工具強制的護欄：commit 與 push hook、密鑰與授權檢查、共用工作目錄的 snapshot hook、伺服器端保護；設定或調整 hook 時用 | Guard rails enforced by tools: commit and push hooks, secret and licence checks, a snapshot hook for shared working trees, server-side protection |
| [`posting-issues-and-prs`](development/posting-issues-and-prs/SKILL.md) | issue 與 PR 的標題與標籤慣例，先看目標 repo 既有慣例；開或改 issue、PR 前用 | One title and label convention for issues and pull requests, after surveying the target repository; use before opening or relabelling one |
| [`reviewing-dangerous-commands`](development/reviewing-dangerous-commands/SKILL.md) | 審查代理將執行的指令：放行、交判定模型、問負責人或擋下（輔助審查層，不是沙箱或安全邊界）；設定或調整指令審查時用 | Review the commands an agent is about to run: allow, judge, ask the owner or block (an assistive layer, not a sandbox or a security boundary); use when setting up or tuning command review |
| [`setting-up-project-env`](development/setting-up-project-env/SKILL.md) | 建立與部署環境一致、可重現的開發環境：版本、套件管理、lint 與 format；新專案或升級版本時用 | Set up a reproducible environment that matches the deployment target: versions, one package manager, lint and format |
| [`starting-agent-ready-project`](development/starting-agent-ready-project/SKILL.md) | 新專案起步或既有專案稽核，讓代理第一天就能安全工作：問卷、提案、依序套用其他技能 | Start a new project or audit an existing one so agents can work safely from day one: questionnaire, proposal, then the other skills in order |
| [`working-on-windows`](development/working-on-windows/SKILL.md) | 避開 Windows 上的常見陷阱：PowerShell、編碼、Python stub、路徑與換行；在 Windows 下執行指令或寫腳本時用 | Avoid common Windows traps: PowerShell, encodings, the Python stub, paths and line endings |
| [`writing-agents-md`](development/writing-agents-md/SKILL.md) | 撰寫或審查 AGENTS.md：放什麼、刪什麼、規則該放哪一層；建立、修改或檔案膨脹時用 | Write or review AGENTS.md: what to include, what to cut, where each rule belongs |
| [`writing-engineering-records`](development/writing-engineering-records/SKILL.md) | 每個里程碑一份有證據的工程紀錄，含驗收、限制與待辦追蹤；步驟完成時用 | One evidence-based engineering record per milestone step, with acceptance, limits and tracked follow-ups |
| [`writing-selectable-tests`](development/writing-selectable-tests/SKILL.md) | 記錄每個測試實際碰過的檔案，只跑改動影響到的測試，全套測試當安全網；寫測試或設定測試選擇時用（全套只要幾分鐘的專案不需要） | Run only the tests a change can affect, from a record of what each test touched, with the full suite as the safety net (not needed when the whole suite runs in a few minutes) |
| [`writing-session-handoffs`](development/writing-session-handoffs/SKILL.md) | 工作未完成時寫簡短交接，讓下一個 session 或代理接手；重開 session 或交接時用 | A short handoff for work still in flight, so another session or agent can continue |
| [`writing-skills`](development/writing-skills/SKILL.md) | 撰寫、通用化或審查可攜技能：命名、description、結構、驗證；建立或修改技能時用 | Write, generalise or review a portable skill: naming, description, structure, validation |
| [`writing-weekly-reports`](development/writing-weekly-reports/SKILL.md) | 從 commit 與 session 紀錄整理週報，用白話依日期與主題分組；要寫週報或工作摘要時用 | A weekly or period work report from commits and session history, in plain words grouped by date and topic |
