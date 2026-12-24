"""P0 DurableOAuthStore tests using a stub psycopg pool (no Postgres required)."""
from __future__ import annotations

import unittest
from contextlib import contextmanager
from unittest import mock

from mcp.server.auth.provider import RefreshToken
from mcp.shared.auth import OAuthToken

import hwpx_mcp.security.auth_store as auth_store
from hwpx_mcp.security.auth_store import DurableOAuthStore

SECRET = "s" * 48
DATABASE_URL = "postgresql://fake/hwpx"
RESOURCE = "https://example.test/mcp"


class _Result:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        self._row = self.conn._next_row(sql)
        self.rowcount = self.conn.rowcount_value
        return self

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self.conn.fetchall_result


class _FakeConnection:
    def __init__(self):
        self.executed: list[tuple[str, object]] = []
        self.responses: dict[str, list] = {}
        self.rowcount_value = 1
        self.fetchall_result: list = []
        self.transactions = 0

    def _next_row(self, sql):
        for marker, queue in self.responses.items():
            if marker in sql and queue:
                return queue.pop(0)
        return None

    def cursor(self):
        return _FakeCursor(self)

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        return _Result(self._next_row(sql))

    @contextmanager
    def transaction(self):
        self.transactions += 1
        yield self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakePool:
    def __init__(self, conn=None):
        self.conn = conn or _FakeConnection()
        self.connection_calls = 0
        self.closed = False
        self.timeouts: list[float | None] = []

    @contextmanager
    def connection(self, timeout=None):
        self.connection_calls += 1
        self.timeouts.append(timeout)
        yield self.conn

    def close(self):
        self.closed = True


class _OwnedFakePool:
    instances: list["_OwnedFakePool"] = []

    def __init__(self, *, conninfo=None, min_size=None, max_size=None, kwargs=None,
                 open=None, name=None, **_extra):
        self.conninfo = conninfo
        self.min_size = min_size
        self.max_size = max_size
        self.connect_kwargs = kwargs
        self.open_arg = open
        self.name = name
        self.conn = _FakeConnection()
        self.opened = None
        self.closed = False
        self.connection_calls = 0
        _OwnedFakePool.instances.append(self)

    def open(self, wait=False):
        self.opened = (True, wait)

    @contextmanager
    def connection(self, timeout=None):
        self.connection_calls += 1
        yield self.conn

    def close(self):
        self.closed = True


