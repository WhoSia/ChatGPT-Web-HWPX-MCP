from __future__ import annotations

import asyncio
import os
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

from hwpx_mcp.security.auth_store import DurableOAuthStore
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

HWPX_SCOPE = "hwpx"
OFFLINE_SCOPE = "offline_access"
SUBJECT = "hwpx-owner"


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


# P0 stability tuning: fewer refreshes (60 min), more room for the human
# approval step after a Render cold start (15 min), and a 120 s idempotent
# replay window for rotated refresh tokens (lost-response retries).
ACCESS_TOKEN_TTL_SECONDS = _env_int("HWPX_OAUTH_ACCESS_TTL_SECONDS", 60 * 60, minimum=1)
REFRESH_TOKEN_TTL_SECONDS = _env_int("HWPX_OAUTH_REFRESH_TTL_SECONDS", 30 * 24 * 60 * 60, minimum=1)
PENDING_TTL_SECONDS = _env_int("HWPX_OAUTH_PENDING_TTL_SECONDS", 15 * 60, minimum=1)
REFRESH_GRACE_SECONDS = _env_int("HWPX_OAUTH_REFRESH_GRACE_SECONDS", 120, minimum=0)
CLEANUP_MIN_INTERVAL_SECONDS = _env_int("HWPX_OAUTH_CLEANUP_INTERVAL_SECONDS", 30, minimum=0)
AUTH_CODE_TTL_SECONDS = 300
MAX_APPROVAL_ATTEMPTS = 5


def _host_of(url: str) -> str:
    try:
        return urlparse(url).hostname or ""
    except ValueError:
        return ""


@dataclass
class PendingAuthorization:
    client_id: str
    params: AuthorizationParams
    expires_at: float
    attempts: int = 0


