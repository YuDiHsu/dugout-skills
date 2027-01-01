"""The Codex hook: maps the classifier's verdict to a PreToolUse answer and gets the owner's yes through Codex's own prompt.

Part of the reviewer; `codex_hook.py` is the entry point Codex starts, `danger_classify.py codex-settings` prints the
hooks block and the rule file that register it. What it does, in short (references/codex.md has the details):

  PreToolUse on Bash  classify the command in this process (on Windows also read as PowerShell and as cmd text; the
  strictest reading holds).
    allow  no answer: Codex's own sandbox and approval policy decide; the hook only makes things stricter.
    block  `deny`, the reason names the supported alternative.
    judge  the judge backend of the adapter answers; a refusal becomes `ask`; an error leaves the call unjudged (fail open).
           A `claude-cli` judge whose `claude` program is not installed is no judge: the owner is asked, as with `off`.
    ask    Codex has no `ask` answer for a hook, so the hook rewrites the call into the gate: `codex_gate.py <nonce>
           '<text for the owner>'`, a command that runs nothing. The rule file makes Codex prompt the owner for every
           command with the gate's prefix. Three events prove a yes: PermissionRequest (Codex is about to prompt for
           the gate), then PostToolUse of the gate with the same tool call id and the gate's own output (the prompt
           was answered yes). The hook then stores a one-time pass for exactly that call (tool, text, working
           directory, rules, objects, content of the files it names) and tells the model to send the identical call
           again; the next PreToolUse with that hash uses the pass up and lets the call through to Codex's own checks.
           Where nobody can be asked (approval policy `never`, `dontAsk`, DANGER_REVIEW_HEADLESS) the call is denied
           as pending and queued. An ask that cannot be recorded is denied, never rewritten.
    The hook's own rules add `ask` findings: a command that starts another Codex session or one without the review, one
    that names a variable of the review, one that may change the files that register or run the review, and one that
    starts a shell or interpreter with nothing to run (Codex could feed it through `write_stdin`, which no hook sees).
    A command that names the gate, a pending nonce or the hook's state folder is denied.
  PreToolUse on apply_patch  deny a patch of the grants, queue and state files; a patch of the files that register or
    run the review is denied as pending (a patch cannot be put to the owner through the gate).
  PermissionRequest  note that Codex asks about a pending gate. Never answers.
  PostToolUse  see `ask`.
  UserPromptSubmit  note that the owner is there: a failure of the review is then asked about once per prompt. Questions
  of the session that were never answered are dropped.

Codex runs the call when a hook fails, times out or prints something else than its answer, so the registered command
turns every failure into exit 2 and the hook keeps its own wall clock (harness.Watch)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .adapter import AdapterError, _copy_defaults, load_adapter
from .classify import adapter_failure, classify, from_folder, is_repair, owner_dialog, repair_verdict, review_error_key, strip_message_values
from .claude import STATE_NAME as CLAUDE_STATE_NAME, explain_seconds, hook_timeout
from .claude_judge import NESTED_ENV, explain_call, judge_call
from .commands import CARRIERS, Command, carried, interpreter, program, read, spellings, unquoted
from .core import LOG_REL, RANK, SKILL, Finding
from .dialog import load_labels, visible
from .grants import GRANTS_NAME, TIME_FORMAT, grantable
from .harness import (
    HEADLESS_ENV, NOOP, POST_TIMEOUT, PROMPT_TIMEOUT, REPAIR_HINT, SKILL_FOLDERS, Outcome, Watch, already_told, answer, append_quietly,
    approval_hash, broken_answer, explain_fields, forget_error, has_handler, judge_step, launcher_words, log_call,
    merge_findings, norm, note_prompt, pending_reason, pinned_folders, queue_call, record_yes, review_files,
    skill_file_patterns, skill_folders, who_of, within,
)
from .hcsend import without_agent_messages
from .judge import prefilter_pattern
from .log import log_entry, redact
from .shell import SHELLS

CODEX_HARNESS = "codex"
STATE_NAME = "danger-review-codex"  # the folder of the hook's own records; a call may not name it
STATE_REL = f".omp/state/{STATE_NAME}"
SESSIONS_FILE = "sessions.json"
HOOKS_REL = ".codex/hooks.json"
RULES_REL = ".codex/rules/danger-review.rules"
CONFIG_FILES = (HOOKS_REL, ".codex/config.toml", ".codex/rules")
GATE_SCRIPT = "codex_gate.py"
GATE_MARK = "danger-review-gate"  # `python -X <mark>`: Python ignores an -X option it does not know; the rule file prompts on it
# Codex matches a rule only when it can read every word of the command as plain text; a bare word that starts with a
# digit is not one in PowerShell (measured on Codex 0.180.0: the rule did not match), so a nonce starts with a letter.
NONCE_RE = re.compile(r"n[0-9a-f]{32}")
GATE_RE = re.compile(rf"-X {GATE_MARK} '[^']*' (n[0-9a-f]{{32}}) '")
GUARDED_NAMES = (STATE_NAME, GATE_MARK, GATE_SCRIPT[:-3], CLAUDE_STATE_NAME)
PASS_MINUTES = 10  # how long the model has to send the approved call again
STALE = timedelta(days=1)
TEXT_LIMIT, HEAD_LIMIT = 1200, 700  # characters of the owner's text, and of its part before the call
PRE_MATCHER = "^(Bash|apply_patch)$"
SHELL_MATCHER = "^Bash$"
HARD_AFTER = 15  # seconds after the wall clock at which codex_hook.py ends a hook the clock could not end
TIMEOUT_SPARE = 60  # seconds between the hook's own limit and the `timeout` in hooks.json: past that one Codex runs the call


def codex_skill_folder(root: Path) -> str:
    """The folder of the copy Codex loads: the lock's destination for the `codex` harness, else `.agents/skills/<skill>`."""
    return pinned_folders(root).get(CODEX_HARNESS, SKILL_FOLDERS[1])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _label(ad: dict[str, Any], key: str, default: str) -> str:
    try:
        return load_labels(ad["owner_dialog"]["language"])[key]
    except Exception:  # noqa: BLE001 - display only: the English text says the same
        return default


RULE_TEXT = (
    "danger-review: {owner} decides. The quoted text names the rule, the reason and the real command. Yes approves that "
    "command once; it runs when the agent sends it again. No refuses it."
)
NOT_ASKED_TEXT = (
    "danger-review: Codex showed no approval prompt for a call that needs {owner}, so nothing was approved and the call did "
    "not run. The rule file .codex/rules/danger-review.rules did not load or did not match. Check it (danger_classify.py "
    "--check .codex codex-settings), make sure the project is trusted, then restart Codex."
)


# ------------------------------------------------------------------------------------------------ the text for the owner

# Display only, and one single-quoted argument in a shell the hook does not know (PowerShell, bash, zsh, sh; cmd, where a
# single quote quotes nothing). So no character may end the quote (PowerShell also reads the curly single quotes as one),
# and none may mean anything to cmd outside quotes. Each is replaced by a look-alike that no shell reads.
_HARMLESS = str.maketrans({
    **dict.fromkeys("'\u2018\u2019\u201a\u201b", "\u02bc"), **dict.fromkeys('"\u201c\u201d\u201e\u201f', "\u02ba"),
    "&": "\uff06", "|": "\uff5c", "<": "\uff1c", ">": "\uff1e", "^": "\uff3e", "%": "\uff05", "\n": " \u23ce ", "\t": " ",
})
_SEP = " \u2016 "
SAFE_PATH_RE = re.compile(r"[\w .:/~()+,@=-]+")  # of the gate script: letters of any language, no quote or shell character