class DurableOAuthStorePoolTests(unittest.TestCase):
    def _store(self):
        conn = _FakeConnection()
        pool = _FakePool(conn)
        store = DurableOAuthStore(DATABASE_URL, SECRET, pool=pool)
        return store, conn, pool

    def test_schema_creates_grace_columns_and_idempotent_alter(self):
        store, conn, pool = self._store()
        self.assertTrue(store.pooled)
        sqls = [sql for sql, _ in conn.executed]
        create = next(sql for sql in sqls if "CREATE TABLE IF NOT EXISTS hwpx_oauth_state" in sql)
        self.assertIn("grace_until TIMESTAMPTZ", create)
        self.assertIn("replay_payload BYTEA", create)
        self.assertTrue(any(
            "ALTER TABLE hwpx_oauth_state ADD COLUMN IF NOT EXISTS grace_until TIMESTAMPTZ" in sql
            for sql in sqls
        ))
        self.assertTrue(any(
            "ALTER TABLE hwpx_oauth_state ADD COLUMN IF NOT EXISTS replay_payload BYTEA" in sql
            for sql in sqls
        ))
        self.assertEqual(pool.connection_calls, 1)

    def test_owned_pool_lifecycle_and_kwargs(self):
        with mock.patch.object(auth_store, "ConnectionPool", _OwnedFakePool):
            _OwnedFakePool.instances.clear()
            store = DurableOAuthStore(DATABASE_URL, SECRET)
            pool = _OwnedFakePool.instances[0]
            self.assertTrue(store.pooled)
            self.assertEqual(pool.conninfo, DATABASE_URL)
            self.assertEqual(pool.min_size, 1)
            self.assertEqual(pool.max_size, 4)
            self.assertEqual(pool.open_arg, False)
            self.assertEqual(pool.opened, (True, False))
            self.assertIs(pool.connect_kwargs["autocommit"], True)
            self.assertIn("connect_timeout", pool.connect_kwargs)
            store.close()
            self.assertTrue(pool.closed)
            self.assertFalse(store.pooled)
            store.close()  # idempotent

    def test_single_connection_fallback_when_pool_unavailable(self):
        conn = _FakeConnection()
        calls = []

        def fake_connect(dsn, **kwargs):
            calls.append((dsn, kwargs))
            return conn

        with mock.patch.object(auth_store, "ConnectionPool", None), \
                mock.patch.object(auth_store.psycopg, "connect", fake_connect):
            store = DurableOAuthStore(DATABASE_URL, SECRET, use_pool=True)
            self.assertFalse(store.pooled)
            self.assertEqual(len(calls), 1)  # schema
            self.assertEqual(calls[0][1].get("autocommit"), True)
            store.put("client", "c1", {"client_id": "c1"})
            self.assertEqual(len(calls), 2)
            conn.responses["SELECT 1"] = [(1,)]
            self.assertTrue(store.ping())
            self.assertEqual(len(calls), 3)

    def test_consume_and_issue_consumed_sets_grace_and_sealed_replay(self):
        store, conn, _pool = self._store()
        init_len = len(conn.executed)
        conn.responses["SELECT revoked_at IS NOT NULL"] = [(False, False, False)]
        replay = OAuthToken(
            access_token="at_replay_secret",
            token_type="Bearer",
            expires_in=3600,
            scope="hwpx offline_access",
            refresh_token="rt_replay_secret",
        )
        issued = [
            {"kind": "access", "key": "at_new", "obj": {"t": "at_new"},
             "client_id": "c", "subject": "s", "expires_at": None},
            {"kind": "refresh", "key": "rt_new", "obj": {"t": "rt_new"},
             "client_id": "c", "subject": "s", "expires_at": None},
        ]
        outcome = store.consume_and_issue(
            consumed_kind="refresh",
            consumed_key="rt_old",
            issued=issued,
            replay=replay,
            grace_seconds=120,
        )
        self.assertEqual(outcome, "consumed")
        self.assertEqual(conn.transactions, 1)
        new_statements = conn.executed[init_len:]
        self.assertEqual(
            sum("INSERT INTO hwpx_oauth_state" in sql for sql, _ in new_statements), 2
        )
        update_sql, update_params = next(
            (sql, params) for sql, params in new_statements if "UPDATE hwpx_oauth_state" in sql
        )
        self.assertIn("grace_until", update_sql)
        self.assertIn("make_interval(secs => %s)", update_sql)
        enable_grace, grace_value, sealed, consumed_kind, key_hash = update_params
        self.assertTrue(enable_grace)
        self.assertEqual(grace_value, 120.0)
        self.assertIsInstance(sealed, (bytes, bytearray))
        self.assertNotIn(b"at_replay_secret", bytes(sealed))
        self.assertNotIn(b"rt_replay_secret", bytes(sealed))
        self.assertEqual(consumed_kind, "refresh")
        self.assertEqual(key_hash, store._fingerprint("refresh", "rt_old"))

    def test_code_consumption_has_no_grace_replay(self):
        store, conn, _pool = self._store()
        init_len = len(conn.executed)
        conn.responses["SELECT revoked_at IS NOT NULL"] = [(False, False, False)]
        outcome = store.consume_and_issue(
            consumed_kind="code",
            consumed_key="code_1",
            issued=[{"kind": "access", "key": "at_1", "obj": {"t": 1},
                     "client_id": "c", "subject": "s", "expires_at": None}],
        )
        self.assertEqual(outcome, "consumed")
        new_statements = conn.executed[init_len:]
        update_params = next(
            params for sql, params in new_statements if "UPDATE hwpx_oauth_state" in sql
        )
        enable_grace, grace_value, sealed, consumed_kind, _key_hash = update_params
        self.assertFalse(enable_grace)
        self.assertEqual(grace_value, 0.0)
        self.assertIsNone(sealed)
        self.assertEqual(consumed_kind, "code")

    def test_consume_and_issue_replayed_and_rejected_do_not_write(self):
        cases = [
            ((True, True, False), "replayed"),
            ((True, False, False), "rejected"),
            ((False, False, True), "rejected"),
            (None, "rejected"),
        ]
        for row, expected in cases:
            with self.subTest(row=row, expected=expected):
                store, conn, _pool = self._store()
                conn.responses["SELECT revoked_at IS NOT NULL"] = [row]
                start = len(conn.executed)
                outcome = store.consume_and_issue(
                    consumed_kind="refresh",
                    consumed_key="rt_old",
                    issued=[{"kind": "access", "key": "at_never", "obj": {},
                             "client_id": "c", "subject": "s", "expires_at": None}],
                    replay=OAuthToken(access_token="at_x", token_type="Bearer",
                                      expires_in=3600, refresh_token="rt_x"),
                    grace_seconds=120,
                )
                self.assertEqual(outcome, expected)
                statements = conn.executed[start:]
                self.assertFalse(any(
                    "UPDATE hwpx_oauth_state" in sql or "INSERT INTO hwpx_oauth_state" in sql
                    for sql, _ in statements
                ))

    def test_get_refresh_for_exchange_is_grace_aware_and_get_replay_decrypts(self):
        store, conn, _pool = self._store()
        refresh = RefreshToken(
            token="rt_old",
            client_id="c",
            scopes=["hwpx", "offline_access"],
            expires_at=4_102_444_800,
            resource=RESOURCE,
            subject="s",
        )
        conn.responses["SELECT payload"] = [(store._seal(refresh),)]
        loaded = store.get_refresh_for_exchange("rt_old")
        self.assertEqual(loaded.token, "rt_old")
        sql, params = conn.executed[-1]
        self.assertIn("grace_until IS NOT NULL AND grace_until > NOW()", sql)
        self.assertIn("replay_payload IS NOT NULL", sql)
        self.assertIn("revoked_at IS NULL", sql)
        self.assertEqual(params, (store._fingerprint("refresh", "rt_old"),))

        replay = OAuthToken(
            access_token="at_r",
            token_type="Bearer",
            expires_in=3600,
            scope="hwpx offline_access",
            refresh_token="rt_r",
        )
        conn.responses["SELECT replay_payload"] = [(store._seal(replay),)]
        got = store.get_replay("refresh", "rt_old")
        self.assertEqual(got.access_token, "at_r")
        self.assertEqual(got.refresh_token, "rt_r")
        sql, _params = conn.executed[-1]
        self.assertIn("revoked_at IS NOT NULL", sql)
        self.assertIn("grace_until > NOW()", sql)

        conn.responses["SELECT replay_payload"] = [None]
        self.assertIsNone(store.get_replay("refresh", "rt_missing"))

    def test_pool_reuse_ping_and_external_pool_not_closed(self):
        store, conn, pool = self._store()
        schema_calls = pool.connection_calls
        conn.responses["SELECT 1"] = [(1,)]
        self.assertTrue(store.ping())
        store.put("client", "c", {"client_id": "c"})
        self.assertEqual(pool.connection_calls, schema_calls + 2)
        self.assertIn("INSERT INTO hwpx_oauth_state", conn.executed[-1][0])
        store.close()
        self.assertFalse(pool.closed)

        store2, conn2, _pool2 = self._store()
        conn2.execute = mock.Mock(side_effect=RuntimeError("down"))
        self.assertFalse(store2.ping())

    def test_cleanup_and_revoke_family_clear_replay_state(self):
        store, conn, _pool = self._store()
        start = len(conn.executed)
        conn.rowcount_value = 3
        self.assertEqual(store.cleanup(), 3)
        cleanup_sql, _params = conn.executed[start]
        self.assertIn("grace_until <= NOW()", cleanup_sql)
        self.assertIn("kind <> 'client'", cleanup_sql)

        start = len(conn.executed)
        conn.rowcount_value = 2
        self.assertEqual(store.revoke_family("c", "s"), 2)
        revoke_sql, params = conn.executed[start]
        self.assertIn("grace_until = NULL", revoke_sql)
        self.assertIn("replay_payload = NULL", revoke_sql)
        self.assertEqual(params, ("c", "s"))


if __name__ == "__main__":
    unittest.main()
