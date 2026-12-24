"""HTTP edge for remote connectors (Claude, ChatGPT and other MCP hosts).

Everything a hosted AI client meets before a tool runs lives here:

* which ``Origin`` headers the Streamable HTTP transport accepts,
* CORS for browser-based MCP clients (MCP Inspector and similar),
* one log line per connector request that says *why* an auth request failed,
  without ever writing a token, code, secret or document text.

Claude's connector backend gives discovery, registration and token requests
10 seconds and refreshes 30 seconds, then treats the flow as failed. The
access log records the duration of each OAuth call so a slow endpoint shows up
in the Render log instead of as an unexplained "Couldn't reach the MCP server".
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs

from mcp.server.transport_security import TransportSecuritySettings

logger = logging.getLogger("hwpx.connector")

# Browser origins of hosted AI clients. Their connector backends normally send
# no Origin at all; these are accepted so a client that does send one is not
# refused with 403 "Invalid Origin header" by DNS-rebinding protection. Bearer
# auth still applies to every /mcp request.
KNOWN_CLIENT_ORIGINS = (
    "https://claude.ai",
    "https://claude.com",
    "https://www.claude.com",
    "https://chatgpt.com",
    "https://chat.openai.com",
)

CONNECTOR_PATHS = (
    "/mcp",
    "/token",
    "/register",
    "/authorize",
    "/revoke",
    "/oauth/approve",
    "/.well-known/",
)

_CORS_ALLOW_HEADERS = (
    "authorization",
    "content-type",
    "accept",
    "mcp-protocol-version",
    "mcp-session-id",
    "last-event-id",
)
_CORS_EXPOSE_HEADERS = ("www-authenticate", "mcp-session-id", "mcp-protocol-version")


def _split_env(name: str) -> list[str]:
    return [part.strip().rstrip("/") for part in os.environ.get(name, "").split(",") if part.strip()]


def allowed_origins(public_host: str | None) -> list[str]:
    """Origins the transport accepts: this server, known AI clients, and extras."""
    origins: list[str] = []
    if public_host:
        origins.append(f"https://{public_host}")
    origins.extend(KNOWN_CLIENT_ORIGINS)
    origins.extend(_split_env("MCP_EXTRA_ALLOWED_ORIGINS"))
    seen: set[str] = set()
    unique = []
    for origin in origins:
        if origin not in seen:
            seen.add(origin)
            unique.append(origin)
    return unique


def build_transport_security(public_host: str | None) -> TransportSecuritySettings:
    """DNS-rebinding protection that still lets hosted AI clients through."""
    public_host = (public_host or "").strip()
    if public_host:
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[public_host, f"{public_host}:*"],
            allowed_origins=allowed_origins(public_host),
        )
    local = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
        allowed_origins=local + list(KNOWN_CLIENT_ORIGINS) + _split_env("MCP_EXTRA_ALLOWED_ORIGINS"),
    )


def token_fingerprint(token: str) -> str:
    """Short, non-reversible label for correlating one token across log lines."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:10]


def _header(scope: dict, name: bytes) -> str:
    for key, value in scope.get("headers") or []:
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


def _clean(value: str, limit: int = 80) -> str:
    value = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in value)
    value = value.replace('"', "'")
    return value[:limit]


def _is_connector_path(path: str) -> bool:
    for prefix in CONNECTOR_PATHS:
        if prefix.endswith("/"):
            if path.startswith(prefix):
                return True
        elif path == prefix or path.startswith(prefix + "/"):
            return True
    return False


TokenDiagnoser = Callable[[str], Awaitable[str]]