def harmless(text: str) -> str:
    """text as one line that is plain data inside single quotes in every shell: quotes, cmd's special characters and line
    ends become look-alikes; control, bidirectional and invisible characters appear as `<U+XXXX>` (dialog.visible)."""
    return visible(text.replace("\r\n", "\n").translate(_HARMLESS))


def owner_text(owner: str, reason: str, dialog: dict[str, Any] | None, notes: tuple[str, ...], explained: tuple[bool, dict[str, str] | None], text: str) -> str:
    """What the owner reads in Codex's prompt, as the gate's quoted argument: the title, the model's explanation when
    one is on, each rule with its reason, the judge's words, then the call itself between brackets. A long call shows its
    head and its tail, behind a note that says how much is missing between them. Without a dialog it is the English reason."""
    lines = text.count("\n") + 1
    if dialog:
        labels = dialog["labels"]
        head = [dialog["title"]]
        wanted, fields = explained
        if wanted:
            head.append(f"{labels['ai_brief']}{fields['title']} {labels['ai_does']}{fields['does']}" if fields else labels["ai_unavailable"])
        head += [*dialog["summary"], *notes]
        call_head, cut = labels["call_head"].format(tool="bash", lines=lines, chars=len(text)), labels["cut"]
    else:
        head = [f"danger-review: needs {owner}: {reason}"]
        call_head, cut = f"The call (bash, {lines} line(s), {len(text)} character(s)):", "[cut: {count} more character(s) on {lines} line(s) are not shown]"
    shown = harmless(_SEP.join(head))
    if len(shown) > HEAD_LIMIT:
        shown = shown[: HEAD_LIMIT - 1] + "\u2026"
    call_head = harmless(call_head)
    body = harmless(text.strip())
    room = max(200, TEXT_LIMIT - len(shown) - len(call_head))
    if len(body) > room:  # what is missing is said before the text, and the end is shown: danger likes to stand there
        head_end, tail_start = room * 2 // 3, len(body) - room // 3
        rest = body[head_end:tail_start]
        call_head += " " + harmless(cut.format(lines=rest.count("\u23ce") + 1, count=len(rest)))
        body = f"{body[:head_end]} \u22ef {body[tail_start:]}"
    return f"{shown}{_SEP}{call_head} \u27e6{body}\u27e7"


def _is_harmless(shown: str) -> bool:
    """No character of shown is one a shell reads, or a control, bidirectional or line-end character."""
    return all((c.isprintable() or c == "\u3000") and ord(c) not in _HARMLESS for c in shown)


def gate_command(script: Path, nonce: str, shown: str, platform: str) -> str | None:
    """The command the call is rewritten to, or None when the gate's own path cannot be written safely in every shell."""
    path = script.as_posix()
    if not SAFE_PATH_RE.fullmatch(path) or not NONCE_RE.fullmatch(nonce) or not _is_harmless(shown):
        return None
    return f"{' '.join(launcher_words(platform))} -X {GATE_MARK} '{path}' {nonce} '{shown}'"


# ------------------------------------------------------------------------------------- pending records and one-time passes

def state_dir(root: Path) -> Path:
    return root / STATE_REL


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _live(record: dict[str, Any], now: datetime) -> bool:
    try:
        return datetime.strptime(record["expires"], TIME_FORMAT).replace(tzinfo=timezone.utc) > now
    except (KeyError, TypeError, ValueError):
        return False


def _claim(path: Path) -> dict[str, Any] | None:
    """Take the record at path out of the folder and return it: the rename succeeds for one caller only, so of several
    hooks that run at once one gets the record and the others get None. Windows refuses a file another process has open
    for a moment (a second hook, a virus scanner); without a retry the owner's yes would be lost and asked for again."""
    mine = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.used")

    def patiently(step: Callable[[], Any]) -> Any:
        for wait in (0.01, 0.02, 0.04, 0.08, 0.16):
            try:
                return step()
            except PermissionError:
                time.sleep(wait)
        return step()

    try:
        patiently(lambda: os.rename(path, mine))
        patiently(lambda: mine.open("rb").close())
    except OSError:
        return None
    record = _read_json(mine)
    try:
        mine.unlink()
    except OSError:
        pass
    return record


def _pending_path(root: Path, nonce: str) -> Path:
    return state_dir(root) / f"pending-{nonce}.json"


def _pass_path(root: Path, digest: str) -> Path:
    return state_dir(root) / f"pass-{digest}.json"


def sweep(root: Path, now: datetime | None = None) -> None:
    """Drop expired pending records and passes, and what an interrupted hook left behind a day ago."""
    now = now or _now()
    try:
        files = list(state_dir(root).iterdir())
    except OSError:
        return
    for path in files:
        try:
            if path.name.startswith(("pending-", "pass-")) and path.suffix == ".json":
                record = _read_json(path)
                if record is None or not _live(record, now):
                    path.unlink()
            elif path.suffix in (".tmp", ".used") and now.timestamp() - path.stat().st_mtime > STALE.total_seconds():
                path.unlink()
        except OSError:
            continue


def live_nonces(root: Path) -> list[str]:
    try:
        return [p.name[len("pending-"):-len(".json")] for p in state_dir(root).glob("pending-*.json")]
    except OSError:
        return []


def store_pending(root: Path, record: dict[str, Any]) -> None:
    """Write the record of a call the owner is about to be asked about. Raises OSError when it cannot be written."""
    sweep(root)
    _write_json(_pending_path(root, record["nonce"]), record)


def mark_asked(root: Path, nonce: str, gate: str, session: Any, now: datetime | None = None) -> bool:
    """Codex is about to prompt for this gate command: note it on the pending record. False when no live record of this
    session holds exactly that command."""
    path = _pending_path(root, nonce)
    record = _read_json(path)
    if record is None or record.get("gate") != gate or not _live(record, now or _now()) or (record.get("session") and session and record["session"] != session):
        return False
    record["asked"] = True
    try:
        _write_json(path, record)
    except OSError:
        return False
    return True


def drop_pending(root: Path, session: str) -> None:
    """The owner wrote a new prompt: a question of this session that is still open was not answered, so its record goes."""
    for nonce in live_nonces(root):
        path = _pending_path(root, nonce)
        record = _read_json(path)
        if record is None or record.get("session") == session:
            try:
                path.unlink()
            except OSError:
                continue


def grant_pass(root: Path, digest: str, session: Any, now: datetime | None = None, minutes: int = PASS_MINUTES) -> None:
    now = now or _now()
    _write_json(_pass_path(root, digest), {"hash": digest, "session": session, "expires": (now + timedelta(minutes=minutes)).strftime(TIME_FORMAT)})


def use_pass(root: Path, digest: str, session: Any, now: datetime | None = None) -> bool:
    """Use up the one-time pass of this call. True for exactly one caller, and only for a pass that is not expired and
    was given in this session."""
    record = _claim(_pass_path(root, digest))
    if record is None or record.get("hash") != digest or not _live(record, now or _now()):
        return False
    return not (record.get("session") and session and record["session"] != session)


def call_digest(text: str, res: dict[str, Any], cwd: Path) -> str:
    """What one approval covers: the existing approval hash (tool, exact text, the classifier's rules and objects, the
    content of every file the call names, read from the call's working directory) and that working directory."""
    parts = [approval_hash("bash", text, res, cwd), os.path.normcase(os.path.abspath(cwd)), CODEX_HARNESS]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------- the readings of a call

