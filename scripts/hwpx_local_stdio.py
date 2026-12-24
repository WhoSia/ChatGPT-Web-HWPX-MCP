"""Run the compact HWPX tool surface over stdio for a local MCP client.

Usage (single trusted user, same database env as the HTTP server):

    P12_AUTH_DATABASE_URL=postgresql://... P12_STATE_SECRET=... \
    P1_DOWNLOAD_SECRET=... P11_OAUTH_PASSPHRASE=... \
    python scripts/hwpx_local_stdio.py

There is no OAuth transport on stdio: the process runs as the local owner named
by ``HWPX_LOCAL_STDIO_OWNER`` (default ``local-stdio``) and documents it creates
belong to that owner. The HTTP server is untouched; this override lives only in
this process. Download/upload links still use ``P1_PUBLIC_BASE_URL``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("HWPX_SURFACE", "compact")
os.environ.setdefault("P1_PUBLIC_BASE_URL", "http://127.0.0.1:8000")

import server as core  # noqa: E402

_owner = os.environ.get("HWPX_LOCAL_STDIO_OWNER", "local-stdio") or "local-stdio"
core._caller_subject = lambda: _owner  # local stdio has no OAuth token context

import server_p2 as app  # noqa: E402
from hwpx_mcp.interfaces.compact_surface import apply_compact_surface  # noqa: E402


def main() -> None:
    apply_compact_surface(app)
    app.core.mcp.run("stdio")


if __name__ == "__main__":
    main()