class ConnectorAccessLog:
    """ASGI middleware: one sanitized line per connector request.

    Logged: method, path, status, duration, client user agent, MCP protocol
    version, whether an Origin and a bearer were sent, a token fingerprint, the
    OAuth grant type and client id, and for a refused bearer the store's reason
    (``missing``/``expired``/``revoked``/``wrong_resource``). Never logged: the
    token, code, verifier, secret, passphrase or request body.
    """

    def __init__(self, app: Any, *, diagnose_token: TokenDiagnoser | None = None) -> None:
        self.app = app
        self.diagnose_token = diagnose_token

    async def __call__(self, scope: dict, receive, send) -> None:
        if scope.get("type") != "http" or not _is_connector_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "")
        started = time.monotonic()
        fields: dict[str, str] = {}
        auth = _header(scope, b"authorization")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if bearer:
            fields["tok"] = token_fingerprint(bearer)
        elif auth:
            fields["auth"] = _clean(auth.split(" ", 1)[0], 12) or "?"

        inner_receive = receive
        if path in ("/token", "/revoke") and method == "POST":
            body = bytearray()
            messages: list[dict] = []
            while True:
                message = await receive()
                messages.append(message)
                if message.get("type") == "http.request":
                    body.extend(message.get("body", b""))
                    if not message.get("more_body"):
                        break
                else:
                    break
                if len(body) > 64_000:
                    break
            try:
                form = parse_qs(bytes(body).decode("utf-8", "replace"))
                if form.get("grant_type"):
                    fields["grant"] = _clean(form["grant_type"][0], 30)
                if form.get("client_id"):
                    fields["client"] = _clean(form["client_id"][0], 12)
                if form.get("resource"):
                    fields["resource"] = _clean(form["resource"][0], 120)
            except Exception:  # pragma: no cover - diagnostics must never break auth
                pass
            pending = list(messages)

            async def replay_receive():
                if pending:
                    return pending.pop(0)
                return await receive()

            inner_receive = replay_receive

        status_holder = {"status": 0}

        async def capture_send(message):
            if message.get("type") == "http.response.start":
                status_holder["status"] = int(message.get("status", 0))
            await send(message)

        try:
            await self.app(scope, inner_receive, capture_send)
        finally:
            status = status_holder["status"]
            if status == 401 and bearer and self.diagnose_token is not None and path.startswith("/mcp"):
                try:
                    fields["why"] = await self.diagnose_token(bearer)
                except Exception as exc:  # pragma: no cover
                    fields["why"] = "diagnose_failed:" + type(exc).__name__
            elapsed_ms = int((time.monotonic() - started) * 1000)
            ua = _clean(_header(scope, b"user-agent"), 60)
            proto = _clean(_header(scope, b"mcp-protocol-version"), 20)
            origin = _clean(_header(scope, b"origin"), 60)
            parts = [f"{method} {path}", f"status={status or 'none'}", f"ms={elapsed_ms}"]
            if proto:
                parts.append(f"mcp={proto}")
            if origin:
                parts.append(f"origin={origin}")
            parts.extend(f"{key}={value}" for key, value in fields.items())
            if ua:
                parts.append(f'ua="{ua}"')
            level = logging.WARNING if status >= 400 and path != "/mcp" or elapsed_ms >= 8000 else logging.INFO
            if status == 0:
                level = logging.WARNING  # client disconnected before a response, e.g. a host timeout
            logger.log(level, "connector %s", " ".join(parts))


class ConnectorCors:
    """CORS for browser MCP clients on the MCP and OAuth paths.

    Preflight ``OPTIONS`` requests are answered here, before the bearer check,
    so a browser client is not refused with 401 on the preflight itself.
    """

    def __init__(self, app: Any, *, origins: list[str]) -> None:
        self.app = app
        self.origins = set(origins)

    def _allowed(self, origin: str) -> bool:
        if not origin:
            return False
        if origin in self.origins:
            return True
        for allowed in self.origins:
            if allowed.endswith(":*") and origin.startswith(allowed[:-1]):
                return True
        return False

    async def __call__(self, scope: dict, receive, send) -> None:
        if scope.get("type") != "http" or not _is_connector_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        origin = _header(scope, b"origin")
        if not self._allowed(origin):
            await self.app(scope, receive, send)
            return
        cors_headers = [
            (b"access-control-allow-origin", origin.encode("latin-1")),
            (b"vary", b"Origin"),
            (b"access-control-expose-headers", ", ".join(_CORS_EXPOSE_HEADERS).encode()),
        ]
        if scope.get("method") == "OPTIONS" and _header(scope, b"access-control-request-method"):
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": cors_headers
                    + [
                        (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
                        (b"access-control-allow-headers", ", ".join(_CORS_ALLOW_HEADERS).encode()),
                        (b"access-control-max-age", b"600"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        async def cors_send(message):
            if message.get("type") == "http.response.start":
                existing = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in (b"access-control-allow-origin", b"access-control-expose-headers")
                ]
                message = dict(message, headers=existing + cors_headers)
            await send(message)

        await self.app(scope, receive, cors_send)


def wrap_connector_app(app: Any, *, public_host: str | None, diagnose_token: TokenDiagnoser | None) -> Any:
    """Outermost layers: CORS first (preflights), then the access log."""
    logged = ConnectorAccessLog(app, diagnose_token=diagnose_token)
    origins = allowed_origins(public_host) if public_host else build_transport_security(None).allowed_origins
    return ConnectorCors(logged, origins=list(origins))


def configure_connector_logging() -> None:
    """Make sure connector lines reach stdout (Render captures stdout)."""
    if logger.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def run_streamable_http(server: Any, *, diagnose_token: TokenDiagnoser | None, public_host: str | None,
                        transport_security: TransportSecuritySettings) -> None:
    """Serve ``server`` (an MCPServer) over stateless Streamable HTTP with the connector edge."""
    import uvicorn

    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", os.environ.get("MCP_PORT", "8000")))
    path = os.environ.get("MCP_PATH", "/mcp")
    app = server.streamable_http_app(
        streamable_http_path=path,
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
        host=host,
    )
    configure_connector_logging()
    wrapped = wrap_connector_app(app, public_host=public_host, diagnose_token=diagnose_token)
    # Render terminates TLS and forwards; trust its X-Forwarded-* so logs and
    # redirects see the public scheme. Keep-alive above Render's idle timeout.
    uvicorn.run(
        wrapped,
        host=host,
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="*",
        timeout_keep_alive=75,
        log_level="info",
    )