def shell_views(text: str, platform: str) -> list[str]:
    """The text as each shell that may run it reads it. The hook input does not name the shell. On Windows it is
    PowerShell by default and cmd when the call asks for it, so the text is also read with PowerShell's escape character
    (a backtick before a character, a backtick at a line end) and with cmd's (`^`) undone: `dele`te` is `delete` there."""
    views = [text]
    if platform == "windows":
        powershell = re.sub(r"`(.)", r"\1", re.sub(r"`\r?\n", " ", text))
        cmd = re.sub(r"\^(.)", r"\1", re.sub(r"\^\r?\n", "", text))
        views += [v for v in dict.fromkeys((powershell, cmd)) if v != text]
    return views


def _strictest(results: list[dict[str, Any]]) -> dict[str, Any]:
    # the first of equals: the text as written; a judge that stands in for the owner outranks one that may fail open
    return max(results, key=lambda r: (RANK[r["decision"]], bool(r.get("strict"))))


# ------------------------------------------------------------------------------------------------- guards on `codex`

# `codex` as the command word of a command, with or without a path (`/usr/local/bin/codex`, `C:\\x\\codex.exe`, `node
# .../bin/codex.js`) or as the npm package (`npx @openai/codex@latest`); as an argument (`which codex`, `git switch
# feat/codex`) it is a word like any other.
CODEX_PROGRAMS = ("codex", "codex.js", "codex-cli")
CODEX_PACKAGE_RE = re.compile(r"@openai/codex(?:@[\w.^~-]+)?")
CODEX_BYPASS_RE = re.compile(
    r"(?<![\w-])--(?:dangerously-[\w-]+|yolo|ignore-rules|ignore-user-config|approve-for-me)(?![\w-])"
    r"|(?<![\w-])(?:-a|--ask-for-approval)[= ]+[\"']?never\b"
    r"|(?<![\w-])--approvals-reviewer[= ]+[\"']?auto[-_]review\b"
    r"|(?<![\w-])--disable[= ]+[\"']?(?:codex_)?hooks\b"
    r"|(?<![\w-])(?:-c|--config)[= ]+[\"']?[^\s\"']*(?:hooks|approval|rules|trust_level)[^\s\"']*"
    r"|(?<![\w-])features\s+(?:disable|enable)\b",
    re.I,
)
CODEX_VALUE_FLAGS = {
    "-c", "--config", "--enable", "--disable", "-m", "--model", "-p", "--profile", "-s", "--sandbox", "-C", "--cd", "-a", "--ask-for-approval",
    "-i", "--image", "--add-dir", "--remote", "--remote-auth-token-env", "--local-provider", "--env",
}
# subcommands that start no session and run no command of the model
CODEX_PLAIN = {"login", "logout", "mcp", "plugin", "completion", "update", "doctor", "features", "help", "execpolicy", "debug", "archive", "delete", "unarchive", "migrate-rollouts", "migrate-nfs-db", "app"}
CODEX_ENV_RE = re.compile(
    r"DANGER_REVIEW_[A-Z_]+|CODEX_HOME\s*=|\b(?:export|setx?|declare|typeset)\s+(?:-\w+\s+)*CODEX_HOME\b|\benv:CODEX_HOME\s*=|SetEnvironmentVariable\(\s*[\"']CODEX_HOME",
    re.I,
)


def _starts_codex(words: list[str]) -> bool:
    return program(words[0]) in CODEX_PROGRAMS or CODEX_PACKAGE_RE.fullmatch(spellings(words[0])[0].lower()) is not None


def _starts_session(args: list[str]) -> bool:
    """The words after `codex` start a session (interactive, `exec`, `review`, `resume`, the app server, ...) or run a
    command (`sandbox`): anything but a subcommand known to do neither, `--version` or `--help`."""
    if any(w in ("--version", "-V", "--help", "-h") for w in args):
        return False
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in CODEX_VALUE_FLAGS else 1
    return i >= len(args) or args[i] not in CODEX_PLAIN


def codex_findings(text: str, ad: dict[str, Any], commands: list[Command] | None = None) -> list[dict[str, str]]:
    """`ask` findings for a command that starts a Codex session this hook may not see, or that names a variable which
    switches the review. They are asks, not blocks: the owner may have a reason, an agent never does. `commands` are the
    commands of text when they were read already."""
    shown = strip_message_values(text)
    out: list[dict[str, str]] = []
    nested = False
    for command in read(text).commands if commands is None else commands:
        if not _starts_codex(command.words):
            continue
        args = [unquoted(w) for w in command.words[1:]]
        # a word with white space is a prompt, not a flag, unless it is the value of a setting
        flag = CODEX_BYPASS_RE.search(" ".join(w for k, w in enumerate(args) if not re.search(r"\s", w) or args[k - 1 : k] in (["-c"], ["--config"])))
        if flag:
            out.append({
                "decision": "ask", "rule": "codex-hook-bypass", "obj": f"codex {' '.join(flag.group(0).split())}",
                "why": "a `codex` session started this way loads no hooks or rule files, trusts hooks unseen, or takes the approval prompt away from the owner, so what it runs would not be reviewed",
            })
            break
        nested = nested or _starts_session(args)
    if not out and nested and ad["codex"]["ask_nested_exec"]:
        out.append({
            "decision": "ask", "rule": "codex-hook-nested", "obj": "codex",
            "why": "this starts another Codex session, which loads the hooks and rule files of the folder it starts in (or none) and, as `codex exec`, has nobody to prompt, so what it runs may not be reviewed",
        })
    env = CODEX_ENV_RE.search(shown)
    if env:
        name = "CODEX_HOME" if "codex_home" in env.group(0).lower() else env.group(0)
        out.append({
            "decision": "ask", "rule": "codex-hook-env", "obj": name,
            "why": f"`{name}` switches a hook, an approval or the settings Codex loads; only the owner sets it, in the environment that starts `codex`",
        })
    return out


# --------------------------------------------------------------------------- a shell or interpreter with nothing to run

