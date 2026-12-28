# Getting started

## 繁體中文
給人看的上手說明：用這些 skill 開始一個新專案，或檢查一個已經在跑的專案。你只需要裝好 skill、對代理說一句話、回答一張問卷、核准一份提案；其餘由代理依序完成。細節與命令見 [INSTALL.md](INSTALL.md)。

### 兩條路
- 新專案：代理讀取現況、問問卷、提出提案，你核准後才開始寫檔。
- 既有專案（稽核模式）：代理只讀取並列出落差，不改任何東西；你挑要補的項目，問卷只問那些項目需要的問題。

新專案：
```mermaid
flowchart LR
  A[安裝 skill] --> B[對代理說一句話]
  B --> C[唯讀探索]
  C --> D[問卷]
  D --> E[提案]
  E --> F{你核准?}
  F -- 否 --> E
  F -- 是 --> G[依序套用]
```

既有專案：
```mermaid
flowchart LR
  A[安裝 skill] --> B[對代理說一句話]
  B --> C[唯讀探索]
  C --> D[落差清單]
  D --> E[你挑要補的項目]
  E --> F[只問相關問題]
  F --> G[提案]
  G --> H{你核准?}
  H -- 是 --> I[由對應 skill 補上]
```

### 步驟
1. 安裝：請代理照 [INSTALL.md](INSTALL.md) 把 skill 釘進專案（專案層級是預設）。
2. 對代理說：新專案「用 starting-agent-ready-project 幫這個新專案設定好，讓代理能安全工作」；既有專案「用 starting-agent-ready-project 稽核這個專案，只列落差，先不要改」。
3. 唯讀探索：代理看語言、測試、CI、既有指示檔與 hook，列出每個事實出自哪個檔；環境檔只列名稱，不讀內容。
4. 問卷：一次問完（見下節）。每題都有預選的建議答案，也可以填別的，或選「還沒決定」。
5. 提案：代理把每條規則分類、列出要建立的檔案與 hook，在你核准前不寫任何東西。
6. 套用：核准後依固定順序逐一啟用 skill：開發環境與單一檢查命令、hook、測試選擇、測試價值檢查、AGENTS.md、命令審查、文件一致性、變更紀錄與路線圖、文件結構、決策紀錄。用不到的會略過並說明。順序與每步的完成條件見 [apply-order.md](development/starting-agent-ready-project/references/apply-order.md)；稽核模式見 [audit-mode.md](development/starting-agent-ready-project/references/audit-mode.md)。
7. 驗證：代理要拿出證據（檢查命令結束碼、壞輸入被 hook 擋下、好輸入通過）；沒跑的項目會標示未驗證。

### 問卷逐題說明
預設值與選項的正式文字只在 [questionnaire.md](development/starting-agent-ready-project/references/questionnaire.md)，這裡只說每題的用意；代理已能從專案看出的答案不會再問。
「還沒決定」的處理：只影響工具選項的題目，先用建議值並在路線圖記一筆待決；牽涉不可逆動作的題目（2、3），AGENTS.md 只寫成標示「暫定」的「先問再做」，不會變成硬規則；目前沒有任何東西依賴答案的題目則什麼都不寫，只在路線圖記一筆。之後你回答時，同一次變更把暫定標記換掉並關閉待決項。

#### Q1 誰是負責人
問：誰核准提案、合併與發佈。建議值通常對，因為此刻正在對話的人就是負責人。多人核准、或由某個角色把關時改選其他。選「還沒決定」：這次由目前的使用者代為核准，路線圖留一筆待決。

#### Q2 哪些資源屬於別人
問：共用的叢集、資料庫、儲存空間、別組的程式庫、正式環境等，代理不得碰。建議值是「這個專案與本機環境之外的一切，先問再動」，因為漏列的代價遠高於多問一次。確定全部都在本機時才選「沒有共用」；有明確清單就逐項寫。選「還沒決定」：保留安全預設，標示暫定。

