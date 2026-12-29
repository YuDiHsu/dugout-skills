# Security

[繁體中文](#繁體中文) · [English](#english)

## 繁體中文
**請不要用公開的 issue 回報安全問題。** 請到 [Security 頁面](https://github.com/YuDiHsu/dugout-skills/security/advisories/new) 私下回報，只有維護者看得到。

請附上：
- 版本，以及使用的代理工具（omp、Claude Code 或 Codex）和它的版本
- 重現步驟，或實際執行的指令
- 預期結果和實際結果

修正只會放在最新版本。

**算安全問題**，例如：
- 應該擋下或先問你的危險指令，卻直接執行了，而且說明文件沒有列為已知限制
- 代理能自己核可原本要問你的指令
- 密鑰檢查漏掉應該擋下的內容
- 安裝程式寫到專案以外的位置

指令審查是輔助，不是沙箱。已知限制寫在 [reviewing-dangerous-commands](development/reviewing-dangerous-commands/SKILL.md) 和它的 `references/`，這些可以用一般的 issue 討論。

## English
**Please do not report a security problem in a public issue.** Report it privately on the [Security page](https://github.com/YuDiHsu/dugout-skills/security/advisories/new); only the maintainer sees it.

Please include:
- the version, and which agent (omp, Claude Code or Codex) you use and its version
- the steps to reproduce it, or the exact command
- what you expected and what happened

Fixes go into the latest version only.

**These are security problems**, for example:
- a dangerous command that should be refused or asked about runs anyway, and the documentation does not list it as a known limit
- an agent can approve a command that you were meant to be asked about
- the secret check misses something it should stop
- the installer writes outside the project

Command review is an aid, not a sandbox. Its known limits are in [reviewing-dangerous-commands](development/reviewing-dangerous-commands/SKILL.md) and its `references/`; use an ordinary issue to discuss those.