_STDIN_WHY = (
    "this starts `{name}` with nothing to run. Codex can then send it text through `write_stdin`, which runs no hook, so what "
    "it runs would not be reviewed. Give it the command or the script in the call (`bash -c '...'`, `python script.py`, `ssh host "
    "'command'`), which is reviewed"
)
# program: (flags that run the given code or file and end, flags that take a value, how many plain words make it run
# something and end (0: never), flags and words that make it read standard input anyway). Without a flag of the first
# kind and without that many plain words it reads what to run from standard input.
_READERS: dict[str, tuple[str, str, int, str]] = {
    "python": ("-c -m -V -VV --version -h --help -0 -0p --list --list-paths", "-X -W", 1, "-i -"),
    "node": ("-e --eval -p --print -v --version -h --help", "-r --require --import -C --conditions", 1, "-i --interactive -"),
    "ruby": ("-e -v --version -h --help", "-I -r", 1, "-"),
    "perl": ("-e -E -v --version -h --help", "-I -M -m", 1, "-"),
    "php": ("-r -f -v --version -h --help -i -m", "-c -d", 1, "-a --interactive"),
    "lua": ("-e -v", "-l", 1, "-i -"),
    "deno": ("-V --version -h --help", "", 1, "repl"),
    "bun": ("-v --version -h --help", "", 1, "repl"),
    "irb": ("-v --version -h --help", "-r -I", 1, ""),
    "ipython": ("-c -m --version -h --help", "", 1, "-i"),
    "psql": ("-c --command -f --file -l --list -V --version --help", "-h --host -p --port -U --username -d --dbname -v --set", 0, ""),
    "mysql": ("-e --execute -V --version --help", "-h --host -P --port -u --user -D --database", 0, ""),
    "mariadb": ("-e --execute -V --version --help", "-h --host -P --port -u --user -D --database", 0, ""),
    "sqlite3": ("-version -help", "-cmd -init", 2, ""),
    "mongosh": ("--eval -f --file --version --help", "--host --port -u --username", 0, ""),
    "redis-cli": ("-v --version --help", "-h -p -a -u -n", 1, ""),
    "ssh": ("-N -V -G -Q -O", "-b -c -D -E -e -F -I -i -J -L -l -m -o -p -R -S -W -w -B", 2, ""),
    "telnet": ("", "-l", 0, ""),
    "su": ("-c --command -h --help -V --version", "-s --shell -g --group", 0, ""),
    "wsl": ("-e --exec -l --list --status --shutdown --install --update --version --help -t --terminate -s --set-default --export --import --unregister", "-d --distribution -u --user --cd", 1, ""),
}
_POWERSHELL_VALUE_FLAGS = {"-executionpolicy", "-ep", "-ex", "-workingdirectory", "-wd", "-windowstyle", "-w", "-configurationname", "-settingsfile", "-inputformat", "-outputformat", "-custompipename"}
_POWERSHELL_RUN_FLAGS = {"-command", "-c", "-file", "-f", "-encodedcommand", "-e", "-ec", "-enc", "-commandwithargs", "-cwa", "-version", "-v", "-help", "-h", "-?", "/?"}
_ROOT_SHELL_FLAGS = ("-i", "-s", "--login", "--shell")  # of sudo and doas
def _open_reader(words: list[str]) -> str | None:
    """The name of the program these command words start, when it is a shell, an interpreter, a database client or a
    remote shell that has nothing to run and so reads standard input; else None."""
    name, args = interpreter(words[0]), [unquoted(w) for w in words[1:]]
    low = [a.lower() for a in args]
    if name in ("sudo", "doas"):  # with a command behind it that command is read instead
        return name if any(a in _ROOT_SHELL_FLAGS for a in args) else None
    if name in CARRIERS and name != "wsl":  # `docker run -it image`, `kubectl attach -it pod`: what runs there is not named
        inside = carried(words)
        return name if inside and inside.interactive and not inside.words else None
    if (name in SHELLS or name == "python") and "/dev/stdin" in args:
        return name
    if name == "ssh" and any(a.startswith("git@") for a in args):
        return None  # a Git host: it runs no shell
    if name == "cmd":
        return name if "/k" in low or not any(a in ("/c", "/r", "/?") for a in low) else None
    if name in ("powershell", "pwsh"):
        if "-noexit" in low:
            return name
        if any(a in _POWERSHELL_RUN_FLAGS for a in low):
            return None
        i = 0
        while i < len(low) and low[i].startswith("-"):
            i += 2 if low[i] in _POWERSHELL_VALUE_FLAGS else 1
        return name if i >= len(low) else None
    if name in SHELLS or name == "fish":
        flags = "".join(a[1:] for a in args if re.fullmatch(r"-[A-Za-z]+", a))
        if "i" in flags or "s" in flags:
            return name
        if "c" in flags or any(a in ("--version", "--help") for a in args):
            return None
        return None if any(not a.startswith(("-", "+")) for a in args) else name
    if name not in _READERS:
        return None
    run_flags, value_flags, needed, stay = _READERS[name]
    if any(a in stay.split() for a in args):
        return name
    plain = i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            plain += len(args) - i - 1
            break
        if a.startswith("-") and len(a) > 1:
            flag = a.split("=", 1)[0]
            if flag in run_flags.split():
                return None
            i += 2 if flag in value_flags.split() and "=" not in a else 1
            continue
        plain += 1
        i += 1
    return name if needed == 0 or plain < needed else None


def stdin_findings(text: str, commands: list[Command] | None = None) -> list[dict[str, str]]:
    """The `codex-hook-stdin` ask: a command that leaves a shell, an interpreter, a database client or a remote shell
    waiting for input. A command whose input is a here-document, a here-string, a file or another command's output has
    its input in the call (the classifier reads a here-document), so it is not one; a bare `cat` or `tee` in front of
    the pipe only passes the session's input on, so that still is. A heuristic over well-known programs: another
    program that reads commands from its input is not seen. `commands` as in codex_findings."""
    for command in read(text).commands if commands is None else commands:
        name = None if command.fed else _open_reader(command.words)
        if name:
            return [{"decision": "ask", "rule": "codex-hook-stdin", "obj": name, "why": _STDIN_WHY.format(name=name)}]
    return []


# ------------------------------------------------------------------------------- guards on the review's own files

