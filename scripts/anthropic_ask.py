#!/usr/bin/env python3
"""Ask a Claude model one question with the Anthropic Python SDK, with an API key or with Workload Identity Federation (Python 3.9+).

It is the model command of the release-time trigger evaluation (`scripts/check_triggers.py --model-cmd`), which starts it once
per request: the prompt is read on stdin, the answer text is printed on stdout. The model is named by --model (there is no
default: a library default would change the measurement). The one dependency is the `anthropic` package (the workflow installs a
pinned version; `pip install anthropic`); this repository's checks never import it. No credential reaches a command line, a log or
an output.

Credential, first one that applies:
  1. ANTHROPIC_API_KEY: a manual run on a workstation. When it is set, federation is not tried.
  2. Federation (the release workflow): `anthropic.WorkloadIdentityCredentials` exchanges a GitHub OIDC token for a short-lived
     access token (RFC 7523 jwt-bearer grant) and the SDK renews it before it expires and drops it on a 401. The identity token is
     fetched fresh from ACTIONS_ID_TOKEN_REQUEST_URL with ACTIONS_ID_TOKEN_REQUEST_TOKEN (audience https://api.anthropic.com) on
     every exchange, because a GitHub token is single use; without those variables, ANTHROPIC_IDENTITY_TOKEN_FILE (a file that holds
     one JWT) is read instead. The IDs come from ANTHROPIC_FEDERATION_RULE_ID, ANTHROPIC_ORGANIZATION_ID,
     ANTHROPIC_SERVICE_ACCOUNT_ID and ANTHROPIC_WORKSPACE_ID, all four required here (the workflow sets them from repository
     variables); a missing one stops the script before any request and is named.
  Each call of this script is its own process, so each one makes its own exchange (one per model request, a few seconds of work
  each): an access token that can expire within minutes of the exchange is never reused by a later process. A 401 on the request
  is repeated once by the SDK after it drops the rejected token (it fetches a fresh GitHub token and exchanges again). ANTHROPIC_BASE_URL (the SDK's own override) points the SDK elsewhere; the tests use it
  for a local stub.

Request: `messages.create` with thinking off and no sampling parameters (Claude Haiku 5.5 takes none); only the text blocks of the
answer are printed; a refusal or an answer without text fails. The SDK retries 429, 5xx and connection errors itself.

Sources (checked 2026-12-19): https://platform.claude.com/docs/en/models/haiku-5-5/overview (model id `claude-haiku-5-5`),
https://platform.claude.com/docs/en/models/haiku-5-5/migration-guide (no temperature; `thinking: {"type": "disabled"}`; pick content
blocks by type; the `refusal` stop reason), https://platform.claude.com/docs/en/manage-claude/wif-providers/github-actions and
https://platform.claude.com/docs/en/manage-claude/wif-reference (the federation settings), and the SDK's own
`anthropic.lib.credentials` (`WorkloadIdentityCredentials`, token cache with refresh before expiry and on 401, anthropic 2.23.0).

Exit status: 0 done, 1 the API or the exchange refused or could not be reached, 2 usage error or missing configuration.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

AUDIENCE = "https://api.anthropic.com"
FEDERATION_VARS = (
    "ANTHROPIC_FEDERATION_RULE_ID",
    "ANTHROPIC_ORGANIZATION_ID",
    "ANTHROPIC_SERVICE_ACCOUNT_ID",
    "ANTHROPIC_WORKSPACE_ID",
)


class Failure(Exception):
    """A refusal or an unreachable service; the message is safe to print (no credential in it)."""


class ConfigError(Exception):
    """Missing configuration; nothing was requested."""


def github_identity_token(env: Mapping[str, str], timeout: float = 60.0) -> str:
    """A fresh GitHub OIDC token for the Anthropic audience; else the single JWT in ANTHROPIC_IDENTITY_TOKEN_FILE."""
    url, bearer = (env.get("ACTIONS_ID_TOKEN_REQUEST_URL") or "").strip(), (env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN") or "").strip()
    if url and bearer:
        request = urllib.request.Request(f"{url}{'&' if '?' in url else '?'}audience={AUDIENCE}", headers={"authorization": f"Bearer {bearer}"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                value = json.loads(response.read().decode("utf-8")).get("value")
        except urllib.error.HTTPError as exc:
            raise Failure(f"GitHub gave no identity token (HTTP {exc.code}); the job needs `permissions: id-token: write`") from None
        except (urllib.error.URLError, OSError, ValueError, AttributeError) as exc:
            raise Failure(f"GitHub gave no identity token: {getattr(exc, 'reason', None) or type(exc).__name__}") from None
        if not isinstance(value, str) or not value:
            raise Failure("GitHub answered without an identity token")
        return value
    path = (env.get("ANTHROPIC_IDENTITY_TOKEN_FILE") or "").strip()
    if not path:
        raise ConfigError(
            "no GitHub identity token: ACTIONS_ID_TOKEN_REQUEST_URL and ACTIONS_ID_TOKEN_REQUEST_TOKEN are not set "
            "(the job needs `permissions: id-token: write`), and neither is ANTHROPIC_IDENTITY_TOKEN_FILE"
        )
    try:
        token = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigError(f"cannot read the identity token file named by ANTHROPIC_IDENTITY_TOKEN_FILE: {exc.strerror or exc}") from None
    if not token:
        raise ConfigError("the identity token file named by ANTHROPIC_IDENTITY_TOKEN_FILE is empty")
    return token


def load_sdk() -> Any:
    try:
        import anthropic
    except ImportError:
        raise ConfigError("the `anthropic` package is not installed: pip install anthropic") from None
    return anthropic


def build_client(env: Mapping[str, str], sdk: Any = None, timeout: float = 120.0) -> Any:
    """The SDK client for the credential the environment offers; raises ConfigError naming what is missing."""
    sdk = sdk or load_sdk()
    key = (env.get("ANTHROPIC_API_KEY") or "").strip()
    if key:
        return sdk.Anthropic(api_key=key, timeout=timeout)
    missing = [name for name in FEDERATION_VARS if not (env.get(name) or "").strip()]
    if missing and not any((env.get(name) or "").strip() for name in FEDERATION_VARS + ("ACTIONS_ID_TOKEN_REQUEST_URL", "ANTHROPIC_IDENTITY_TOKEN_FILE")):
        raise ConfigError(
            "no credential: set ANTHROPIC_API_KEY (a manual run), or for Workload Identity Federation " + ", ".join(FEDERATION_VARS)
            + " in a job with `permissions: id-token: write`"
        )
    if missing:
        raise ConfigError(
            "missing: " + ", ".join(missing) + ". In the workflow they are the repository variables of the same names "
            "(Settings, Secrets and variables, Actions, Variables). For a manual run set ANTHROPIC_API_KEY instead."
        )
    if not ((env.get("ACTIONS_ID_TOKEN_REQUEST_URL") or "").strip() and (env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN") or "").strip()):
        github_identity_token(env)  # the token file is read now: a missing identity source is a configuration error before any request
    credentials = sdk.WorkloadIdentityCredentials(
        identity_token_provider=lambda: github_identity_token(env),
        federation_rule_id=env["ANTHROPIC_FEDERATION_RULE_ID"].strip(),
        organization_id=env["ANTHROPIC_ORGANIZATION_ID"].strip(),
        service_account_id=env["ANTHROPIC_SERVICE_ACCOUNT_ID"].strip(),
        workspace_id=env["ANTHROPIC_WORKSPACE_ID"].strip(),
    )
    return sdk.Anthropic(credentials=credentials, timeout=timeout)


def answer_text(message: Any) -> str:
    if getattr(message, "stop_reason", None) == "refusal":
        raise Failure("the model refused the request (stop_reason refusal)")
    text = "".join(getattr(block, "text", "") for block in (message.content or []) if getattr(block, "type", None) == "text")
    if not text:
        raise Failure(f"the answer has no text block (stop_reason {getattr(message, 'stop_reason', None)})")
    return text


def describe(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    body = body if isinstance(body, dict) else {}
    nested = body.get("error")
    error = nested if isinstance(nested, dict) else body
    kind = str(error.get("type") or type(exc).__name__)
    message = " ".join(str(error.get("message") or "").split())[:300]
    return (f"HTTP {status} " if status else "") + kind + (f": {message}" if message else "")


def ask(env: Mapping[str, str], model: str, prompt: str, system: str, max_tokens: int, timeout: float, sdk: Any = None) -> str:
    sdk = sdk or load_sdk()
    client = build_client(env, sdk, timeout)
    # No temperature, top_p or top_k: Haiku 5.5 takes none of them. Thinking is off: the answer is one short JSON object.
    args: dict = {"model": model, "max_tokens": max_tokens, "thinking": {"type": "disabled"}, "messages": [{"role": "user", "content": prompt}]}
    if system:
        args["system"] = system
    try:
        return answer_text(client.messages.create(**args))
    except sdk.AuthenticationError as exc:  # the SDK has already dropped the rejected token and repeated the request once
        raise Failure(f"the Messages API refused the credential: {describe(exc)}") from None
    except sdk.APIStatusError as exc:
        raise Failure(f"the Messages API refused the request: {describe(exc)}") from None
    except sdk.APIConnectionError as exc:
        cause = exc.__cause__
        if isinstance(cause, (Failure, ConfigError)):  # the identity token provider failed inside the SDK
            raise Failure(str(cause)) from None
        raise Failure(f"cannot reach the Messages API: {type(cause or exc).__name__}") from None
    except sdk.AnthropicError as exc:  # the token exchange itself was refused
        raise Failure(f"the token exchange failed: {describe(exc)}. The reason is in the Claude Console, Workload identity, authentication history.") from None


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0], epilog="The text at the head of anthropic_ask.py is the full reference.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, metavar="ID", help="model id, always named explicitly (for example claude-haiku-5-5)")
    ap.add_argument("--system", default="", metavar="TEXT", help="system prompt (default none)")
    ap.add_argument("--max-tokens", type=int, default=1024, metavar="N", help="answer limit (default 1024)")
    ap.add_argument("--timeout", type=float, default=120.0, metavar="SECONDS", help="per request (default 120)")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    if args.max_tokens < 1 or args.timeout <= 0:
        print("anthropic_ask: --max-tokens must be at least 1 and --timeout positive", file=sys.stderr)
        return 2
    try:
        sdk = load_sdk()
        build_client(os.environ, sdk, args.timeout)  # fail on a missing configuration before the prompt is read
        prompt = sys.stdin.read()
        if not prompt.strip():
            print("anthropic_ask: the prompt on stdin is empty", file=sys.stderr)
            return 2
        sys.stdout.write(ask(os.environ, args.model, prompt, args.system, args.max_tokens, args.timeout, sdk))
        sys.stdout.flush()
        return 0
    except ConfigError as exc:
        print(f"anthropic_ask: {exc}", file=sys.stderr)
        return 2
    except Failure as exc:
        print(f"anthropic_ask: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
