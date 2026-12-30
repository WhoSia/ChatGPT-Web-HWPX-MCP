"""Production entrypoint for the compact HWPX tool surface.

The production image sets ``HWPX_SURFACE=compact`` and starts this module
(``python -m hwpx_mcp.interfaces.compact_server``). It boots the OAuth and
durable-document host in ``server``, registers the human ``/p418/host/review``
confirmation route, replaces the tool listing with the eighteen everyday tools
from ``compact_surface`` (backed by ``compact_core``), and serves the same
custom routes as before (OAuth, ``/upload``, ``/pdf``, delivery links).

Importing this module never loads the legacy ``server_p2`` tool listing.
``server_p2`` stays the canonical declaration of the served version identity
(``contracts/version_pins.ts`` reads ``P2_VERSION`` there); this module repeats
the same literals as an executable pin, so the version-pin preflight lists it.
"""
from __future__ import annotations

import server as core

P2_VERSION = "0.43.0-p4.18"
core.VERSION = P2_VERSION
core.PHASE = "P4.18"

_original_metadata = core._metadata


def _metadata_with_revision(*args, **kwargs) -> dict:
    metadata = _original_metadata(*args, **kwargs)
    metadata.setdefault("revision", 1)
    return metadata


# Existing P1.2 create/ingest tools resolve this global at call time, so new
# documents start with revision=1 without duplicating the tool definitions.
core._metadata = _metadata_with_revision


def install_compact_surface() -> None:
    """Register the human approval route and replace the tool listing."""
    from hwpx_mcp.interfaces import compact_core
    from hwpx_mcp.interfaces.compact_surface import apply_compact_surface
    from hwpx_mcp.interfaces.p418_host_review import register_trusted_host_review

    register_trusted_host_review(core)
    apply_compact_surface(compact_core)


def main() -> None:
    from hwpx_mcp.security.connector_http import run_streamable_http

    install_compact_surface()
    run_streamable_http(
        core.mcp,
        diagnose_token=core.OAUTH_PROVIDER.diagnose_access_token,
        public_host=core._public_host(),
        transport_security=core._transport_security(),
    )


if __name__ == "__main__":
    main()
