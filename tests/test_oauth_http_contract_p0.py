"""HTTP-level P0 OAuth contract tests against the real mcp 2.4.1 auth routes.

No Postgres or HTTP client is required: the Starlette auth app and the bearer
challenge middleware are invoked directly through their ASGI interface.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import unittest
from urllib.parse import parse_qs, urlencode, urlparse

from mcp.server.auth.middleware.bearer_auth import RequireAuthMiddleware
from mcp.server.auth.routes import (
    build_resource_metadata_url,
    create_auth_routes,
    create_protected_resource_routes,
)
from starlette.applications import Starlette

from hwpx_mcp.security.oauth_provider import SingleUserOAuthProvider, build_auth_settings
from oauth_p0_support import InMemoryOAuthStore, asgi_request

BASE = "https://example.test"
RESOURCE = BASE + "/mcp"
REDIRECT_URI = "https://claude.ai/api/mcp/auth_callback"
PASSPHRASE = "x" * 16


class OAuthHttpContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = [time.time()]
        self.store = InMemoryOAuthStore(clock=lambda: self.now[0])
        self.provider = SingleUserOAuthProvider(
            base_url=BASE,
            resource_url=RESOURCE,
            passphrase=PASSPHRASE,
            store=self.store,
        )
        self.settings = build_auth_settings(base_url=BASE, resource_url=RESOURCE)
        routes = create_auth_routes(
            self.provider,
            self.settings.issuer_url,
            None,
            self.settings.client_registration_options,
            self.settings.revocation_options,
        )
        routes += create_protected_resource_routes(
            self.settings.resource_server_url,
            [self.settings.issuer_url],
            scopes_supported=self.settings.scopes_supported,
        )
        self.app = Starlette(routes=routes)

    async def _get(self, path, query=None):
        query_string = urlencode(query) if query else ""
        status, headers, body = await asgi_request(
            self.app, "GET", path, query=query_string
        )
        return status, headers, body

    async def _post_form(self, path, **form):
        status, headers, body = await asgi_request(
            self.app,
            "POST",
            path,
            body=urlencode(form).encode(),
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        return status, headers, body

    async def _post_json(self, path, payload):
        return await asgi_request(
            self.app,
            "POST",
            path,
            body=json.dumps(payload).encode(),
            headers={"content-type": "application/json"},
        )

    async def _authorize_and_exchange(self):
        registration = {
            "client_name": "P0 contract test (public client)",
            "redirect_uris": [REDIRECT_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": "hwpx offline_access",
        }
        status, _headers, body = await self._post_json("/register", registration)
        self.assertEqual(status, 201, body)
        client = json.loads(body)
        self.assertEqual(client["token_endpoint_auth_method"], "none")
        self.assertNotIn("client_secret", client)
        client_id = client["client_id"]

        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        status, headers, _body = await self._get(
            "/authorize",
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "state": "state-1",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "hwpx offline_access",
                "resource": RESOURCE,
            },
        )
        self.assertEqual(status, 302, headers)
        approval_url = headers["location"]
        self.assertTrue(approval_url.startswith(BASE + "/oauth/approve?request="))
        request_id = parse_qs(urlparse(approval_url).query)["request"][0]
        ok, redirect = self.provider.approve(request_id, PASSPHRASE)
        self.assertTrue(ok, redirect)
        code = parse_qs(urlparse(redirect).query)["code"][0]

        status, _headers, body = await self._post_form(
            "/token",
            grant_type="authorization_code",
            code=code,
            redirect_uri=REDIRECT_URI,
            client_id=client_id,
            code_verifier=verifier,
            resource=RESOURCE,
        )
        self.assertEqual(status, 200, body)
        return client_id, code, verifier, json.loads(body)

    async def test_discovery_metadata_contract(self):
        status, _headers, body = await self._get("/.well-known/oauth-authorization-server")
        self.assertEqual(status, 200)
        metadata = json.loads(body)
        self.assertEqual(metadata["issuer"], BASE)  # no trailing slash
        self.assertEqual(metadata["token_endpoint"], BASE + "/token")
        self.assertIn("none", metadata["token_endpoint_auth_methods_supported"])
        self.assertIn("offline_access", metadata["scopes_supported"])
        self.assertIn("hwpx", metadata["scopes_supported"])
        self.assertIn("S256", metadata["code_challenge_methods_supported"])
        self.assertEqual(metadata["revocation_endpoint"], BASE + "/revoke")

        status, _headers, body = await self._get(
            "/.well-known/oauth-protected-resource/mcp"
        )
        self.assertEqual(status, 200)
        prm = json.loads(body)
        self.assertEqual(prm["resource"], RESOURCE)
        self.assertEqual(prm["authorization_servers"], [BASE])  # no trailing slash
        self.assertEqual(prm["scopes_supported"], ["hwpx", "offline_access"])

    async def test_public_client_flow_refresh_replay_and_grace_expiry(self):
        client_id, code, verifier, token1 = await self._authorize_and_exchange()
        self.assertEqual(token1["token_type"], "Bearer")
        self.assertEqual(token1["expires_in"], 3600)
        self.assertEqual(set(token1["scope"].split()), {"hwpx", "offline_access"})
        self.assertTrue(token1["refresh_token"])

        # A reused authorization code is rejected as RFC 6749 invalid_grant (400).
        status, _headers, body = await self._post_form(
            "/token",
            grant_type="authorization_code",
            code=code,
            redirect_uri=REDIRECT_URI,
            client_id=client_id,
            code_verifier=verifier,
            resource=RESOURCE,
        )
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"], "invalid_grant")

        # Normal refresh rotation.
        status, _headers, body = await self._post_form(
            "/token",
            grant_type="refresh_token",
            refresh_token=token1["refresh_token"],
            client_id=client_id,
        )
        self.assertEqual(status, 200, body)
        token2 = json.loads(body)
        self.assertNotEqual(token2["refresh_token"], token1["refresh_token"])
        self.assertEqual(token2["expires_in"], 3600)

        # Retry with the old refresh token inside the 120 s grace window returns
        # the identical token pair (idempotent replay, no second rotation).
        status, _headers, body = await self._post_form(
            "/token",
            grant_type="refresh_token",
            refresh_token=token1["refresh_token"],
            client_id=client_id,
        )
        self.assertEqual(status, 200, body)
        replayed = json.loads(body)
        self.assertEqual(replayed["access_token"], token2["access_token"])
        self.assertEqual(replayed["refresh_token"], token2["refresh_token"])

        # After the grace window the old refresh token is a standard 400 invalid_grant.
        self.now[0] += 121
        status, _headers, body = await self._post_form(
            "/token",
            grant_type="refresh_token",
            refresh_token=token1["refresh_token"],
            client_id=client_id,
        )
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"], "invalid_grant")

        # The current refresh token still rotates normally.
        status, _headers, body = await self._post_form(
            "/token",
            grant_type="refresh_token",
            refresh_token=token2["refresh_token"],
            client_id=client_id,
        )
        self.assertEqual(status, 200, body)
        token3 = json.loads(body)
        self.assertNotEqual(token3["refresh_token"], token2["refresh_token"])

    async def test_revocation_endpoint_cancels_replay_and_refresh(self):
        client_id, _code, _verifier, token1 = await self._authorize_and_exchange()
        # Rotate once so the old refresh token sits inside its replay grace window.
        status, _headers, body = await self._post_form(
            "/token",
            grant_type="refresh_token",
            refresh_token=token1["refresh_token"],
            client_id=client_id,
        )
        self.assertEqual(status, 200, body)
        token2 = json.loads(body)

        status, _headers, _body = await self._post_form(
            "/revoke",
            token=token2["access_token"],
            token_type_hint="access_token",
            client_id=client_id,
        )
        self.assertEqual(status, 200)

        # Family revocation clears grace, so the old token no longer replays.
        status, _headers, body = await self._post_form(
            "/token",
            grant_type="refresh_token",
            refresh_token=token1["refresh_token"],
            client_id=client_id,
        )
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"], "invalid_grant")

        status, _headers, body = await self._post_form(
            "/token",
            grant_type="refresh_token",
            refresh_token=token2["refresh_token"],
            client_id=client_id,
        )
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"], "invalid_grant")

    async def test_unauthenticated_mcp_challenge_header(self):
        async def inner(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        metadata_url = build_resource_metadata_url(self.settings.resource_server_url)
        guarded = RequireAuthMiddleware(
            inner,
            ["hwpx"],
            resource_metadata_url=metadata_url,
            scopes_supported=self.settings.scopes_supported,
        )
        status, headers, body = await asgi_request(guarded, "POST", "/mcp", body=b"{}")
        self.assertEqual(status, 401)
        header = headers.get("www-authenticate", "")
        self.assertTrue(header.startswith("Bearer "), header)
        self.assertIn(
            f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"',
            header,
        )
        self.assertIn('scope="hwpx offline_access"', header)
        self.assertEqual(json.loads(body)["error"], "invalid_token")


if __name__ == "__main__":
    unittest.main()
