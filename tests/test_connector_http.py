"""Connector edge: Origin allowlist, CORS preflight, sanitized access log, consent page data."""
from __future__ import annotations

import asyncio
import logging
import os
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull

from hwpx_mcp.security import connector_http
from hwpx_mcp.security.connector_http import (
    ConnectorAccessLog,
    ConnectorCors,
    allowed_origins,
    build_transport_security,
    token_fingerprint,
)
from hwpx_mcp.security.oauth_provider import SingleUserOAuthProvider
from oauth_p0_support import InMemoryOAuthStore

BASE = "https://example.test"
RESOURCE = BASE + "/mcp"
PASSPHRASE = "p" * 16


async def _call(app, *, method="POST", path="/mcp", headers=(), body=b""):
    sent = []
    received = []
    chunks = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        if chunks:
            return chunks.pop(0)
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
    }
    await app(scope, receive, send)
    return sent, received


class OriginTests(unittest.TestCase):
    def test_public_host_and_ai_clients_are_allowed(self):
        origins = allowed_origins("hwpx.example.com")
        self.assertEqual(origins[0], "https://hwpx.example.com")
        for origin in ("https://claude.ai", "https://claude.com", "https://chatgpt.com"):
            self.assertIn(origin, origins)
        settings = build_transport_security("hwpx.example.com")
        self.assertTrue(settings.enable_dns_rebinding_protection)
        self.assertIn("https://claude.ai", settings.allowed_origins)
        self.assertIn("hwpx.example.com", settings.allowed_hosts)

    def test_extra_origins_from_environment(self):
        with mock.patch.dict(os.environ, {"MCP_EXTRA_ALLOWED_ORIGINS": "https://a.example/, https://b.example"}):
            origins = allowed_origins("h.example")
        self.assertIn("https://a.example", origins)
        self.assertIn("https://b.example", origins)
        self.assertEqual(len(origins), len(set(origins)))

    def test_local_settings_keep_loopback(self):
        settings = build_transport_security("")
        self.assertIn("127.0.0.1:*", settings.allowed_hosts)
        self.assertIn("https://claude.ai", settings.allowed_origins)


class CorsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.inner_calls = 0

        async def inner(scope, receive, send):
            self.inner_calls += 1
            await send({"type": "http.response.start", "status": 401, "headers": [(b"www-authenticate", b"Bearer x")]})
            await send({"type": "http.response.body", "body": b"{}"})

        self.app = ConnectorCors(inner, origins=["https://claude.ai"])

    async def test_preflight_is_answered_before_auth(self):
        sent, _ = await _call(
            self.app,
            method="OPTIONS",
            headers=[("Origin", "https://claude.ai"), ("Access-Control-Request-Method", "POST")],
        )
        self.assertEqual(sent[0]["status"], 204)
        headers = dict(sent[0]["headers"])
        self.assertEqual(headers[b"access-control-allow-origin"], b"https://claude.ai")
        self.assertIn(b"authorization", headers[b"access-control-allow-headers"])
        self.assertEqual(self.inner_calls, 0)

    async def test_actual_response_exposes_www_authenticate(self):
        sent, _ = await _call(self.app, headers=[("Origin", "https://claude.ai")])
        headers = dict(sent[0]["headers"])
        self.assertIn(b"www-authenticate", headers[b"access-control-expose-headers"])
        self.assertEqual(sent[0]["status"], 401)

    async def test_unknown_origin_passes_through_untouched(self):
        sent, _ = await _call(self.app, headers=[("Origin", "https://evil.example")])
        headers = dict(sent[0]["headers"])
        self.assertNotIn(b"access-control-allow-origin", headers)

    async def test_non_connector_path_is_not_wrapped(self):
        sent, _ = await _call(self.app, method="GET", path="/artifacts/doc_x", headers=[("Origin", "https://claude.ai")])
        self.assertNotIn(b"access-control-allow-origin", dict(sent[0]["headers"]))


