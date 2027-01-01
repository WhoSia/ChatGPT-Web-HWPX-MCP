"""The served tool surface: a handful of everyday HWPX tools.

``server_p2`` registers several hundred tools accumulated over development
phases; clients pick badly from that and pay for every schema. This replaces
the listing with a few tools that call the same validated, revision-guarded
functions. The production entrypoint is ``hwpx_mcp.interfaces.compact_server``
(``compact_core`` is its ``app``); ``HWPX_SURFACE=compact python server_p2.py``
gives the same listing through the legacy module. Unset keeps the old listing
that the phase smokes exercise.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path

from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from starlette.responses import HTMLResponse, JSONResponse, Response

from hwpx_mcp.delivery.p333_file_delivery import export_revision, handoff
from hwpx_mcp.agentic.story_text import outside_body
from hwpx_mcp.forms.blanks import find_blanks, plan_fill
from hwpx_mcp.interfaces.edit_contract import check_edits
from hwpx_mcp.interfaces.p425_competitive_workflows import markdown_to_rich_plan
from hwpx_mcp.render.page_image import hwp_to_hwpx, render_page_png, render_page_review, render_pdf

UPLOAD_TTL_SECONDS = 600

INSTRUCTIONS = (
    "Korean Hangul (HWPX) documents. New document: hwpx_create from Markdown. "
    "Existing .hwpx or .hwp: hwpx_upload_link, give the person the link, they reply with "
    "the document_id. Then hwpx_read, hwpx_edit (keeps the original formatting), or "
    "hwpx_form + hwpx_fill for blank forms. Check hwpx_preview before handing over the "
    "download link, and say it is an approximation of Hancom's layout.\n"
    "Long documents: hwpx_outline gives numbered section ids (s1, s2...) and "
    "hwpx_read(section='s3') reads just that section; hwpx_find locates text or a cell "
    "with its locator and section.\n"
    "Forms: hwpx_form lists blanks; hwpx_form_schema adds guessed types/formats and a "
    "JSON schema; hwpx_fill_form(values, strict=true) validates all values then fills "
    "blanks and native fields in one atomic commit.\n"
    "Quality: hwpx_lint reports unfilled placeholders, numbering/date issues, missing "
    "font or image references, spacing and common typos; fix=true applies only safe "
    "spacing/typo fixes. Before a document with personal data is shared, "
    "hwpx_lint(checks='pii') finds identifiers and fix=true masks them.\n"
    "Several kinds of edit at once: hwpx_patch(edits, dry_run=true) previews the "
    "paragraph/cell diff, then dry_run=false commits all-or-nothing. hwpx_restore undoes.\n"
    "Two documents: hwpx_compare (paragraph and table-cell diff). Tables: hwpx_table "
    "(markdown / totals / fill / sort). Several documents: hwpx_extract.\n"
    "Writing rules: put math in $...$ or $$...$$ as LaTeX, never as typed symbols. Keep "
    "hedging and notes to the author out of the body. Never cite a page number or source "
    "detail you have not actually read. Flag anything unverified with a memo edit."
)

_UPLOAD_PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>한글 문서 올리기</title>
<body style="font-family:sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem">
<h1>한글 문서 올리기</h1><input id="f" type="file" accept=".hwpx,.hwp">
<p id="s">.hwpx 또는 .hwp 파일 하나를 고르면 바로 올라갑니다 (8MB 이하). .hwp는 .hwpx로 변환합니다.</p>
<script>
f.onchange=async()=>{const x=f.files[0];if(!x)return;s.textContent='올리는 중…';
const r=await fetch(location.href+'&name='+encodeURIComponent(x.name),{method:'POST',body:x});
const j=await r.json().catch(()=>({}));
s.textContent=r.ok?'완료. 이 문서 ID를 대화에 붙여 주세요: '+j.document_id:'실패: '+(j.error||r.status);
if(r.ok)f.disabled=true;};
</script></body></html>"""


