import unittest

from scripts.verify_production_boundary import (
    is_doc_only_lag,
    validate_authorization_server,
    validate_protected_resource,
    validate_unauthorized_mcp,
    verify,
)

BASE = 'https://example.org'
WWW_AUTHENTICATE = (
    f'Bearer resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp", '
    'scope="hwpx offline_access"'
)


def healthy(commit):
    return {
        'version': '0.39.0-p4.14',
        'release_commit': commit,
        'oauth': {'durable_store_reachable': True},
        'documents': {'durable_store_reachable': True},
        'p414_evidence': {'durable_store_reachable': True},
    }


def protected_resource():
    return {
        'resource': BASE + '/mcp',
        'scopes_supported': ['hwpx', 'offline_access'],
        'authorization_servers': [BASE],
        'bearer_methods_supported': ['header'],
    }


def authorization_server():
    return {
        'issuer': BASE,
        'authorization_endpoint': BASE + '/authorize',
        'token_endpoint': BASE + '/token',
        'registration_endpoint': BASE + '/register',
        'scopes_supported': ['hwpx', 'offline_access'],
        'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token'],
        'token_endpoint_auth_methods_supported': [
            'client_secret_post', 'client_secret_basic', 'none',
        ],
        'code_challenge_methods_supported': ['S256'],
    }


class _GitResult:
    def __init__(self, returncode=0, stdout=''):
        self.returncode = returncode
        self.stdout = stdout


