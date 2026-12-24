"""P0 OAuth stability contract tests (no Postgres required).

Covers the refresh-token replay grace window, RFC 6749 invalid_grant error
mapping, TTL defaults/env overrides, canonical metadata (issuer trailing slash,
offline_access, token_endpoint_auth_methods includes none, revocation endpoint),
and throttled cleanup.
"""
from __future__ import annotations

import asyncio
import importlib
import os
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from mcp.server.auth.provider import TokenError
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

import hwpx_mcp.security.oauth_provider as oauth_provider
from hwpx_mcp.security.oauth_provider import SingleUserOAuthProvider, build_auth_settings
from oauth_p0_support import InMemoryOAuthStore

RESOURCE = "https://example.test/mcp"


def _client() -> OAuthClientInformationFull:
    return OAuthClientInformationFull.model_validate(
        {
            "client_id": "client-1",
            "client_secret": "secret-1",
            "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post",
            "scope": "hwpx offline_access",
        }
    )


class OAuthProviderSettingsTests(unittest.TestCase):
    def test_auth_settings_metadata_contract(self):
        from mcp.server.auth.routes import build_metadata

        settings = build_auth_settings(
            base_url="https://example.test/", resource_url="https://example.test/mcp/"
        )
        self.assertEqual(str(settings.issuer_url), "https://example.test")
        self.assertEqual(str(settings.resource_server_url), "https://example.test/mcp")
        self.assertEqual(settings.scopes_supported, ["hwpx", "offline_access"])
        self.assertTrue(settings.revocation_options.enabled)
        self.assertTrue(settings.validate_token_resource)

        metadata = build_metadata(
            settings.issuer_url,
            None,
            settings.client_registration_options,
            settings.revocation_options,
        )
        self.assertEqual(str(metadata.issuer), "https://example.test")
        self.assertIn("offline_access", metadata.scopes_supported)
        self.assertIn("hwpx", metadata.scopes_supported)
        self.assertIn("none", metadata.token_endpoint_auth_methods_supported)
        self.assertIn("S256", metadata.code_challenge_methods_supported)
        self.assertEqual(str(metadata.revocation_endpoint), "https://example.test/revoke")

    def test_ttl_defaults_and_env_overrides(self):
        self.assertEqual(oauth_provider.ACCESS_TOKEN_TTL_SECONDS, 3600)
        self.assertEqual(oauth_provider.PENDING_TTL_SECONDS, 900)
        self.assertEqual(oauth_provider.REFRESH_TOKEN_TTL_SECONDS, 30 * 24 * 60 * 60)
        self.assertEqual(oauth_provider.REFRESH_GRACE_SECONDS, 120)
        try:
            with mock.patch.dict(
                os.environ,
                {
                    "HWPX_OAUTH_ACCESS_TTL_SECONDS": "120",
                    "HWPX_OAUTH_PENDING_TTL_SECONDS": "60",
                    "HWPX_OAUTH_REFRESH_GRACE_SECONDS": "30",
                    "HWPX_OAUTH_CLEANUP_INTERVAL_SECONDS": "5",
                },
            ):
                reloaded = importlib.reload(oauth_provider)
                self.assertEqual(reloaded.ACCESS_TOKEN_TTL_SECONDS, 120)
                self.assertEqual(reloaded.PENDING_TTL_SECONDS, 60)
                self.assertEqual(reloaded.REFRESH_GRACE_SECONDS, 30)
                self.assertEqual(reloaded.CLEANUP_MIN_INTERVAL_SECONDS, 5)
        finally:
            importlib.reload(oauth_provider)


class OAuthProviderFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = [time.time()]
        self.store = InMemoryOAuthStore(clock=lambda: self.now[0])
        self.provider = SingleUserOAuthProvider(
            base_url="https://example.test",
            resource_url=RESOURCE,
            passphrase="x" * 16,
            store=self.store,
        )
        self.client = _client()

    async def _issue_first_tokens(self, scopes=None):
        await self.provider.register_client(self.client)
        params = oauth_provider.AuthorizationParams(
            state="state-1",
            scopes=scopes if scopes is not None else ["hwpx", "offline_access"],
            code_challenge="abc",
            redirect_uri=self.client.redirect_uris[0],
            redirect_uri_provided_explicitly=True,
            resource=RESOURCE,
        )
        url = await self.provider.authorize(self.client, params)
        request_id = parse_qs(urlparse(url).query)["request"][0]
        ok, redirect = self.provider.approve(request_id, "x" * 16)
        self.assertTrue(ok, redirect)
        code = parse_qs(urlparse(redirect).query)["code"][0]
        auth_code = await self.provider.load_authorization_code(self.client, code)
        self.assertIsNotNone(auth_code)
        token = await self.provider.exchange_authorization_code(self.client, auth_code)
        return auth_code, token

    async def test_authorization_code_flow_and_single_use_invalid_grant(self):
        auth_code, token = await self._issue_first_tokens(scopes=["hwpx"])
        self.assertIsInstance(token, OAuthToken)
        self.assertEqual(token.expires_in, 3600)
        self.assertEqual(set(token.scope.split()), {"hwpx", "offline_access"})
        self.assertTrue(token.refresh_token)

        with self.assertRaises(TokenError) as ctx:
            await self.provider.exchange_authorization_code(self.client, auth_code)
        self.assertEqual(ctx.exception.error, "invalid_grant")

        # The consumed code is no longer loadable.
        self.assertIsNone(
            await self.provider.load_authorization_code(self.client, auth_code.code)
        )

    async def test_refresh_rotation_replays_identically_inside_grace_window(self):
        _, token1 = await self._issue_first_tokens()
        rt1 = await self.provider.load_refresh_token(self.client, token1.refresh_token)
        self.assertIsNotNone(rt1)
        token2 = await self.provider.exchange_refresh_token(self.client, rt1, ["hwpx"])
        self.assertNotEqual(token2.refresh_token, token1.refresh_token)
        self.assertEqual(token2.expires_in, 3600)
        self.assertEqual(set(token2.scope.split()), {"hwpx", "offline_access"})

        # Strict get() still hides the revoked token.
        self.assertIsNone(self.store.get("refresh", token1.refresh_token))

        # A retry inside 120 s loads the rotated token and gets the same response.
        rt_retry = await self.provider.load_refresh_token(self.client, token1.refresh_token)
        self.assertIsNotNone(rt_retry)
        token2_again = await self.provider.exchange_refresh_token(self.client, rt_retry, ["hwpx"])
        self.assertEqual(token2_again.access_token, token2.access_token)
        self.assertEqual(token2_again.refresh_token, token2.refresh_token)
        self.assertEqual(token2_again.expires_in, token2.expires_in)
        # No second rotation happened: exactly one active refresh token remains.
        active_refresh = [
            key for (kind, key), row in self.store.rows.items()
            if kind == "refresh" and row["revoked_at"] is None
        ]
        self.assertEqual(active_refresh, [token2.refresh_token])

        # A third retry still replays the same pair.
        rt_retry_again = await self.provider.load_refresh_token(self.client, token1.refresh_token)
        token2_third = await self.provider.exchange_refresh_token(
            self.client, rt_retry_again, ["hwpx"]
        )
        self.assertEqual(token2_third.refresh_token, token2.refresh_token)

        # Once the grace window has elapsed the old token is rejected as invalid_grant.
        self.now[0] += 121
        self.assertIsNone(self.store.get_replay("refresh", token1.refresh_token))
        self.assertIsNone(await self.provider.load_refresh_token(self.client, token1.refresh_token))
        with self.assertRaises(TokenError) as ctx:
            await self.provider.exchange_refresh_token(self.client, rt1, ["hwpx"])
        self.assertEqual(ctx.exception.error, "invalid_grant")

        # The newly rotated token still works after the old token's grace expired.
        rt2 = await self.provider.load_refresh_token(self.client, token2.refresh_token)
        self.assertIsNotNone(rt2)

    async def test_concurrent_refresh_attempts_receive_same_replayed_pair(self):
        _, token1 = await self._issue_first_tokens()
        rt_a = await self.provider.load_refresh_token(self.client, token1.refresh_token)
        rt_b = await self.provider.load_refresh_token(self.client, token1.refresh_token)
        token_a, token_b = await asyncio.gather(
            self.provider.exchange_refresh_token(self.client, rt_a, ["hwpx"]),
            self.provider.exchange_refresh_token(self.client, rt_b, ["hwpx"]),
        )
        # Only one rotation happened; the racing second request got the replay.
        self.assertEqual(token_a.access_token, token_b.access_token)
        self.assertEqual(token_a.refresh_token, token_b.refresh_token)
        self.assertNotEqual(token_a.refresh_token, token1.refresh_token)
        active_refresh = [
            key for (kind, key), row in self.store.rows.items()
            if kind == "refresh" and row["revoked_at"] is None
        ]
        self.assertEqual(active_refresh, [token_a.refresh_token])

    async def test_revoked_family_clears_replay_grace(self):
        _, token1 = await self._issue_first_tokens()
        rt1 = await self.provider.load_refresh_token(self.client, token1.refresh_token)
        token2 = await self.provider.exchange_refresh_token(self.client, rt1, ["hwpx"])

        access2 = await self.provider.load_access_token(token2.access_token)
        self.assertIsNotNone(access2)
        await self.provider.revoke_token(access2)

        self.assertIsNone(self.store.get_replay("refresh", token1.refresh_token))
        self.assertIsNone(await self.provider.load_refresh_token(self.client, token1.refresh_token))
        with self.assertRaises(TokenError) as ctx:
            await self.provider.exchange_refresh_token(self.client, rt1, ["hwpx"])
        self.assertEqual(ctx.exception.error, "invalid_grant")

    async def test_cleanup_is_throttled_between_token_requests(self):
        self.assertEqual(self.store.cleanup_calls, 0)
        await self.provider.load_access_token("at_missing")
        await self.provider.load_access_token("at_missing")
        self.assertEqual(self.store.cleanup_calls, 1)
        self.provider._last_cleanup -= oauth_provider.CLEANUP_MIN_INTERVAL_SECONDS + 1
        await self.provider.load_access_token("at_missing")
        self.assertEqual(self.store.cleanup_calls, 2)


if __name__ == "__main__":
    unittest.main()