def _ticket_signature(core, nonce: str, expiry: int) -> str:
    message = f"upload|{nonce}|{expiry}".encode()
    return hmac.new(core._download_secret(), message, hashlib.sha256).hexdigest()


def register_upload(core) -> None:
    """Browser upload guarded by a signed, short-lived, single-use ticket."""

    @core.mcp.custom_route("/upload", methods=["GET", "POST"])
    async def upload(request):
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        query = request.query_params
        nonce, sig = query.get("t", ""), query.get("sig", "")
        try:
            expiry = int(query.get("exp", "0"))
        except ValueError:
            expiry = 0
        if expiry < time.time() or not hmac.compare_digest(sig.encode(), _ticket_signature(core, nonce, expiry).encode()):
            return JSONResponse({"error": "LINK_EXPIRED_OR_INVALID"}, 403, headers)
        if request.method == "GET":
            return HTMLResponse(_UPLOAD_PAGE, headers=headers)

        payload = bytearray()
        async for chunk in request.stream():
            payload += chunk
            if len(payload) > core.MAX_INGEST_BYTES:
                return JSONResponse({"error": "FILE_TOO_LARGE"}, 413, headers)
        legacy = payload[:8] == bytes.fromhex("d0cf11e0a1b11ae1")
        if not legacy and payload[:2] != b"PK":
            return JSONResponse({"error": "NOT_HWP_OR_HWPX"}, 415, headers)
        filename = core.sanitize_filename(query.get("name", "uploaded.hwpx"))
        document_id = core._idempotent_document_id(core.SUBJECT, "upload:" + nonce)
        try:
            core._load_metadata(document_id)
            return JSONResponse({"error": "LINK_ALREADY_USED"}, 409, headers)
        except FileNotFoundError:
            pass
        path, _ = core._paths(document_id)
        if legacy:
            try:
                payload = await asyncio.to_thread(hwp_to_hwpx, bytes(payload))
            except RuntimeError:
                return JSONResponse(
                    {"error": "HWP_CONVERSION_FAILED (암호·배포용 문서는 한글에서 .hwpx로 저장해 주세요)"}, 422, headers)
            filename = core.sanitize_filename(Path(query.get("name", "uploaded.hwp")).stem + ".hwpx")
        try:
            path.write_bytes(bytes(payload))
            validation, normalization = core._validate_and_normalize_ingress(path)
            metadata = core._metadata(
                document_id,
                filename=filename,
                owner_subject=core.SUBJECT,
                validation=validation,
                source="existing-ingress",
            )
            if legacy:
                metadata["converted_from"] = "hwp"
            if normalization is not None:
                metadata["ingress_normalization"] = normalization
            core._write_metadata(document_id, metadata)
        except Exception as exc:
            core._delete_document_files(document_id)
            return JSONResponse({"error": f"INVALID_HWPX: {type(exc).__name__}"}, 422, headers)
        return JSONResponse({"document_id": document_id}, headers=headers)


def _pdf_signature(core, document_id: str, revision: int, expiry: int) -> str:
    message = f"pdf|{document_id}|{revision}|{expiry}".encode()
    return hmac.new(core._download_secret(), message, hashlib.sha256).hexdigest()


def register_pdf(core) -> None:
    """Render a revision to PDF when its signed link is opened."""

    @core.mcp.custom_route("/pdf", methods=["GET"])
    async def pdf(request):
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        query = request.query_params
        document_id, sig = query.get("d", ""), query.get("sig", "")
        try:
            revision, expiry = int(query.get("rev", "0")), int(query.get("exp", "0"))
        except ValueError:
            revision = expiry = 0
        expected = _pdf_signature(core, document_id, revision, expiry)
        if expiry < time.time() or not hmac.compare_digest(sig.encode(), expected.encode()):
            return JSONResponse({"error": "LINK_EXPIRED_OR_INVALID"}, 403, headers)
        row = core.DOCUMENT_STORE.load_revision(document_id, revision)
        if row is None:
            return JSONResponse({"error": "DOCUMENT_NOT_AVAILABLE"}, 404, headers)
        try:
            payload, _ = await asyncio.to_thread(render_pdf, bytes(row["bytes"]))
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, 422, headers)
        headers["Content-Disposition"] = f'attachment; filename="{document_id}-r{revision}.pdf"'
        return Response(payload, media_type="application/pdf", headers=headers)


