#!/usr/bin/env python3
"""Tests for anthropic_ask.py against a local stub of the API and of GitHub's OIDC endpoint (Python 3.9+, standard library only).

Run:  python test_anthropic_ask.py            (all tests)
The script needs the `anthropic` package; the tests that drive it skip when it is not installed (run them with
`uv run --no-project --with anthropic python test_anthropic_ask.py`). No network and no real credential: every request goes to a
server on 127.0.0.1 that records what it received and answers from a script. Exit status 0 all passed, 1 a test failed.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Dict, List, Tuple
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anthropic_ask as aa  # noqa: E402

try:
    import anthropic  # noqa: F401
    HAVE_SDK = True
except ImportError:
    HAVE_SDK = False

KEY = "sk-ant-api03-a-local-key"
Reply = Tuple[int, dict, Dict[str, str]]


class Stub:
    """A local server: records every request, answers the scripted replies of its path in order (the last one repeats)."""

    def __init__(self) -> None:
        self.requests: List[dict] = []
        self.replies: Dict[str, List[Reply]] = {}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                length = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else None
                path = self.path.split("?")[0]
                stub.requests.append({"path": path, "query": self.path.partition("?")[2], "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                queue = stub.replies[path]
                status, payload, extra = queue.pop(0) if len(queue) > 1 else queue[0]
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_GET = handle_any  # noqa: N815

            def log_message(self, *args: object) -> None:
                return None

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def to(self, path: str) -> List[dict]:
        return [r for r in self.requests if r["path"] == path]


def answer(text: str) -> Reply:
    return 200, {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}], "stop_reason": "end_turn"}, {}


def access(token: str, lifetime: int = 600) -> Reply:
    return 200, {"access_token": token, "token_type": "Bearer", "expires_in": lifetime, "scope": "workspace:developer"}, {}


def github(*jwts: str) -> List[Reply]:
    return [(200, {"value": j}, {}) for j in jwts]


UNAUTHORIZED: Reply = (401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid bearer token"}}, {})


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.stub = Stub()
        self.addCleanup(self.stub.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_main(self, env: dict, stdin: str = "which skills?", *extra: str) -> Tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        # Windows sockets need SYSTEMROOT and friends, so only the variables this script reads are removed
        kept = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "ACTIONS_ID_"))}
        with mock.patch.dict(os.environ, {**kept, **env}, clear=True), mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = aa.main(["--model", "claude-haiku-5-5", *extra])
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def federation(self, **overrides: str | None) -> dict:
        env: Dict[str, str | None] = {
            "ANTHROPIC_BASE_URL": self.stub.url,
            "ACTIONS_ID_TOKEN_REQUEST_URL": f"{self.stub.url}/oidc?api-version=2.0", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runner-bearer",
            "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_rule", "ANTHROPIC_ORGANIZATION_ID": "00000000-0000-0000-0000-000000000001",
            "ANTHROPIC_SERVICE_ACCOUNT_ID": "svac_sa", "ANTHROPIC_WORKSPACE_ID": "wrkspc_ws",
        }
        env.update(overrides)
        return {k: v for k, v in env.items() if v is not None}

    def script(self, oidc: List[Reply], tokens: List[Reply], messages: List[Reply]) -> None:
        self.stub.replies["/oidc"], self.stub.replies["/v1/oauth/token"], self.stub.replies["/v1/messages"] = oidc, tokens, messages


@unittest.skipUnless(HAVE_SDK, "needs the anthropic package")
class FederationTests(Case):
    def test_the_exchange_sends_the_rfc_7523_body_with_a_fresh_github_token_for_the_anthropic_audience(self):
        self.script(github("jwt-1"), [access("tok-1")], [answer('{"skills": []}')])
        code, out, err = self.run_main(self.federation())
        self.assertEqual((code, out, err), (0, '{"skills": []}', ""))
        (oidc,) = self.stub.to("/oidc")
        self.assertEqual(oidc["headers"]["authorization"], "Bearer runner-bearer")
        self.assertIn("api-version=2.0&audience=https://api.anthropic.com", oidc["query"])
        (exchange,) = self.stub.to("/v1/oauth/token")
        self.assertEqual(exchange["body"], {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": "jwt-1", "federation_rule_id": "fdrl_rule",
            "organization_id": "00000000-0000-0000-0000-000000000001", "service_account_id": "svac_sa", "workspace_id": "wrkspc_ws",
        })
        (call,) = self.stub.to("/v1/messages")
        self.assertEqual(call["headers"]["authorization"], "Bearer tok-1")
        self.assertIn("anthropic-version", call["headers"])
        self.assertNotIn("x-api-key", call["headers"])
        self.assertEqual(call["body"], {"model": "claude-haiku-5-5", "max_tokens": 1024, "thinking": {"type": "disabled"}, "messages": [{"role": "user", "content": "which skills?"}]})

    def test_a_401_from_an_expired_token_fetches_a_new_github_token_exchanges_again_and_repeats_the_call(self):
        self.script(github("jwt-1", "jwt-2"), [access("tok-1"), access("tok-2")], [UNAUTHORIZED, answer("fine")])
        code, out, err = self.run_main(self.federation())
        self.assertEqual((code, out, err), (0, "fine", ""))
        self.assertEqual([r["headers"]["authorization"] for r in self.stub.to("/v1/messages")], ["Bearer tok-1", "Bearer tok-2"])
        self.assertEqual([r["body"]["assertion"] for r in self.stub.to("/v1/oauth/token")], ["jwt-1", "jwt-2"])

    def test_a_second_401_is_final_and_neither_token_appears_in_the_output(self):
        self.script(github("jwt-1", "jwt-2"), [access("tok-1"), access("tok-2")], [UNAUTHORIZED])
        code, out, err = self.run_main(self.federation())
        self.assertEqual((code, out), (1, ""))
        self.assertGreaterEqual(len(self.stub.to("/v1/messages")), 2)  # the SDK repeats a 401 once with a fresh token
        self.assertIn("HTTP 401 authentication_error: invalid bearer token", err)
        for secret in ("tok-1", "tok-2", "jwt-1", "jwt-2", "runner-bearer"):
            self.assertNotIn(secret, err + out)

    def test_a_refused_exchange_fails_names_the_cause_and_makes_no_model_request(self):
        self.script(github("jwt-1"), [(401, {"type": "error", "error": {"type": "authentication_error", "message": "Authentication failed"}}, {})], [answer("x")])
        code, out, err = self.run_main(self.federation())
        self.assertEqual((code, out, self.stub.to("/v1/messages")), (1, "", []))
        self.assertIn("HTTP 401 authentication_error: Authentication failed", err)
        self.assertIn("authentication history", err)

    def test_every_missing_variable_is_named_and_nothing_is_requested(self):
        env = self.federation(ANTHROPIC_FEDERATION_RULE_ID="", ANTHROPIC_WORKSPACE_ID="  ")
        del env["ANTHROPIC_SERVICE_ACCOUNT_ID"]
        code, out, err = self.run_main(env)
        self.assertEqual((code, out, self.stub.requests), (2, "", []))
        missing = err.split("missing: ")[1].split(". In the workflow")[0]
        self.assertEqual(missing, "ANTHROPIC_FEDERATION_RULE_ID, ANTHROPIC_SERVICE_ACCOUNT_ID, ANTHROPIC_WORKSPACE_ID")

    def test_without_the_runner_variables_a_single_use_token_file_is_read(self):
        jwt_file = Path(self.tmp.name) / "jwt"
        jwt_file.write_text("jwt-file\n", encoding="utf-8")
        self.script([], [access("tok-1")], [answer("a")])
        env = self.federation(ACTIONS_ID_TOKEN_REQUEST_URL=None, ACTIONS_ID_TOKEN_REQUEST_TOKEN=None, ANTHROPIC_IDENTITY_TOKEN_FILE=str(jwt_file))
        self.assertEqual(self.run_main(env)[0], 0)
        self.assertEqual(self.stub.to("/v1/oauth/token")[0]["body"]["assertion"], "jwt-file")
        jwt_file.write_text("", encoding="utf-8")
        code, out, err = self.run_main(env)
        self.assertEqual(code, 2)
        self.assertIn("empty", err)

    def test_no_identity_token_source_is_a_configuration_error(self):
        code, out, err = self.run_main(self.federation(ACTIONS_ID_TOKEN_REQUEST_URL=None, ACTIONS_ID_TOKEN_REQUEST_TOKEN=None))
        self.assertEqual((code, self.stub.requests), (2, []))
        self.assertIn("id-token: write", err)

    def test_github_refusing_a_token_says_what_the_job_needs(self):
        self.script([(403, {"message": "denied"}, {})], [access("tok")], [answer("x")])
        code, out, err = self.run_main(self.federation())
        self.assertEqual((code, self.stub.to("/v1/oauth/token")), (1, []))
        self.assertIn("id-token: write", err)


@unittest.skipUnless(HAVE_SDK, "needs the anthropic package")
class AskTests(Case):
    def key_env(self) -> dict:
        return {"ANTHROPIC_BASE_URL": self.stub.url, "ANTHROPIC_API_KEY": KEY}

    def test_an_api_key_is_used_alone_and_federation_is_not_tried(self):
        self.stub.replies["/v1/messages"] = [answer("ok")]
        code, out, err = self.run_main({**self.federation(), "ANTHROPIC_API_KEY": KEY}, "p", "--system", "Answer only in the requested format.")
        self.assertEqual((code, out), (0, "ok"))
        (call,) = self.stub.requests  # one request: no GitHub token, no exchange
        self.assertEqual(call["path"], "/v1/messages")
        self.assertIn(KEY, (call["headers"].get("x-api-key"), call["headers"].get("authorization", "").replace("Bearer ", "")))
        self.assertEqual(call["body"]["system"], "Answer only in the requested format.")

    def test_a_401_with_an_api_key_is_final(self):
        self.stub.replies["/v1/messages"] = [UNAUTHORIZED]
        code, out, err = self.run_main(self.key_env())
        self.assertEqual((code, len(self.stub.requests)), (1, 1))
        self.assertNotIn(KEY, err)

    def test_with_nothing_configured_nothing_is_requested_and_both_ways_are_named(self):
        code, out, err = self.run_main({"ANTHROPIC_BASE_URL": self.stub.url})
        self.assertEqual((code, self.stub.requests), (2, []))
        self.assertIn("ANTHROPIC_API_KEY", err)
        self.assertIn("ANTHROPIC_FEDERATION_RULE_ID", err)

    def test_an_empty_prompt_is_a_usage_error(self):
        self.assertEqual(self.run_main(self.key_env(), "  \n")[0:1] + (self.stub.requests,), (2, []))

    def test_a_rate_limit_is_retried_and_a_bad_request_is_not(self):
        self.stub.replies["/v1/messages"] = [(429, {"error": {"type": "rate_limit_error", "message": "slow down"}}, {"retry-after": "1"}), answer("fine")]
        code, out, err = self.run_main(self.key_env())
        self.assertEqual((code, out, len(self.stub.requests)), (0, "fine", 2))
        self.stub.requests.clear()
        self.stub.replies["/v1/messages"] = [(400, {"error": {"type": "invalid_request_error", "message": "model: not found"}}, {})]
        code, out, err = self.run_main(self.key_env())
        self.assertEqual((code, len(self.stub.requests)), (1, 1))
        self.assertIn("HTTP 400 invalid_request_error: model: not found", err)

    def test_a_service_that_keeps_failing_is_given_up_after_three_attempts(self):
        self.stub.replies["/v1/messages"] = [(529, {"error": {"type": "overloaded_error", "message": "Overloaded"}}, {})]
        code, out, err = self.run_main(self.key_env())
        self.assertEqual((code, len(self.stub.requests)), (1, 3))
        self.assertIn("overloaded_error", err)

    def test_a_refusal_or_an_answer_without_text_fails_instead_of_printing_nothing(self):
        self.stub.replies["/v1/messages"] = [(200, {"content": [], "stop_reason": "refusal"}, {})]
        code, out, err = self.run_main(self.key_env())
        self.assertEqual((code, out), (1, ""))
        self.assertIn("refused", err)
        self.stub.replies["/v1/messages"] = [(200, {"content": [{"type": "thinking", "thinking": ""}], "stop_reason": "max_tokens"}, {})]
        code, out, err = self.run_main(self.key_env())
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no text block", err)

    def test_the_model_is_required(self):
        with mock.patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit) as stop:
            aa.main([])
        self.assertEqual(stop.exception.code, 2)


class WithoutTheSdk(Case):
    def test_a_missing_package_is_a_configuration_error_that_says_how_to_install_it(self):
        with mock.patch.dict(sys.modules, {"anthropic": None}):
            code, out, err = self.run_main({"ANTHROPIC_API_KEY": KEY})
        self.assertEqual((code, out), (2, ""))
        self.assertIn("pip install anthropic", err)


if __name__ == "__main__":
    unittest.main()
