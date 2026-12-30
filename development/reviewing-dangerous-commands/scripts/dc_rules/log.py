"""Redaction and the review log."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SECRET_RE = re.compile(
    # bounded: each keyword of a long run would otherwise scan to its end
    r"""(?i)((?:password|passwd|passphrase|pwd|secret|token|credential|api[-_]?key|access[-_]?key)\w{0,80}["']?\]?\s{0,80}[:=]\s{0,80})("[^"]*"|'[^']*'|[^\s,;&)]+)"""
)
FLAG_SECRET_RE = re.compile(r"(?i)(--?(?:password|passwd|passphrase|token|secret|api[-_]?key|access-key|secret-key)[ =]+)\S+")
BEARER_RE = re.compile(r"(?i)(bearer\s+)[\w.\-~+/=]+")
# scheme://userinfo@ : the userinfo ends at the last @ before the path
URL_CRED_RE = re.compile(r"""(?i)((?<![a-z0-9+.-])[a-z0-9+.-]+://)([^/\s:@"'?#]*)(:[^/\s"']*)?@""")  # one start per word: not quadratic
# an Authorization header or field of any scheme: the name, then the scheme (when there is one), then the credential
AUTH_RE = re.compile(
    r"""(?i)(\bauthorization["']?[ \t]*[:=][ \t]*["']?)([a-z][\w.-]*[ \t]+(?=[^\s"',;]))?"""
    r"""((?:[\w-]+=(?:"[^"]*"|[^\s"',;]+)|[^\s"',;]+)(?:[,;][ \t]*[\w-]+=(?:"[^"]*"|[^\s"',;]+))*)"""
)
USER_FLAG_RE = re.compile(r"""(?<![\w-])(-u[ \t]*|--(?:proxy-)?user(?:[ \t]+|=))("[^"\r\n]*"|'[^'\r\n]*'|[^\s;&|<>()]+)""")
# an option that names a key or another secret in two words or more (`--account-key X`, `--client-secret X`)
OPTION_SECRET_RE = re.compile(r"""(?i)((?<![\w-])--(?:[a-z0-9]+-)+(?:key|secret|token|password|passwd|credential)(?:[ \t]+|=))("[^"\r\n]*"|'[^'\r\n]*'|[^\s;&|<>()]+)""")
# `aws configure set aws_secret_access_key X` and other `config set <secret name> <value>`
CONFIG_SET_RE = re.compile(r"""(?i)(\bconfig(?:ure)?[ \t]+set[ \t]+(\S{1,200})[ \t]+)("[^"\r\n]*"|'[^'\r\n]*'|[^\s;&|<>()]+)""")
SECRET_NAME_RE = re.compile(r"(?i)secret|token|password|passwd|passphrase|credential|access[-_]?key|api[-_]?key|account[-_]?key")
# options that name a key of a table, not a secret
PLAIN_OPTION_RE = re.compile(r"(?i)--(?:sort|partition|primary)-key(?![\w-])")
SIGNATURE_RE = re.compile(r"(?i)([?&]sig=|X-Amz-Signature=)[^&\s\"'#]+")  # a signed URL's signature
COOKIE_RE = re.compile(r"""(?i)(\b(?:set-)?cookie["']?[ \t]*:[ \t]*["']?)([^\s"';,]+(?:;[ \t]*[\w.-]+=[^\s"';,]*)*)""")
# NAME=value where the name ends in PAT, KEY, PWD or _PASS as a word of its own (GH_PAT, ssh-key, AccountKey): `compat=`,
# `monkey=` and PATH are other words. TOKEN, SECRET, PASSWORD, PASSWD and CREDENTIAL(S) are SECRET_RE's.
ASSIGN_RE = re.compile(
    r"""(?<![\w.$-])((?:(?:[A-Za-z0-9_-]*[_-])?(?i:pat|key|pwd)|[A-Za-z0-9_-]*_(?i:pass)|[A-Za-z0-9_-]*(?:KEY|Key|PWD|Pwd))["']?\]?"""
    r"""(?:[ \t]*=[ \t]*|:[ \t]+(?=["'])))("[^"\r\n]*"|'[^'\r\n]*'|[^\s,;&|<>()]+)"""
)
# what such an assignment gives that is not a secret: a path, a variable, or a value redacted already
PLAIN_VALUE_RE = re.compile(r"""["']?(?:[$%/]|\.{1,2}[/\\]|~[/\\]|[A-Za-z]:[/\\]|\*\*\*)""")


def _userinfo(m: re.Match[str]) -> str:
    scheme, user, password = m.group(1), m.group(2), m.group(3)
    if password is None:  # a bare token; `git@` is the account every clone address has
        return m.group(0) if user in ("", "git") else f"{scheme}***@"
    if password in (":", ":x-oauth-basic"):  # the token is the user name
        return f"{scheme}***{password}@"
    return f"{scheme}{user}:***@"


def _authorization(m: re.Match[str]) -> str:
    name, scheme, value = m.group(1), m.group(2) or "", m.group(3)
    if scheme and name[-1] in ":=":  # `-H Authorization:abc123 url`: nothing is quoted, the next word is not part of it
        return f"{name}*** {value}"
    if value.startswith(("$", "*")):  # a variable or a substitution names no secret
        return m.group(0)
    return f"{name}{scheme}***"


def _user_flag(m: re.Match[str]) -> str:
    value = m.group(2)
    quote = value[0] if value[:1] in ("'", '"') else ""
    user, _, password = value.strip("\"'").partition(":")
    # `-u 1000:1000` and `root:root` are a user and a group; a drive, a path or a variable is no password
    if len(user) < 2 or not re.match(r"[\w$]", user) or not password or password[0] in "/\\$" or (user.isdigit() and password.isdigit()) or (user, password) == ("root", "root"):
        return m.group(0)
    return f"{m.group(1)}{quote}{user}:***{quote}"


def _unless_plain(m: re.Match[str]) -> str:
    """The match with its value (the second group) replaced, unless that is a path, a variable or redacted already, or
    the name is a key of a table."""
    return m.group(0) if PLAIN_VALUE_RE.match(m.group(2)) or PLAIN_OPTION_RE.match(m.group(1)) else m.group(1) + "***"


def redact(text: str) -> str:
    text = SECRET_RE.sub(lambda m: m.group(1) + "***", text)
    text = FLAG_SECRET_RE.sub(lambda m: m.group(1) + "***", text)
    text = URL_CRED_RE.sub(_userinfo, text)
    text = AUTH_RE.sub(_authorization, text)
    text = USER_FLAG_RE.sub(_user_flag, text)
    text = OPTION_SECRET_RE.sub(_unless_plain, text)
    text = CONFIG_SET_RE.sub(lambda m: m.group(1) + "***" if SECRET_NAME_RE.search(m.group(2)) and not PLAIN_VALUE_RE.match(m.group(3)) else m.group(0), text)
    text = SIGNATURE_RE.sub(lambda m: m.group(1) + "***", text)
    text = COOKIE_RE.sub(_unless_plain, text)
    text = ASSIGN_RE.sub(_unless_plain, text)
    return BEARER_RE.sub(lambda m: m.group(1) + "***", text)


def log_entry(event: str, payload: dict[str, Any], result: dict[str, Any] | None = None) -> dict[str, Any]:
    text = str(payload.get("text") or "")
    entry: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": event,
        "tool": payload.get("tool"),
        "tool_call_id": payload.get("tool_call_id"),
        "session": payload.get("session"),
        "agent": payload.get("agent"),
    }
    if result is not None:
        entry.update({k: result[k] for k in ("decision", "rules", "objects", "mark", "granted")})
        entry["judge_expected"] = result["decision"] == "judge"
        entry["reasons"] = [redact(r) for r in result["reasons"]]
        if result.get("strict"):
            entry["delegated"] = result["delegated"]
    for key in ("decision", "decided_by", "detail", "probabilities", "model", "ms"):
        if key in payload and key not in entry:
            entry[key] = redact(str(payload[key])) if key == "detail" else payload[key]
    if text:
        entry["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        entry["command"] = redact(text)[:300]
    return entry


def append_log(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