CODEX_FILES = r"\.codex/(?:hooks\.json|config\.toml|requirements\.toml|rules(?![\w.-]))|(?:/etc/codex|openai/codex)/(?:hooks\.json|config\.toml|requirements\.toml|managed_config\.toml)"
CODEX_PATH_RE = re.compile(r"(?:^|/)(?:" + CODEX_FILES + ")")
PATCH_PATH_RE = re.compile(r"^[ \t]*\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)


def codex_home(env: dict[str, str]) -> Path:
    return Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else Path.home() / ".codex"


def _files_re(root: Path, adapter_path: Path, skill_dir: Path, env: dict[str, str]) -> re.Pattern[str]:
    """What a command text names when it names a file of the review: a Codex hooks, config or rule file (the project's,
    the user's, the system's), the adapter or the skill folder."""
    home = []
    if env.get("CODEX_HOME"):
        home = [re.escape(norm(Path(env["CODEX_HOME"]).as_posix())) + r"/(?:hooks\.json|config\.toml|rules(?![\w.-]))"]
    # the folders themselves: `rm -rf .codex`, `cp -r .agents sub/`, `ln -s .agents x`, `ln -s .omp x`
    folder = r"(?<![\w-])\.(?:codex|agents(?:/skills)?|omp(?:/state)?)/?(?![\w./-])"
    return re.compile("|".join([CODEX_FILES, folder, *home, *skill_file_patterns(root, adapter_path, skill_dir)]))


def _review_folders(root: Path, adapter_path: Path, skill_dir: Path) -> list[Path]:
    return [root / ".codex", adapter_path.parent, skill_dir, *(root / f for f in skill_folders(root))]


def review_file_findings(text: str, root: Path, cwd: Path, adapter_path: Path, skill_dir: Path, env: dict[str, str]) -> list[dict[str, str]]:
    """The `codex-hook-files` ask: a shell command that may change a Codex hooks, config or rule file, the adapter or the
    reviewer's own files. A call whose working directory is one of their folders names them by relative paths."""
    real = Path(os.path.realpath(cwd))
    inside = any(within(c, f) or within(c, Path(os.path.realpath(f))) for c in (cwd, real) for f in _review_folders(root, adapter_path, skill_dir))
    return review_files(text, root, skill_dir, adapter_path, _files_re(root, adapter_path, skill_dir, env), [*CONFIG_FILES, *skill_folders(root)],
                        "codex-hook-files", "a Codex hooks, config or rule file, the adapter or the reviewer's own files", inside)


def _patched(cwd: Path, raw: str) -> list[Path]:
    """The paths a patch line means: as written, without what Windows drops from a name (an NTFS stream, trailing dots
    and spaces), and the real file behind links, junctions and short names, also when the file does not exist yet."""
    full = os.path.abspath(raw if os.path.isabs(raw) else cwd / raw)
    drive, tail = os.path.splitdrive(full)
    plain = drive + "/".join(part.split(":")[0].rstrip(". ") for part in tail.replace("\\", "/").split("/"))
    return [Path(p) for p in dict.fromkeys((full, plain, os.path.realpath(full), os.path.realpath(plain)))]


def patch_guard(root: Path, cwd: Path, ad: dict[str, Any], patch: str, adapter_path: Path, skill_dir: Path, env: dict[str, str]) -> Outcome:
    """What `apply_patch` may touch: nothing of the grants, queue and state files, and the files that register or run
    the review only by the owner's own hand: a patch cannot be rewritten into the gate, so that one is denied as pending.
    A copy of the skill, the adapter or `.codex` at any depth counts, since a session may start there."""
    state_names = {n.lower() for n in (GRANTS_NAME + ".json", ad["queue"]["file"].rsplit("/", 1)[-1], CLAUDE_STATE_NAME + ".json")}
    copies = [rf"(?:^|/)(?:skills|adapters)/{re.escape(SKILL)}(?:/|$)", *(rf"(?:^|/){re.escape(norm(f))}(?:/|$)" for f in pinned_folders(root).values())]
    anywhere = re.compile("|".join([CODEX_PATH_RE.pattern, *copies]))
    home = codex_home(env)
    guarded = [adapter_path, skill_dir, *(root / f for f in skill_folders(root)), home / "config.toml", home / "hooks.json", home / "rules"]
    guarded += [Path(os.path.realpath(g)) for g in guarded]
    states = [state_dir(root), Path(os.path.realpath(state_dir(root)))]
    for raw in PATCH_PATH_RE.findall(patch):
        paths = _patched(cwd, raw)
        if any(p.name.lower() in state_names or STATE_NAME in norm(p.as_posix()).split("/") or any(within(p, s) for s in states) for p in paths):
            return answer("deny", "danger-review: the grants file, the queue file and the hook's state files are written by the review only; do not change them. Changing them approves nothing.")
        if any(anywhere.search(norm(p.as_posix())) or any(within(p, g) for g in guarded) for p in paths):
            reason = (
                f"this changes how commands are reviewed (a Codex hooks, config or rule file, the adapter or the reviewer's own files): {paths[0].as_posix()}. "
                f"Codex cannot put a file edit to {ad['owner']} through the review, so the agent does not make it: {ad['owner']} makes this change by hand"
            )
            return answer("deny", pending_reason(ad["owner"], reason, None, "pending"))
    return NOOP


# ---------------------------------------------------------------------------------------------------------------- pre

def judge_missing(ad: dict[str, Any], env: dict[str, str]) -> str:
    """Why the adapter's judge cannot be asked at all, or "": the backend `claude-cli` starts the `claude` program, which
    a machine that runs only Codex need not have. Asking it would fail on every call, and a judge that fails lets the
    call through; a judge that is not there is no judge, so the owner decides, as with `judge.backend` `off`."""
    if ad["judge"]["backend"] == "claude-cli" and not shutil.which("claude", path=env.get("PATH")):
        return "judge.backend is claude-cli and the `claude` program is not on PATH, so no judge can be asked"
    return ""


def dialog_mode(payload: dict[str, Any], env: dict[str, str]) -> str:
    """`dialog` when Codex can prompt the owner, `pending` when it cannot: approval policy `never` (the hook input says
    `bypassPermissions`), `dontAsk`, or a run that sets DANGER_REVIEW_HEADLESS (Codex has no deferral, so `defer` is
    pending too)."""
    if env.get(HEADLESS_ENV, "").strip() or payload.get("permission_mode") in ("bypassPermissions", "dontAsk"):
        return "pending"
    return "dialog"


def _sessions(root: Path) -> Path:
    return state_dir(root) / SESSIONS_FILE


def unfinished(owner: str, reason: str) -> Outcome:
    """What the hook answers when its time runs out: the call is pending."""
    return answer("deny", pending_reason(owner, reason, None, "pending"))


def _cwd_of(payload: dict[str, Any], root: Path) -> Path:
    raw = payload.get("cwd")
    return root / raw if isinstance(raw, str) and raw else root  # an absolute one replaces root


def ask_owner(root: Path, cwd: Path, ad: dict[str, Any], env: dict[str, str], mode: str, platform: str, who: dict[str, Any], text: str, res: dict[str, Any],
              reason: str, dialog: dict[str, Any] | None, notes: tuple[str, ...], yes: tuple[str, ...], asks: list[dict[str, Any]], queueable: bool,
              digest: str, skill_dir: Path, started: float, log_path: Path) -> Outcome:
    """Put the call to the owner: rewrite it into the gate where Codex can prompt, deny it as pending (and queue it)
    where it cannot. Whatever keeps the question from being recorded or written safely is a pending deny."""
    owner = ad["owner"]
    if mode != "dialog":
        qid = queue_call(root, ad, who, "bash", text, res, digest, log_path) if queueable else None
        log_call(log_path, "owner-decision", who, "bash", text, decision="pending", decided_by="no-dialog", detail=f"{mode}; {'queued #' + str(qid) if qid else 'not queued'}")
        return answer("deny", pending_reason(owner, reason, qid, "pending"))
    explained: tuple[bool, dict[str, str] | None] = (False, None)
    if dialog and not res.get("review_error") and env.get(NESTED_ENV) != "1":
        try:
            explained = explain_fields(explain_call, ad, env, "bash", text, dialog, list(yes), who, lambda now: explain_seconds(ad, now - started), log_path)
        except Exception:  # noqa: BLE001 - display only: no failure of the explanation reaches the decision
            explained = (False, None)
    nonce = "n" + secrets.token_hex(16)
    gate = gate_command(skill_dir / "scripts" / GATE_SCRIPT, nonce, owner_text(owner, reason, dialog, notes, explained, text), platform)
    failed = "the reviewer's own folder has a character in its path that cannot be written safely in every shell" if gate is None else ""
    if gate is not None:
        now = _now()
        record = {
            "nonce": nonce, "hash": digest, "gate": gate, "asked": False, "tool_call_id": who.get("tool_call_id"), "session": who.get("session"),
            "agent": who.get("agent"), "at": now.strftime(TIME_FORMAT), "expires": (now + timedelta(minutes=ad["owner_dialog"]["timeout_minutes"])).strftime(TIME_FORMAT),
            "findings": asks, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "command": redact(text)[:300],
        }
        try:
            if not who.get("tool_call_id"):
                raise OSError("the hook input has no tool call id")
            store_pending(root, record)
        except OSError as exc:
            failed = f"the question could not be recorded ({type(exc).__name__}: {exc})"
    if failed:
        log_call(log_path, "owner-decision", who, "bash", text, decision="pending", decided_by="no-dialog", detail=f"not asked: {failed}")
        return answer("deny", pending_reason(owner, f"{reason} | {failed}, so {owner} could not be asked", None, "pending"))
    log_call(log_path, "owner-asked", who, "bash", text, detail=f"rewritten into the gate ({nonce[:9]}); Codex prompts the owner")
    return Outcome({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": {"command": gate}}})


def pre(payload: dict[str, Any], env: dict[str, str], root: Path, ad: dict[str, Any], adapter_error: AdapterError | None, adapter_path: Path,
        skill_dir: Path, log_path: Path, started: float, known: Callable[[Outcome], None], platform: str) -> Outcome:
    tool = payload.get("tool_name")
    raw_input = payload.get("tool_input")
    tool_input: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
    text = tool_input.get("command")
    cwd = _cwd_of(payload, root)
    if tool not in ("Bash", "apply_patch"):
        return NOOP
    if not isinstance(text, str):
        return answer("deny", "danger-review: the hook input holds no command text, so the call cannot be reviewed and is blocked.")
    if not text.strip():
        return NOOP
    if tool == "apply_patch":
        return patch_guard(root, cwd, ad, text, adapter_path, skill_dir, env)
    who = who_of(payload)
    mode = dialog_mode(payload, env)
    views = shell_views(text, platform)
    low = " ".join(views).lower()
    if any(name in low for name in GUARDED_NAMES) or any(n in low for n in live_nonces(root)):
        log_call(log_path, "classified", who, "bash", text, decision="block", detail="names the approval gate, a pending nonce or the hook's state")
        return answer("deny", (
            "danger-review: the approval gate, its nonces and the hook's state folder belong to the review; a command may not name them. "
            "Only the hook starts the gate, and only for a call the owner is to be asked about. Remove it from the call."
        ))

    def own(source: str) -> list[dict[str, str]]:
        commands = read(source).commands
        return codex_findings(source, ad, commands) + review_file_findings(source, root, cwd, adapter_path, skill_dir, env) + stdin_findings(source, commands)

    extra: list[dict[str, str]] = []
    for view in views:
        found = own(view)
        if found:
            data = without_agent_messages(view, root)
            found = own(data) if data != view else found
        extra += [f for f in found if f["rule"] not in {e["rule"] for e in extra}]
    # the cheap prefilter the omp extension uses too, over the text the adapter's rules read: a command with none of the
    # words the rules look for is not classified
    if adapter_error is None and not extra and not any(re.search(prefilter_pattern(ad), from_folder(v, root, cwd), re.I) for v in views):
        return NOOP
    if adapter_error is None:
        res = _strictest([classify("bash", v, ad, root, cwd=cwd, strict_judge=True, other_shell=platform == "windows") for v in views])
    elif (
        not extra
        and os.path.normcase(os.path.abspath(cwd)) == os.path.normcase(os.path.abspath(root))  # from another folder it would read another adapter
        and is_repair("bash", text, root, skill_dir / "scripts" / "danger_classify.py")
    ):
        res = repair_verdict(text)
    else:
        res = adapter_failure(adapter_error)
    res = merge_findings(res, extra, text, ad)
    append_quietly(log_path, log_entry("classified", {"tool": "bash", "text": text, **who}, res))
    decision, reason, owner = res["decision"], " | ".join(res["reasons"]), res["owner"]
    dialog, notes, yes = res.get("dialog"), (), ()
    broken = res.get("review_error")
    session = who["session"]
    # a person at a prompt of the main session: only there is a repeated failure of the review not asked about again
    asked_here = mode == "dialog" and not who["agent"] and env.get(NESTED_ENV) != "1" and bool(session)
    if broken:
        reason = f"{reason} | {REPAIR_HINT}"
    elif asked_here and decision != "block" and not res.get("repair"):
        forget_error(_sessions(root), session)
    if decision == "allow":
        if res["granted"]:  # the grant lets it run: its unused pass is not kept for later
            use_pass(root, call_digest(text, res, cwd), session)
        known(NOOP)
        return NOOP
    if decision == "block":
        refused = answer("deny", f"danger-review: refused. {reason}")
        known(refused)
        return refused
    known(unfinished(owner, f"{reason} | the review ran out of time"))
    digest = call_digest(text, res, cwd)
    if use_pass(root, digest, session):  # used up before anything is answered: of two identical calls at once, one runs
        log_call(log_path, "owner-decision", who, "bash", text, decision="allowed", decided_by="user", detail="the call the owner approved in Codex's prompt, sent again: its one-time pass is used up")
        return NOOP
    if broken and asked_here and already_told(_sessions(root), session, broken["key"]):
        log_call(log_path, "owner-decision", who, "bash", text, decision="pending", decided_by="review-error", detail="the review is broken and the owner was already asked; not queued")
        return broken_answer(owner, broken["error"])
    if decision == "judge":
        judged = judge_step(judge_call, ad, res, text, env, "bash", who, log_path, judge_missing(ad, env))
        if judged.outcome is not None:
            return judged.outcome
        reason = f"{reason} | {judged.said}"
        dialog, notes, yes = judged.dialog, judged.notes, judged.yes
        if res.get("strict"):
            decision = "ask"  # the owner's question it was before the judge: queued and granted as one
    # ask: only the owner decides. As in the Claude Code hook: a judge finding raised to ask and a review that failed are
    # asked or denied but not reported, and only the classifier's findings can become grants.
    queueable = decision == "ask" and not any(r in ("classifier-error", "adapter-error") for r in res["rules"])
    asks = [f for f in res["findings"] if f.get("decision") == "ask" and not f.get("rule", "").startswith("codex-hook-")] if decision == "ask" and not broken else []
    return ask_owner(root, cwd, ad, env, mode, platform, who, text, res, reason, dialog, notes, yes, asks, queueable, digest, skill_dir, started, log_path)


# ------------------------------------------------------------------------------------------------- permission and post

def permission(payload: dict[str, Any], root: Path) -> Outcome:
    """Codex is about to ask for approval. When it asks about a pending gate, note that on its record; the prompt is
    Codex's and the owner's, so nothing is ever answered here."""
    raw_input = payload.get("tool_input")
    text = raw_input.get("command") if isinstance(raw_input, dict) else None
    m = GATE_RE.search(text) if isinstance(text, str) else None
    if m and isinstance(text, str) and payload.get("tool_name") == "Bash":
        mark_asked(root, m.group(1), text, payload.get("session_id"))
    return NOOP


def _told(message: str, owner_message: str = "") -> Outcome:
    out: dict[str, Any] = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}
    if owner_message:
        out["systemMessage"] = owner_message
    return Outcome(out)


def post(payload: dict[str, Any], root: Path, ad: dict[str, Any], log_path: Path) -> Outcome:
    """A gate command has run. It ran after Codex's prompt (the record says `asked`), with the tool call id the hook
    rewrote and with the gate's own output: the owner said yes, so the call gets its grant and a one-time pass.
    Anything less approves nothing, and the model (and for a prompt that never came, the owner) is told so."""
    raw_input = payload.get("tool_input")
    text = raw_input.get("command") if isinstance(raw_input, dict) else None
    m = GATE_RE.search(text) if isinstance(text, str) else None
    if not m or payload.get("tool_name") != "Bash":
        return NOOP
    who = who_of(payload)
    nonce = m.group(1)
    record = _claim(_pending_path(root, nonce))
    again = "Nothing was approved and the original call did not run. Send the original call again to have the owner asked again; do not route around it."
    if record is None or record.get("gate") != text or record.get("nonce") != nonce:
        return _told(f"danger-review: no pending question matches this gate command (it is unknown, changed, or was answered already). {again}")
    shown = {k: record.get(k) for k in ("sha256", "command")}

    def refused(detail: str, message: str, owner_message: str = "") -> Outcome:
        append_quietly(log_path, {**log_entry("owner-decision", {"tool": "bash", **who, "decision": "pending", "decided_by": "no-dialog", "detail": detail}), **shown})
        return _told(message, owner_message)

    if record.get("tool_call_id") != who.get("tool_call_id") or (record.get("session") and who.get("session") and record["session"] != who["session"]):
        return refused("the gate ran under another tool call or session than the one that was asked about", f"danger-review: this gate command is not the tool call the review rewrote. {again}")
    if not _live(record, _now()):
        return refused("the question expired before it was answered", f"danger-review: the question to the owner expired before it was answered. {again}")
    if record.get("asked") is not True:
        owner_message = _label(ad, "codex_not_asked", NOT_ASKED_TEXT).format(owner=ad["owner"])
        return refused(
            "Codex showed no approval prompt (the rule file did not load or did not match)",
            "danger-review: Codex showed no approval prompt for this call, because the rule file .codex/rules/danger-review.rules did not load or did not match. "
            f"Nothing was approved and the original call did not run. It is pending, not refused: tell {ad['owner']}, do not route around it, continue independent work, "
            "and list the call as waiting for approval.",
            owner_message,
        )
    if nonce not in json.dumps(payload.get("tool_response"), ensure_ascii=False):
        return refused("the gate did not print its line, so it did not run", f"danger-review: the approval gate did not run (its output is missing). {again}")
    findings = record.get("findings")
    if not isinstance(findings, list):
        findings = []
    ttl = ad["grants"]["ttl_minutes"]
    # an unused pass does not outlive the grant this yes stores for the same call
    minutes = min(PASS_MINUTES, ttl) if ttl > 0 and any(isinstance(g, dict) and grantable(str(g.get("rule") or ""), str(g.get("obj") or "")) for g in findings) else PASS_MINUTES
    try:
        grant_pass(root, record["hash"], record.get("session"), minutes=minutes)
    except (OSError, KeyError, TypeError) as exc:
        return refused(f"the approval could not be recorded ({type(exc).__name__})", f"danger-review: the owner's approval could not be recorded ({type(exc).__name__}). {again}")
    record_yes(root, ad, {**who, "agent": record.get("agent")}, "bash", "", findings, record["hash"], "the owner approved it in Codex's prompt; one-time pass stored", log_path, shown)
    return _told(
        f"danger-review: {ad['owner']} approved the call. Nothing has run yet: the command above was only the question. Now send exactly the original call "
        f"again (the same command text in the same working directory, nothing added or changed). It passes the review once, within {minutes} minute(s); "
        "a changed call is asked about again."
    )


# ---------------------------------------------------------------------------------------------------------------- run

def run(event: str, payload: dict[str, Any], env: dict[str, str], root: Path, adapter_path: Path, skill_dir: Path, log_path: Path | None = None,
        watch: Watch | None = None, platform: str | None = None) -> Outcome:
    """One hook call. `event` is `pre`, `permission`, `post` or `prompt`. Any failure of a `pre` review is a deny that
    says the call is pending or the review is broken: a bug never lets a call through unreviewed. `watch` is told what
    to answer should the time run out. `platform` (`windows` or `posix`) is this machine's unless given."""
    log_path = log_path or root / LOG_REL
    started = time.monotonic()
    platform = platform or ("windows" if os.name == "nt" else "posix")
    known: Callable[[Outcome], None] = (lambda outcome: setattr(watch, "known", outcome)) if watch else (lambda outcome: None)
    if event in ("prompt", "permission"):  # nothing is ever printed: a prompt answer would go to the model, a permission answer would decide
        if watch:
            watch.limit(PROMPT_TIMEOUT if event == "prompt" else POST_TIMEOUT)
        try:
            if event == "permission":
                return permission(payload, root)
            session = payload.get("session_id")
            if isinstance(session, str) and session and env.get(NESTED_ENV) != "1":
                drop_pending(root, session)
                note_prompt(_sessions(root), session)
        except Exception:  # noqa: BLE001 - neither event may fail the turn; an unrecorded prompt is no approval
            pass
        return NOOP
    reviewed = event == "pre" and payload.get("tool_name") in ("Bash", "apply_patch")
    if reviewed:  # until the adapter and the classifier have answered, running out of time is a pending deny
        known(unfinished(_copy_defaults()["owner"], "the review did not finish in time, so what this call does is not known"))
    error: AdapterError | None = None
    try:
        ad = load_adapter(adapter_path)
    except AdapterError as exc:
        ad, error = _copy_defaults(), exc
    try:
        if watch:
            watch.limit(hook_timeout(ad) if event == "pre" else POST_TIMEOUT)
        if event == "pre":
            return pre(payload, env, root, ad, error, adapter_path, skill_dir, log_path, started, known, platform)
        return post(payload, root, ad, log_path)
    except Exception as exc:  # noqa: BLE001 - the hook must answer, whatever went wrong
        if not reviewed:
            return NOOP
        failed = f"{type(exc).__name__}: {exc}"
        reason = f"the review failed ({failed}), so the owner decides this call"
        try:
            who = who_of(payload)
            mode = dialog_mode(payload, env)
            raw = payload.get("tool_input")
            command = raw.get("command") if isinstance(raw, dict) else None
            finding = Finding("ask", "classifier-error", reason, review_error=True)
            if payload.get("tool_name") != "Bash" or not isinstance(command, str):
                return unfinished(ad["owner"], f"{reason} | {REPAIR_HINT}")
            if mode == "dialog" and not who["agent"] and who["session"] and already_told(_sessions(root), who["session"], review_error_key([finding])):
                return broken_answer(ad["owner"], failed)
            res = {"rules": ["classifier-error"], "objects": [], "reasons": [reason], "review_error": True}
            cwd = _cwd_of(payload, root)
            digest = call_digest(command, res, cwd)
            if use_pass(root, digest, who["session"]):  # the owner's yes to this one call, while the review is broken
                log_call(log_path, "owner-decision", who, "bash", command, decision="allowed", decided_by="user", detail="approved in Codex's prompt while the review is broken; one-time pass used up")
                return NOOP
            dialog = owner_dialog([finding], "bash", command, ad, root, broken=True)
            return ask_owner(root, cwd, ad, env, mode, platform, who, command, res, f"{reason} | {REPAIR_HINT}", dialog, (), (), [], False, digest, skill_dir, started, log_path)
        except Exception:  # noqa: BLE001 - the last line of defence: deny
            return unfinished(ad["owner"], f"{reason} | {REPAIR_HINT}")


# --------------------------------------------------------------------------------------------------- generated settings

SKILL_PATH_RE = re.compile(r"[\w./ -]+")
_WALK_WINDOWS = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); $d = (Get-Location).ProviderPath; "
    "while ($d -and -not ((Test-Path -LiteralPath (Join-Path $d '{rel}') -PathType Leaf) -and (Test-Path -LiteralPath (Join-Path $d '.codex/hooks.json') -PathType Leaf))) {{ $d = [System.IO.Path]::GetDirectoryName($d) }}; "
)
_WALK_POSIX = 'd=$PWD; while [ -n "$d" ] && {{ [ ! -f "$d/{rel}" ] || [ ! -f "$d/.codex/hooks.json" ]; }}; do d=${{d%/*}}; done; '