#### Q3 哪些動作無法復原
問：做了就回不來的事，例如刪掉 git 以外的資料、強制推送、發佈、動到機密。建議清單涵蓋常見的幾項，增減都可以；多數專案保留預設再加上自己的特殊項目。選「還沒決定」：同 Q2，暫定且先問再做。

#### Q4 哪些代理工具會讀這個專案
問：有哪些工具（例如 omp、Claude Code、Codex、Cursor）要讀你的指示檔。建議值取自探索看到的資料夾與檔案，因為那就是實際在用的工具。之後要加工具，選了才會產生對應的匯入檔。選「還沒決定」：沿用探索結果，沒有線索就當 omp。

#### Q5 提交訊息的語言與格式
問：commit 訊息與變更紀錄怎麼寫。建議值跟著最近幾筆提交的一致風格，沒有就用最通行的格式，因為新規矩不該與歷史打架。團隊另有慣例時改選。選「還沒決定」：用建議值，路線圖記一筆。

#### Q6 推送前跑哪些測試、能等多久
問：提交只跑快速檢查；推送前要多嚴。建議值是只跑改動會影響的測試、控制在大約一分鐘，因為太慢會讓人想繞過 hook。想完全不在推送前跑測試、或每次都跑全套，或預算不同，改選其他。選「還沒決定」：用建議值，路線圖記一筆。

#### Q7 完整測試在哪裡跑
問：選出的測試之外，完整測試作為安全網在哪裡跑。建議值依探索結果：有 CI 就用 CI，沒有就用本機的替代方案。很少合併、多半在分支上工作的專案可選另一種；也可指定具體的 CI 工作或排程。各選項的正式定義在 `writing-selectable-tests`。選「還沒決定」：用建議值，路線圖記一筆。

#### Q8 會有多個代理同時改同一份工作目錄嗎
問：若會，提交時需要額外保護，避免別人的未提交修改被洗掉。建議值是「不會，每個代理用自己的工作樹」，這也是較安全的做法。確實共用一份目錄時才選「會」。選「還沒決定」：用建議值。

#### Q9 設定要多完整：輕量或完整
問：輕量是單一檢查命令、快速的提交前檢查、AGENTS.md，以及推送前跑整套測試；完整再加測試選擇與文件影響地圖。建議值看測試跑得多久與專案多大：小而快就輕量，慢或大才完整，因為選擇機制只在整套測試很慢時划算。之後隨時可以從輕量補成完整。選「還沒決定」：用建議值。選輕量時 Q6、Q7 會自動變成「推送前跑整套」與「CI 再跑一次的位置」。

| | 輕量 | 完整 |
|---|---|---|
| 適合 | 還沒有測試，或整套測試約 5 分鐘內跑完的小專案 | 整套測試要 5 分鐘以上，或較大的專案 |
| 單一檢查命令、提交前的快速檢查、AGENTS.md | ✓ | ✓ |
| 測試價值檢查、危險指令審查 | ✓ | ✓ |
| 推送前 | 跑整套測試 | 只跑受影響的測試，另外安排完整測試 |
| 文件影響地圖（改了什麼就提醒更新哪份文件） | 不裝，仍檢查連結與用詞 | ✓ |

#### Q10 要開啟代理工具內建的沙箱嗎
問：是否為這個專案開啟代理工具自己的沙箱，限制它執行的命令能寫到哪裡、能連到哪裡；這是命令審查之外的第二層，不取代審查，也不是安全邊界。只在用得到時才問：macOS、Linux 或 WSL 2 上的 Claude Code，以及 Codex。建議值：完整設定是「開啟，寫在專案檔」；輕量是「不動，維持工具現狀」，不增加任何工作。也可以改成只在各開發者自己的機器上開。選開啟：提案列出要改的設定檔與該裝的套件，可能有些命令之後要經你同意。選「還沒決定」：用建議值，路線圖記一筆。沙箱擋不到什麼見 [sandbox.md](development/starting-agent-ready-project/references/sandbox.md)。

另外，只有在一個無法從專案讀出、又會擋住計畫的事實時，代理才會再多問一題，例如程式實際跑在哪個環境。

