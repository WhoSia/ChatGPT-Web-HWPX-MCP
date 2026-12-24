"""Shared fakes/helpers for the P0 OAuth tests (no Postgres required)."""
from __future__ import annotations

import threading
import time

RESOURCE = "https://example.test/mcp"


class InMemoryOAuthStore:
    """Duck-typed store mirroring DurableOAuthStore's P0 contract."""

    mode = "memory"

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.RLock()
        self.rows: dict[tuple[str, str], dict] = {}
        self.cleanup_calls = 0

    def put(self, kind, key, obj, *, client_id=None, subject=None, expires_at=None) -> None:
        with self._lock:
            self.rows[(kind, key)] = {
                "kind": kind,
                "obj": obj,
                "client_id": client_id,
                "subject": subject,
                "expires_at": expires_at,
                "revoked_at": None,
                "grace_until": None,
                "replay": None,
            }

    def get(self, kind, key):
        with self._lock:
            row = self.rows.get((kind, key))
            if row is None:
                return None
            now = self._clock()
            if row["revoked_at"] is not None:
                return None
            if row["expires_at"] is not None and row["expires_at"] <= now:
                return None
            return row["obj"]

    def inspect(self, kind, key):
        with self._lock:
            row = self.rows.get((kind, key))
            if row is None:
                return "missing"
            if row["revoked_at"] is not None:
                return "revoked"
            if row["expires_at"] is not None and row["expires_at"] <= self._clock():
                return "expired"
            return "active"

    def get_refresh_for_exchange(self, key):
        with self._lock:
            row = self.rows.get(("refresh", key))
            if row is None:
                return None
            now = self._clock()
            if row["expires_at"] is not None and row["expires_at"] <= now:
                return None
            if row["revoked_at"] is None:
                return row["obj"]
            if (
                row["grace_until"] is not None
                and row["grace_until"] > now
                and row["replay"] is not None
            ):
                return row["obj"]
            return None

    def get_replay(self, kind, key):
        with self._lock:
            row = self.rows.get((kind, key))
            if row is None:
                return None
            now = self._clock()
            if (
                row["revoked_at"] is not None
                and row["grace_until"] is not None
                and row["grace_until"] > now
                and row["replay"] is not None
            ):
                return row["replay"]
            return None

    def consume_and_issue(
        self, *, consumed_kind, consumed_key, issued, replay=None, grace_seconds=0
    ) -> str:
        with self._lock:
            row = self.rows.get((consumed_kind, consumed_key))
            if row is None:
                return "rejected"
            now = self._clock()
            if row["revoked_at"] is not None:
                if (
                    row["grace_until"] is not None
                    and row["grace_until"] > now
                    and row["replay"] is not None
                ):
                    return "replayed"
                return "rejected"
            if row["expires_at"] is not None and row["expires_at"] <= now:
                return "rejected"
            row["revoked_at"] = now
            if replay is not None and grace_seconds and grace_seconds > 0:
                row["grace_until"] = now + float(grace_seconds)
                row["replay"] = replay
            else:
                row["grace_until"] = None
                row["replay"] = None
            for item in issued:
                self.put(
                    item["kind"],
                    item["key"],
                    item["obj"],
                    client_id=item.get("client_id"),
                    subject=item.get("subject"),
                    expires_at=item.get("expires_at"),
                )
            return "consumed"

    def delete(self, kind, key) -> None:
        with self._lock:
            self.rows.pop((kind, key), None)

    def revoke_family(self, client_id, subject) -> int:
        with self._lock:
            now = self._clock()
            affected = 0
            for row in self.rows.values():
                if (
                    row["kind"] in ("access", "refresh")
                    and row["client_id"] == client_id
                    and (subject is None or row["subject"] == subject)
                    and (row["revoked_at"] is None or row["grace_until"] is not None)
                ):
                    if row["revoked_at"] is None:
                        row["revoked_at"] = now
                    row["grace_until"] = None
                    row["replay"] = None
                    affected += 1
            return affected

    def cleanup(self) -> int:
        with self._lock:
            self.cleanup_calls += 1
            now = self._clock()
            remove = []
            for key, row in self.rows.items():
                if row["kind"] == "client":
                    continue
                expired = row["expires_at"] is not None and row["expires_at"] <= now
                grace_over = (
                    row["revoked_at"] is not None
                    and row["grace_until"] is not None
                    and row["grace_until"] <= now
                )
                if expired or grace_over:
                    remove.append(key)
            for key in remove:
                del self.rows[key]
            return len(remove)


async def asgi_request(app, method, path, *, query="", body=b"", headers=None):
    """Invoke an ASGI app without an HTTP client; returns (status, headers, body)."""
    messages = []
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    request_headers = {"host": "example.test"}
    request_headers.update(headers or {})
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": [
            (key.lower().encode(), value.encode())
            for key, value in request_headers.items()
        ],
        "server": ("example.test", 443),
        "client": ("127.0.0.1", 12345),
        "root_path": "",
        "extra": {},
    }
    await app(scope, receive, send)
    start = next(message for message in messages if message["type"] == "http.response.start")
    response_headers = {
        key.decode().lower(): value.decode()
        for key, value in start["headers"]
    }
    response_body = b"".join(
        message.get("body", b"")
        for message in messages
        if message["type"] == "http.response.body"
    )
    return start["status"], response_headers, response_body
