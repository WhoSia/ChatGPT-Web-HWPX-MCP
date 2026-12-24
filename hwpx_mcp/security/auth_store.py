from __future__ import annotations

import hashlib
import os
import pickle
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

try:  # psycopg[pool] extra; single-connection mode remains a safe fallback.
    from psycopg_pool import ConnectionPool
except ImportError:  # pragma: no cover - minimal installs without the pool extra
    ConnectionPool = None  # type: ignore[assignment]

AAD = b"chatgpt-web-hwpx-mcp:p1.2:oauth-state"


class DurableOAuthStore:
    """Encrypted Postgres-backed state for OAuth clients, codes, and tokens.

    Lookup keys are SHA-256 fingerprints. Serialized MCP SDK objects are encrypted
    and authenticated with AES-GCM before leaving the process, so the database
    never stores usable bearer/refresh/code values in plaintext.

    Connections come from a small ``psycopg_pool.ConnectionPool`` by default, so a
    token request reuses warm connections instead of paying the 2-4 s render
    Postgres connect cost on every store method. When the pool extra is absent
    (or ``use_pool=False``/``pool=None`` is forced) the store falls back to a
    fresh autocommit connection per call.
    """

    def __init__(
        self,
        database_url: str,
        state_secret: str,
        *,
        pool: Any | None = None,
        pool_min_size: int = 1,
        pool_max_size: int = 4,
        pool_timeout: float = 10.0,
        connect_timeout: int = 10,
        use_pool: bool = True,
    ) -> None:
        if not database_url:
            raise RuntimeError("P12_AUTH_DATABASE_URL is required")
        if len(state_secret) < 32:
            raise RuntimeError("P12_STATE_SECRET must contain at least 32 characters")
        self.database_url = database_url
        self._cipher = AESGCM(hashlib.sha256(state_secret.encode("utf-8")).digest())
        self._pool_timeout = float(pool_timeout)
        self._owns_pool = False
        self._pool: Any | None = None
        if pool is not None:
            self._pool = pool
        elif use_pool and ConnectionPool is not None:
            self._pool = ConnectionPool(
                conninfo=database_url,
                min_size=pool_min_size,
                max_size=pool_max_size,
                kwargs={"autocommit": True, "connect_timeout": connect_timeout},
                open=False,
                name="hwpx-oauth-pool",
                # Hosted Postgres (and NAT in between) silently drops idle
                # connections. Checking on checkout costs one round trip and
                # turns a dead socket into a fresh connection instead of a 500
                # on /token, which a connector host reports as a failed sign-in.
                check=getattr(ConnectionPool, "check_connection", None),
                max_idle=240.0,
            )
            self._pool.open(wait=False)
            self._owns_pool = True
        self._ensure_schema()

    @property
    def mode(self) -> str:
        return "postgres-encrypted"

    @property
    def pooled(self) -> bool:
        return self._pool is not None

    def close(self) -> None:
        """Release the connection pool this store owns (no-op for injected pools)."""
        if self._pool is not None and self._owns_pool:
            self._pool.close()
            self._pool = None

    @staticmethod
    def _fingerprint(kind: str, key: str) -> str:
        return hashlib.sha256(f"{kind}\0{key}".encode("utf-8")).hexdigest()

    def _seal(self, obj: Any) -> bytes:
        nonce = os.urandom(12)
        raw = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
        return nonce + self._cipher.encrypt(nonce, raw, AAD)

    def _open(self, payload: bytes) -> Any:
        raw = bytes(payload)
        nonce, ciphertext = raw[:12], raw[12:]
        return pickle.loads(self._cipher.decrypt(nonce, ciphertext, AAD))

    @contextmanager
    def _connection(self):
        """Yield a warm pooled connection, or one fresh autocommit connection."""
        if self._pool is not None:
            with self._pool.connection(timeout=self._pool_timeout) as conn:
                yield conn
            return
        with psycopg.connect(self.database_url, autocommit=True) as conn:
            yield conn

    def ping(self) -> bool:
        """Bounded SELECT 1 readiness probe that reuses the pool."""
        try:
            with self._connection() as conn:
                row = conn.execute("SELECT 1").fetchone()
            return bool(row) and row[0] == 1
        except Exception:
            return False

    def _ensure_schema(self) -> None:
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS hwpx_oauth_state (
                    kind TEXT NOT NULL,
                    key_hash TEXT NOT NULL,
                    client_id TEXT,
                    subject TEXT,
                    expires_at TIMESTAMPTZ,
                    revoked_at TIMESTAMPTZ,
                    grace_until TIMESTAMPTZ,
                    replay_payload BYTEA,
                    payload BYTEA NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (kind, key_hash)
                )
                """
            )
            # Idempotent migrations for databases created before the replay grace columns.
            cur.execute(
                "ALTER TABLE hwpx_oauth_state "
                "ADD COLUMN IF NOT EXISTS grace_until TIMESTAMPTZ"
            )
            cur.execute(
                "ALTER TABLE hwpx_oauth_state "
                "ADD COLUMN IF NOT EXISTS replay_payload BYTEA"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS hwpx_oauth_state_family_idx "
                "ON hwpx_oauth_state (client_id, subject, kind)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS hwpx_oauth_state_expiry_idx "
                "ON hwpx_oauth_state (expires_at)"
            )

    @staticmethod
    def _expiry(value: float | int | None):
        if value is None:
            return None
        return datetime.fromtimestamp(float(value), tz=timezone.utc)

    def _upsert_cursor(
        self,
        cur,
        *,
        kind: str,
        key: str,
        obj: Any,
        client_id: str | None = None,
        subject: str | None = None,
        expires_at: float | int | None = None,
    ) -> None:
        cur.execute(
            """
            INSERT INTO hwpx_oauth_state
                (kind, key_hash, client_id, subject, expires_at, revoked_at,
                 grace_until, replay_payload, payload, updated_at)
            VALUES (%s, %s, %s, %s, %s, NULL, NULL, NULL, %s, NOW())
            ON CONFLICT (kind, key_hash) DO UPDATE SET
                client_id = EXCLUDED.client_id,
                subject = EXCLUDED.subject,
                expires_at = EXCLUDED.expires_at,
                revoked_at = NULL,
                grace_until = NULL,
                replay_payload = NULL,
                payload = EXCLUDED.payload,
                updated_at = NOW()
            """,
            (
                kind,
                self._fingerprint(kind, key),
                client_id,
                subject,
                self._expiry(expires_at),
                self._seal(obj),
            ),
        )

    def put(
        self,
        kind: str,
        key: str,
        obj: Any,
        *,
        client_id: str | None = None,
        subject: str | None = None,
        expires_at: float | int | None = None,
    ) -> None:
        with self._connection() as conn, conn.cursor() as cur:
            self._upsert_cursor(
                cur,
                kind=kind,
                key=key,
                obj=obj,
                client_id=client_id,
                subject=subject,
                expires_at=expires_at,
            )

    def get(self, kind: str, key: str) -> Any | None:
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT payload
                FROM hwpx_oauth_state
                WHERE kind = %s AND key_hash = %s
                  AND revoked_at IS NULL
                  AND (expires_at IS NULL OR expires_at > NOW())
                """,
                (kind, self._fingerprint(kind, key)),
            )
            row = cur.fetchone()
        return None if row is None else self._open(row[0])

    def inspect(self, kind: str, key: str) -> str:
        """Diagnostic state of one row: ``active``, ``expired``, ``revoked`` or ``missing``.

        Used only to explain a refused bearer in the connector log; it never
        returns the payload.
        """
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT revoked_at IS NOT NULL,
                       expires_at IS NOT NULL AND expires_at <= NOW()
                FROM hwpx_oauth_state
                WHERE kind = %s AND key_hash = %s
                """,
                (kind, self._fingerprint(kind, key)),
            )
            row = cur.fetchone()
        if row is None:
            return "missing"
        if bool(row[0]):
            return "revoked"
        if bool(row[1]):
            return "expired"
        return "active"

    def get_refresh_for_exchange(self, key: str) -> Any | None:
        """Load an active refresh token, or a rotated one still inside its grace window.

        A revoked row is only returned when it was rotated (has a replay payload)
        and ``grace_until`` has not elapsed, so the SDK token handler can call
        ``exchange_refresh_token`` and receive the idempotent replayed response.
        Family revocation clears ``grace_until``/``replay_payload`` and therefore
        is never replayable.
        """
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT payload
                FROM hwpx_oauth_state
                WHERE kind = 'refresh' AND key_hash = %s
                  AND (expires_at IS NULL OR expires_at > NOW())
                  AND (
                    revoked_at IS NULL
                    OR (grace_until IS NOT NULL AND grace_until > NOW()
                        AND replay_payload IS NOT NULL)
                  )
                """,
                (self._fingerprint("refresh", key),),
            )
            row = cur.fetchone()
        return None if row is None else self._open(row[0])

    def get_replay(self, kind: str, key: str) -> Any | None:
        """Return the stored first response for a token still in its replay grace window."""
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT replay_payload
                FROM hwpx_oauth_state
                WHERE kind = %s AND key_hash = %s
                  AND revoked_at IS NOT NULL
                  AND grace_until IS NOT NULL AND grace_until > NOW()
                  AND replay_payload IS NOT NULL
                """,
                (kind, self._fingerprint(kind, key)),
            )
            row = cur.fetchone()
        return None if row is None else self._open(row[0])

    def delete(self, kind: str, key: str) -> None:
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM hwpx_oauth_state WHERE kind = %s AND key_hash = %s",
                (kind, self._fingerprint(kind, key)),
            )

    def consume_and_issue(
        self,
        *,
        consumed_kind: str,
        consumed_key: str,
        issued: list[dict[str, Any]],
        replay: Any | None = None,
        grace_seconds: float = 0,
    ) -> str:
        """Atomically consume a one-time code/refresh token and issue successors.

        Returns ``"consumed"`` when this call rotated the token, ``"replayed"``
        when a refresh token was already rotated inside its grace window (the
        stored first response must be fetched with ``get_replay``), or
        ``"rejected"`` when the token is unknown, expired, or revoked outside
        the grace window.
        """
        key_hash = self._fingerprint(consumed_kind, consumed_key)
        grace = max(0.0, float(grace_seconds or 0))
        replay_payload = self._seal(replay) if (replay is not None and grace > 0) else None
        enable_grace = replay_payload is not None
        grace_value = grace if enable_grace else 0.0
        with self._connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT revoked_at IS NOT NULL,
                               grace_until IS NOT NULL AND grace_until > NOW()
                                   AND replay_payload IS NOT NULL,
                               expires_at IS NOT NULL AND expires_at <= NOW()
                        FROM hwpx_oauth_state
                        WHERE kind = %s AND key_hash = %s
                        FOR UPDATE
                        """,
                        (consumed_kind, key_hash),
                    )
                    row = cur.fetchone()
                    if row is None:
                        return "rejected"
                    revoked, replayable, expired = bool(row[0]), bool(row[1]), bool(row[2])
                    if revoked:
                        return "replayed" if replayable else "rejected"
                    if expired:
                        return "rejected"
                    cur.execute(
                        """
                        UPDATE hwpx_oauth_state
                        SET revoked_at = NOW(),
                            grace_until = CASE WHEN %s
                                               THEN NOW() + make_interval(secs => %s)
                                               ELSE NULL END,
                            replay_payload = %s,
                            updated_at = NOW()
                        WHERE kind = %s AND key_hash = %s
                        """,
                        (enable_grace, grace_value, replay_payload, consumed_kind, key_hash),
                    )
                    for item in issued:
                        self._upsert_cursor(cur, **item)
        return "consumed"

    def revoke_family(self, client_id: str, subject: str | None) -> int:
        with self._connection() as conn, conn.cursor() as cur:
            if subject is None:
                cur.execute(
                    """
                    UPDATE hwpx_oauth_state
                    SET revoked_at = COALESCE(revoked_at, NOW()),
                        grace_until = NULL,
                        replay_payload = NULL,
                        updated_at = NOW()
                    WHERE client_id = %s
                      AND kind IN ('access', 'refresh')
                      AND (revoked_at IS NULL OR grace_until IS NOT NULL)
                    """,
                    (client_id,),
                )
            else:
                cur.execute(
                    """
                    UPDATE hwpx_oauth_state
                    SET revoked_at = COALESCE(revoked_at, NOW()),
                        grace_until = NULL,
                        replay_payload = NULL,
                        updated_at = NOW()
                    WHERE client_id = %s
                      AND subject = %s
                      AND kind IN ('access', 'refresh')
                      AND (revoked_at IS NULL OR grace_until IS NOT NULL)
                    """,
                    (client_id, subject),
                )
            return cur.rowcount

    def cleanup(self) -> int:
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM hwpx_oauth_state
                WHERE kind <> 'client'
                  AND (
                    (expires_at IS NOT NULL AND expires_at <= NOW())
                    OR (revoked_at IS NOT NULL AND grace_until IS NOT NULL
                        AND grace_until <= NOW())
                  )
                """
            )
            return cur.rowcount

    def counts(self) -> dict[str, int]:
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT kind, COUNT(*)
                FROM hwpx_oauth_state
                WHERE revoked_at IS NULL
                  AND (expires_at IS NULL OR expires_at > NOW())
                GROUP BY kind
                """
            )
            return {kind: int(count) for kind, count in cur.fetchall()}