class SingleUserOAuthProvider(
    OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]
):
    """Single-user OAuth 2.1 provider with durable encrypted server-side state."""

    def __init__(
        self,
        *,
        base_url: str,
        resource_url: str,
        passphrase: str,
        store: DurableOAuthStore,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.resource_url = resource_url
        self.passphrase = passphrase
        self.store = store
        self._last_cleanup = float("-inf")
        # request_id -> (redirect_url, expires_at). A browser that loses the
        # 303 to the client's callback (closed popup, flaky network, double
        # submit) can resubmit and receive the same, still single-use code.
        self._recent_approvals: dict[str, tuple[str, float]] = {}

    @property
    def configured(self) -> bool:
        return len(self.passphrase) >= 12

    @property
    def state_store_mode(self) -> str:
        return self.store.mode

    @staticmethod
    async def _store_call(func, *args, **kwargs):
        """Run blocking store drivers off the event loop (Postgres round-trips)."""
        return await asyncio.to_thread(func, *args, **kwargs)

    def _cleanup(self) -> None:
        # Token exchanges used to run DELETE cleanup on every request. Throttling
        # keeps the token endpoint to the queries it actually needs while still
        # sweeping expired rows regularly.
        now = time.monotonic()
        if (
            CLEANUP_MIN_INTERVAL_SECONDS > 0
            and (now - self._last_cleanup) < CLEANUP_MIN_INTERVAL_SECONDS
        ):
            return
        self._last_cleanup = now
        self.store.cleanup()

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await self._store_call(self.store.get, "client", client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        await self._store_call(
            self.store.put,
            "client",
            client_info.client_id,
            client_info,
            client_id=client_info.client_id,
        )

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        await self._store_call(self._cleanup)
        request_id = secrets.token_urlsafe(32)
        pending = PendingAuthorization(
            client_id=client.client_id,
            params=params,
            expires_at=time.time() + PENDING_TTL_SECONDS,
        )
        await self._store_call(
            self.store.put,
            "pending",
            request_id,
            pending,
            client_id=client.client_id,
            expires_at=pending.expires_at,
        )
        return f"{self.base_url}/oauth/approve?{urlencode({'request': request_id})}"

    def approval_status(self, request_id: str) -> str:
        self._cleanup()
        pending = self.store.get("pending", request_id)
        if pending is None:
            return "missing"
        if not self.configured:
            return "unconfigured"
        return "ready"

    def approval_view(self, request_id: str) -> dict:
        """What the consent page shows: who is asking and where the browser returns."""
        self._cleanup()
        recent = self._recent_approval(request_id)
        if recent is not None:
            return {"status": "approved", "redirect_host": _host_of(recent)}
        pending: PendingAuthorization | None = self.store.get("pending", request_id)
        if pending is None:
            return {"status": "missing"}
        if not self.configured:
            return {"status": "unconfigured"}
        client = self.store.get("client", pending.client_id)
        name = str(getattr(client, "client_name", "") or "").strip() if client is not None else ""
        return {
            "status": "ready",
            "client_name": name[:80] or "MCP client",
            "redirect_host": _host_of(str(pending.params.redirect_uri)),
            "expires_in": max(0, int(pending.expires_at - time.time())),
        }

    def _recent_approval(self, request_id: str) -> str | None:
        now = time.time()
        for key, (_url, expires_at) in list(self._recent_approvals.items()):
            if expires_at <= now:
                self._recent_approvals.pop(key, None)
        entry = self._recent_approvals.get(request_id)
        return entry[0] if entry else None

    def approve(self, request_id: str, supplied_passphrase: str) -> tuple[bool, str]:
        self._cleanup()
        pending: PendingAuthorization | None = self.store.get("pending", request_id)
        if pending is None:
            recent = self._recent_approval(request_id)
            if recent is not None and self.configured and secrets.compare_digest(
                supplied_passphrase.encode(), self.passphrase.encode()
            ):
                return True, recent
            return False, "Authorization request expired or is unknown."
        if not self.configured:
            return False, "P11_OAUTH_PASSPHRASE is not configured with at least 12 characters."

        if not secrets.compare_digest(supplied_passphrase.encode(), self.passphrase.encode()):
            pending.attempts += 1
            if pending.attempts >= MAX_APPROVAL_ATTEMPTS:
                self.store.delete("pending", request_id)
                return False, "Too many failed approval attempts; restart authorization."
            self.store.put(
                "pending",
                request_id,
                pending,
                client_id=pending.client_id,
                expires_at=pending.expires_at,
            )
            return False, "Invalid authorization passphrase."

        params = pending.params
        scopes = list(params.scopes or [HWPX_SCOPE, OFFLINE_SCOPE])
        if HWPX_SCOPE not in scopes:
            scopes.append(HWPX_SCOPE)
        if OFFLINE_SCOPE not in scopes:
            scopes.append(OFFLINE_SCOPE)
        resource = params.resource or self.resource_url
        code = AuthorizationCode(
            code="code_" + secrets.token_urlsafe(32),
            client_id=pending.client_id,
            scopes=scopes,
            expires_at=time.time() + AUTH_CODE_TTL_SECONDS,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=resource,
            subject=SUBJECT,
        )
        self.store.put(
            "code",
            code.code,
            code,
            client_id=code.client_id,
            subject=code.subject,
            expires_at=code.expires_at,
        )
        self.store.delete("pending", request_id)
        redirect = construct_redirect_uri(
            str(params.redirect_uri),
            code=code.code,
            state=params.state,
        )
        self._recent_approvals[request_id] = (redirect, time.time() + AUTH_CODE_TTL_SECONDS)
        return True, redirect

    def deny(self, request_id: str) -> str | None:
        self._cleanup()
        pending: PendingAuthorization | None = self.store.get("pending", request_id)
        if pending is None:
            return None
        self.store.delete("pending", request_id)
        return construct_redirect_uri(
            str(pending.params.redirect_uri),
            error="access_denied",
            state=pending.params.state,
        )

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        await self._store_call(self._cleanup)
        code: AuthorizationCode | None = await self._store_call(
            self.store.get, "code", authorization_code
        )
        if code is None or code.client_id != client.client_id:
            return None
        return code

    def _mint_access_token(self, *, client_id: str, scopes: list[str], resource: str, subject: str) -> AccessToken:
        return AccessToken(
            token="at_" + secrets.token_urlsafe(32),
            client_id=client_id,
            scopes=scopes,
            expires_at=int(time.time()) + ACCESS_TOKEN_TTL_SECONDS,
            resource=resource,
            subject=subject,
            claims={"iss": self.base_url},
        )

    def _mint_refresh_token(self, *, client_id: str, scopes: list[str], resource: str, subject: str) -> RefreshToken:
        return RefreshToken(
            token="rt_" + secrets.token_urlsafe(40),
            client_id=client_id,
            scopes=scopes,
            expires_at=int(time.time()) + REFRESH_TOKEN_TTL_SECONDS,
            resource=resource,
            subject=subject,
        )

    @staticmethod
    def _issued_item(kind: str, token: AccessToken | RefreshToken) -> dict:
        return {
            "kind": kind,
            "key": token.token,
            "obj": token,
            "client_id": token.client_id,
            "subject": token.subject,
            "expires_at": token.expires_at,
        }

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        await self._store_call(self._cleanup)
        resource = authorization_code.resource or self.resource_url
        subject = authorization_code.subject or SUBJECT
        access = self._mint_access_token(
            client_id=authorization_code.client_id,
            scopes=authorization_code.scopes,
            resource=resource,
            subject=subject,
        )
        refresh = self._mint_refresh_token(
            client_id=authorization_code.client_id,
            scopes=authorization_code.scopes,
            resource=resource,
            subject=subject,
        )
        outcome = await self._store_call(
            self.store.consume_and_issue,
            consumed_kind="code",
            consumed_key=authorization_code.code,
            issued=[self._issued_item("access", access), self._issued_item("refresh", refresh)],
        )
        if outcome != "consumed":
            raise TokenError(
                error="invalid_grant",
                error_description="authorization code already used or expired",
            )
        return OAuthToken(
            access_token=access.token,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            scope=" ".join(authorization_code.scopes),
            refresh_token=refresh.token,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        await self._store_call(self._cleanup)
        return await self._store_call(self.store.get, "access", token)

    async def diagnose_access_token(self, token: str) -> str:
        """Why a bearer was refused, for the connector log (never the token itself)."""
        inspect = getattr(self.store, "inspect", None)
        if not callable(inspect):
            return "unknown"
        state = await self._store_call(inspect, "access", token)
        if state != "active":
            return state
        access: AccessToken | None = await self._store_call(self.store.get, "access", token)
        if access is None:
            return "missing"
        if access.expires_at and access.expires_at < int(time.time()):
            return "expired"
        if str(access.resource or "").rstrip("/").lower() != self.resource_url.rstrip("/").lower():
            return "wrong_resource"
        if HWPX_SCOPE not in (access.scopes or []):
            return "missing_scope"
        return "active"

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        await self._store_call(self._cleanup)
        # Grace-aware lookup: a refresh token rotated less than
        # REFRESH_GRACE_SECONDS ago is still loadable so the token handler can
        # reach exchange_refresh_token and receive the identical replayed
        # response instead of an invalid_grant error.
        token: RefreshToken | None = await self._store_call(
            self.store.get_refresh_for_exchange, refresh_token
        )
        if token is None or token.client_id != client.client_id:
            return None
        return token

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        await self._store_call(self._cleanup)
        requested = list(scopes or refresh_token.scopes)
        if not set(requested).issubset(set(refresh_token.scopes)):
            requested = list(refresh_token.scopes)
        if HWPX_SCOPE not in requested:
            requested.append(HWPX_SCOPE)
        if OFFLINE_SCOPE not in requested:
            requested.append(OFFLINE_SCOPE)

        resource = refresh_token.resource or self.resource_url
        subject = refresh_token.subject or SUBJECT
        access = self._mint_access_token(
            client_id=client.client_id,
            scopes=requested,
            resource=resource,
            subject=subject,
        )
        rotated = self._mint_refresh_token(
            client_id=client.client_id,
            scopes=requested,
            resource=resource,
            subject=subject,
        )
        result = OAuthToken(
            access_token=access.token,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL_SECONDS,
            scope=" ".join(requested),
            refresh_token=rotated.token,
        )
        outcome = await self._store_call(
            self.store.consume_and_issue,
            consumed_kind="refresh",
            consumed_key=refresh_token.token,
            issued=[self._issued_item("access", access), self._issued_item("refresh", rotated)],
            replay=result,
            grace_seconds=REFRESH_GRACE_SECONDS,
        )
        if outcome == "replayed":
            replayed: OAuthToken | None = await self._store_call(
                self.store.get_replay, "refresh", refresh_token.token
            )
            if replayed is None:
                raise TokenError(
                    error="invalid_grant",
                    error_description="refresh token expired or revoked",
                )
            return replayed
        if outcome != "consumed":
            raise TokenError(
                error="invalid_grant",
                error_description="refresh token expired or revoked",
            )
        return result

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await self._store_call(self.store.revoke_family, token.client_id, token.subject)


def build_auth_settings(*, base_url: str, resource_url: str) -> AuthSettings:
    scopes = [HWPX_SCOPE, OFFLINE_SCOPE]
    # mcp>=2.4 sets AuthSettings.model_config url_preserve_empty_path=True, so
    # passing strings (not AnyHttpUrl(...)) keeps the canonical issuer without
    # a trailing '/', which RFC 8414 clients compare as an exact string.
    return AuthSettings(
        issuer_url=base_url.rstrip("/"),
        resource_server_url=resource_url.rstrip("/"),
        required_scopes=[HWPX_SCOPE],
        scopes_supported=scopes,
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=scopes,
            default_scopes=scopes,
        ),
        revocation_options=RevocationOptions(enabled=True),
        validate_token_resource=True,
    )
