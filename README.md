# Dugout

*Where coding agents gear up, get the signs and hand off.*

[![CI](https://github.com/YuDiHsu/dugout-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/YuDiHsu/dugout-skills/actions/workflows/ci.yml)

[繁體中文](#繁體中文) · [English](#english) · [技能一覽 / Skills](#技能一覽--skills)

## 繁體中文
給 AI 程式代理用的一組技能（skills）。現在的模型已經很會寫程式，所以 Dugout 不教它怎麼做，只做三件事：

- **補上容易漏掉的地方**：危險指令先問你；提交前擋下密鑰、被刪掉的測試和被關掉的檢查；改了程式就提醒該更新哪些文件。
- **統一寫法**：不管用哪個代理、在哪個專案，文件、決策紀錄、CHANGELOG 和交接都用同一種寫法。
- **配合你的專案**：你的規則寫在自己的設定檔裡，更新技能時不會被蓋掉。

### 依你的專案調整
每個技能都分成兩部分：通用的流程由這裡更新，**你專案的規則**寫在專案裡的 adapter 檔（`.agents/adapters/<技能名稱>/adapter.md`）。

以危險指令審查為例，剛裝好時它不認識你的專案，會比較常問你。告訴它哪些環境是你的、哪些工具可以放心用，它就會少問；你也可以要求某些操作一定要先問：

| 代理要執行的指令 | 剛裝好 | 填好 adapter 後 |
|---|---|---|
| 清除自家工具的快取 | 問你 | 直接放行 |
| 刪除別的團隊環境裡的東西 | 問你 | 問你 |
| 部署到正式環境 | 直接放行 | 問你 |
| 強制推送到 `main` | 擋下 | 擋下，不能放寬 |

不用自己從頭寫：代理會依專案內容填好，找不到的才問你。

### 快速開始
先試用一個技能（需要 Node.js，在專案資料夾執行）：
```sh
npx skills add YuDiHsu/dugout-skills --skill <技能名稱>
```

要長期使用，就安裝到專案裡（需要 git 和 Python 3.9 以上）：
```sh
git clone https://github.com/YuDiHsu/dugout-skills.git
python dugout-skills/scripts/install.py project <專案路徑> --select design development
```
這會裝上全部通用技能；做遊戲的專案再加上 `design/game`。

然後對代理說：
- 新專案：「用 starting-agent-ready-project 幫這個專案設定好」
- 既有專案：「用 starting-agent-ready-project 稽核這個專案，只列落差，先不要改」

代理會先問你幾個問題，提出計畫，你同意後才動手。它也會問要「輕量」還是「完整」：小專案選輕量就好，整套測試要跑 5 分鐘以上再考慮完整，之後隨時能補。

### 支援的代理工具

| | omp | Claude Code | Codex |
|---|:-:|:-:|:-:|
| 技能 | ✓ | ✓ | ✓ |
| 提交與推送前的檢查 | ✓ | ✓ | ✓ |
| 危險指令審查 | ✓ | ✓ | ✓ * |
| 文件更新提醒 | ✓ | ✓ | ✓ * |

\* Codex 要先在 `/hooks` 信任這些 hook 才會生效，每次更新設定後要再信任一次。目前只在 Codex CLI 0.180.0 搭配模擬的模型測過，還沒用真的模型測。

技能的寫法不綁定特定模型。不過，會不會在對的時候用到對的技能，目前只用 Claude（Haiku 5.5）測過，還沒用 OpenAI 等其他模型測。

指令審查是輔助，不是沙箱，不能取代權限控管。

### 更多說明
- [GETTING-STARTED.md](GETTING-STARTED.md)：從頭到尾的步驟、會問的問題、對話範例
- [INSTALL.md](INSTALL.md)：安裝、更新、移除，以及各代理工具的設定
- [CHANGELOG.md](CHANGELOG.md)：每一版改了什麼
- [CONTRIBUTING.md](CONTRIBUTING.md)：參與貢獻
- [SECURITY.md](SECURITY.md)：回報安全問題

## English
A set of skills for AI coding agents. Today's models already write code well, so Dugout does not teach them how. It does three things:

- **Covers what agents tend to miss**: asks you before a dangerous command, stops secrets, deleted tests and switched-off checks before a commit, and says which documents a code change makes out of date.
- **Keeps one way of writing**: documents, decision records, changelogs and handoffs look the same whichever agent wrote them and in every project.
- **Fits your project**: your rules live in your own files, and updating a skill does not overwrite them.

### Fit it to your project
Every skill has two parts: the general procedure, which is updated here, and **your project's rules**, which you keep in an adapter file in the project (`.agents/adapters/<skill name>/adapter.md`).

Take the review of dangerous commands. Right after installing, it does not know your project and asks more often. Tell it which environments are yours and which tools are safe, and it asks less; you can also make it always ask about certain actions:

| The agent wants to | Just installed | With your adapter |
|---|---|---|
| Clear the cache of your own tool | asks you | runs |
| Delete something in another team's environment | asks you | asks you |
| Deploy to production | runs | asks you |
| Force-push to `main` | refused | refused; this cannot be relaxed |

You do not write it from scratch: the agent fills it in from your project and asks only about what it cannot find.

### Quick start
Try one skill (needs Node.js; run it in your project folder):
```sh
npx skills add YuDiHsu/dugout-skills --skill <skill name>
```

To keep using them, install into the project (needs git and Python 3.9 or later):
```sh
git clone https://github.com/YuDiHsu/dugout-skills.git
python dugout-skills/scripts/install.py project <project path> --select design development
```
This installs all the general skills; add `design/game` for a game project.

Then tell your agent:
- New project: "Use starting-agent-ready-project to set up this project"
- Existing project: "Use starting-agent-ready-project to audit this project; list the gaps and change nothing yet"

The agent asks a few questions, proposes a plan and starts only after you agree. It also asks whether you want a light or a full setup: light is right for a small project; consider full when the whole test suite takes 5 minutes or more. You can go from light to full later.

### Supported agents

| | omp | Claude Code | Codex |
|---|:-:|:-:|:-:|
| Skills | ✓ | ✓ | ✓ |
| Checks before commit and push | ✓ | ✓ | ✓ |
| Dangerous-command review | ✓ | ✓ | ✓ * |
| Document reminders | ✓ | ✓ | ✓ * |

\* In Codex the hooks work only after you trust them in `/hooks`, again after each change of the settings. Tested so far on Codex CLI 0.180.0 with a simulated model, not yet with a real one.

The skills are written for any model. Whether the right skill is picked at the right time has been tested only with Claude (Haiku 5.5) so far, not with OpenAI or other models.

Command review is an aid, not a sandbox, and does not replace access control.

### More
- [GETTING-STARTED.md](GETTING-STARTED.md): every step, the questions you will be asked, a sample conversation
- [INSTALL.md](INSTALL.md): install, update, remove, and settings for each agent
- [CHANGELOG.md](CHANGELOG.md): what changed in each version
- [CONTRIBUTING.md](CONTRIBUTING.md): how to contribute
- [SECURITY.md](SECURITY.md): report a security problem

## 技能一覽 / Skills

| 技能 Skill | 做什麼 | What it does |
| :-- | :-- | :-- |
| **專案起步 Getting set up** | | |
| [`starting-agent-ready-project`](development/starting-agent-ready-project/SKILL.md) | 設定新專案，或稽核既有專案 | Set up a new project or audit an existing one |
| [`setting-up-project-env`](development/setting-up-project-env/SKILL.md) | 建立和部署環境一致的開發環境 | Build a development environment that matches production |
| [`writing-agents-md`](development/writing-agents-md/SKILL.md) | 撰寫或精簡給代理看的 AGENTS.md | Write or trim AGENTS.md, the instructions agents read |
| [`working-on-windows`](development/working-on-windows/SKILL.md) | 避開 Windows 的常見陷阱，改善測試太慢 | Avoid common Windows traps and slow test runs |
| **安全與護欄 Safety** | | |
| [`reviewing-dangerous-commands`](development/reviewing-dangerous-commands/SKILL.md) | 審查代理要執行的指令，有風險的先問你 | Review commands before they run and ask you about risky ones |
| [`guarding-repository`](development/guarding-repository/SKILL.md) | 提交與推送前的檢查；多個代理共用目錄時不互相覆蓋 | Checks before commit and push; keeps agents in one folder from losing each other's edits |
| **測試 Tests** | | |
| [`writing-selectable-tests`](development/writing-selectable-tests/SKILL.md) | 只跑受影響的測試（適合整套測試很慢的專案） | Run only the affected tests (for projects with a slow suite) |
| [`checking-test-value`](development/checking-test-value/SKILL.md) | 找出永遠不會失敗、沒有作用的測試 | Find tests that can never fail |
| **文件與紀錄 Documents and records** | | |
| [`keeping-docs-consistent`](design/keeping-docs-consistent/SKILL.md) | 同一件事寫在多份文件時，一次改齊 | Change something written in several documents everywhere at once |
| [`structuring-docs`](design/structuring-docs/SKILL.md) | 決定文件放哪裡、怎麼拆分與命名 | Decide where documents live, how to split and name them |
| [`maintaining-changelog-roadmap`](design/maintaining-changelog-roadmap/SKILL.md) | 讓 CHANGELOG 和 ROADMAP 跟上進度 | Keep the changelog and roadmap up to date |
| [`recording-decisions`](design/recording-decisions/SKILL.md) | 記下重要決定和原因 | Record important decisions and why they were made |
| [`writing-engineering-records`](development/writing-engineering-records/SKILL.md) | 每個里程碑留一份有證據的紀錄 | Write an evidence-based record for each milestone |
| **協作 Working with others** | | |
| [`writing-session-handoffs`](development/writing-session-handoffs/SKILL.md) | 工作未完成時寫交接 | Hand over unfinished work |
| [`posting-issues-and-prs`](development/posting-issues-and-prs/SKILL.md) | 統一 issue 和 PR 的標題與標籤 | Give issues and pull requests consistent titles and labels |
| [`writing-weekly-reports`](development/writing-weekly-reports/SKILL.md) | 從工作紀錄整理出看得懂的週報 | Turn work history into a readable weekly report |
| [`writing-skills`](development/writing-skills/SKILL.md) | 撰寫或改善技能 | Write or improve a skill |
| **遊戲設計 Game design**（選裝 optional） | | |
| [`designing-data-driven-content`](design/game/designing-data-driven-content/SKILL.md) | 修改遊戲資料時，讓規則、資料與公式保持一致 | Keep rules, data and formulas in agreement when game content changes |
| [`tuning-balance-with-simulation`](design/game/tuning-balance-with-simulation/SKILL.md) | 用模擬調整遊戲平衡 | Tune game balance by simulation |
| [`writing-game-copy`](design/game/writing-game-copy/SKILL.md) | 撰寫與審查遊戲內文字 | Write and review in-game text |

## 授權 / Licence
[MIT](LICENSE)