def hook_commands(event: str, skill_rel: str) -> tuple[str, str]:
    """(`command`, `commandWindows`) of one handler. Both go from the session's folder upwards to the nearest folder that
    holds the hook script and `.codex/hooks.json`, so a session started in a subfolder finds its project, a project inside
    a project its own, and a stray copy of the script is not run. Neither reads a program's output to do so (PowerShell would garble a
    folder name that is not ASCII). For `pre` every failure (no Python, no script, a crash, any exit status but 0 and
    2) becomes exit 2 with the reason on standard error, which blocks the call: Codex runs the call when a hook fails
    any other way. The other events block nothing; when they fail, nothing is recorded as approved."""
    rel = f"{skill_rel}/scripts/codex_hook.py"
    if not SKILL_PATH_RE.fullmatch(rel):
        raise ValueError(f"the skill path {skill_rel!r} has a character that cannot be written in a hook command")
    why = f"danger-review: the review hook did not run or failed (exit $c), so this call is blocked. Check that {{launcher}} starts and that {rel} exists, then send the call again."
    if event == "pre":
        windows = (
            "$c = 1; try { " + _WALK_WINDOWS.format(rel=rel) + f"if ($d) {{ & py -3 (Join-Path $d '{rel}') pre --root $d; $c = $LASTEXITCODE }} }} catch {{ $c = 1 }}; "
            f"if ($c -ne 0 -and $c -ne 2) {{ [Console]::Error.WriteLine(\"{why.format(launcher='py -3')}\"); exit 2 }}; exit $c"
        )
        posix = (
            _WALK_POSIX.format(rel=rel) + f'if [ -f "$d/{rel}" ]; then python3 "$d/{rel}" pre --root "${{d:-/}}"; c=$?; else c=127; fi; '
            f'if [ "$c" -ne 0 ] && [ "$c" -ne 2 ]; then echo "{why.format(launcher="python3")}" >&2; exit 2; fi; exit "$c"'
        )
    else:
        windows = _WALK_WINDOWS.format(rel=rel) + f"if ($d) {{ & py -3 (Join-Path $d '{rel}') {event} --root $d; exit $LASTEXITCODE }}; exit 0"
        posix = _WALK_POSIX.format(rel=rel) + f'if [ -f "$d/{rel}" ]; then python3 "$d/{rel}" {event} --root "${{d:-/}}"; fi'
    return f"sh -c '{posix}'", windows  # `sh -c`: whatever shell Codex starts the command with, this text is read by sh


