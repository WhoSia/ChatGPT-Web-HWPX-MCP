"""A Hangul passphrase typo or signature is a refusal, never a 500."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from hwpx_mcp.delivery.p333_file_delivery import download_revision
from hwpx_mcp.interfaces.compact_surface import register_pdf, register_upload
from hwpx_mcp.security.oauth_provider import SingleUserOAuthProvider


_CORE = SimpleNamespace(_download_secret=lambda: b"k" * 32,
                        DOC_ID_RE=SimpleNamespace(fullmatch=lambda _: True))


def _route(register):
    if register is download_revision:
        return lambda request: download_revision(_CORE, request)
    seen = {}
    mcp = SimpleNamespace(custom_route=lambda *a, **k: lambda f: seen.setdefault("f", f))
    register(SimpleNamespace(mcp=mcp, **vars(_CORE)))
    return seen["f"]


@pytest.mark.parametrize("register", [register_upload, register_pdf, download_revision])
def test_signed_routes_answer_403_to_a_non_ascii_signature(register):
    request = SimpleNamespace(method="GET", path_params={"document_id": "d"},
                              query_params={"sig": "가", "exp": "9999999999", "rev": "1"})
    assert asyncio.run(_route(register)(request)).status_code == 403


def test_non_ascii_passphrase_counts_as_a_wrong_attempt():
    pending = SimpleNamespace(attempts=0, client_id="c", expires_at=9999999999)
    store = SimpleNamespace(get=lambda *a: pending, put=lambda *a, **k: None,
                            delete=lambda *a: None, cleanup_expired=lambda *a: None)
    provider = SingleUserOAuthProvider(base_url="http://x", resource_url="http://x/mcp",
                                       passphrase="correct-passphrase", store=store)
    provider._cleanup = lambda: None
    assert provider.approve("r", "비밀번호") == (False, "Invalid authorization passphrase.")
    assert pending.attempts == 1
