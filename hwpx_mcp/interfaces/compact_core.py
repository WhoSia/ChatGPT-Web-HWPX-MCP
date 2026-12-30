"""Document helpers shared by the compact HWPX tool surface.

``compact_surface`` and ``compact_agentic`` (the eighteen tools served when
``HWPX_SURFACE=compact``) borrow a small set of document helpers from an "app"
object: ownership, revision-aware metadata refresh, the five revision-guarded
apply transactions, plan creation and delivery-after-commit. Those helpers
used to live in ``server_p2``, whose module import registers every historical
phase tool (~58k Python lines imported at startup). They live here now so the
production entrypoint (``hwpx_mcp.interfaces.compact_server``) can expose the
compact surface without loading that legacy tool listing.

``server_p2`` keeps registering the legacy tools and delegates to these same
functions, so both surfaces run one implementation.

The module doubles as the ``app`` object ``apply_compact_surface`` expects:
it exposes ``core`` (the ``server`` module) plus the helpers and map builders
the compact tools call by attribute.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

import server as core
from mcp.types import CallToolResult, TextContent

from hwpx_mcp.delivery.p333_file_delivery import export_revision, handoff
from hwpx_mcp.document.p2_document import apply_edits_atomic, build_document_map
from hwpx_mcp.document.p210_equations import build_equation_map
from hwpx_mcp.document.p22_formatting import build_formatting_map
from hwpx_mcp.document.p24_inline import apply_inline_edits_atomic, build_inline_map
from hwpx_mcp.document.p28_tables import apply_table_edits_atomic, build_table_map
from hwpx_mcp.document.p29_objects import build_object_map
from hwpx_mcp.document.p320_annotation_apparatus import (
    apply_annotation_apparatus_atomic,
    build_annotation_apparatus_map,
)
from hwpx_mcp.document.p321_document_composer import (
    compose_document_plan,
    validate_document_plan as validate_composition_plan,
)
from hwpx_mcp.document.p323_advanced_tables import (
    apply_advanced_table_edits_atomic,
    build_advanced_table_map,
)
from hwpx_mcp.orchestration.p336r2_design import (
    compile_design_plan as p336r2_compile_design_plan,
)
from hwpx_mcp.orchestration.p338_rich_builder import (
    compile_rich_document_plan as p338_compile_rich_document_plan,
    evaluate_preview_readiness as p338_evaluate_preview_readiness,
)
from hwpx_mcp.quality.p317_fidelity_envelope import assess_edit_fidelity_envelope


def _owned_document(document_id: str) -> tuple[dict, Path]:
    """Return one caller-owned document's metadata and cache path.

    Legacy metadata written before revisions existed starts at revision 1.
    """
    metadata = core._load_metadata(document_id)
    core._require_owner(metadata)
    path, _ = core._paths(document_id)
    if "revision" not in metadata:
        metadata["revision"] = 1
        core._write_metadata(document_id, metadata)
    return metadata, path


def _update_metadata_digests(
    metadata: dict,
    validation: dict,
    document_map: dict,
    formatting_map: dict | None = None,
    inline_map: dict | None = None,
    table_map: dict | None = None,
    object_map: dict | None = None,
    equation_map: dict | None = None,
) -> dict:
    """Copy one validation receipt and fresh map digests into ``metadata``."""
    metadata["sha256"] = validation["sha256"]
    metadata["bytes"] = validation["bytes"]
    metadata["semantic_sha256"] = document_map["semantic_sha256"]
    metadata["structure_sha256"] = document_map["structure_sha256"]
    if formatting_map is not None:
        metadata["formatting_sha256"] = formatting_map["formatting_sha256"]
    if inline_map is not None:
        metadata["inline_text_sha256"] = inline_map["inline_text_sha256"]
        metadata["inline_structure_sha256"] = inline_map["inline_structure_sha256"]
    if table_map is not None:
        metadata["table_structure_sha256"] = table_map["table_structure_sha256"]
        metadata["table_format_sha256"] = table_map["table_format_sha256"]
        if "table_object_sha256" in table_map:
            metadata["table_object_sha256"] = table_map["table_object_sha256"]
    if object_map is not None:
        metadata["object_structure_sha256"] = object_map["object_structure_sha256"]
        metadata["object_geometry_sha256"] = object_map["object_geometry_sha256"]
        metadata["media_custody_sha256"] = object_map["media_custody_sha256"]
    if equation_map is not None:
        metadata["equation_structure_sha256"] = equation_map["equation_structure_sha256"]
        metadata["equation_geometry_sha256"] = equation_map["equation_geometry_sha256"]
        metadata["equation_script_custody_sha256"] = equation_map["equation_script_custody_sha256"]
    return metadata


def _refresh_metadata(document_id: str, metadata: dict, *maps, **named_maps) -> dict:
    """Refresh the metadata digests from fresh maps and persist them."""
    _update_metadata_digests(metadata, *maps, **named_maps)
    core._write_metadata(document_id, metadata)
    return metadata


def restore_document_revision(
    document_id: str,
    revision: int,
    expected_revision: int,
    lease_token: str = "",
) -> dict:
    """Promote one durable historical snapshot as a new monotonic revision."""
    metadata, path = _owned_document(document_id)
    current_revision = int(metadata["revision"])
    if int(expected_revision) != current_revision:
        raise ValueError(
            f"Stale revision: expected {expected_revision}, current {current_revision}"
        )
    source_revision = int(revision)
    if source_revision < 1 or source_revision > current_revision:
        raise ValueError("Recovery source revision is outside durable history")
    historical = core.DOCUMENT_STORE.load_revision(document_id, source_revision)
    if historical is None:
        raise FileNotFoundError("Durable revision not found")
    if historical["owner_subject"] != metadata.get("owner_subject"):
        raise PermissionError("Durable revision owner mismatch")

    fd, tmp_name = tempfile.mkstemp(
        prefix=path.stem + ".p30-restore-",
        suffix=".hwpx",
        dir=str(path.parent),
    )
    os.close(fd)
    candidate = Path(tmp_name)
    candidate.write_bytes(historical["bytes"])
    try:
        validation = core.validate_hwpx_package(
            candidate,
            ingress=metadata.get("source") == "existing-ingress",
        )
        new_revision = current_revision + 1
        restored = dict(metadata)
        restored["revision"] = new_revision
        restored["sha256"] = validation["sha256"]
        restored["bytes"] = validation["bytes"]
        restored["recovered_from_revision"] = source_revision
        restored["recovered_at"] = core._utc_iso()
        if lease_token:
            restored["_commit_lease_token"] = lease_token
        os.replace(candidate, path)
        core._write_metadata(document_id, restored)
    except Exception:
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass
        raise

    return {
        "ok": True,
        "document_id": document_id,
        "revision_before": current_revision,
        "revision_after": new_revision,
        "recovered_from_revision": source_revision,
        "sha256": validation["sha256"],
        "bytes": validation["bytes"],
        "storage": core.DOCUMENT_STORE.mode,
        "transaction": "RECOVERED_AS_NEW_REVISION",
    }


def apply_edits(document_id: str, expected_revision: int, operations: list[dict], lease_token: str = "") -> dict:
    """Apply one revision-guarded atomic text/paragraph-structure transaction."""
    metadata, path = _owned_document(document_id)
    current_revision = int(metadata["revision"])
    ingress = metadata.get("source") == "existing-ingress"
    transaction = apply_edits_atomic(
        path,
        operations,
        expected_revision=int(expected_revision),
        current_revision=current_revision,
        validator=lambda candidate: core.validate_hwpx_package(candidate, ingress=ingress),
    )
    validation = transaction["validation"]
    after_map = build_document_map(path)
    after_formatting = build_formatting_map(path)
    after_inline = build_inline_map(path)
    metadata["revision"] = current_revision + 1
    metadata["last_edit_at"] = core._utc_iso()
    if lease_token:
        metadata["_commit_lease_token"] = lease_token
    _refresh_metadata(
        document_id, metadata, validation, after_map, after_formatting, after_inline
    )
    return {
        "ok": True,
        "document_id": document_id,
        "revision_before": current_revision,
        "revision_after": int(metadata["revision"]),
        "sha256": validation["sha256"],
        "diff": transaction,
        "semantic_diff": transaction,
        "structure_diff": {
            "changed": transaction["structure_changed"],
            "before_sha256": transaction["before"]["structure_sha256"],
            "after_sha256": transaction["after"]["structure_sha256"],
            "paragraph_count_before": transaction["before"]["paragraph_count"],
            "paragraph_count_after": transaction["after"]["paragraph_count"],
        },
        "locator_rebinding": transaction["locator_rebinding"],
        "validation": validation,
        "transaction": "COMMITTED",
    }


def apply_inline_edits(document_id: str, expected_revision: int, operations: list[dict], lease_token: str = "") -> dict:
    """Apply one revision-guarded control-aware inline text transaction."""
    metadata, path = _owned_document(document_id)
    current_revision = int(metadata["revision"])
    ingress = metadata.get("source") == "existing-ingress"
    transaction = apply_inline_edits_atomic(
        path,
        operations,
        expected_revision=int(expected_revision),
        current_revision=current_revision,
        validator=lambda candidate: core.validate_hwpx_package(candidate, ingress=ingress),
    )
    validation = transaction["validation"]
    after_document = build_document_map(path)
    after_formatting = build_formatting_map(path)
    after_inline = build_inline_map(path)
    metadata["revision"] = current_revision + 1
    metadata["last_edit_at"] = core._utc_iso()
    if lease_token:
        metadata["_commit_lease_token"] = lease_token
    _refresh_metadata(
        document_id,
        metadata,
        validation,
        after_document,
        after_formatting,
        after_inline,
    )
    return {
        "ok": True,
        "document_id": document_id,
        "revision_before": current_revision,
        "revision_after": int(metadata["revision"]),
        "sha256": validation["sha256"],
        "inline_diff": transaction,
        "semantic_changed": transaction["semantic_changed"],
        "structure_changed": transaction["structure_changed"],
        "inline_text_changed": transaction["inline_text_changed"],
        "inline_structure_changed": transaction["inline_structure_changed"],
        "validation": validation,
        "transaction": "COMMITTED",
    }


def apply_table_edits(document_id: str, expected_revision: int, operations: list[dict], lease_token: str = "") -> dict:
    """Apply one revision-guarded table structure/geometry/cell-format transaction."""
    metadata, path = _owned_document(document_id)
    current_revision = int(metadata["revision"])
    ingress = metadata.get("source") == "existing-ingress"
    transaction = apply_table_edits_atomic(
        path,
        operations,
        expected_revision=int(expected_revision),
        current_revision=current_revision,
        validator=lambda candidate: core.validate_hwpx_package(candidate, ingress=ingress),
    )
    validation = transaction["validation"]
    after_document = build_document_map(path)
    after_formatting = build_formatting_map(path)
    after_inline = build_inline_map(path)
    after_tables = build_table_map(path)
    metadata["revision"] = current_revision + 1
    metadata["last_edit_at"] = core._utc_iso()
    if lease_token:
        metadata["_commit_lease_token"] = lease_token
    _refresh_metadata(
        document_id,
        metadata,
        validation,
        after_document,
        after_formatting,
        after_inline,
        after_tables,
    )
    return {
        "ok": True,
        "document_id": document_id,
        "revision_before": current_revision,
        "revision_after": int(metadata["revision"]),
        "sha256": validation["sha256"],
        "table_diff": transaction,
        "table_structure_changed": transaction["table_structure_changed"],
        "table_format_changed": transaction["table_format_changed"],
        "table_object_changed": transaction["table_object_changed"],
        "table_rebinding": transaction["table_object_rebinding"],
        "validation": validation,
        "transaction": "COMMITTED",
    }


def apply_annotation_apparatus(
    document_id: str,
    expected_revision: int,
    operations: list[dict],
    lease_token: str = "",
) -> dict:
    """Apply one revision-guarded academic/report annotation transaction."""
    metadata, path = _owned_document(document_id)
    current_revision = int(metadata["revision"])
    ingress = metadata.get("source") == "existing-ingress"
    fidelity = assess_edit_fidelity_envelope(operations)
    transaction = apply_annotation_apparatus_atomic(
        path,
        operations,
        expected_revision=int(expected_revision),
        current_revision=current_revision,
        validator=lambda candidate: core.validate_hwpx_package(candidate, ingress=ingress),
    )
    validation = transaction["validation"]
    after_document = build_document_map(path)
    after_formatting = build_formatting_map(path)
    after_inline = build_inline_map(path)
    after_tables = build_table_map(path)
    after_objects = build_object_map(path)
    after_equations = build_equation_map(path)
    metadata["revision"] = current_revision + 1
    metadata["last_edit_at"] = core._utc_iso()
    if lease_token:
        metadata["_commit_lease_token"] = lease_token
    _refresh_metadata(
        document_id,
        metadata,
        validation,
        after_document,
        after_formatting,
        after_inline,
        after_tables,
        after_objects,
        after_equations,
    )
    return {
        "ok": True,
        "document_id": document_id,
        "revision_before": current_revision,
        "revision_after": int(metadata["revision"]),
        "sha256": validation["sha256"],
        "annotation_apparatus_diff": transaction,
        "annotation_apparatus": build_annotation_apparatus_map(path),
        "fidelity": fidelity,
        "validation": validation,
        "transaction": "COMMITTED",
    }


def apply_advanced_table_edits(
    document_id: str,
    expected_revision: int,
    operations: list[dict],
    lease_token: str = "",
) -> dict:
    """Apply one revision-guarded P3.23 advanced-table transaction."""
    metadata, path = _owned_document(document_id)
    current_revision = int(metadata["revision"])
    ingress = metadata.get("source") == "existing-ingress"
    fidelity = assess_edit_fidelity_envelope(operations)
    transaction = apply_advanced_table_edits_atomic(
        path,
        operations,
        expected_revision=int(expected_revision),
        current_revision=current_revision,
        validator=lambda candidate: core.validate_hwpx_package(candidate, ingress=ingress),
    )
    validation = transaction["validation"]
    after_document = build_document_map(path)
    after_formatting = build_formatting_map(path)
    after_inline = build_inline_map(path)
    after_tables = build_advanced_table_map(path)
    after_objects = build_object_map(path)
    after_equations = build_equation_map(path)
    metadata["revision"] = current_revision + 1
    metadata["last_edit_at"] = core._utc_iso()
    if lease_token:
        metadata["_commit_lease_token"] = lease_token
    _refresh_metadata(
        document_id,
        metadata,
        validation,
        after_document,
        after_formatting,
        after_inline,
        after_tables,
        after_objects,
        after_equations,
    )
    return {
        "ok": True,
        "document_id": document_id,
        "revision_before": current_revision,
        "revision_after": int(metadata["revision"]),
        "sha256": validation["sha256"],
        "advanced_table_diff": transaction,
        "advanced_tables": build_advanced_table_map(path),
        "fidelity": fidelity,
        "validation": validation,
        "transaction": "COMMITTED",
        "authority": "STRUCTURAL_AUTHORITY_ONLY",
        "native_render_batch_status": "DEFERRED_BY_DESIGN",
        "collaboration": {
            "server_revision_history": True,
            "cas_guarded": True,
            "lease_compatible": True,
        },
    }


def create_document_from_plan(
    plan: dict,
    filename: str = "document.hwpx",
    template_document_id: str = "",
    request_id: str = "",
) -> dict:
    """Compile one declarative plan into a validated HWPX in a single atomic creation call."""
    owner_subject = core._caller_subject()
    core._cleanup_expired()
    safe_filename = core.sanitize_filename(filename)
    normalized_request_id = str(request_id or "").strip()
    if normalized_request_id and len(normalized_request_id) > 160:
        raise ValueError("request_id exceeds 160 characters")

    template_document_id = str(template_document_id or "").strip()
    template_path = None
    template_metadata = None
    if template_document_id:
        template_metadata = core._load_metadata(template_document_id)
        core._require_owner(template_metadata)
        template_path, _ = core._paths(template_document_id)

    checked = validate_composition_plan(plan)
    fingerprint_payload = {
        "plan_sha256": checked["plan_sha256"],
        "filename": safe_filename,
        "template_document_id": template_document_id or None,
    }
    request_fingerprint = hashlib.sha256(
        json.dumps(
            fingerprint_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    document_id = (
        core._idempotent_document_id(owner_subject, normalized_request_id)
        if normalized_request_id
        else core._new_document_id()
    )

    if normalized_request_id:
        try:
            existing = core._load_metadata(document_id)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            core._require_owner(existing)
            if existing.get("create_request_sha256") != request_fingerprint:
                raise RuntimeError(
                    "Idempotency conflict: request_id already used with different composition plan"
                )
            return {
                "ok": True,
                **existing,
                "composition": existing.get("composition_receipt"),
                "idempotent_replay": True,
                "request_id": normalized_request_id,
                "next": "Call export_document for a signed download URL.",
            }

    hwpx_path, _ = core._paths(document_id)
    try:
        composition = compose_document_plan(
            hwpx_path,
            plan,
            template_path=template_path,
            validator=lambda candidate: core.validate_hwpx_package(
                candidate,
                ingress=False,
            ),
        )
        validation = composition["validation"]
        logical_document = plan.get("document") if isinstance(plan, dict) else {}
        title = ""
        if isinstance(logical_document, dict):
            title = str(logical_document.get("title") or "")
        metadata = core._metadata(
            document_id,
            filename=safe_filename,
            owner_subject=owner_subject,
            validation=validation,
            title=title,
            source="generated-plan-template" if template_path is not None else "generated-plan",
        )
        metadata["composition_sha256"] = composition["composition_sha256"]
        metadata["composition_plan_sha256"] = composition["plan_sha256"]
        metadata["composition_block_count"] = int(composition["block_count"])
        metadata["composition_preset"] = composition["preset"]
        metadata["composition_template_document_id"] = template_document_id or None
        metadata["composition_receipt"] = composition
        document_map = build_document_map(hwpx_path)
        formatting_map = build_formatting_map(hwpx_path)
        inline_map = build_inline_map(hwpx_path)
        table_map = build_table_map(hwpx_path)
        object_map = build_object_map(hwpx_path)
        equation_map = build_equation_map(hwpx_path)
        metadata["semantic_sha256"] = document_map["semantic_sha256"]
        metadata["structure_sha256"] = document_map["structure_sha256"]
        metadata["formatting_sha256"] = formatting_map["formatting_sha256"]
        metadata["inline_text_sha256"] = inline_map["inline_text_sha256"]
        metadata["inline_structure_sha256"] = inline_map["inline_structure_sha256"]
        metadata["table_structure_sha256"] = table_map["table_structure_sha256"]
        metadata["table_format_sha256"] = table_map["table_format_sha256"]
        metadata["object_structure_sha256"] = object_map["object_structure_sha256"]
        metadata["object_geometry_sha256"] = object_map["object_geometry_sha256"]
        metadata["media_custody_sha256"] = object_map["media_custody_sha256"]
        metadata["equation_structure_sha256"] = equation_map["equation_structure_sha256"]
        metadata["equation_geometry_sha256"] = equation_map["equation_geometry_sha256"]
        metadata["equation_script_custody_sha256"] = equation_map["equation_script_custody_sha256"]
        if normalized_request_id:
            metadata["create_request_sha256"] = request_fingerprint
            metadata["create_request_id_sha256"] = hashlib.sha256(
                normalized_request_id.encode("utf-8")
            ).hexdigest()
        core._write_metadata(document_id, metadata)
    except Exception:
        core._delete_document_files(document_id)
        raise

    return {
        "ok": True,
        **metadata,
        "composition": composition,
        "idempotent_replay": False,
        "request_id": normalized_request_id or None,
        "next": "Call export_document for a signed download URL.",
    }


def _delivery_after_commit(document_id: str, revision: int, link_ttl_seconds: int, workflow: str,
                           extra: dict | None = None, *,
                           export_revision_fn=None,
                           handoff_fn=None) -> CallToolResult:
    """Return the signed download handoff for a revision that is already committed.

    ``export_revision_fn``/``handoff_fn`` default to the p333 delivery functions;
    ``server_p2`` passes its own module-level names so patches on that module
    (``patch.object(server_p2, "export_revision", ...)``) still apply.
    """
    export_revision_fn = export_revision_fn or export_revision
    handoff_fn = handoff_fn or handoff
    try:
        receipt = export_revision_fn(core, document_id, link_ttl_seconds, revision)
        if (receipt.get("document_id") != document_id or receipt.get("revision") != revision
                or (extra and "sha256" in extra and receipt.get("sha256") != extra["sha256"])):
            raise ValueError("P428_DELIVERY_RECEIPT_MISMATCH")
    except Exception as exc:
        # A failed handoff must not encourage replaying an already committed mutation.
        receipt = {"ok": False, "document_id": document_id, "revision": revision,
                   "workflow": workflow, "transaction": "COMMITTED",
                   "delivery_status": "RETRY_DELIVERY_ONLY", "error_type": type(exc).__name__,
                   "recovery": "Call deliver_document for this document_id and revision; do not repeat the mutation."}
        if extra:
            receipt.update(extra)
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(receipt))],
                              structuredContent=receipt, isError=True)
    receipt.update(workflow=workflow, transaction="COMMITTED")
    if extra:
        receipt.update(extra)
    return handoff_fn(receipt)


def create_rich_document_and_deliver(
    rich_plan: dict,
    filename: str = "document.hwpx",
    request_id: str = "",
    design_mode: str = "AUTO",
    explicit_tokens: dict | None = None,
    link_ttl_seconds: int = 900,
) -> CallToolResult:
    """Compile a rich multi-section plan, validate static preview readiness, and return the native HWPX."""
    core._caller_subject()
    core._download_secret()
    compiled = p338_compile_rich_document_plan(rich_plan)
    effective_plan = compiled["plan"]
    mode = str(design_mode or "").upper()
    design = None
    if mode not in {"", "AUTO"}:
        design = p336r2_compile_design_plan(
            effective_plan,
            mode,
            explicit_tokens=explicit_tokens,
        )
        effective_plan = design["plan"]

    created = create_document_from_plan(effective_plan, filename, "", request_id)
    metadata, path = _owned_document(created["document_id"])
    readiness = p338_evaluate_preview_readiness(
        path,
        mode=("POLISHED_REPORT" if mode in {"", "AUTO"} else mode),
        validator=lambda candidate: core.validate_hwpx_package(candidate, ingress=False),
    )
    if readiness["verdict"] in {"FAIL", "HOLD"}:
        if not created.get("idempotent_replay"):
            core._delete_document_files(created["document_id"])
        raise ValueError(
            "P3.38 preview-readiness gate refused delivery: "
            + readiness["verdict"]
        )

    metadata["p338_compile_sha256"] = compiled["compile_sha256"]
    metadata["p338_section_count"] = compiled["section_count"]
    metadata["p338_preview_readiness_sha256"] = readiness["preview_readiness_sha256"]
    metadata["p338_preview_verdict"] = readiness["verdict"]
    core._write_metadata(created["document_id"], metadata)

    return _delivery_after_commit(
        created["document_id"],
        int(created.get("revision", 1)),
        int(link_ttl_seconds),
        "P338_RICH_CREATE_PREVIEW_GATE_DELIVER",
        extra={
            "phase": "P3.38",
            "product_context": {
                "rich_authoring": {
                    "section_count": compiled["section_count"],
                    "block_count": compiled["block_count"],
                    "compile_sha256": compiled["compile_sha256"],
                    "design_mode": mode or "PLAN_DEFINED",
                    "design_plan_sha256": None if design is None else design.get("design_plan_sha256"),
                },
                "preview_readiness": readiness,
            },
        },
    )