### 怎麼看提案
提案把每條規則歸成六類之一，並附一行理由：
- 工具：能用工具強制的就交給工具（hook、lint、CI 檢查），不靠文字提醒。
- skill：多步驟的作法放進 skill，AGENTS.md 只列名稱與 adapter 路徑。
- 路徑規則：只在特定資料夾才適用的規則。
- 硬規則：絕不能碰的界線，會被編成每次都載入的規則檔。
- AGENTS.md：每個工作階段都該知道、但不屬於上面幾類的內容，保持簡短。
- 不寫：程式碼或文件已經顯示的事，不重複。

核准前檢查：
- 負責人、別人的資源、無法復原的動作是否正確；這三項是代理不該自己猜的。
- 硬規則是不是真的非守不可；多放會讓整份規則被忽略。
- 標「暫定」或「待決」的項目是否你能接受。
- 要建立的檔案與 hook、要釘的 skill 是否合理，輕量或完整是否適合專案現在的大小。
- 不同意就直接說要改哪裡，代理會改提案再給你看；核准前不會寫入。

### 設定完成之後
日常工作中，skill 依各自的描述自動觸發，你用平常的話說就行：
- 週報：「幫我寫這週的週報」→ `writing-weekly-reports`。
- 交接：「要換新的工作階段，寫交接」→ `writing-session-handoffs`。
- 決策：「我們決定改用 X，原因是…」→ `recording-decisions` 留一筆決策紀錄並更新相關文件。
- 發佈：「準備發佈，更新變更紀錄」→ `maintaining-changelog-roadmap`。
- 改了多份文件共有的規則或數字：→ `keeping-docs-consistent`。
- hook 擋下提交或推送：→ `guarding-repository`。
- 要新增一個 skill：→ `writing-skills`。
各 skill 的完整列表見 [README.md](README.md) 的技能一覽。

### 範例對話
> 你：用 starting-agent-ready-project 幫這個新專案設定好，讓代理能安全工作。
> 代理：已唯讀探索：Python 專案，有 `pyproject.toml` 與 uv 鎖定檔，尚無測試與 CI，最近 20 筆提交都是英文 Conventional Commits。我整理成一張表單，大部分題目已預選建議值，請確認。
> 你：（Q2 填「正式資料庫與共用儲存空間屬於別組，不可碰」，Q9 保持輕量，其餘照預設，Q5 選「還沒決定」。）
> 代理：提案如下：硬規則 2 條、AGENTS.md 一頁、hook 3 個、釘 6 個 skill；Q5 先用英文 Conventional Commits，路線圖記為待決。核准嗎？
> 你：核准。
> 代理：已依序套用；檢查命令結束碼 0；故意寫壞的提交訊息與假機密都被擋下，正常提交通過；未驗證：第二種代理工具。

## English
A walkthrough for people: start a new project with these skills, or audit one that already runs. You install the skills, say one sentence to the agent, answer one questionnaire and approve one proposal; the agent does the rest in order. Details and commands: [INSTALL.md](INSTALL.md).

### Two routes
- New project: the agent reads what exists, asks the questionnaire, proposes, and writes files only after you approve.
- Existing project (audit mode): the agent only reads and lists mismatches and changes nothing; you pick which gaps to close, and only the questions those gaps need are asked.

New project:
```mermaid
flowchart LR
  A[Install the skills] --> B[Say one sentence to the agent]
  B --> C[Read-only exploration]
  C --> D[Questionnaire]
  D --> E[Proposal]
  E --> F{You approve?}
  F -- no --> E
  F -- yes --> G[Apply in order]
```

Existing project:
```mermaid
flowchart LR
  A[Install the skills] --> B[Say one sentence to the agent]
  B --> C[Read-only exploration]
  C --> D[List of mismatches]
  D --> E[You pick the gaps to close]
  E --> F[Only the related questions]
  F --> G[Proposal]
  G --> H{You approve?}
  H -- yes --> I[Owning skill closes each gap]
```