def _with_id(result: CallToolResult) -> CallToolResult:
    """Put the identifiers where the model can read them, not only in structured content."""
    receipt = result.structured_content or {}
    note = f"document_id={receipt.get('document_id')} revision={receipt.get('revision')}"
    result.content.append(TextContent(type="text", text=note))
    return result


def register_tools(app) -> None:
    """``app`` provides ``core`` plus the helpers in ``compact_core`` (or the legacy ``server_p2`` module)."""
    core = app.core

    def tool(function):
        """Register a tool whose failures tell the caller what to do differently."""
        @functools.wraps(function)
        def run(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except (ValueError, KeyError, FileNotFoundError, PermissionError, RuntimeError) as exc:
                raise ToolError(f"{type(exc).__name__}: {exc}") from exc
        return core.mcp.tool()(run)

    @tool
    def hwpx_create(markdown: str, filename: str = "document.hwpx"):
        """Create a Hangul document from Markdown and return its download link.

        First "# " line is the title; ## headings are numbered Korean-style
        (do not type numbers yourself unless you want them converted).
        Supports lists, pipe tables, $inline$ and $$display$$ LaTeX math.
        """
        plan = markdown_to_rich_plan(markdown)
        return _with_id(app.create_rich_document_and_deliver(plan, filename=filename))

    @tool
    def hwpx_upload_link() -> dict:
        """Get a one-time link where the person uploads their own .hwpx or .hwp file."""
        core._caller_subject()
        nonce, expiry = secrets.token_urlsafe(18), int(time.time()) + UPLOAD_TTL_SECONDS
        return {
            "upload_url": f"{core.PUBLIC_BASE_URL}/upload?t={nonce}&exp={expiry}"
                          f"&sig={_ticket_signature(core, nonce, expiry)}",
            "expires_at": core._utc_iso(expiry),
            "next": "Ask the person to open the link, pick the file, and paste back the document_id.",
        }

    @tool
    def hwpx_read(
        document_id: str, query: str = "", offset: int = 0, limit: int = 80, section: str = "",
        format: str = "json", include_tables: bool = True,
    ) -> dict:
        """Read body paragraphs and tables with the addresses hwpx_edit takes.
        The first JSON page also lists header, footer, note and text box text
        as outside_body; edit those with the same addresses or find/replace.

        query keeps only paragraphs containing it in either format; tables are not
        filtered by query and come with the first JSON page only. Set
        include_tables=false to omit grids (especially large documents). JSON pages count matching paragraphs; Markdown pages count body
        positions before filtering. Use offset for long files.
        section="s3" (an id from hwpx_outline) reads only that section's paragraphs
        and tables - preferred for long documents instead of reading everything.
        format="markdown" returns the same range as one Markdown text in reading
        order (headings, tables in place, [수식: ...]) - cheaper for reading and
        summarising; locators are kept in <!-- --> comments for later edits.
        """
        if format == "markdown":
            from hwpx_mcp.agentic.maps import load_maps
            from hwpx_mcp.agentic.markdown_export import read_markdown

            metadata, path = app._owned_document(document_id)
            reading = read_markdown(
                load_maps(path, formatting=True),
                equation_map=app.build_equation_map(path),
                section=section, offset=offset, limit=limit, query=query, include_tables=include_tables,
            )
            return {"document_id": document_id, "revision": int(metadata["revision"]),
                    "filename": metadata.get("filename"), **reading}
        if format != "json":
            raise ValueError("format must be 'json' or 'markdown'")
        if section:
            from hwpx_mcp.interfaces.compact_agentic import read_outline_section

            return read_outline_section(app, document_id, section, offset=offset, limit=limit, query=query, include_tables=include_tables)
        metadata, path = app._owned_document(document_id)
        math: dict[str, list[str]] = {}
        for equation in app.build_equation_map(path)["equations"]:
            math.setdefault(equation["paragraph_locator"], []).append(equation["script"])
        mapped = app.build_document_map(path)
        rows = [
            {"at": p["locator"], "text": p["text"],
             **({"equations": math[p["locator"]]} if p["locator"] in math else {})}
            for p in mapped["paragraphs"]
            if p["container"] == "section-body"
            and (p["text"].strip() or p["locator"] in math) and query in p["text"]
        ]
        tables = []
        for table in app.build_table_map(path)["tables"] if include_tables and offset <= 0 else []:
            grid = [[None] * table["cols"] for _ in range(table["rows"])]
            for cell in table["cells"]:
                grid[cell["row"]][cell["col"]] = cell["text"]
            tables.append({"table": table["locator"], "rows": table["rows"],
                           "cols": table["cols"], "grid": grid})
        offset, limit = max(0, offset), max(1, min(limit, 200))
        return {
            "document_id": document_id, "revision": int(metadata["revision"]),
            "filename": metadata.get("filename"), "converted_from": metadata.get("converted_from"), "paragraphs": rows[offset:offset + limit],
            "paragraph_total": len(rows), "tables": tables,
            **({"tables_on_first_page": True} if include_tables and offset > 0 else {}),
            **({"outside_body": extra} if offset == 0 and (extra := outside_body(path, mapped, query=query)) else {}),
            "note": "null in a grid means the cell is covered by a merged cell.",
        }

    @tool
    def hwpx_edit(document_id: str, revision: int, edits: list[dict]):
        """Edit a document, keeping its formatting, and return the new download link.

        revision is the one hwpx_read returned. One kind of edit per call:
        - text: {"find": "old", "replace": "new", "all": false}  (also inside tables)
        - paragraph: {"at": addr, "text": s} | {"after": addr, "insert": s} | {"delete": addr}
        - table: {"table": addr, "row": 0, "col": 0, "text": s}
                 | {"table": addr, "row": 0, "col": 0, "shade": "#D9D9D9"}
                 | {"table": addr, "add_row_after": 0} | {"table": addr, "delete_row": 0}
                 | {"table": addr, "delete_column": 0}
                 | {"table": addr, "merge": [[0, 0], [0, 2]]} | {"table": addr, "split": [0, 0]}
                 | {"table": addr, "add_column_after": 0}  (one new column per call, alone)
        - memo: {"at": addr, "memo": "note for the author"}  (Hangul margin memo; use it
          for doubtful facts, unverified citations or wording the author should check)
        Rows and columns count from 0. All edits in a call apply together or not at all.
        """
        if not edits:
            raise ValueError("EDITS_REQUIRED")
        check_edits(edits)
        kinds = {"text" if "find" in e else "table" if "table" in e
                 else "memo" if "memo" in e else "paragraph" for e in edits}
        if len(kinds) != 1:
            raise ValueError("ONE_EDIT_KIND_PER_CALL: send text, paragraph, table and memo edits separately")
        kind = kinds.pop()
        if kind == "text":
            result = app.apply_inline_edits(document_id, revision, _find_replace(app, document_id, edits))
        elif kind == "table":
            operations = _table_ops(app, document_id, edits)
            if any(o["op"] == "insert_column_native_bounded" for o in operations):
                if len(operations) != 1:
                    raise ValueError("ADD_COLUMN_ALONE: send add_column_after as the only edit")
                result = app.apply_advanced_table_edits(document_id, revision, operations)
            else:
                result = app.apply_table_edits(document_id, revision, operations)
        elif kind == "memo":
            result = app.apply_annotation_apparatus(document_id, revision, [
                {"op": "add_memo", "paragraph": e["at"], "text": e["memo"]} for e in edits])
        else:
            result = app.apply_edits(document_id, revision, [_paragraph_op(e) for e in edits])
        return _with_id(app._delivery_after_commit(document_id, result["revision_after"], 900, "hwpx_edit"))

    def blanks_of(document_id: str):
        metadata, path = app._owned_document(document_id)
        blanks = find_blanks(app.build_table_map(path)["tables"],
                             app.build_inline_map(path)["paragraphs"])
        return int(metadata["revision"]), blanks

    @tool
    def hwpx_form(document_id: str) -> dict:
        """List the blanks of a form (empty cells beside labels, "label:" lines,
        {{placeholders}}, □ boxes). Fill them with hwpx_fill using these keys."""
        revision, blanks = blanks_of(document_id)
        return {"document_id": document_id, "revision": revision, "total": len(blanks),
                "blanks": [{"key": b["key"], "kind": b["kind"],
                            **({"near": b["near"]} if b.get("near") else {})} for b in blanks[:300]]}

    @tool
    def hwpx_fill(document_id: str, revision: int, values: dict):
        """Write values into a form's blanks, keeping its formatting.

        values maps a key from hwpx_form to text, or to true for a □ box.
        """
        current, blanks = blanks_of(document_id)
        if revision != current:
            raise ValueError(f"Stale revision: current is {current}")
        inline, table = plan_fill(blanks, values)
        if not inline and not table:
            raise ValueError("NOTHING_TO_FILL")
        latest = current
        try:
            if inline:
                latest = app.apply_inline_edits(document_id, latest, inline)["revision_after"]
            if table:
                latest = app.apply_table_edits(document_id, latest, table)["revision_after"]
        except Exception:
            if latest != current:  # second step failed: undo the first
                app.restore_document_revision(document_id, current, latest)
            raise
        return _with_id(app._delivery_after_commit(document_id, latest, 900, "hwpx_fill"))

    @tool
    def hwpx_preview(document_id: str, page: int = 1, expected_revision: int | None = None,
                     include_paragraph_candidates: bool = False, candidate_offset: int = 0):
        """See a page image (approximate layout; Hancom may break lines differently).
        Request paragraph candidates to locate visible source text for edits.
        Candidates are heuristic, not complete page geometry. Continue with the
        same expected_revision and next_candidate_offset.
        """
        metadata, path = app._owned_document(document_id)
        revision = int(metadata["revision"])
        if expected_revision is not None and expected_revision != revision:
            raise ValueError(f"STALE_REVISION: expected {expected_revision}, current {revision}")
        if candidate_offset and (expected_revision is None or not include_paragraph_candidates):
            raise ValueError("CANDIDATE_CONTINUATION_REQUIRES_REVISION_AND_CANDIDATES")
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if metadata.get("sha256") and metadata["sha256"] != digest:
            raise ValueError("REVISION_BYTES_MISMATCH: retry preview")
        if include_paragraph_candidates:
            png, total, candidates = render_page_review(data, page, candidate_offset=candidate_offset)
            note = json.dumps({"page": page, "pages": total, "revision": revision,
                               "source_sha256": digest, **candidates}, ensure_ascii=False)
        else:
            png, total = render_page_png(data, page)
            note = f"page {page}/{total}, revision {revision}, sha256 {digest}"
        return [note, Image(data=png, format="png")]

    @tool
    def hwpx_download(document_id: str, revision: int = 0, format: str = "hwpx"):
        """Get a fresh download link (0 = latest revision). format "pdf" gives an
        image-based PDF for sharing or printing (approximate layout, up to 60 pages)."""
        metadata, _ = app._owned_document(document_id)
        if format == "pdf":
            latest = int(metadata["revision"])
            if not 0 <= revision <= latest:
                raise ValueError(f"REVISION_OUT_OF_RANGE: 0 (latest) or 1..{latest}")
            current, expiry = revision or latest, int(time.time()) + 900
            url = (f"{core.PUBLIC_BASE_URL}/pdf?d={document_id}&rev={current}&exp={expiry}"
                   f"&sig={_pdf_signature(core, document_id, current, expiry)}")
            return {"download_url": url, "revision": current, "expires_at": core._utc_iso(expiry),
                    "note": "Pages are images; text is not selectable. Hancom may break lines differently."}
        if format != "hwpx":
            raise ValueError('UNKNOWN_FORMAT: use "hwpx" or "pdf"')
        return _with_id(handoff(export_revision(core, document_id, 900, revision or None)))

    @tool
    def hwpx_restore(document_id: str, to_revision: int, revision: int):
        """Undo: bring back an earlier revision. revision is the current one."""
        result = app.restore_document_revision(document_id, to_revision, revision)
        current = int(result.get("revision_after") or result.get("revision"))
        return _with_id(app._delivery_after_commit(document_id, current, 900, "hwpx_restore"))


def _find_replace(app, document_id: str, edits: list[dict]) -> list[dict]:
    _, path = app._owned_document(document_id)
    paragraphs = app.build_inline_map(path)["paragraphs"]
    operations = []
    for edit in edits:
        find, replace = edit["find"], edit["replace"]
        if not find:
            raise ValueError("FIND_TEXT_REQUIRED")
        hits = []
        for paragraph in paragraphs:
            start = paragraph["inline_text"].find(find)
            while start >= 0:
                hits.append((paragraph["locator"], start))
                start = paragraph["inline_text"].find(find, start + len(find))
        if not hits:
            raise ValueError(f"TEXT_NOT_FOUND: {find!r}")
        if len(hits) > 1 and not edit.get("all"):
            raise ValueError(f"TEXT_NOT_UNIQUE: {find!r} occurs {len(hits)} times; "
                             "use a longer phrase or set all=true")
        operations += [
            {"op": "replace_inline_text", "target": target, "start": start,
             "end": start + len(find), "text": replace, "expected_text": find}
            for target, start in hits
        ]
    return operations


def _paragraph_op(edit: dict) -> dict:
    if "delete" in edit:
        return {"op": "delete_paragraph", "target": edit["delete"]}
    if "after" in edit:
        return {"op": "insert_paragraph_after", "target": edit["after"], "text": edit["insert"]}
    return {"op": "replace_paragraph_text", "target": edit["at"], "text": edit["text"]}


def _table_ops(app, document_id: str, edits: list[dict]) -> list[dict]:
    _, path = app._owned_document(document_id)
    tables = {t["locator"]: t for t in app.build_table_map(path)["tables"]}
    operations = []
    for edit in edits:
        table = tables.get(edit["table"])
        if table is None:
            raise ValueError("UNKNOWN_TABLE: use an address from hwpx_read")

        def cell_at(row, col, table=table):
            cell = next((c for c in table["cells"] if (c["row"], c["col"]) == (row, col)), None)
            if cell is None:
                raise ValueError(f"NO_CELL at row {row} col {col} (merged or out of range)")
            return cell["locator"]

        base = {"table": edit["table"]}
        if "add_row_after" in edit:
            operations.append({**base, "op": "insert_row_by_clone", "ref_row": edit["add_row_after"]})
        elif "delete_row" in edit:
            operations.append({**base, "op": "delete_row", "row": edit["delete_row"]})
        elif "delete_column" in edit:
            operations.append({**base, "op": "delete_column", "col": edit["delete_column"]})
        elif "add_column_after" in edit:
            col = edit["add_column_after"]
            anchor = next((c for c in table["cells"]
                           if c["col"] == col and c["row_span"] == 1 and c["col_span"] == 1), None)
            if anchor is None:
                raise ValueError(f"NO_UNMERGED_CELL in column {col}")
            operations.append({**base, "op": "insert_column_native_bounded",
                               "cell": anchor["locator"], "direction": "RIGHT"})
        elif "merge" in edit:
            (top, left), (bottom, right) = edit["merge"]
            operations.append({**base, "op": "merge_cells", "start_cell": cell_at(top, left),
                               "end_cell": cell_at(bottom, right)})
        elif "split" in edit:
            operations.append({**base, "op": "split_merged_cell", "cell": cell_at(*edit["split"])})
        elif "shade" in edit:
            operations.append({**base, "op": "set_cell_shading",
                               "cell": cell_at(edit["row"], edit["col"]), "color": edit["shade"]})
        else:
            operations.append({**base, "op": "set_cell_text",
                               "cell": cell_at(edit["row"], edit["col"]), "text": edit["text"]})
    return operations


# (title shown in the host's tool list, read_only, idempotent). Every tool works
# on the caller's own documents (openWorldHint false), and no edit is
# destructive: each one makes a new revision that hwpx_restore can undo.
TOOL_DISPLAY = {
    "hwpx_create": ("한글 문서 새로 만들기", False, False),
    "hwpx_upload_link": ("내 HWPX·HWP 파일 올릴 링크 받기", False, False),
    "hwpx_read": ("문서 읽기", True, True),
    "hwpx_edit": ("문서 고치기", False, False),
    "hwpx_form": ("양식 빈칸 찾기", True, True),
    "hwpx_fill": ("양식 빈칸 채우기", False, False),
    "hwpx_preview": ("쪽 미리보기 (PNG)", True, True),
    "hwpx_download": ("내려받기 링크 (HWPX·PDF)", True, True),
    "hwpx_restore": ("이전 판으로 되돌리기", False, False),
    "hwpx_outline": ("개요·목차 보기", True, True),
    "hwpx_find": ("문서에서 찾기", True, True),
    "hwpx_form_schema": ("양식 항목과 형식 알아보기", True, True),
    "hwpx_fill_form": ("양식 검사 후 한 번에 채우기", False, False),
    "hwpx_patch": ("여러 수정 미리보기·한 번에 적용", False, False),
    "hwpx_lint": ("문서 점검 (빈칸·날짜·오타)", False, True),
    "hwpx_compare": ("두 문서 비교", True, True),
    "hwpx_table": ("표 다루기 (합계·정렬·채우기)", False, False),
    "hwpx_extract": ("여러 문서에서 값 뽑기", True, True),
}


def annotate_tools(mcp) -> list[str]:
    """Give each served tool a readable title and MCP behaviour hints.

    Hosts use the hints: Claude and ChatGPT group or auto-allow read-only
    tools and ask before tools that change something. Returns tool names
    that have no entry, so a new tool cannot ship without one unnoticed.
    """
    from mcp.types import ToolAnnotations

    missing = []
    for tool in mcp._tool_manager.list_tools():
        entry = TOOL_DISPLAY.get(tool.name)
        if entry is None:
            missing.append(tool.name)
            continue
        title, read_only, idempotent = entry
        tool.title = title
        tool.annotations = ToolAnnotations(
            title=title,
            read_only_hint=read_only,
            destructive_hint=False,
            idempotent_hint=idempotent,
            open_world_hint=False,
        )
    return missing


def apply_compact_surface(app) -> None:
    mcp = app.core.mcp
    for tool in asyncio.run(mcp.list_tools()):
        mcp.remove_tool(tool.name)
    register_upload(app.core)
    register_pdf(app.core)
    register_tools(app)
    from hwpx_mcp.interfaces.compact_agentic import register_agentic_prompts, register_agentic_tools

    register_agentic_tools(app)
    register_agentic_prompts(mcp)
    annotate_tools(mcp)
    mcp._lowlevel_server.instructions = INSTRUCTIONS