class AccessLogTests(unittest.IsolatedAsyncioTestCase):
    async def test_refused_bearer_is_explained_without_the_token(self):
        async def inner(scope, receive, send):
            await send({"type": "http.response.start", "status": 401, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def diagnose(token):
            return "expired"

        app = ConnectorAccessLog(inner, diagnose_token=diagnose)
        secret = "at_" + "s" * 40
        with self.assertLogs("hwpx.connector", level="INFO") as logs:
            await _call(app, headers=[("Authorization", "Bearer " + secret), ("User-Agent", "Claude-User"),
                                      ("MCP-Protocol-Version", "2025-06-18")])
        line = "\n".join(logs.output)
        self.assertIn("status=401", line)
        self.assertIn("why=expired", line)
        self.assertIn("tok=" + token_fingerprint(secret), line)
        self.assertIn("mcp=2025-06-18", line)
        self.assertNotIn(secret, line)

    async def test_token_request_body_reaches_the_handler_and_secrets_stay_out(self):
        seen = {}

        async def inner(scope, receive, send):
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if not message.get("more_body"):
                    break
            seen["body"] = body
            await send({"type": "http.response.start", "status": 400, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        app = ConnectorAccessLog(inner)
        body = b"grant_type=refresh_token&refresh_token=rt_SECRETVALUE&client_id=abc123&client_secret=CS_SECRET"
        with self.assertLogs("hwpx.connector", level="INFO") as logs:
            await _call(app, path="/token", body=body,
                        headers=[("Content-Type", "application/x-www-form-urlencoded")])
        self.assertEqual(seen["body"], body)
        line = "\n".join(logs.output)
        self.assertIn("grant=refresh_token", line)
        self.assertIn("client=abc123", line)
        self.assertNotIn("SECRETVALUE", line)
        self.assertNotIn("CS_SECRET", line)

    async def test_health_and_other_paths_are_not_logged(self):
        async def inner(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        app = ConnectorAccessLog(inner)
        logger = logging.getLogger("hwpx.connector")
        with mock.patch.object(logger, "log") as log:
            await _call(app, method="GET", path="/health")
        log.assert_not_called()


class ConsentPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = InMemoryOAuthStore()
        self.provider = SingleUserOAuthProvider(
            base_url=BASE, resource_url=RESOURCE, passphrase=PASSPHRASE, store=self.store
        )
        self.client = OAuthClientInformationFull(
            client_id="client-1",
            client_name="Claude",
            redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
            token_endpoint_auth_method="none",
        )
        await self.provider.register_client(self.client)
        params = AuthorizationParams(
            state="st",
            scopes=["hwpx"],
            code_challenge="c" * 43,
            redirect_uri="https://claude.ai/api/mcp/auth_callback",
            redirect_uri_provided_explicitly=True,
            resource=RESOURCE,
        )
        url = await self.provider.authorize(self.client, params)
        self.request_id = parse_qs(urlparse(url).query)["request"][0]

    async def test_view_names_client_and_redirect_host(self):
        view = self.provider.approval_view(self.request_id)
        self.assertEqual(view["status"], "ready")
        self.assertEqual(view["client_name"], "Claude")
        self.assertEqual(view["redirect_host"], "claude.ai")
        self.assertGreater(view["expires_in"], 60)

    async def test_resubmit_after_approval_returns_the_same_redirect(self):
        ok, first = self.provider.approve(self.request_id, PASSPHRASE)
        self.assertTrue(ok)
        self.assertEqual(self.provider.approval_view(self.request_id)["status"], "approved")
        ok_again, second = self.provider.approve(self.request_id, PASSPHRASE)
        self.assertTrue(ok_again)
        self.assertEqual(first, second)
        wrong, message = self.provider.approve(self.request_id, "w" * 16)
        self.assertFalse(wrong)
        self.assertIn("expired", message)

    async def test_recent_approval_expires_with_the_code(self):
        ok, _ = self.provider.approve(self.request_id, PASSPHRASE)
        self.assertTrue(ok)
        url, _exp = self.provider._recent_approvals[self.request_id]
        self.provider._recent_approvals[self.request_id] = (url, time.time() - 1)
        self.assertEqual(self.provider.approval_view(self.request_id)["status"], "missing")

    async def test_diagnose_access_token_reasons(self):
        self.assertEqual(await self.provider.diagnose_access_token("at_nope"), "missing")
        ok, redirect = self.provider.approve(self.request_id, PASSPHRASE)
        code = parse_qs(urlparse(redirect).query)["code"][0]
        loaded = await self.provider.load_authorization_code(self.client, code)
        token = await self.provider.exchange_authorization_code(self.client, loaded)
        self.assertEqual(await self.provider.diagnose_access_token(token.access_token), "active")
        await self.provider.revoke_token(await self.provider.load_access_token(token.access_token))
        self.assertEqual(await self.provider.diagnose_access_token(token.access_token), "revoked")


if __name__ == "__main__":
    unittest.main()
