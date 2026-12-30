"""P4.18-P3 independent human approval host wiring for ``server``.

The browser page itself lives in ``hwpx_mcp.orchestration.p418_p3_host_routes``
(``/p418/host/review``). This module supplies its trusted-host factory against
the ``server`` host: the durable admission ledger, the encrypted review store,
the human review passphrase and signing key from ``P418_HOST_*`` environment
secrets, and the owner-scoped native executor that runs one approved draft.

The P4.17/P4.18 execution chain is imported inside the functions. The route is
registered at startup and answers "disabled" when its secrets are absent;
an enabled approval request imports the chain on first use.
"""
from __future__ import annotations

import os

import server as core

_OWNER = core.SUBJECT


def refresh_execution_receipt(document_id: str, metadata: dict, path, receipt: dict) -> dict:
    """Refresh stored map digests after one P4.17/P4.18 execution receipt."""
    from hwpx_mcp.document.p2_document import build_document_map
    from hwpx_mcp.document.p210_equations import build_equation_map
    from hwpx_mcp.document.p22_formatting import build_formatting_map
    from hwpx_mcp.document.p24_inline import build_inline_map
    from hwpx_mcp.document.p28_tables import build_table_map
    from hwpx_mcp.document.p29_objects import build_object_map
    from hwpx_mcp.interfaces import compact_core

    validation = receipt.get("package_validation")
    if not isinstance(validation, dict):
        validation = core.validate_hwpx_package(
            path,
            ingress=metadata.get("source") == "existing-ingress",
        )
    return compact_core._refresh_metadata(
        document_id,
        metadata,
        validation,
        build_document_map(path),
        build_formatting_map(path),
        build_inline_map(path),
        build_table_map(path),
        build_object_map(path),
        build_equation_map(path),
    )


class AuthenticatedHostCore:
    """Owner-scoped native executor for a separately reauthenticated browser.

    The normal MCP ``_caller_subject()`` requires a bearer token unavailable to
    browser confirmation requests. This host wrapper instead uses the single
    fixed OAuth owner AFTER explicit independent passphrase verification.
    """

    DOCUMENT_STORE = core.DOCUMENT_STORE
    validate_hwpx_package = staticmethod(core.validate_hwpx_package)
    _utc_iso = staticmethod(core._utc_iso)

    @staticmethod
    def _caller_subject():
        return _OWNER

    @staticmethod
    def _load_metadata(document_id):
        return core._load_metadata(document_id)

    @staticmethod
    def _require_owner(metadata):
        if metadata.get("owner_subject") != _OWNER:
            raise PermissionError("document does not belong to trusted host principal")
        return _OWNER


def _host_owned_document(document_id):
    metadata = AuthenticatedHostCore._load_metadata(document_id)
    AuthenticatedHostCore._require_owner(metadata)
    path, _ = core._paths(document_id)
    return metadata, path


def _trusted_host_native_adapter(**kwargs):
    from hwpx_mcp.interfaces.p417_mcp import execute_owned_intent_transformation

    return execute_owned_intent_transformation(
        AuthenticatedHostCore,
        _host_owned_document,
        refresh_execution_receipt,
        **kwargs,
    )


def _execute_as_authenticated_host(
    *, owner: str, workflow_id: str, approval_key: str,
    draft: dict, preview: dict, bound_inputs: dict, execution_key: str,
):
    from hwpx_mcp.orchestration.p418_p2_admission import (
        AdmissionError, get_durable_approval_ledger,
    )
    from hwpx_mcp.orchestration.p418_p3_native_edit_bridge import execute_host_approved_native_edit

    if owner != _OWNER:
        raise AdmissionError("trusted host owner mismatch")
    url = getattr(core.DOCUMENT_STORE, "database_url", None)
    if not url:
        raise AdmissionError("durable PostgreSQL custody required")
    return execute_host_approved_native_edit(
        core=AuthenticatedHostCore,
        ledger=get_durable_approval_ledger(url),
        workflow_id=workflow_id, approval_key=approval_key,
        draft=draft, preview=preview,
        bound_inputs=bound_inputs, execution_key=execution_key,
        native_edit_adapter=_trusted_host_native_adapter,
    )


def execute_after_trusted_host_confirmation(
    *, workflow_id: str, approval_key: str, draft: dict, preview: dict,
    bound_inputs: dict, execution_key: str, native_edit_adapter,
) -> dict:
    """Internal connection: approved EDIT_INTENT -> native edit -> durable receipt.

    Deliberately unregistered. Independent host approval UI and origin
    authentication remain required before this can be used in production.
    """
    from hwpx_mcp.orchestration.p418_p2_admission import (
        AdmissionError, get_durable_approval_ledger,
    )
    from hwpx_mcp.orchestration.p418_p3_native_edit_bridge import execute_host_approved_native_edit

    url = getattr(core.DOCUMENT_STORE, "database_url", None)
    if not url:
        raise AdmissionError("durable PostgreSQL custody required")
    return execute_host_approved_native_edit(
        core=core,
        ledger=get_durable_approval_ledger(url),
        workflow_id=workflow_id,
        approval_key=approval_key,
        draft=draft,
        preview=preview,
        bound_inputs=bound_inputs,
        execution_key=execution_key,
        native_edit_adapter=native_edit_adapter,
    )


def trusted_review_host_factory():
    """Build the approval host for one browser confirmation request."""
    from hwpx_mcp.orchestration.p418_p2_admission import (
        AdmissionError, get_durable_approval_ledger,
    )
    from hwpx_mcp.orchestration.p418_p3_host_approval import TrustedNativeEditApprovalHost
    from hwpx_mcp.orchestration.p418_p3_review_store import get_native_review_store

    url = getattr(core.DOCUMENT_STORE, "database_url", None)
    if not url:
        raise AdmissionError("durable PostgreSQL custody required")
    secret = str(getattr(core, "STATE_SECRET", "") or "")
    if len(secret) < 32:
        raise AdmissionError("review encryption key not configured")
    return TrustedNativeEditApprovalHost(
        ledger=get_durable_approval_ledger(url),
        reviews=get_native_review_store(url, secret),
        owner=_OWNER,
        review_passphrase=os.environ.get("P418_HOST_REVIEW_PASSPHRASE", ""),
        signing_secret=os.environ.get("P418_HOST_APPROVAL_SIGNING_SECRET", "").encode(),
        native_executor=_execute_as_authenticated_host,
    )


def register_trusted_host_review(host=None) -> None:
    """Register ``/p418/host/review`` on ``host`` (default: the ``server`` module)."""
    from hwpx_mcp.orchestration.p418_p3_host_routes import register_host_review_route

    register_host_review_route(host or core, host_factory=trusted_review_host_factory)