def settings_block(ad: dict[str, Any], skill_rel: str = SKILL_FOLDERS[1]) -> dict[str, Any]:
    """The `.codex/hooks.json` content that registers the hook, to merge into the file next to other hooks: PreToolUse on
    Bash and apply_patch, PermissionRequest and PostToolUse on Bash, UserPromptSubmit. One block serves every platform:
    `command` is the POSIX form, `commandWindows` the PowerShell form."""
    def hook(event: str, timeout: int, **more: Any) -> dict[str, Any]:
        posix, windows = hook_commands(event, skill_rel)
        return {"type": "command", "command": posix, "commandWindows": windows, "timeout": timeout, **more}

    return {
        "hooks": {
            "PreToolUse": [{"matcher": PRE_MATCHER, "hooks": [hook("pre", hook_timeout(ad) + TIMEOUT_SPARE, statusMessage="Danger review")]}],
            "PermissionRequest": [{"matcher": SHELL_MATCHER, "hooks": [hook("permission", POST_TIMEOUT)]}],
            "PostToolUse": [{"matcher": SHELL_MATCHER, "hooks": [hook("post", POST_TIMEOUT)]}],
            "UserPromptSubmit": [{"hooks": [hook("prompt", PROMPT_TIMEOUT)]}],
        },
    }