class ProductionBoundaryColdStartTests(unittest.TestCase):
    def setUp(self):
        self.healthy = healthy('a' * 40)
        self.prm = protected_resource()
        self.auth = authorization_server()

    def _fetch_factory(self, *, prm=None, auth=None, www_authenticate=WWW_AUTHENTICATE,
                       health=None):
        prm = self.prm if prm is None else prm
        auth = self.auth if auth is None else auth
        health = self.healthy if health is None else health
        calls = []

        def fetch(url, post=False):
            calls.append((url, post))
            if url.endswith('/health'):
                return 200, health, None, None
            if 'protected-resource' in url:
                return 200, prm, None, None
            if 'authorization-server' in url:
                return 200, auth, None, None
            return 401, None, None, www_authenticate

        return fetch, calls

    def test_transient_render_wake_interstitial_retries_route_then_passes(self):
        calls = []
        delays = []

        def fetch(url, post=False):
            calls.append((url, post))
            if url.endswith('/health'):
                return 200, self.healthy, None, None
            if 'protected-resource' in url:
                route_calls = sum('protected-resource' in item[0] for item in calls)
                return (503, None, None, None) if route_calls == 1 else (200, self.prm, None, None)
            if 'authorization-server' in url:
                return 200, self.auth, None, None
            return 401, None, None, WWW_AUTHENTICATE

        result = verify(
            BASE, '0.39.0-p4.14', 'a' * 40,
            fetch=fetch, sleep=delays.append,
        )

        self.assertTrue(result['ok'])
        self.assertEqual(result['classification'], 'PRODUCTION_BOUNDARY_PASS')
        self.assertEqual(delays, [5])
        self.assertEqual(
            [attempt['http_status'] for attempt in result['boundary_checks'][0]['attempts']],
            [503, 200],
        )

    def test_persistent_route_unavailable_remains_blocking(self):
        delays = []

        def fetch(url, post=False):
            if url.endswith('/health'):
                return 200, self.healthy, None, None
            return 503, None, None, None

        result = verify(
            BASE, '0.39.0-p4.14', 'a' * 40,
            fetch=fetch, sleep=delays.append,
        )

        self.assertFalse(result['ok'])
        self.assertEqual(len(result['boundary_checks'][0]['attempts']), 4)
        self.assertEqual(delays, [5, 15, 30])
        self.assertEqual(result['classification'], 'PROTECTED_BOUNDARY_FAILURE')

    def test_legacy_three_tuple_fetch_is_still_accepted(self):
        def fetch(url, post=False):
            if url.endswith('/health'):
                return 200, self.healthy, None
            if 'protected-resource' in url:
                return 200, self.prm, None
            if 'authorization-server' in url:
                return 200, self.auth, None
            return 401, None, None

        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'missing_bearer_challenge')
        self.assertEqual(result['classification'], 'PROTECTED_BOUNDARY_FAILURE')

    def test_protected_resource_requires_offline_access_and_no_trailing_slash(self):
        fetch, _ = self._fetch_factory(prm={**self.prm, 'scopes_supported': ['hwpx']})
        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'missing_offline_access_scope')

        fetch, _ = self._fetch_factory(
            prm={**self.prm, 'authorization_servers': [BASE + '/']}
        )
        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'authorization_server_mismatch_or_trailing_slash')

    def test_authorization_server_contract_rejects_slash_and_missing_none(self):
        fetch, _ = self._fetch_factory(auth={**self.auth, 'issuer': BASE + '/'})
        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'issuer_mismatch_or_trailing_slash')

        fetch, _ = self._fetch_factory(
            auth={**self.auth,
                  'token_endpoint_auth_methods_supported': ['client_secret_post']}
        )
        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'missing_none_auth_method')

        fetch, _ = self._fetch_factory(
            auth={**self.auth, 'scopes_supported': ['offline_access']}
        )
        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'missing_scope')

    def test_unauthorized_mcp_requires_bearer_challenge_header(self):
        fetch, _ = self._fetch_factory(www_authenticate=None)
        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'missing_bearer_challenge')

        fetch, _ = self._fetch_factory(www_authenticate='Bearer realm="mcp"')
        result = verify(BASE, '0.39.0-p4.14', 'a' * 40, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'missing_resource_metadata_pointer')

    def test_doc_only_lag_passes_with_warning_and_real_code_lag_still_fails(self):
        deploy_sha = 'a' * 40
        head_sha = 'b' * 40
        fetch, _ = self._fetch_factory()

        stale = verify(BASE, '0.39.0-p4.14', head_sha, fetch=fetch, sleep=lambda _s: None)
        self.assertFalse(stale['ok'])
        self.assertEqual(stale['classification'], 'PRODUCTION_VERSION_STALE')

        lag = verify(
            BASE, '0.39.0-p4.14', head_sha, fetch=fetch, sleep=lambda _s: None,
            doc_only_lag=lambda observed, expected: True,
        )
        self.assertTrue(lag['ok'])
        self.assertEqual(lag['classification'], 'PRODUCTION_BOUNDARY_PASS')
        self.assertEqual(lag['docs_only_lag']['observed_commit'], deploy_sha)
        self.assertEqual(lag['docs_only_lag']['expected_commit'], head_sha)
        self.assertEqual(lag['observations'][-1]['state'], 'DEPLOY_PENDING_DOCS_ONLY')
        self.assertEqual(len(lag['observations']), 1)

        # A version mismatch is never excused as a docs-only lag.
        fetch, _ = self._fetch_factory(health={**self.healthy, 'version': '0.39.0-p4.13'})
        mismatch = verify(
            BASE, '0.39.0-p4.14', head_sha, fetch=fetch, sleep=lambda _s: None,
            doc_only_lag=lambda observed, expected: True,
        )
        self.assertFalse(mismatch['ok'])
        self.assertEqual(mismatch['classification'], 'PRODUCTION_VERSION_STALE')

    def test_is_doc_only_lag_git_helper(self):
        def runner_for(diff_output, ancestor_rc=0):
            def run(args, repo_root):
                if args[0] == 'merge-base':
                    return _GitResult(returncode=ancestor_rc)
                if args[0] == 'diff':
                    return _GitResult(returncode=0, stdout=diff_output)
                raise AssertionError(args)
            return run

        self.assertTrue(is_doc_only_lag(
            'a' * 40, 'b' * 40, repo_root='/repo',
            run=runner_for('CLAUDE.md\ndocs/notes/new.md\n'),
        ))
        self.assertFalse(is_doc_only_lag(
            'a' * 40, 'b' * 40, repo_root='/repo',
            run=runner_for('server.py\nCLAUDE.md\n'),
        ))
        self.assertFalse(is_doc_only_lag(
            'a' * 40, 'b' * 40, repo_root='/repo',
            run=runner_for('CLAUDE.md\n', ancestor_rc=1),
        ))
        self.assertFalse(is_doc_only_lag(
            'a' * 40, 'a' * 40, repo_root='/repo',
            run=runner_for('CLAUDE.md\n'),
        ))
        self.assertFalse(is_doc_only_lag(
            'a' * 40, 'b' * 40, repo_root='/repo',
            run=runner_for(''),
        ))

    def test_validators_directly(self):
        self.assertEqual(validate_protected_resource(BASE, 200, self.prm), (True, 'ok'))
        self.assertEqual(validate_authorization_server(BASE, 200, self.auth), (True, 'ok'))
        self.assertEqual(validate_unauthorized_mcp(BASE, 401, WWW_AUTHENTICATE), (True, 'ok'))
        self.assertEqual(validate_unauthorized_mcp(BASE, 200, WWW_AUTHENTICATE), (False, 'expected_401'))


if __name__ == '__main__':
    unittest.main()
