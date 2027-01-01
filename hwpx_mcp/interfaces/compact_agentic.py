"""Agentic tools added to the compact HWPX surface.

Registered from ``compact_surface.apply_compact_surface`` next to the nine
everyday tools. Read-only tools (outline, find, form schema, lint report,
compare, extract, table analysis) never change the document; writing tools
(lint fix, fill form, patch, table sort/fill) go through the same
revision-guarded atomic engines and delivery pipeline as ``hwpx_edit``.
"""
from __future__ import annotations

import functools
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from hwpx_mcp.agentic.compact_views import compact_fields, form_map, sample_findings
from hwpx_mcp.agentic.diff import compare_documents
from hwpx_mcp.agentic.extract import extract_documents, records_to_csv
from hwpx_mcp.agentic.form_schema import (
    discover_form_schema,
    native_fields_from_path,
    validate_form_values,
)
from hwpx_mcp.agentic.lint import ALL_CHECKS, lint_document, plan_autofix_operations
from hwpx_mcp.agentic.maps import load_maps, table_grid
from hwpx_mcp.interfaces.edit_contract import check_edits
from hwpx_mcp.agentic.pii import mask_pii, scan_pii
from hwpx_mcp.agentic.outline import build_outline, locate_matches, read_section
from hwpx_mcp.agentic.patch import (
    apply_patch_to_candidate,
    patch_plan_sha256,
    preview_patch,
)
from hwpx_mcp.agentic.tables import (
    analyse_totals,
    fill_from_markdown_operations,
    parse_markdown_table,
    sort_row_operations,
    to_markdown,
)
from hwpx_mcp.document.p2_document import build_document_map
from hwpx_mcp.document.p210_equations import build_equation_map
from hwpx_mcp.document.p22_formatting import build_formatting_map
from hwpx_mcp.document.p24_inline import apply_inline_edits_atomic, build_inline_map
from hwpx_mcp.document.p28_tables import apply_table_edits_atomic, build_table_map
from hwpx_mcp.document.p29_objects import build_object_map
from hwpx_mcp.forms.blanks import find_blanks, plan_fill

MAX_OUTLINE_SECTIONS = 200
MAX_SCHEMA_FIELDS = 200
MAX_BATCH_DOCUMENTS = 20
INLINE_CHUNK = 100


def _with_id(result: CallToolResult) -> CallToolResult:
    receipt = result.structured_content or {}
    result.content.append(
        TextContent(type="text", text=f"document_id={receipt.get('document_id')} revision={receipt.get('revision')}")
    )
    return result


def _core(app):
    return getattr(app, "core", app)


def _validator_for(app, metadata: dict):
    core = _core(app)
    ingress = metadata.get("source") == "existing-ingress"
    return lambda candidate: core.validate_hwpx_package(candidate, ingress=ingress)


def _candidate_path(path: Path) -> Path:
    fd, name = tempfile.mkstemp(prefix=path.stem + ".agentic-", suffix=".hwpx", dir=str(path.parent))
    os.close(fd)
    candidate = Path(name)
    shutil.copyfile(path, candidate)
    return candidate