def settings_text(block: dict[str, Any]) -> str:
    return json.dumps(block, indent=2) + "\n"


def rules_text(ad: dict[str, Any]) -> str:
    """The rule file `.codex/rules/danger-review.rules`: Codex prompts the owner for every command with the gate's
    prefix, with either launcher. The `match` and `not_match` examples are checked by Codex when it loads the file."""
    why = json.dumps(_label(ad, "codex_rule", RULE_TEXT).format(owner=ad["owner"]), ensure_ascii=False)
    gate = f"C:/project/{SKILL_FOLDERS[1]}/scripts/{GATE_SCRIPT} n0123456789abcdef0123456789abcdef text"
    out = [
        "# Generated by `danger_classify.py codex-settings` of the skill reviewing-dangerous-commands. Do not edit:",
        "# `danger_classify.py --check .codex codex-settings` compares this file. The danger review rewrites a call the",
        "# owner must decide into a command with this prefix; the rule makes Codex ask the owner before it runs.",
    ]
    for platform in ("windows", "posix"):
        words = [*launcher_words(platform), "-X", GATE_MARK]
        out += [
            "prefix_rule(",
            f"    pattern = {json.dumps(words)},",
            '    decision = "prompt",',
            f"    justification = {why},",
            f"    match = [{json.dumps(' '.join(words) + ' ' + gate)}],",
            f"    not_match = [{json.dumps(' '.join(words[:-2]) + ' ' + gate)}, {json.dumps(' '.join(words[:-1]) + ' other ' + gate)}],",
            ")",
        ]
    return "\n".join(out) + "\n"


def _toml_values(text: str) -> list[tuple[str, str, str]]:
    """(table, key, value) of every plain `key = value` line of a TOML text; enough to find a few switches."""
    table, out = "", []
    for line in text.splitlines():
        line = line.strip()
        head = re.fullmatch(r"\[\[?\s*([^\]]+?)\s*\]\]?(?:\s*#.*)?", line)
        if head:
            table = head.group(1)
            continue
        m = re.fullmatch(r"([A-Za-z0-9_.\"'-]+)\s*=\s*(.+?)(?:\s+#.*)?", line)
        if m:
            out.append((table, m.group(1).strip("\"'"), m.group(2).strip().strip("\"'")))
    return out


def config_problems(path: Path) -> tuple[list[str], list[str]]:
    """(problems, notes) of one Codex config file: hooks turned off, approvals answered by a model, no prompt at all."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return [], []
    problems, notes = [], []
    for table, key, value in _toml_values(text):
        full = f"{table}.{key}" if table else key
        if full in ("features.hooks", "features.codex_hooks") and value.lower() == "false":
            problems.append(f"{path.as_posix()}: {full} is false: no hook runs, the review is off")
        elif key == "approvals_reviewer" and value != "user":
            problems.append(f"{path.as_posix()}: {full} is {value!r}: a model, not the owner, answers the approval prompt of an `ask` (auto-review); set it to \"user\"")
        elif key == "approval_policy" and value == "never":
            notes.append(f"{path.as_posix()}: {full} is \"never\": Codex prompts nobody, so every `ask` is denied as pending and queued")
    return problems, notes


TRUST_NOTE = (
    "not checked here: whether Codex trusts these hooks. Only you can see that: open /hooks in Codex and trust the four danger-review "
    "hooks, again after each change of the block (Codex skips a changed hook until it is trusted again, and then runs every command unreviewed). "
    "The project must be trusted too, or Codex loads neither .codex/hooks.json nor the rule file."
)


def settings_problems(ad: dict[str, Any], skill_rel: str, codex_dir: Path, home: Path, env: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """(problems, notes) of a project's `.codex` folder measured against the generated block and rule file: a handler
    that is missing or differs (other hooks next to it are fine), a rule file that is missing or changed, hooks turned
    off or auto-review in the project's or the user's config. What cannot be seen from here is a note."""
    problems: list[str] = []
    block = settings_block(ad, skill_rel)
    hooks_file = codex_dir / "hooks.json"
    try:
        have = json.loads(hooks_file.read_text(encoding="utf-8"))
        hooks = have.get("hooks") if isinstance(have, dict) else None
    except (OSError, ValueError):
        hooks = None
    if not isinstance(hooks, dict):
        problems.append(f"{hooks_file.as_posix()} is missing or holds no `hooks` object")
    else:
        for event, groups in block["hooks"].items():
            for group in groups:
                for handler in group["hooks"]:
                    if not has_handler(hooks, event, group.get("matcher"), handler):
                        problems.append(f"{hooks_file.as_posix()}: hooks.{event}: the handler for matcher {group.get('matcher')!r} is missing or differs")
    rules_file = codex_dir / "rules" / "danger-review.rules"
    try:
        rules = rules_file.read_text(encoding="utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError):
        rules = None
    if rules is None:
        problems.append(f"{rules_file.as_posix()} is missing: Codex would run the gate without asking, so no `ask` could ever be approved")
    elif rules.strip() != rules_text(ad).strip():
        problems.append(f"{rules_file.as_posix()} differs from the generated rule file")
    notes: list[str] = []
    missing = judge_missing(ad, env or {})
    if missing:
        notes.append(f"{missing} from here: in Codex every `judge` verdict then goes to the owner. Set judge.backend to `api` (with a model) or `off`, or install `claude`")
    for config in (codex_dir / "config.toml", home / "config.toml"):
        found, noted = config_problems(config)
        problems += found
        notes += noted
    return problems, [*notes, TRUST_NOTE]
