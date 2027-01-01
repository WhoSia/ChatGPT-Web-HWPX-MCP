from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import time
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlencode
from xml.etree import ElementTree

from hwpx import HwpxDocument
from mcp.server import MCPServer
from mcp.types import CallToolResult
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.transport_security import TransportSecuritySettings

from hwpx_mcp.security.connector_http import build_transport_security, run_streamable_http
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from hwpx_mcp.security.auth_store import DurableOAuthStore
from hwpx_mcp.storage.document_store import DurableDocumentStore
from hwpx_mcp.operations.durable_health import probe_durable_stores
from hwpx_mcp.evidence.p414_evidence_store import P414EvidenceStore, default_database_url as p414_default_database_url
from hwpx_mcp.security.oauth_provider import HWPX_SCOPE, SUBJECT, SingleUserOAuthProvider, build_auth_settings

PROJECT = "ChatGPT Web HWPX MCP"
VERSION = "0.2.2-p1.2"
PHASE = "P1.2"


def _public_base_url() -> str:
    explicit = os.environ.get("P1_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    host = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
    if host:
        return f"https://{host}"
    return "http://127.0.0.1:8000"


PUBLIC_BASE_URL = _public_base_url()
MCP_RESOURCE_URL = f"{PUBLIC_BASE_URL}/mcp"
OAUTH_PASSPHRASE = os.environ.get("P11_OAUTH_PASSPHRASE", "")
AUTH_DATABASE_URL = os.environ.get("P12_AUTH_DATABASE_URL", "")
STATE_SECRET = os.environ.get("P12_STATE_SECRET", "")
DOCUMENT_DATABASE_URL = os.environ.get("P30_DOCUMENT_DATABASE_URL", "").strip() or AUTH_DATABASE_URL
OAUTH_STORE = DurableOAuthStore(AUTH_DATABASE_URL, STATE_SECRET)
DOCUMENT_STORE = DurableDocumentStore(DOCUMENT_DATABASE_URL, STATE_SECRET)
P414_EVIDENCE_STORE = P414EvidenceStore(p414_default_database_url())
OAUTH_PROVIDER = SingleUserOAuthProvider(
    base_url=PUBLIC_BASE_URL,
    resource_url=MCP_RESOURCE_URL,
    passphrase=OAUTH_PASSPHRASE,
    store=OAUTH_STORE,
)

mcp = MCPServer(
    PROJECT,
    instructions=(
        "P1.2 authenticated HWPX service for ChatGPT Web. OAuth clients, refresh-token families, "
        "and revocation state survive service restarts in an encrypted Postgres store. Tools never "
        "accept passwords or bearer tokens as arguments. Existing HWPX ingress is bounded and validated."
    ),
    auth=build_auth_settings(base_url=PUBLIC_BASE_URL, resource_url=MCP_RESOURCE_URL),
    auth_server_provider=OAUTH_PROVIDER,
)

OBJECT_DIR = Path(os.environ.get("P1_OBJECT_DIR", "/tmp/chatgpt-web-hwpx-mcp-p1"))
OBJECT_DIR.mkdir(parents=True, exist_ok=True)
DOWNLOAD_SECRET = os.environ.get("P1_DOWNLOAD_SECRET", "")
DOC_TTL_SECONDS = max(
    3600,
    min(
        int(
            os.environ.get(
                "P30_DOC_RETENTION_SECONDS",
                os.environ.get("P1_DOC_TTL_SECONDS", "604800"),
            )
        ),
        2_592_000,
    ),
)
MAX_TEXT_CHARS = max(1000, min(int(os.environ.get("P1_MAX_TEXT_CHARS", "100000")), 500000))
MAX_PACKAGE_BYTES = 8_000_000
MAX_INGEST_BYTES = MAX_PACKAGE_BYTES
MAX_HWP5_INGEST_BYTES = 2_000_000
MAX_ZIP_ENTRIES = 512
MAX_EXPANDED_BYTES = 32_000_000
MAX_ENTRY_BYTES = 8_000_000
MAX_COMPRESSION_RATIO = 100.0
DOC_ID_RE = re.compile(r"^doc_[A-Za-z0-9_-]{20,64}$")
REQUIRED_HWPX_ENTRIES = {
    "mimetype",
    "version.xml",
    "META-INF/container.xml",
    "Contents/content.hpf",
    "Contents/header.xml",
    "Contents/section0.xml",
}


def _utc_iso(timestamp: float | None = None) -> str:
    if timestamp is None:
        timestamp = time.time()
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _caller_subject() -> str:
    token = get_access_token()
    if token is None:
        raise PermissionError("Authenticated MCP request required")
    if HWPX_SCOPE not in token.scopes:
        raise PermissionError("Missing hwpx scope")
    if token.subject != SUBJECT:
        raise PermissionError("Unknown resource owner")
    return token.subject


def _require_owner(metadata: dict) -> str:
    subject = _caller_subject()
    if metadata.get("owner_subject") != subject:
        raise PermissionError("Document is not owned by the authenticated principal")
    return subject


def _download_secret() -> bytes:
    if not DOWNLOAD_SECRET:
        raise RuntimeError("P1_DOWNLOAD_SECRET is not configured on the server")
    return DOWNLOAD_SECRET.encode("utf-8")


def sanitize_filename(filename: str) -> str:
    name = Path(filename or "document.hwpx").name
    name = re.sub(r"[^0-9A-Za-z._\-가-힣 ]+", "_", name).strip(" .")
    if not name:
        name = "document.hwpx"
    if not name.lower().endswith(".hwpx"):
        name += ".hwpx"
    stem = Path(name).stem[:64] or "document"
    return f"{stem}.hwpx"


def _new_document_id() -> str:
    return "doc_" + secrets.token_urlsafe(18)


def _idempotent_document_id(owner_subject: str, request_id: str) -> str:
    key = _download_secret()
    digest = hmac.new(
        key,
        f"create-document\0{owner_subject}\0{request_id}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    token = base64.urlsafe_b64encode(digest[:18]).decode("ascii").rstrip("=")
    return "doc_" + token


def _paths(document_id: str) -> tuple[Path, Path]:
    if not DOC_ID_RE.fullmatch(document_id):
        raise ValueError("Invalid document_id")
    return OBJECT_DIR / f"{document_id}.hwpx", OBJECT_DIR / f"{document_id}.json"


def _hydrate_local(document_id: str, durable: dict) -> dict:
    hwpx_path, metadata_path = _paths(document_id)
    metadata = dict(durable["metadata"])
    metadata["revision"] = int(durable["revision"])
    metadata["sha256"] = durable["sha256"]
    metadata["bytes"] = len(durable["bytes"])
    metadata["expires_at_epoch"] = float(durable["expires_at_epoch"])
    metadata["expires_at"] = _utc_iso(float(durable["expires_at_epoch"]))
    metadata["storage"] = DOCUMENT_STORE.mode
    hwpx_path.write_bytes(durable["bytes"])
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return metadata


def _write_metadata(document_id: str, metadata: dict) -> dict:
    hwpx_path, metadata_path = _paths(document_id)
    if not hwpx_path.is_file():
        raise FileNotFoundError("Document bytes missing before durable commit")
    metadata = dict(metadata)
    lease_token = str(metadata.pop("_commit_lease_token", "") or "")
    metadata["storage"] = DOCUMENT_STORE.mode
    metadata.setdefault("revision", 1)
    revision = int(metadata["revision"])
    raw = hwpx_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    metadata["sha256"] = digest
    metadata["bytes"] = len(raw)
    try:
        receipt = DOCUMENT_STORE.put_revision(
            document_id=document_id,
            owner_subject=str(metadata["owner_subject"]),
            revision=revision,
            expected_revision=max(0, revision - 1),
            metadata=metadata,
            data=raw,
            expires_at_epoch=float(metadata["expires_at_epoch"]),
            lease_token=lease_token or None,
        )
    except Exception:
        durable = DOCUMENT_STORE.load_current(document_id, allow_expired=True)
        if durable is None:
            for path in (hwpx_path, metadata_path):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
        else:
            _hydrate_local(document_id, durable)
        raise
    metadata["last_commit_receipt"] = receipt
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return receipt


def _load_metadata(document_id: str, *, allow_expired: bool = False) -> dict:
    hwpx_path, metadata_path = _paths(document_id)
    durable = DOCUMENT_STORE.load_current(document_id, allow_expired=allow_expired)
    if durable is None:
        raise FileNotFoundError("Unknown document_id")

    needs_hydration = True
    if hwpx_path.is_file() and metadata_path.is_file():
        try:
            local = json.loads(metadata_path.read_text(encoding="utf-8"))
            local_revision = int(local.get("revision", 1))
            local_sha = hashlib.sha256(hwpx_path.read_bytes()).hexdigest()
            needs_hydration = not (
                local_revision == int(durable["revision"])
                and local_sha == durable["sha256"]
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            needs_hydration = True

    metadata = _hydrate_local(document_id, durable) if needs_hydration else json.loads(
        metadata_path.read_text(encoding="utf-8")
    )
    if not allow_expired and float(metadata["expires_at_epoch"]) <= time.time():
        _delete_document_files(document_id)
        raise FileNotFoundError("Document expired")
    return metadata


def _delete_document_files(document_id: str) -> bool:
    hwpx_path, metadata_path = _paths(document_id)
    removed = DOCUMENT_STORE.delete_document(document_id)
    for path in (hwpx_path, metadata_path):
        try:
            path.unlink()
            removed = True
        except FileNotFoundError:
            pass
    return removed


def _cleanup_expired() -> None:
    DOCUMENT_STORE.cleanup_expired()
    now = time.time()
    for metadata_path in OBJECT_DIR.glob("doc_*.json"):
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if float(metadata.get("expires_at_epoch", 0)) <= now:
                document_id = metadata_path.stem
                if DOC_ID_RE.fullmatch(document_id):
                    hwpx_path, _ = _paths(document_id)
                    for path in (hwpx_path, metadata_path):
                        try:
                            path.unlink()
                        except FileNotFoundError:
                            pass
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue


def _safe_zip_name(name: str) -> bool:
    if not name or "\x00" in name or "\\" in name:
        return False
    path = PurePosixPath(name)
    return not path.is_absolute() and ".." not in path.parts


def validate_hwpx_package(path: Path, *, ingress: bool = False) -> dict:
    return _validate_hwpx_package(path, ingress=ingress)


def _validate_hwpx_package(
    path: Path, *, ingress: bool, allow_compressed_mimetype: bool = False,
) -> dict:
    package_bytes = path.stat().st_size
    if package_bytes > MAX_PACKAGE_BYTES:
        raise ValueError(f"HWPX package exceeds {MAX_PACKAGE_BYTES} bytes")

    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        if not infos:
            raise ValueError("Empty HWPX package")
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError("HWPX package contains too many ZIP entries")
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate ZIP entry names are not allowed")
        if any(not _safe_zip_name(name) for name in names):
            raise ValueError("Unsafe ZIP entry path")
        if any(info.flag_bits & 0x1 for info in infos):
            raise ValueError("Encrypted ZIP entries are not allowed")
        if infos[0].filename != "mimetype":
            raise ValueError("HWPX mimetype must be the first ZIP entry")
        compressed_mimetype = infos[0].compress_type != zipfile.ZIP_STORED
        if compressed_mimetype and not (
            allow_compressed_mimetype and infos[0].compress_type == zipfile.ZIP_DEFLATED
        ):
            raise ValueError("HWPX mimetype must be stored without compression")

        expanded = 0
        for info in infos:
            if info.file_size > MAX_ENTRY_BYTES:
                raise ValueError(f"ZIP entry is too large: {info.filename}")
            expanded += info.file_size
            if expanded > MAX_EXPANDED_BYTES:
                raise ValueError("Expanded HWPX package is too large")
            if info.file_size > 1_000_000 and info.compress_size > 0:
                ratio = info.file_size / info.compress_size
                if ratio > MAX_COMPRESSION_RATIO:
                    raise ValueError(f"Suspicious ZIP compression ratio: {info.filename}")

        missing = sorted(REQUIRED_HWPX_ENTRIES - set(names))
        if missing:
            raise ValueError(f"Missing required HWPX entries: {', '.join(missing)}")
        if archive.read("mimetype") != b"application/hwp+zip":
            raise ValueError("Invalid HWPX mimetype signature")
        bad_crc = archive.testzip()
        if bad_crc is not None:
            raise ValueError(f"CRC failure in ZIP entry: {bad_crc}")

        parsed_xml = 0
        for info in infos:
            lower = info.filename.lower()
            if not (lower.endswith(".xml") or lower.endswith(".hpf")):
                continue
            payload = archive.read(info.filename)
            upper = payload.upper()
            if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
                raise ValueError(f"DTD/entity declarations are not allowed: {info.filename}")
            ElementTree.fromstring(payload)
            parsed_xml += 1

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "valid": True,
        "sha256": digest,
        "bytes": package_bytes,
        "zip_entries": len(infos),
        "expanded_bytes": expanded,
        "parsed_xml_entries": parsed_xml,
        "required_entries": sorted(REQUIRED_HWPX_ENTRIES),
        "ingress_profile": "bounded-existing-hwpx" if ingress else "generated-hwpx",
    }


def _validate_and_normalize_ingress(path: Path) -> tuple[dict, dict | None]:
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        normalize = bool(infos and infos[0].filename == "mimetype"
                         and infos[0].compress_type == zipfile.ZIP_DEFLATED)
    if not normalize:
        return validate_hwpx_package(path, ingress=True), None

    before = _validate_hwpx_package(path, ingress=True, allow_compressed_mimetype=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        candidate = Path(directory) / "normalized.hwpx"
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(candidate, "w") as target:
            target.comment = source.comment
            for entry in source.infolist():
                payload = source.read(entry)
                if entry.filename == "mimetype":
                    entry.compress_type = zipfile.ZIP_STORED
                target.writestr(entry, payload)
        validation = validate_hwpx_package(candidate, ingress=True)
        candidate.replace(path)
    return validation, {
        "operation": "STORE_MIMETYPE_WITHOUT_COMPRESSION",
        "submitted_sha256": before["sha256"],
        "submitted_bytes": before["bytes"],
    }


def materialize_hwpx(path: Path, text: str, title: str = "") -> dict:
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"text exceeds P1_MAX_TEXT_CHARS={MAX_TEXT_CHARS}")
    if not text.strip() and not title.strip():
        raise ValueError("Document must contain title or text")
    document = HwpxDocument.new()
    if title.strip():
        document.add_paragraph(title.strip())
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        document.add_paragraph(paragraph)
    document.save_to_path(str(path))
    return validate_hwpx_package(path)


def _metadata(document_id: str, *, filename: str, owner_subject: str, validation: dict, title: str = "", source: str) -> dict:
    created = time.time()
    expires = created + DOC_TTL_SECONDS
    return {
        "document_id": document_id,
        "filename": filename,
        "title": title[:500],
        "owner_subject": owner_subject,
        "created_at": _utc_iso(created),
        "created_at_epoch": created,
        "expires_at": _utc_iso(expires),
        "expires_at_epoch": expires,
        "sha256": validation["sha256"],
        "bytes": validation["bytes"],
        "storage": DOCUMENT_STORE.mode,
        "format": "hwpx",
        "source": source,
    }


def _download_signature(document_id: str, expires_at: int) -> str:
    payload = f"{document_id}:{expires_at}".encode("utf-8")
    return hmac.new(_download_secret(), payload, hashlib.sha256).hexdigest()


@mcp.tool()
def probe_read(message: str = "hello") -> dict:
    subject = _caller_subject()
    return {
        "ok": True,
        "project": PROJECT,
        "version": VERSION,
        "probe": "read",
        "message": message[:500],
        "authenticated_subject": subject,
        "server_time_utc": _utc_iso(),
    }


@mcp.tool()
def probe_capabilities() -> dict:
    subject = _caller_subject()
    return {
        "project": PROJECT,
        "version": VERSION,
        "authenticated_subject": subject,
        "transport_target": "OAuth-protected MCP Streamable HTTP",
        "oauth_state_store": OAUTH_PROVIDER.state_store_mode,
        "endpoint": "/mcp",
        "tools": [
            "probe_read",
            "probe_capabilities",
            "create_document",
            "ingest_document",
            "inspect_document",
            "export_document",
            "delete_document",
            "inspect_document_formatting",
            "preview_document_formatting",
            "format_document_and_deliver",
            "export_document_markdown",
            "list_report_presets",
            "preview_report_plan",
            "create_report_from_sections_and_deliver",
            "get_document_render_options",
            "preview_document_svg_pages",
            "inspect_document_references",
            "inspect_document_table_layout",
            "preview_native_equation_script",
            "inspect_document_equations",
            "discover_hwpx_workflows",
            "create_and_deliver_document",
            "create_rich_document_and_deliver",
            "create_from_markdown_and_deliver",
            "list_document_figures",
            "list_document_tables",
            "edit_table_and_deliver",
            "read_document_structure",
            "find_document_text",
            "preview_template_fill",
            "fill_template_and_deliver",
            "replace_text_and_deliver",
            "list_p424_native_pdfs",
            "issue_p424_native_pdf_download",
        ],
        "user_facing_workflows": [
            "inspect_document_formatting",
            "preview_document_formatting",
            "format_document_and_deliver",
            "export_document_markdown",
            "list_report_presets",
            "preview_report_plan",
            "create_report_from_sections_and_deliver",
            "get_document_render_options",
            "preview_document_svg_pages",
            "inspect_document_references",
            "inspect_document_table_layout",
            "preview_native_equation_script",
            "inspect_document_equations",
            "discover_hwpx_workflows",
            "create_and_deliver_document",
            "create_rich_document_and_deliver",
            "create_from_markdown_and_deliver",
            "list_document_figures",
            "list_document_tables",
            "edit_table_and_deliver",
            "read_document_structure",
            "find_document_text",
            "preview_template_fill",
            "fill_template_and_deliver",
            "replace_text_and_deliver",
            "export_document",
        ],
        "p12_scope": [
            "durable encrypted OAuth client/token state",
            "restart-safe DCR and refresh-token authority",
            "refresh-token rotation and family revocation",
            "secret-free MCP tool schemas",
            "authenticated document ownership",
            "bounded existing-HWPX base64 ingress",
            "ZIP path/size/ratio/encryption/duplicate/CRC checks",
            "DTD/entity rejection and XML parse checks",
            "opaque document_id and short-lived signed export",
        ],
        "not_in_scope_yet": [
            "large-file streaming ingress",
            "native layout-equivalent preview without a renderer",
            "unified remote Hancom PDF workflow",
        ],
    }


@mcp.tool()
def create_document(
    text: str,
    title: str = "",
    filename: str = "document.hwpx",
    request_id: str = "",
) -> dict:
    """Create one document; optional request_id makes creation replay-safe across lost responses."""
    owner_subject = _caller_subject()
    _cleanup_expired()
    safe_filename = sanitize_filename(filename)
    normalized_request_id = str(request_id or "").strip()
    if normalized_request_id and len(normalized_request_id) > 160:
        raise ValueError("request_id exceeds 160 characters")
    request_fingerprint = hashlib.sha256(
        json.dumps(
            {"text": text, "title": title, "filename": safe_filename},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    document_id = (
        _idempotent_document_id(owner_subject, normalized_request_id)
        if normalized_request_id
        else _new_document_id()
    )
    if normalized_request_id:
        try:
            existing = _load_metadata(document_id)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            _require_owner(existing)
            if existing.get("create_request_sha256") != request_fingerprint:
                raise RuntimeError("Idempotency conflict: request_id already used with different create payload")
            return {
                "ok": True,
                **existing,
                "validation": {
                    "sha256": existing["sha256"],
                    "bytes": existing["bytes"],
                },
                "idempotent_replay": True,
                "request_id": normalized_request_id,
                "next": "Call export_document for a signed download URL.",
            }

    hwpx_path, _ = _paths(document_id)
    validation = materialize_hwpx(hwpx_path, text, title)
    metadata = _metadata(
        document_id,
        filename=safe_filename,
        owner_subject=owner_subject,
        validation=validation,
        title=title,
        source="generated",
    )
    if normalized_request_id:
        metadata["create_request_sha256"] = request_fingerprint
        metadata["create_request_id_sha256"] = hashlib.sha256(
            normalized_request_id.encode("utf-8")
        ).hexdigest()
    _write_metadata(document_id, metadata)
    return {
        "ok": True,
        **metadata,
        "validation": validation,
        "idempotent_replay": False,
        "request_id": normalized_request_id or None,
        "next": "Call export_document for a signed download URL.",
    }


@mcp.tool()
def ingest_document(content_base64: str, filename: str = "existing.hwpx") -> dict:
    """Admit one existing HWPX after bounded package and XML validation."""
    owner_subject = _caller_subject()
    _cleanup_expired()
    if len(content_base64) > ((MAX_INGEST_BYTES + 2) // 3) * 4 + 16:
        raise ValueError("Encoded HWPX exceeds the P1.2 ingress limit")
    try:
        payload = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("content_base64 is not valid base64") from exc
    if len(payload) > MAX_INGEST_BYTES:
        raise ValueError(f"Existing-HWPX ingress exceeds {MAX_INGEST_BYTES} bytes")
    if payload[:2] != b"PK":
        raise ValueError("Existing-HWPX ingress is not a ZIP package")

    document_id = _new_document_id()
    hwpx_path, _ = _paths(document_id)
    try:
        hwpx_path.write_bytes(payload)
        validation, normalization = _validate_and_normalize_ingress(hwpx_path)
        metadata = _metadata(
            document_id,
            filename=sanitize_filename(filename),
            owner_subject=owner_subject,
            validation=validation,
            source="existing-ingress",
        )
        if normalization is not None:
            metadata["ingress_normalization"] = normalization
        _write_metadata(document_id, metadata)
    except Exception:
        _delete_document_files(document_id)
        raise
    return {"ok": True, **metadata, "validation": validation, "admission": "PASS"}


@mcp.tool()
def inspect_document(document_id: str) -> dict:
    metadata = _load_metadata(document_id)
    _require_owner(metadata)
    hwpx_path, _ = _paths(document_id)
    validation = validate_hwpx_package(hwpx_path, ingress=metadata.get("source") == "existing-ingress")
    return {"ok": True, **metadata, "validation": validation}


@mcp.tool()
def export_document(document_id: str, link_ttl_seconds: int = 300) -> CallToolResult:
    """Return a downloadable HWPX file/link and the existing receipt in structuredContent."""
    import sys
    from hwpx_mcp.delivery.p333_file_delivery import export_revision, handoff
    return handoff(export_revision(sys.modules[__name__], document_id, link_ttl_seconds))


@mcp.custom_route("/deliveries/{document_id}", methods=["GET"])
async def download_delivery(request):
    import sys
    from hwpx_mcp.delivery.p333_file_delivery import download_revision
    return await download_revision(sys.modules[__name__], request)


@mcp.tool()
def list_p424_native_pdfs(
    document_id: str, revision: int, limit: int = 20,
) -> dict:
    """List available native Hancom PDFs for an owned HWPX revision.

    Returns PDF_NOT_GENERATED when no PDF has been received and stored.
    Does not create PDFs or require a signed evidence ID from the user.
    """
    import sys
    from hwpx_mcp.delivery.p424_pdf_http import list_authenticated_native_pdfs
    return list_authenticated_native_pdfs(
        sys.modules[__name__], document_id=document_id,
        revision=revision, limit=limit,
    )


@mcp.tool()
def issue_p424_native_pdf_download(
    document_id: str, revision: int, evidence_id: str | None = None,
    link_ttl_seconds: int = 300,
) -> dict:
    """Issue an OAuth-required link for a stored native PDF.

    Evidence ID is optional: defaults to the latest stored PDF for this
    exact owned revision. Returns P424_PDF_NOT_GENERATED if absent. This
    does not render or ingest; HTTP redemption requires OAuth headers.
    """
    import sys
    from hwpx_mcp.delivery.p424_pdf_http import issue_authenticated_pdf_link
    return issue_authenticated_pdf_link(
        sys.modules[__name__], document_id=document_id, revision=revision,
        evidence_id=evidence_id, link_ttl_seconds=link_ttl_seconds,
    )


@mcp.custom_route("/p424/native-pdf/{document_id}", methods=["GET"])
async def p424_native_pdf_download(request):
    """Owner-scoped PDF GET; signed URL alone is never an access credential."""
    import sys
    from hwpx_mcp.delivery.p424_pdf_http import download_authenticated_pdf
    return await download_authenticated_pdf(sys.modules[__name__], request)


@mcp.tool()
def delete_document(document_id: str) -> dict:
    metadata = _load_metadata(document_id, allow_expired=True)
    _require_owner(metadata)
    removed = _delete_document_files(document_id)
    return {"ok": True, "document_id": document_id, "deleted": removed}


_APPROVE_STYLE = (
    "body{font-family:system-ui,-apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;"
    "max-width:34rem;margin:3rem auto;padding:0 1.2rem;line-height:1.55;color:#1d1d1f}"
    "h1{font-size:1.35rem}.box{border:1px solid #d2d2d7;border-radius:12px;padding:1rem 1.2rem;margin:1rem 0}"
    "label{display:block;margin:.8rem 0 .3rem}input[type=password]{width:100%;font-size:1rem;padding:.55rem;"
    "border:1px solid #b0b0b5;border-radius:8px;box-sizing:border-box}button{font-size:1rem;padding:.55rem 1.1rem;"
    "border-radius:8px;border:1px solid #888;margin:.8rem .5rem 0 0;cursor:pointer}"
    "button.primary{background:#0a66ff;color:#fff;border-color:#0a66ff}.muted{color:#6e6e73;font-size:.92rem}"
)


def _approve_page(title: str, body: str, status_code: int, headers: dict) -> HTMLResponse:
    page = (
        "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{html.escape(title)}</title><style>{_APPROVE_STYLE}</style></head><body><main>{body}</main></body></html>"
    )
    return HTMLResponse(page, status_code=status_code, headers=headers)


def _approve_form(request_id: str, view: dict, note: str = "") -> str:
    safe_request = html.escape(request_id, quote=True)
    client = html.escape(str(view.get("client_name") or "MCP client"))
    redirect_host = html.escape(str(view.get("redirect_host") or "?"))
    minutes = max(1, int(view.get("expires_in") or 0) // 60) if view.get("expires_in") else None
    expiry = f"<p class=\"muted\">이 요청은 약 {minutes}분 동안 유효합니다.</p>" if minutes else ""
    note_html = f"<p><strong>{html.escape(note)}</strong></p>" if note else ""
    return (
        "<h1>한글 문서(HWPX) 커넥터 연결 승인</h1>"
        f"{note_html}"
        "<div class=\"box\">"
        f"<p><strong>{client}</strong> 이(가) 이 서버의 HWPX 문서 도구(만들기·읽기·고치기·내려받기)를 쓰도록 허락을 요청합니다.</p>"
        f"<p class=\"muted\">승인하면 브라우저가 <strong>{redirect_host}</strong> 로 돌아갑니다. 이 주소가 쓰고 있는 앱(Claude는 claude.ai, ChatGPT는 chatgpt.com)이 아니면 거부하세요.</p>"
        f"{expiry}"
        "</div>"
        "<form method=\"post\" action=\"/oauth/approve\" autocomplete=\"off\" "
        "onsubmit=\"if(this.dataset.sent){return false}this.dataset.sent=1;return true\">"
        f"<input type=\"hidden\" name=\"request\" value=\"{safe_request}\">"
        "<label for=\"pp\">승인 비밀번호 (Authorization passphrase)</label>"
        "<input id=\"pp\" type=\"password\" name=\"passphrase\" minlength=\"12\" required autofocus>"
        "<button class=\"primary\" type=\"submit\" name=\"decision\" value=\"approve\">승인 (Authorize)</button>"
        "<button type=\"submit\" name=\"decision\" value=\"deny\" formnovalidate>거부 (Deny)</button>"
        "</form>"
        "<p class=\"muted\">승인 뒤에는 이 창이 자동으로 닫히거나 앱으로 돌아갑니다. 연결 버튼을 여러 번 누르지 말고, 가장 최근에 열린 승인 창에서만 승인하세요.</p>"
    )


_EXPIRED_BODY = (
    "<h1>승인 요청이 만료되었거나 이미 처리되었습니다</h1>"
    "<p>Claude(또는 ChatGPT)의 커넥터 설정으로 돌아가 <strong>연결</strong>을 한 번만 다시 누르고, 새로 열린 창에서 승인하세요.</p>"
    "<p class=\"muted\">Authorization request expired or already used. Return to your AI app and reconnect once.</p>"
)


@mcp.custom_route("/oauth/approve", methods=["GET", "POST"])
async def oauth_approve(request):
    headers = {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }
    if request.method == "GET":
        request_id = request.query_params.get("request", "")
        view = await asyncio.to_thread(OAUTH_PROVIDER.approval_view, request_id)
        status = view.get("status")
        if status == "missing":
            return _approve_page("승인 요청 만료", _EXPIRED_BODY, 410, headers)
        if status == "unconfigured":
            return _approve_page(
                "OAuth not configured",
                "<h1>OAuth 승인 비밀번호가 서버에 설정되지 않았습니다</h1><p>Set P11_OAUTH_PASSPHRASE (12자 이상) on the server, then reconnect.</p>",
                503,
                headers,
            )
        note = ""
        if status == "approved":
            note = "이미 승인한 요청입니다. 앱으로 돌아가지 않았다면 비밀번호를 다시 넣고 승인을 누르세요."
        return _approve_page("HWPX 커넥터 승인", _approve_form(request_id, view, note), 200, headers)

    body = (await request.body()).decode("utf-8", errors="replace")
    form = parse_qs(body, keep_blank_values=True)
    request_id = form.get("request", [""])[0]
    decision = form.get("decision", ["approve"])[0]
    if decision == "deny":
        redirect = await asyncio.to_thread(OAUTH_PROVIDER.deny, request_id)
        if redirect is None:
            return _approve_page("승인 요청 만료", _EXPIRED_BODY, 410, headers)
        return RedirectResponse(redirect, status_code=303, headers=headers)
    supplied = form.get("passphrase", [""])[0]
    ok, result = await asyncio.to_thread(OAUTH_PROVIDER.approve, request_id, supplied)
    if not ok:
        view = await asyncio.to_thread(OAUTH_PROVIDER.approval_view, request_id)
        if view.get("status") in ("ready", "approved"):
            return _approve_page(
                "승인 실패",
                _approve_form(request_id, view, f"승인하지 못했습니다: {result} 비밀번호를 확인하고 다시 시도하세요."),
                401,
                headers,
            )
        return _approve_page("승인 실패", _EXPIRED_BODY, 401, headers)
    return RedirectResponse(result, status_code=303, headers=headers)


@mcp.custom_route("/artifacts/{document_id}", methods=["GET"])
async def download_artifact(request):
    document_id = request.path_params.get("document_id", "")
    if not DOC_ID_RE.fullmatch(document_id):
        return PlainTextResponse("Invalid document id", status_code=400)
    try:
        expires_at = int(request.query_params.get("exp", "0"))
    except ValueError:
        return PlainTextResponse("Invalid expiry", status_code=400)
    signature = request.query_params.get("sig", "")
    if expires_at <= int(time.time()):
        return PlainTextResponse("Download link expired", status_code=410)
    expected = _download_signature(document_id, expires_at)
    if not signature or not secrets.compare_digest(signature.encode(), expected.encode()):
        return PlainTextResponse("Invalid download signature", status_code=403)
    try:
        metadata = _load_metadata(document_id)
        hwpx_path, _ = _paths(document_id)
    except FileNotFoundError:
        return PlainTextResponse("Document not found", status_code=404)
    return FileResponse(hwpx_path, media_type="application/hwp+zip", filename=metadata["filename"], headers={"Cache-Control": "private, no-store"})


@mcp.custom_route("/p32-r2/auth-probe", methods=["POST"])
async def p32_r2_auth_probe(request):
    """R2 diagnostic: verify bearer lookup without entering MCP transport."""
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        return JSONResponse({"ok": False, "reason": "missing_bearer"}, status_code=401)
    raw_token = authorization.split(" ", 1)[1].strip()
    if not raw_token:
        return JSONResponse({"ok": False, "reason": "missing_bearer"}, status_code=401)
    try:
        token = await OAUTH_PROVIDER.load_access_token(raw_token)
    except Exception as exc:
        return JSONResponse(
            {"ok": False, "reason": "lookup_error", "error_type": type(exc).__name__},
            status_code=500,
        )
    if token is None:
        return JSONResponse({"ok": False, "reason": "unknown_token"}, status_code=401)
    valid = (
        HWPX_SCOPE in token.scopes
        and token.subject == SUBJECT
        and str(token.resource).rstrip("/") == MCP_RESOURCE_URL.rstrip("/")
    )
    return JSONResponse(
        {
            "ok": bool(valid),
            "subject": token.subject,
            "scopes": list(token.scopes),
            "resource_matches": str(token.resource).rstrip("/") == MCP_RESOURCE_URL.rstrip("/"),
            "expires_at": token.expires_at,
        },
        status_code=200 if valid else 403,
        headers={"Cache-Control": "no-store"},
    )


@mcp.custom_route("/health", methods=["GET"])
async def health(_request):
    # Render's Free instance has a 5-second health-check budget. Probe each
    # unique durable database with one bounded SELECT instead of running
    # several table-wide counts on every health request.
    store_health = await asyncio.to_thread(
        probe_durable_stores,
        {
            "oauth": OAUTH_STORE,
            "documents": DOCUMENT_STORE,
            "p414_evidence": P414_EVIDENCE_STORE,
        },
    )
    oauth_ok = store_health["oauth"]
    document_ok = store_health["documents"]
    p414_evidence_ok = store_health["p414_evidence"]
    # Counts remain available through the operational MCP surfaces; health is
    # a readiness signal, not a dashboard query.
    oauth_counts = document_counts = p414_evidence_counts = {}
    durable_ok = oauth_ok and document_ok and p414_evidence_ok
    return JSONResponse(
        {
            "status": "ok" if durable_ok else "degraded",
            "release_commit": os.environ.get("RENDER_GIT_COMMIT", ""),
            "project": PROJECT,
            "version": VERSION,
            "phase": PHASE,
            "oauth": {
                "enabled": True,
                "configured": OAUTH_PROVIDER.configured,
                "resource": MCP_RESOURCE_URL,
                "scope": HWPX_SCOPE,
                "state_store": OAUTH_PROVIDER.state_store_mode,
                "durable_store_reachable": oauth_ok,
                "active_state_counts": oauth_counts,
                "counts_sampled": False,
            },
            "documents": {
                "store": DOCUMENT_STORE.mode,
                "durable_store_reachable": document_ok,
                "active_counts": document_counts,
                "counts_sampled": False,
                "local_cache": str(OBJECT_DIR),
                "retention_seconds_default": DOC_TTL_SECONDS,
                "restart_rehydration": True,
                "concurrency": {
                    "revision_cas": True,
                    "ttl_leases": True,
                    "idempotent_commit_receipts": True,
                    "crash_consistent_cache_rehydration": True,
                },
            },
            "p414_evidence": {
                "phase": "P4.14",
                "product": "0.39.0-p4.14",
                "durable_store_reachable": p414_evidence_ok,
                "store_mode": P414_EVIDENCE_STORE.mode,
                "counts": p414_evidence_counts,
                "counts_sampled": False,
                "private_keys_present_on_server": False,
            },
            "ingress": {
                "enabled": True,
                "max_bytes": MAX_INGEST_BYTES,
                "hwp5_max_bytes": MAX_HWP5_INGEST_BYTES,
                "transport": "base64-tool-argument",
            },
        },
        status_code=200 if durable_ok else 503,
    )


def _public_host() -> str:
    return (os.environ.get("MCP_PUBLIC_HOST") or os.environ.get("RENDER_EXTERNAL_HOSTNAME") or "").strip()


def _transport_security() -> TransportSecuritySettings:
    # Hosted AI clients (claude.ai, chatgpt.com) are accepted when they send an
    # Origin; bearer auth still guards every request.
    return build_transport_security(_public_host())


@mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET", "OPTIONS"])
async def protected_resource_metadata_root(_request):
    # RFC 9728 path form (/.well-known/oauth-protected-resource/mcp) is served by
    # the SDK. Claude probes the root form too when it cannot use the
    # WWW-Authenticate pointer, so answer it with the same document.
    return JSONResponse(
        {
            "resource": MCP_RESOURCE_URL,
            "authorization_servers": [PUBLIC_BASE_URL],
            "scopes_supported": [HWPX_SCOPE, "offline_access"],
            "bearer_methods_supported": ["header"],
        },
        headers={"Cache-Control": "public, max-age=3600", "Access-Control-Allow-Origin": "*"},
    )


# P4.25: expose the existing P3.37 template-edit engine as actual MCP tools.
# No new parser, renderer or local Windows dependency is introduced.
import sys as _p425_sys
from hwpx_mcp.interfaces.p425_competitive_workflows import register_competitive_workflows
register_competitive_workflows(_p425_sys.modules[__name__])
from hwpx_mcp.interfaces.p425_format_interchange import register_format_interchange_tools
register_format_interchange_tools(_p425_sys.modules[__name__])
from hwpx_mcp.interfaces.p425_report_presets import register_report_preset_tools
register_report_preset_tools(_p425_sys.modules[__name__])
from hwpx_mcp.interfaces.p426_equation_experience import register_equation_experience
register_equation_experience(_p425_sys.modules[__name__])
from hwpx_mcp.interfaces.p426_visual_preview import register_visual_preview
register_visual_preview(_p425_sys.modules[__name__])
from hwpx_mcp.interfaces.p426_academic_references import register_academic_reference_tools
register_academic_reference_tools(_p425_sys.modules[__name__])
from hwpx_mcp.interfaces.p426_table_layout import register_table_layout_tools
register_table_layout_tools(_p425_sys.modules[__name__])


if __name__ == "__main__":
    run_streamable_http(
        mcp,
        diagnose_token=OAUTH_PROVIDER.diagnose_access_token,
        public_host=_public_host(),
        transport_security=_transport_security(),
    )
