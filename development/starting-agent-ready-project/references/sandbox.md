# Built-in sandbox of the coding agent

A sandbox is a limit the operating system puts on the commands an agent runs. It is a second layer beside command review (`reviewing-dangerous-commands`), not a replacement: review judges what a command means, the sandbox limits what it can reach. Offer it with question 10; never switch it on silently. Both products change often, so read the current documentation before writing a setting.

## Claude Code (Bash sandboxing)
- Covers shell commands (Bash, PowerShell and Monitor tools) and the programs they start. By default they can write only to the working folders and a temporary folder, and reach only allowed network hosts.
- Systems: macOS (nothing to install), Linux and WSL 2 (install `bubblewrap` and `socat`). Not native Windows: run Claude Code in WSL 2 to use it.
- Project file: `{"sandbox": {"enabled": true}}` in `.claude/settings.json` shares it; `/sandbox` writes `.claude/settings.local.json` for one developer.
- Not protected: the documentation says it is not a security boundary. File and web tools (Read, Edit, Write, WebFetch), hooks and local MCP servers run outside it. Commands can read most files and exported environment variables; list secrets in `sandbox.credentials` or permission rules. Claude can ask to rerun a command outside the sandbox, and some permission modes approve that with no prompt. When the sandbox cannot start, commands run unsandboxed.
- Do not put `sandbox.failIfUnavailable` in a shared file of a team with native Windows: Claude Code then does not start there.
- Check: in the manual permission mode, `touch ~/sandbox-probe` fails; decline any retry outside the sandbox.

## Codex (CLI, IDE extension, desktop app)
- Covers the commands Codex runs and their child processes. The default permissions apply a sandbox; in `workspace-write`, writes stay in the workspace and network access is off. `.git`, `.agents` and `.codex` stay read-only there, so a commit needs approval.
- Systems: macOS, Linux and WSL 2 (install `bubblewrap`), and native Windows with its own Windows sandbox (implementations differ in strength; `unelevated` isolates the network weakly).
- Project file: `sandbox_mode = "workspace-write"` in `.codex/config.toml`, loaded only when the project is trusted. A `sandbox_mode` in any loaded file replaces permission profiles (`default_permissions`), so do not add it where a developer relies on a profile.
- Not protected: the approval policy and `danger-full-access` decide what can leave the sandbox; app and connector traffic is not held by the command network limits. Do not assume reads are limited; deny paths with a permission profile when secrets must stay unread.
- Check: ask Codex to write a file outside the workspace; it must ask for approval or fail.

## Other harnesses
Offer nothing that their own documentation does not describe as an operating-system sandbox.