### Steps
1. Install: ask the agent to follow [INSTALL.md](INSTALL.md) and pin the skills into the project (the project level is the default).
2. Say, for a new project: "Use starting-agent-ready-project to set this new project up so agents can work in it safely." For an existing one: "Use starting-agent-ready-project to audit this project; list the gaps and change nothing yet."
3. Read-only exploration: the agent looks at languages, tests, CI, existing instruction files and hooks, and lists each fact with the file it came from; environment files are named, never read.
4. Questionnaire: asked once (next section). Every question has a recommended answer preselected, a free-text answer, and "Not decided yet".
5. Proposal: the agent classifies every rule and lists the files and hooks it would create. Nothing is written before you approve.
6. Apply: after approval the skills run in a fixed order: environment and one check command, hooks, test selection, test-value check, AGENTS.md, command review, docs consistency, changelog and roadmap, docs structure, decision records. A skill the plan does not need is skipped and named. The order and each step's done-condition: [apply-order.md](development/starting-agent-ready-project/references/apply-order.md); audit mode: [audit-mode.md](development/starting-agent-ready-project/references/audit-mode.md).
7. Verify: the agent shows evidence (check command exit status, a bad input refused by a hook, a good one accepted); what it could not run is marked not verified.

### The questionnaire, question by question
The exact defaults and options live only in [questionnaire.md](development/starting-agent-ready-project/references/questionnaire.md); this section explains what each question is for. A question the repository already answers is not asked.
What "Not decided yet" does: for a question that only sets a tool option, the default is used and the roadmap lists an open choice; for one that guards something irreversible (2 and 3), AGENTS.md carries only a `provisional` ask-before line, never a hard rule; where nothing depends on the answer yet, nothing is written except the roadmap line. When you answer later, the same change replaces the marker and closes the item.

#### Q1 Who is the owner
Asks who approves proposals, merges and releases. The default is usually right because the person in the session is the owner. Pick another when several people approve or a role gates releases. Undecided: the session user approves for this start and the roadmap keeps an open decision.

#### Q2 Which resources belong to others
Asks for shared clusters, databases, storage, other teams' repositories or production that the agent must not touch. The default is everything outside this repository and the local environment, ask first, because a missed item costs far more than an extra question. Choose "nothing shared" only when all of it is local; name the items when you know them. Undecided: the safe default stays, marked provisional.

#### Q3 Which actions cannot be undone
Asks for the things that cannot be taken back, such as deleting data outside git, force-pushing, publishing or touching secrets. The default list covers the usual ones; add your own and remove what truly does not apply. Undecided: same as Q2, provisional and ask-before.

#### Q4 Which agent tools read this project
Asks which tools (for example omp, Claude Code, Codex, Cursor) read your instruction files. The default comes from the folders and files exploration found, because that is what is in use. Add a tool and its import file is generated. Undecided: what exploration found, or omp when there is no clue.

#### Q5 Commit language and format
Asks how commit messages and the changelog are written. The default follows the recent commits when they are consistent, so the new rule does not fight history. Choose another when your team has a convention. Undecided: the default is used and the roadmap notes it.

#### Q6 Tests before a push, and the time you accept
Asks how strict the pre-push step is; a commit runs only fast checks. The default runs just the tests the change needs within about a minute, because a slow hook gets bypassed. Pick no pre-push tests, the full suite, or another budget when that fits better. Undecided: the default is used and the roadmap notes it.

#### Q7 Where the full suite runs
Asks where the whole suite runs as the safety net behind the selected tests. The default follows what exploration found: CI if there is one, a local substitute if not. A project that works on branches and merges rarely may prefer another option, or name a CI job or a schedule. The formal definition of each option is in `writing-selectable-tests`. Undecided: the default is used and the roadmap notes it.

#### Q8 Several agents in one checkout
Asks whether several agents will edit the same working folder at once; if so, commits need extra protection so no one's uncommitted edits are lost. The default is no, each agent in its own worktree, which is also the safer way. Say yes only when a folder is really shared. Undecided: the default.