def _commit_candidate(
    app, document_id: str, metadata: dict, candidate: Path, validation: dict, workflow: str, extra: dict | None = None
) -> CallToolResult:
    """Promote a validated candidate to a new revision through the shared pipeline."""
    core = _core(app)
    _metadata, path = app._owned_document(document_id)
    new_revision = int(metadata["revision"]) + 1
    metadata["revision"] = new_revision
    metadata["last_edit_at"] = core._utc_iso()
    os.replace(candidate, path)
    app._refresh_metadata(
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
    payload = {"sha256": validation.get("sha256"), "bytes": validation.get("bytes")}
    if extra:
        payload.update(extra)
    return app._delivery_after_commit(document_id, new_revision, 900, workflow, extra=payload)


def _lint_pii(app, document_id: str, metadata: dict, path: Path, current: int, fix: bool):
    report = scan_pii(path)
    if not fix or not report["total"]:
        return {"document_id": document_id, "revision": current, "fixed": False, **report,
                "next": 'hwpx_lint(checks="pii", fix=true) masks these in a new revision.'}
    candidate = _candidate_path(path)
    try:
        outcome = mask_pii(path, candidate)
        validation = _validator_for(app, metadata)(candidate)
        result = _commit_candidate(
            app, document_id, metadata, candidate, validation, "hwpx_lint",
            extra={**outcome, "by_kind": report["by_kind"],
                   "note": "Earlier revisions still hold the original values. "
                           "Names, addresses and pictures were not checked."},
        )
    except Exception:
        candidate.unlink(missing_ok=True)
        raise
    return _with_id(result)


def _resolve_table(tables: list[dict], reference) -> dict:
    text = str(reference or "").strip()
    for table in tables:
        if table["locator"] == text:
            return table
    if text.isdigit():
        index = int(text)
        if 0 <= index < len(tables):
            return tables[index]
    if text.startswith("#") and text[1:].isdigit():
        index = int(text[1:])
        if 0 <= index < len(tables):
            return tables[index]
    raise ValueError(f"UNKNOWN_TABLE: {reference!r}; use a locator from hwpx_read/hwpx_outline or a 0-based index")


def read_outline_section(app, document_id: str, section: str, offset: int = 0, limit: int = 120, *, query: str = "", include_tables: bool = True) -> dict:
    metadata, path = app._owned_document(document_id)
    maps = load_maps(path, formatting=True)
    reading = read_section(maps, section, offset=offset, limit=limit, query=query, include_tables=include_tables)
    return {
        "document_id": document_id,
        "revision": int(metadata["revision"]),
        "filename": metadata.get("filename"),
        **reading,
        "note": "at is the paragraph locator hwpx_edit and hwpx_patch take; heading is the outline id of that paragraph when it is a heading.",
    }


def register_agentic_tools(app) -> None:
    core = _core(app)

    def tool(function):
        @functools.wraps(function)
        def run(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except (ValueError, KeyError, FileNotFoundError, PermissionError, RuntimeError) as exc:
                raise ToolError(f"{type(exc).__name__}: {exc}") from exc

        return core.mcp.tool()(run)

    @tool
    def hwpx_outline(document_id: str, include_tables: bool = True, view: str = "outline") -> dict:
        """Table of contents of a document: numbered section ids, heading text and
        paragraph ranges, so a long document can be read section by section
        (hwpx_read with section="s3") instead of whole. Long files: read only the
        sections you need.

        view="map" answers "what is in this form and where do I type": title,
        headings, data tables with their first row, and each table's blank keys
        for hwpx_fill. Start there for forms.
        """
        metadata, path = app._owned_document(document_id)
        maps = load_maps(path, formatting=True)
        data = build_outline(maps)
        if view == "map":
            tables = maps["tables"].get("tables", [])
            blanks = find_blanks(tables, maps["inline"].get("paragraphs", []))
            return {"document_id": document_id, "revision": int(metadata["revision"]),
                    "filename": metadata.get("filename"), **form_map(data, tables, blanks)}
        outline = data["outline"]
        if not include_tables:
            outline = [{key: value for key, value in entry.items() if key != "tables"} for entry in outline]
        return {
            "document_id": document_id,
            "revision": int(metadata["revision"]),
            "filename": metadata.get("filename"),
            "title": data["title"],
            "outline_count": data["outline_count"],
            "truncated": data["truncated"] or len(outline) > MAX_OUTLINE_SECTIONS,
            "paragraph_count": data["paragraph_count"],
            "table_count": data["table_count"],
            "text_chars": data["text_chars"],
            "outline": outline[:MAX_OUTLINE_SECTIONS],
            "next": "hwpx_read(document_id, section='s1') for one section; hwpx_find to locate a phrase or cell.",
        }

    @tool
    def hwpx_find(
        document_id: str,
        query: str,
        use_regex: bool = False,
        case_sensitive: bool = False,
        max_results: int = 20,
        match_offset: int = 0,
        expected_revision: int | None = None,
    ) -> dict:
        """Find text in body paragraphs and table cells and return its paragraph
        locator (at) or cell address plus the outline section id it belongs to.
        Continue with next_match_offset and the same query and expected_revision.
        """
        metadata, path = app._owned_document(document_id)
        revision = int(metadata["revision"])
        if match_offset and expected_revision is None:
            raise ValueError("MATCH_CONTINUATION_REQUIRES_EXPECTED_REVISION")
        if expected_revision is not None and expected_revision != revision:
            raise ValueError(f"Stale revision: current is {revision}")
        # Read a single snapshot: concurrent hydration must not mix XML maps
        # from different revisions or label new bytes as an old revision.
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if metadata.get("sha256") and metadata["sha256"] != digest:
            raise ValueError("REVISION_BYTES_MISMATCH: retry search")
        with tempfile.TemporaryDirectory(prefix="hwpx-find-") as tmp:
            snapshot = Path(tmp) / "source.hwpx"
            snapshot.write_bytes(data)
            maps = load_maps(snapshot, formatting=True)
        result = locate_matches(
            maps, query, use_regex=use_regex, case_sensitive=case_sensitive, max_results=max_results, match_offset=match_offset
        )
        return {"document_id": document_id, "revision": revision, "source_sha256": digest, **result}

    @tool
    def hwpx_form_schema(document_id: str, include_json_schema: bool = False) -> dict:
        """Describe what a form asks for before filling it: every blank (cell beside
        a label, "label:" line, {{placeholder}}, □ box, native click-here field)
        with a guessed type and format (date, phone, email, money, …), required
        hints. Fields omit defaults (optional, empty, plain text up to 200 chars);
        include_json_schema=true adds the same rules as a JSON Schema.
        """
        metadata, path = app._owned_document(document_id)
        maps = load_maps(path)
        native = native_fields_from_path(path)
        schema = discover_form_schema(maps, native_fields=native)
        return {
            "document_id": document_id,
            "revision": int(metadata["revision"]),
            "field_count": schema["field_count"],
            "required": schema["required"],
            "fields": compact_fields(schema["fields"][:MAX_SCHEMA_FIELDS]),
            "truncated": schema["field_count"] > MAX_SCHEMA_FIELDS,
            **({"json_schema": schema["json_schema"]} if include_json_schema else {}),
            "note": "Fill with hwpx_fill_form(document_id, revision, values): keys are field 'key'; checkbox values are true/false.",
        }

    @tool
    def hwpx_fill_form(document_id: str, revision: int, values: dict, strict: bool = True):
        """Fill a form from one values object after validating every value against
        the discovered schema (hwpx_form_schema).

        strict=true refuses values with wrong formats (date/phone/email/money/tel…),
        unknown keys, or missing required fields, and changes nothing. On success
        fills all blanks and native fields in one atomic commit, verifies the
        written values, and returns the new download link.
        """
        metadata, path = app._owned_document(document_id)
        current = int(metadata["revision"])
        if int(revision) != current:
            raise ValueError(f"Stale revision: current is {current}")
        maps = load_maps(path)
        native = native_fields_from_path(path)
        schema = discover_form_schema(maps, native_fields=native)
        gate = validate_form_values(schema, values, strict=strict)
        if not gate["ok"]:
            return {
                "ok": False,
                "applied": False,
                "document_id": document_id,
                "revision": current,
                "errors": gate["errors"],
                "warnings": gate["warnings"],
                "hint": "Fix the listed errors (or drop them) and call hwpx_fill_form again; nothing was changed.",
            }
        normalized = gate["values"]
        if not normalized:
            return {"ok": False, "applied": False, "document_id": document_id, "revision": current,
                    "errors": [], "warnings": gate["warnings"], "hint": "NOTHING_TO_FILL: values was empty."}
        by_key = {f["key"]: f for f in schema["fields"]}
        blank_values = {k: v for k, v in normalized.items() if by_key.get(k, {}).get("kind") != "field"}
        native_values = {k: v for k, v in normalized.items() if by_key.get(k, {}).get("kind") == "field"}

        inline_ops: list[dict] = []
        table_ops: list[dict] = []
        if blank_values:
            blanks = find_blanks(maps["tables"].get("tables", []), maps["inline"].get("paragraphs", []))
            blank_key_map = {b["key"]: b for b in blanks}
            renamed = {k: v for k, v in blank_values.items() if k in blank_key_map}
            if renamed:
                inline_ops, table_ops = plan_fill(blanks, renamed)
        if not inline_ops and not table_ops and not native_values:
            return {
                "ok": False, "applied": False, "document_id": document_id, "revision": current,
                "errors": [], "warnings": gate["warnings"],
                "hint": "NOTHING_TO_FILL: 주어진 값이 모두 비었거나 이미 같은 상태(예: 모두 false 체크박스)입니다.",
            }

        validator = _validator_for(app, metadata)
        candidate = _candidate_path(path)
        try:
            if inline_ops or table_ops:
                if inline_ops:
                    apply_inline_edits_atomic(candidate, inline_ops, expected_revision=1, current_revision=1)
                if table_ops:
                    apply_table_edits_atomic(candidate, table_ops, expected_revision=1, current_revision=1)
            if native_values:
                from hwpx import HwpxDocument

                document = HwpxDocument.open(str(candidate))
                try:
                    for key, value in native_values.items():
                        field = by_key[key]
                        kwargs = {"field_id": field["field_id"]} if field.get("field_id") else {"name": field.get("native_name") or key}
                        document.fields.fill(str(value), **kwargs)
                    document.save_to_path(str(candidate))
                finally:
                    document.close()
            verification = _verify_filled(candidate, by_key, normalized)
            if verification["failed"]:
                raise ValueError(f"FILL_VERIFICATION_FAILED: {verification['failed']}")
            validation = validator(candidate)
            result = _commit_candidate(
                app,
                document_id,
                metadata,
                candidate,
                validation,
                "hwpx_fill_form",
                extra={
                    "filled_keys": sorted(normalized),
                    "verified_keys": verification["verified"],
                    "verified": not verification["failed"],
                },
            )
        except Exception:
            candidate.unlink(missing_ok=True)
            raise
        return _with_id(result)

    @tool
    def hwpx_patch(document_id: str, revision: int, edits: list[dict], dry_run: bool = True):
        """Apply several edits of different kinds (text, paragraph, table, memo) as
        one transaction.

        Same edit shapes as hwpx_edit: {"find","replace","all":false} (text),
        {"at","text"} | {"after","insert"} | {"delete"} (paragraph),
        {"table","row","col","text"|"shade"} | merge/split/add_row_after/delete_row/
        delete_column/add_column_after (table), {"at","memo"} (memo).
        dry_run=true (default) returns the paragraph/cell-level diff preview and
        changes nothing. dry_run=false commits once — if any edit fails, nothing
        is written (the whole patch rolls back).
        """
        metadata, path = app._owned_document(document_id)
        current = int(metadata["revision"])
        if int(revision) != current:
            raise ValueError(f"Stale revision: current is {current}")
        check_edits(edits)
        plan_sha = patch_plan_sha256(edits, current)
        validator = _validator_for(app, metadata)
        if dry_run:
            outcome = preview_patch(path, edits, validator=validator)
            return {
                "document_id": document_id,
                "revision": current,
                "dry_run": True,
                "applied": False,
                "plan_sha256": plan_sha,
                **outcome,
                "next": "If the diff matches the intent, call hwpx_patch(dry_run=false) with the same edits and revision.",
            }
        candidate = _candidate_path(path)
        try:
            outcome = apply_patch_to_candidate(candidate, edits, validator=validator)
            if outcome["verification"]["no_op"]:
                candidate.unlink(missing_ok=True)
                return {
                    "document_id": document_id,
                    "revision": current,
                    "dry_run": False,
                    "applied": False,
                    "no_op": True,
                    "plan_sha256": plan_sha,
                    **outcome,
                }
            validation = outcome["validation"]
            result = _commit_candidate(
                app,
                document_id,
                metadata,
                candidate,
                validation,
                "hwpx_patch",
                extra={
                    "plan_sha256": plan_sha,
                    "phases": outcome["phases"],
                    "edits_planned": outcome["edits_planned"],
                    "diff_counts": outcome["diff"]["counts"],
                    "verification": outcome["verification"],
                },
            )
        except Exception:
            candidate.unlink(missing_ok=True)
            raise
        return _with_id(result)

    @tool
    def hwpx_lint(document_id: str, checks: str = "", fix: bool = False):
        """Check a document for problems: broken package/XML, missing font or image
        references, unfilled {{placeholders}}/○○○/( )/___, numbering and 조문
        continuity, invalid or mixed date formats, spacing, common typos, empty
        table cells, repeated headings.

        checks is a comma list (package,fonts,media,placeholders,numbering,dates,
        whitespace,typos,tables,structure) or empty for all. fix=true applies only
        the safe whitespace/typo fixes atomically and returns the new download link.

        checks="pii" (on its own, never part of "all") finds resident, card,
        business, phone, email, passport, licence and account numbers and shows
        them masked; with fix=true it masks them in a new revision. Names,
        addresses and text inside pictures are not detected.
        """
        metadata, path = app._owned_document(document_id)
        current = int(metadata["revision"])
        selected = [c.strip() for c in str(checks or "").split(",") if c.strip()] or None
        if selected and "pii" in selected:
            if selected != ["pii"]:
                raise ValueError('PII_RUNS_ALONE: call hwpx_lint(checks="pii") separately')
            return _lint_pii(app, document_id, metadata, path, current, fix)
        maps = load_maps(path, formatting=True)
        report = lint_document(path, maps, selected)
        if not fix:
            if not selected or len(selected) > 1:
                report["findings"], omitted = sample_findings(report["findings"])
                if omitted:
                    report["findings_omitted"] = f"{omitted} repeats; run one check alone to list them"
            return {"document_id": document_id, "revision": current, "fixed": False, **report,
                    "next": "hwpx_lint(fix=true) applies safe whitespace/typo fixes; other findings need hwpx_edit or hwpx_patch."}
        plan = plan_autofix_operations(maps, selected or list(ALL_CHECKS))
        operations = plan["operations"]
        if not operations:
            return {"document_id": document_id, "revision": current, "fixed": False, **report,
                    "fix": {"applied": 0, "reason": "NO_SAFE_AUTOFIX: 자동 적용 가능한 공백·오타 항목이 없습니다"}}
        # All chunks go onto one candidate, so there is one new revision or none.
        # Back to front keeps the offsets of the chunks still to come valid.
        ordered = operations[::-1]
        candidate = _candidate_path(path)
        try:
            for start in range(0, len(ordered), INLINE_CHUNK):
                apply_inline_edits_atomic(candidate, ordered[start:start + INLINE_CHUNK],
                                          expected_revision=current, current_revision=current)
            validation = _validator_for(app, metadata)(candidate)
            after_report = lint_document(candidate, load_maps(candidate, formatting=True), selected)
            result = _commit_candidate(
                app, document_id, metadata, candidate, validation, "hwpx_lint",
                extra={"fixes_applied": len(operations), "findings_before": report["counts"],
                       "findings_after": after_report["counts"]},
            )
        except Exception:
            candidate.unlink(missing_ok=True)
            raise
        return _with_id(result)

    @tool
    def hwpx_compare(document_id: str, other_document_id: str) -> dict:
        """Compare two documents (e.g. a report v1 and v2): paragraph changes
        (changed/added/removed), table cell changes, table add/remove/resize and
        outline sections. Read-only.
        """
        if document_id == other_document_id:
            raise ValueError("SAME_DOCUMENT: compare two different document_ids")
        meta_a, path_a = app._owned_document(document_id)
        meta_b, path_b = app._owned_document(other_document_id)
        result = compare_documents(path_a, path_b)
        return {
            "before": {"document_id": document_id, "revision": int(meta_a["revision"]), "filename": meta_a.get("filename")},
            "after": {"document_id": other_document_id, "revision": int(meta_b["revision"]), "filename": meta_b.get("filename")},
            **result,
        }

    @tool
    def hwpx_table(
        document_id: str,
        table: str,
        action: str = "markdown",
        revision: int = 0,
        column: int = 0,
        descending: bool = False,
        header_rows: int = 1,
        markdown: str = "",
        start_row: int = 0,
    ):
        """Work with one table (locator from hwpx_read/hwpx_outline, or 0-based index).

        action:
        - "markdown": export the table grid as Markdown (read-only)
        - "totals": numeric column sum/avg/min/max and a check of 합계/총계 rows (read-only)
        - "fill": write a Markdown pipe table into this table's cells starting at
          start_row (needs revision; with revision=0 returns the planned operations)
        - "sort": reorder data rows by column, numeric if possible, keeping the
          first header_rows rows fixed (needs revision)
        Writes commit once and return the new download link.
        """
        metadata, path = app._owned_document(document_id)
        current = int(metadata["revision"])
        tables = build_table_map(path)["tables"]
        target = _resolve_table(tables, table)
        if action == "markdown":
            grid = table_grid(target)
            return {
                "document_id": document_id,
                "revision": current,
                "table": target["locator"],
                "rows": target["rows"],
                "cols": target["cols"],
                "caption": target.get("caption_text") or target.get("preceding_paragraph_text") or "",
                "markdown": to_markdown(grid),
                "grid": grid,
            }
        if action == "totals":
            return {"document_id": document_id, "revision": current, **analyse_totals(target, header_rows=header_rows)}
        if action == "fill":
            parsed = parse_markdown_table(markdown)
            planned = fill_from_markdown_operations(target, markdown, start_row=start_row)
            if not revision or int(revision) != current:
                return {"document_id": document_id, "revision": current, "dry_run": True, "applied": False,
                        "markdown_rows": parsed["row_count"], **planned,
                        "next": "Pass the current revision to write these operations."}
            if not planned["operations"]:
                return {"document_id": document_id, "revision": current, "applied": False, "no_op": True, **planned}
            outcome = app.apply_table_edits(document_id, int(revision), planned["operations"])
            return _with_id(app._delivery_after_commit(
                document_id, outcome["revision_after"], 900, "hwpx_table_fill",
                extra={"table": target["locator"], "writes": planned["write_count"]},
            ))
        if action == "sort":
            planned = sort_row_operations(target, column, descending=descending, header_rows=header_rows)
            if not revision or int(revision) != current:
                return {"document_id": document_id, "revision": current, "dry_run": True, "applied": False, **planned,
                        "next": "Pass the current revision to write these operations."}
            if not planned["operations"]:
                return {"document_id": document_id, "revision": current, "applied": False, "no_op": True, **planned}
            outcome = app.apply_table_edits(document_id, int(revision), planned["operations"])
            return _with_id(app._delivery_after_commit(
                document_id, outcome["revision_after"], 900, "hwpx_table_sort",
                extra={"table": target["locator"], "column": column, "writes": planned["write_count"]},
            ))
        raise ValueError('UNKNOWN_TABLE_ACTION: use "markdown", "totals", "fill" or "sort"')

    @tool
    def hwpx_extract(document_ids: list[str], include_tables: bool = False, format: str = "json") -> dict:
        """Batch-extract filled field values (label→value, checkboxes, native
        fields) from several documents at once; include_tables adds each table
        grid. format="csv" also returns a CSV string (one row per document).
        """
        if not isinstance(document_ids, list) or not document_ids:
            raise ValueError("DOCUMENT_IDS_REQUIRED")
        if len(document_ids) > MAX_BATCH_DOCUMENTS:
            raise ValueError(f"TOO_MANY_DOCUMENTS: at most {MAX_BATCH_DOCUMENTS} per call")
        documents = []
        revisions = {}
        for document_id in document_ids:
            metadata, owned = app._owned_document(str(document_id))
            revisions[str(document_id)] = int(metadata["revision"])
            documents.append({"document_id": str(document_id), "path": owned, "filename": metadata.get("filename")})
        result = extract_documents(documents, include_fields=True, include_tables=bool(include_tables))
        payload = {"revisions": revisions, **result}
        if str(format or "").lower() == "csv":
            payload["csv"] = records_to_csv(result)
        elif str(format or "").lower() not in {"", "json"}:
            raise ValueError('UNKNOWN_FORMAT: use "json" or "csv"')
        return payload


def _verify_filled(candidate: Path, by_key: dict, normalized: dict) -> dict:
    """Re-open the candidate and confirm each requested value actually landed."""
    maps = load_maps(candidate)
    inline = {p["locator"]: p for p in maps["inline"].get("paragraphs", [])}
    cells: dict[str, str] = {}
    for table in maps["tables"].get("tables", []):
        for cell in table.get("cells", []):
            cells[cell["locator"]] = str(cell.get("text", ""))
    native = {f["field_id"]: f for f in native_fields_from_path(candidate)}
    verified: list[str] = []
    failed: list[str] = []
    for key, value in normalized.items():
        field = by_key.get(key, {})
        kind = field.get("kind")
        if kind == "field":
            current = native.get(field.get("field_id"), {}).get("value", "")
            ok = str(current).strip() == str(value).strip()
        elif kind == "cell":
            ok = str(cells.get(field.get("target", ""), "")).strip() == str(value).strip()
        elif kind == "checkbox":
            text = inline.get(field.get("target", ""), {}).get("inline_text", "")
            ok = (str(value).strip().lower() in {"true", "1", "예", "네", "y", "yes", "■", "checked", "선택"}) == ("■" in text)
        elif kind == "line":
            text = inline.get(field.get("target", ""), {}).get("inline_text", "")
            ok = str(value).strip() in text
        else:  # placeholder
            text = inline.get(field.get("target", ""), {}).get("inline_text", "")
            ok = str(value).strip() in text
        (verified if ok else failed).append(key)
    return {"verified": verified, "failed": failed}


def register_agentic_prompts(mcp) -> None:
    from hwpx_mcp.agentic.prompts import register_prompts

    register_prompts(mcp)
