"""A PDF link is only handed out for a revision that can exist."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from hwpx_mcp.interfaces.compact_surface import register_tools


def _download(revision: int):
    core = SimpleNamespace(mcp=MCPServer("t"), PUBLIC_BASE_URL="http://x",
                           _download_secret=lambda: b"k" * 32, _utc_iso=str)
    app = SimpleNamespace(core=core, _owned_document=lambda _: ({"revision": 2}, None))
    register_tools(app)
    return asyncio.run(core.mcp.call_tool(
        "hwpx_download", {"document_id": "d", "revision": revision, "format": "pdf"}))


@pytest.mark.parametrize("revision", [-1, 3, 99])
def test_impossible_revisions_are_refused(revision):
    with pytest.raises(ToolError, match="REVISION_OUT_OF_RANGE"):
        _download(revision)


def test_zero_means_the_latest_revision():
    assert "rev=2&" in _download(0).content[0].text