#### Q9 How much setup: light or full
Light is one check command, fast pre-commit checks, AGENTS.md and a whole-suite run before a push; full adds test selection and the docs-impact map. The default depends on how long the suite takes and how big the project is: small and fast is light, slow or large is full, because selection only pays when the suite is slow. A light project can become full later. Undecided: the default. With light, Q6 and Q7 become "the whole suite before a push" and "where it runs again (CI)".

| | Light | Full |
|---|---|---|
| Fits | no tests yet, or a small project whose whole suite runs in under about 5 minutes | a suite of 5 minutes or more, or a larger project |
| One check command, fast pre-commit checks, AGENTS.md | yes | yes |
| Test-value check, danger review | yes | yes |
| Before a push | the whole suite | only the affected tests, with a full run elsewhere |
| Docs-impact map (which documents a change must update) | no; links and terms are still checked | yes |

#### Q10 The agent tool's built-in sandbox
Asks whether to turn on the agent tool's own sandbox for this project, which limits where the commands it runs can write and connect. It is a second layer beside command review, not a replacement, and not a security boundary. It is asked only where it exists: Claude Code on macOS, Linux or WSL 2, and Codex. The default for a full setup is yes, set in the project file; for a light one it is to leave the tool as it is, which adds no work. You can also choose each developer's own machine only. Yes: the proposal lists the settings file and any packages to install, and some commands may then need your approval. Undecided: the default is used and the roadmap notes it. What the sandbox does not cover: [sandbox.md](development/starting-agent-ready-project/references/sandbox.md).

One more question appears only for a blocking fact that cannot be read, such as which environment the code runs in.

### Reading the proposal
The proposal puts every rule in one of six classes, with a one-line reason:
- Tool: what a tool can enforce (hook, linter, CI check) goes to the tool, not to a sentence.
- Skill: a multi-step method lives in a skill; AGENTS.md only names it and its adapter path.
- Path rule: a rule that applies to one folder only.
- Hard rule: a boundary that must never be crossed; it is compiled into a rules file loaded every time.
- AGENTS.md: what every session must know and no other class fits; kept short.
- Nothing: what the code or the docs already show is not repeated.

Check before approving:
- The owner, the resources of others and the irreversible actions are right; the agent must never guess these three.
- Each hard rule is really a must; too many make the whole file ignored.
- You can live with every item marked provisional or open.
- The files, hooks and pinned skills make sense, and light or full fits the project's size today.
- If not, say what to change; the agent revises the proposal and shows it again, and still writes nothing.

### After setup
In daily work the skills trigger by their descriptions; say what you want in plain words:
- Weekly report: "Write my report for this week" -> `writing-weekly-reports`.
- Handoff: "I am starting a new session, write the handoff" -> `writing-session-handoffs`.
- Decisions: "We decided to use X because ..." -> `recording-decisions` writes a decision record and updates what it affects.
- Release: "Prepare a release and update the changelog" -> `maintaining-changelog-roadmap`.
- A rule or number written in several documents changed -> `keeping-docs-consistent`.
- A hook refused a commit or a push -> `guarding-repository`.
- A new skill is needed -> `writing-skills`.
The full list is under Skills in [README.md](README.md).

### An example exchange
> You: Use starting-agent-ready-project to set this new project up so agents can work in it safely.
> Agent: Read-only exploration done: a Python project with `pyproject.toml` and a uv lock file, no tests or CI yet, the last 20 commits are English Conventional Commits. I put everything in one form with the recommended answers preselected; please check it.
> You: (Q2: "the production database and the shared storage belong to another team, never touch"; Q9 stays light; Q5 "Not decided yet"; the rest as preselected.)
> Agent: Proposal: 2 hard rules, a one-page AGENTS.md, 3 hooks, 6 skills pinned. Q5 uses English Conventional Commits for now and sits in the roadmap as open. Approve?
> You: Approved.
> Agent: Applied in order; the check command exits 0; a bad commit message and a fake secret were refused and a good commit accepted. Not verified: a second agent tool.
