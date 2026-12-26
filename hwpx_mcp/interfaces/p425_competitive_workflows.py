"""P4.25 everyday HWPX editing tools: exposed from existing P3.37 engine.

Inspired by template filling and plan/preview/apply UX offered by MIT
HWPX MCP peers. No upstream source code is copied. Reuses existing native
inline editing and the P3.0 durable revision store, not a new XML engine.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
import tempfile
from mcp.types import CallToolResult

from hwpx_mcp.equations.latex_to_eqedit import latex_to_eqedit
from hwpx_mcp.orchestration.p337_product_workflow import (
    fill_template_atomic,
    plan_literal_placeholder_fill,
)


# Pandoc's rule: "$x$" is math, "$5 and $10" is not.
_INLINE_MATH = re.compile(r"(?<![\\$])\$(?![\s$])((?:\\.|[^$\\])+?)(?<![\s\\])\$(?![\d$])")


def _plain(text: str) -> str:
    """Drop Markdown markers that would otherwise appear literally in the document."""
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)


def _converts(latex: str) -> bool:
    try:
        latex_to_eqedit(latex)
    except ValueError:
        return False
    return True


def _paragraph_block(text: str) -> dict:
    """A paragraph, with any inline $math$ as native equation objects."""
    parts, last = [], 0
    for match in _INLINE_MATH.finditer(text):
        if not _converts(match.group(1)):
            continue  # keep unsupported LaTeX visible rather than losing it
        if match.start() > last:
            parts.append({"text": _plain(text[last:match.start()])})
        parts.append({"latex": match.group(1)})
        last = match.end()
    if not parts:
        return {"type": "paragraph", "text": _plain(text)}
    if last < len(text):
        parts.append({"text": _plain(text[last:])})
    if len(parts) > 64:
        return {"type": "paragraph", "text": _plain(text)}
    return {"type": "equation_line", "parts": parts}


def markdown_to_rich_plan(markdown: str) -> dict:
    """Compile Markdown headings, lists and simple pipe tables to P3.38.

    A leading "# " line is the document title. Bold, code and link markers
    are removed, $math$ and $$math$$ become native equations; other
    HTML/media stay literal text. This is a supported subset rather than a round-trip Markdown parser.
    """
    if not isinstance(markdown, str) or not markdown.strip():
        raise ValueError("MARKDOWN_TEXT_REQUIRED")
    if len(markdown) > 200000:
        raise ValueError("MARKDOWN_TOO_LONG")
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks = []
    i = 0

    def cells(value):
        return [part.replace(r"\|", "|").strip()
                for part in re.split(r"(?<!\\)\|", value.strip().strip("|"))]

    def separator(value):
        pieces = cells(value)
        return bool(pieces) and all(re.fullmatch(r":?-{3,}:?", p) for p in pieces)

    def special(value):
        return bool(re.match(r"^#{1,6}\s+", value)
                    or re.match(r"^\s{0,6}(?:[-*+]\s+|\d+[.)]\s+)", value)
                    or value.strip().startswith("|"))

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        display = re.match(r"^\s*\$\$(.*)$", line)
        if display:
            body, j = [display.group(1)], i
            while not body[-1].rstrip().endswith("$$") and j + 1 < len(lines):
                j += 1
                body.append(lines[j])
            latex = " ".join(part.strip() for part in body).strip()
            if latex.endswith("$$") and _converts(latex[:-2].strip()):
                blocks.append({"type": "equation", "latex": latex[:-2].strip()})
                i = j + 1
                continue
        heading = re.match(r"^(#{1,6})\s+(.+)$", line)
        if heading:
            level, text = len(heading.group(1)), _plain(heading.group(2).strip())
            if level == 1 and not blocks:
                blocks.append({"type": "title", "text": text})
            else:
                blocks.append({"type": "heading", "level": level, "text": text})
            i += 1
            continue
        entry = re.match(r"^(\s{0,6})([-*+]|\d+[.)])\s+(.+)$", line)
        if entry:
            indent, marker, value = entry.groups()
            blocks.append({"type": "list_item",
                           "kind": "number" if marker[0].isdigit() else "bullet",
                           "level": min(3, len(indent) // 2 + 1),
                           "text": _plain(value.strip())})
            i += 1
            continue
        if line.strip().startswith("|") and i + 1 < len(lines) and separator(lines[i + 1]):
            header = [_plain(cell) for cell in cells(line)]
            width = len(header)
            if not 1 <= width <= 100 or len(cells(lines[i + 1])) != width:
                raise ValueError("MARKDOWN_TABLE_WIDTH_INVALID")
            rows = [header]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                row = [_plain(cell) for cell in cells(lines[i])]
                if len(row) != width:
                    raise ValueError("MARKDOWN_TABLE_ROW_WIDTH_MISMATCH")
                rows.append(row)
                i += 1
            if len(rows) > 200:
                raise ValueError("MARKDOWN_TABLE_ROWS_INVALID")
            blocks.append({"type": "table", "rows": len(rows),
                           "cols": width, "cells": rows, "first_row_header": True})
            continue
        paragraph = [re.sub(r"^\s*>\s?", "", line).strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not special(lines[i]):
            paragraph.append(re.sub(r"^\s*>\s?", "", lines[i]).strip())
            i += 1
        blocks.append(_paragraph_block("\n".join(paragraph)))
    if not blocks:
        raise ValueError("MARKDOWN_NO_BLOCKS")
    return {"sections": [{"blocks": blocks}], "preset": "polished-report"}


def register_competitive_workflows(core):
    """Register practical tools on the same authenticated Streamable HTTP host."""

    def _owned(document_id: str):
        subject = core._caller_subject()
        metadata = core._load_metadata(document_id)
        if metadata["owner_subject"] != subject:
            raise PermissionError("DOCUMENT_NOT_OWNED")
        row = core.DOCUMENT_STORE.load_current(document_id)
        if row is None:
            raise FileNotFoundError("DOCUMENT_REVISION_NOT_AVAILABLE")
        if row["owner_subject"] != subject:
            raise PermissionError("DOCUMENT_NOT_OWNED")
        return metadata, row

    @core.mcp.tool()
    def discover_hwpx_workflows(
        task: str = "",
        limit: int = 5,
    ) -> dict:
        """Find the smallest useful user-facing HWPX MCP workflow.

        This is a lightweight gateway inspired by peer tool-search
        patterns. It describes real, registered actions, not imaginary
        capabilities and never executes document modifications.
        """
        core._caller_subject()
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("WORKFLOW_LIMIT_INVALID")
        if not isinstance(task, str) or len(task) > 500:
            raise ValueError("WORKFLOW_QUERY_INVALID")
        workflows = [
            ("create_and_deliver_document", "create",
             "Create a simple HWPX and return a file attachment in one call.",
             "plan or text; optional filename, request_id (title applies to text)"),
            ("create_rich_document_and_deliver", "create rich report",
             "Create a native multi-section HWPX with tables, equations and images.",
             "rich_plan; optional filename"),
            ("read_document_structure", "read inspect outline paragraphs",
             "Read structured sections and nested paragraph text.",
             "document_id; optional offset, limit, include_text, expected_revision"),
            ("find_document_text", "search find text",
             "Search normal and table-cell text with exact locators.",
             "document_id, query; optional max_matches, case_sensitive, inline_coordinates, expected_revision"),
            ("preview_template_fill", "preview template fill",
             "Preview placeholder replacements without modifying the document.",
             "document_id, values; optional require_each, require_unique"),
            ("fill_template_and_deliver", "fill template apply",
             "Fill HWPX placeholders and return the revised attachment.",
             "document_id, values, expected_revision; optional expected_plan_sha256"),
            ("replace_text_and_deliver", "replace batch find",
             "Replace multiple literal strings in one durable revision.",
             "document_id, replacements, expected_revision; optional expected_plan_sha256"),
            ("list_document_figures", "figure image graph chart list inspect",
             "Inspect native HWPX figure placement and object references.",
             "document_id; optional offset, limit"),
            ("inspect_document_table_layout", "table pagination pagebreak header repeat layout long",
             "Inspect saved native HWPX table page-break modes and repeated header rows.",
             "document_id; optional offset, limit"),
            ("list_document_tables", "table list inspect cells",
             "Inspect grids, merged cells and captions.",
             "document_id; optional offset, limit"),
            ("edit_preserved_table_and_deliver", "table cell phrase edit preserve formula deliver",
             "Edit one table field with preservation checks and deliver the exact committed revision.",
             "document_id, expected_revision, operation; optional lease_token, link_ttl_seconds"),
            ("preview_preserved_table_batch", "table cell phrase preserve batch multiple preview",
             "Check several table edits and show before/after values without saving.",
             "document_id, expected_revision, operations"),
            ("edit_preserved_table_batch_and_deliver", "table cell phrase edit preserve batch multiple deliver",
             "Apply several preserved table edits together and deliver their single committed revision.",
             "document_id, expected_revision, operations; optional lease_token, link_ttl_seconds, expected_plan_sha256"),
            ("edit_table_and_deliver", "table edit merge cell row column",
             "Edit HWPX table cells/structure and return revised attachment.",
             "document_id, expected_revision, operations"),
            ("inspect_document_formatting", "format style inspect font paragraph",
             "Inspect native paragraph and run formatting before editing.",
             "document_id; optional offset, limit, include_runs"),
            ("preview_document_formatting", "preview format style font paragraph",
             "Validate formatting changes without writing a new revision.",
             "document_id, operations"),
            ("format_document_and_deliver", "format edit font paragraph style",
             "Change native font and paragraph styles and deliver an updated HWPX.",
             "document_id, expected_revision, operations"),
            ("export_document_markdown", "markdown export text read convert",
             "Extract semantic HWPX text to Markdown, including nested paragraphs.",
             "document_id; optional include_table_cells, max_chars"),
            ("create_from_markdown_and_deliver", "markdown import create convert",
             "Compile Markdown headings, lists and simple tables into native HWPX.",
             "markdown; optional filename"),
            ("preview_native_equation_script", "equation eqedit latex compatibility portable math",
             "Preview editable native HWP EqEdit scripts and explicit LaTeX compatibility.",
             "latex; optional policy strict|portable"),
            ("inspect_document_equations", "equation math script inspect document",
             "Read real saved HWPX equation scripts, identity and geometry.",
             "document_id; optional offset, limit, include_script"),
            ("get_document_render_options", "render pdf svg preview capabilities",
             "Explain available native Hancom and optional SVG renderers.",
             "no required inputs"),
            ("preview_document_svg_pages", "preview svg page render diagram",
             "Render page images only when an external rhwp renderer is installed.",
             "document_id; optional start_page, max_pages, profile"),
            ("inspect_document_references", "reference bookmark crossref bibliography caption",
             "Inspect native saved bookmarks, page cross-reference fields and captions.",
             "document_id; optional limit"),
            ("list_report_presets", "report preset style science school institution",
             "List available report presets and example section layouts.",
             "no required inputs"),
            ("preview_report_plan", "preview report science sections toc layout caption",
             "Preview real native report block counts, setup and plan digest without writing.",
             "title, sections; optional preset, subtitle, author, page_numbers, table_of_contents, number_captions"),
            ("create_report_from_sections_and_deliver", "report science school experiment tables figure image graph footnote caption equation create",
             "Create a native report interleaving text, editable formulas, tables, images, footnotes and numbered captions.",
             "title, sections; optional preset, layout, number_captions, caption_clearance_pt, equation_caption_mode=native|visible-paragraph, fit_figures_to_page, segment_long_tables"),
        ]
        tokens = {word.casefold() for word in task.split() if word.strip()}
        synonyms = {
            "표": "table", "셀": "cell", "병합": "merge",
            "긴표": "table", "머리글": "header", "페이지나눔": "pagebreak", "읽기": "read",
            "검색": "search", "찾기": "find", "치환": "replace",
            "수정": "edit", "작성": "create", "생성": "create",
            "구절": "phrase", "보존": "preserve", "일괄": "batch", "여러": "multiple",
            "템플릿": "template",
            "수식": "equation", "보고서": "report",
            "글꼴": "font", "서식": "format", "스타일": "style",
            "문단": "paragraph", "마크다운": "markdown",
            "변환": "convert", "추출": "export",
            "탐구": "science", "실험": "experiment",
            "그림": "figure", "그래프": "graph", "사진": "image",
            "각주": "footnote", "출처": "footnote", "캡션": "caption", "프리셋": "preset",
            "양식": "preset", "학교": "school",
            "참조": "reference", "책갈피": "bookmark", "페이지": "page",
            "미리보기": "preview", "렌더링": "render", "다운로드": "deliver",
        }
        tokens |= {synonyms[word] for word in tokens if word in synonyms}
        ranked = []
        for index, (name, keywords, description, inputs) in enumerate(workflows):
            hay = (name + " " + keywords).casefold()
            score = sum(1 for token in tokens if token in hay)
            ranked.append((score, index, {
                "tool": name, "purpose": description, "inputs": inputs,
            }))
        if tokens:
            ranked = [row for row in ranked if row[0] > 0]
        ranked.sort(key=lambda row: (-row[0], row[1]))
        selected = [row[2] for row in ranked[:limit]]
        return {
            "ok": True, "phase": "P4.26",
            "matching_workflows": selected,
            "matching_count": len(ranked),
            "no_matches": not bool(selected),
            "executes_mutations": False,
            "next_step": "Call the suggested MCP tool with its required arguments.",
        }

    @core.mcp.tool()
    def create_and_deliver_document(
        text: str,
        title: str = "",
        filename: str = "document.hwpx",
        request_id: str = "",
        link_ttl_seconds: int = 900,
    ) -> CallToolResult:
        """Create a real HWPX and provide its download in one MCP call.

        Uses the existing replay-safe create_document and P3.33 file
        delivery. There is no second document format or extra database.
        If a previous creation succeeded but the response was lost,
        repeat the same request_id with identical content.
        """
        if not isinstance(text, str) or not text.strip():
            raise ValueError("DOCUMENT_TEXT_REQUIRED")
        created = core.create_document(
            text=text, title=title, filename=filename,
            request_id=request_id,
        )
        from hwpx_mcp.delivery.p333_file_delivery import export_revision, handoff
        delivered = export_revision(
            core, document_id=created["document_id"],
            link_ttl_seconds=link_ttl_seconds,
        )
        attachment = handoff({
            **delivered,
            "created": True,
            "idempotent_replay": created.get("idempotent_replay", False),
            "request_id": request_id or None,
            "native_pdf_created": False,
        })
        return attachment

    core._p425_create_text_and_deliver = create_and_deliver_document

    @core.mcp.tool()
    def create_rich_document_and_deliver(
        rich_plan: dict,
        filename: str = "report.hwpx",
    ):
        """Author a real multi-section HWPX with headings/tables/equations.

        Reuses the P3.38 rich-plan compiler and P3.21 native composer.
        A new owned revision is committed and returned as an MCP attachment.
        No Windows Hancom process, local validation folder or raw XML
        authorship is required.
        """
        from hwpx_mcp.orchestration.p338_rich_builder import compile_rich_document_plan
        from hwpx_mcp.document.p321_document_composer import compose_document_plan
        from hwpx_mcp.delivery.p333_file_delivery import export_revision, handoff

        owner = core._caller_subject()
        compiled = compile_rich_document_plan(rich_plan)
        with tempfile.TemporaryDirectory(prefix="p425-rich-") as tmp:
            destination = Path(tmp) / "report.hwpx"
            composition = compose_document_plan(
                destination, compiled["plan"],
                validator=lambda path: core.validate_hwpx_package(path, ingress=False),
            )
            data = destination.read_bytes()
        document_id = core._new_document_id()
        filename = core.sanitize_filename(filename)
        hwpx_path, _metadata_path = core._paths(document_id)
        hwpx_path.write_bytes(data)
        try:
            validated = core.validate_hwpx_package(hwpx_path, ingress=False)
            if validated.get("valid") is not True:
                raise ValueError("COMPOSED_HWPX_FAILED_VALIDATION")
            metadata = core._metadata(
                document_id, filename=filename, owner_subject=owner,
                validation=validated,
                title=str((rich_plan.get("document") or {}).get("title")
                          or rich_plan.get("title") or ""),
                source="p425-rich-composer",
            )
            committed = core._write_metadata(document_id, metadata)
        except Exception:
            # The canonical durable commit handles rollback/re-hydration.
            # Before a first successful commit, prevent orphaned local bytes.
            if core.DOCUMENT_STORE.load_current(document_id, allow_expired=True) is None:
                hwpx_path.unlink(missing_ok=True)
            raise
        delivered = export_revision(core, document_id, link_ttl_seconds=900)
        result = handoff({
            **delivered, "ok": True, "created": True,
            "rich_plan_sha256": compiled["plan_sha256"],
            "rich_block_count": compiled["block_count"],
            "rich_sections": compiled["section_count"],
            "composer_receipt": composition,
            "commit_receipt": committed,
            "native_pdf_created": False,
        })
        return result

    @core.mcp.tool()
    def list_document_figures(
        document_id: str, offset: int = 0, limit: int = 20,
    ) -> dict:
        """Inspect retained native HWPX images, position and media metadata.

        This reads existing P2.9 object topology, not image bytes or
        a renderer screenshot. Use returned locators for future edits.
        """
        if type(offset) is not int or offset < 0:
            raise ValueError("OFFSET_INVALID")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("LIMIT_INVALID")
        _metadata, row = _owned(document_id)
        from hwpx_mcp.document.p29_objects import build_object_map
        with tempfile.TemporaryDirectory(prefix="p425-figures-") as tmp:
            path = Path(tmp) / "owned.hwpx"
            path.write_bytes(row["bytes"])
            result = build_object_map(path)
        pictures = result["pictures"]
        return {
            "ok": True, "document_id": document_id,
            "revision": row["revision"],
            "figure_count": len(pictures),
            "figures": [
                {
                    "locator": item["locator"],
                    "paragraph_locator": item["paragraph_locator"],
                    "section_index": item["section_index"],
                    "picture_index": item["picture_index"],
                    "width": item["width"], "height": item["height"],
                    "placement": item["placement"],
                    "binary_item_id_ref": item["binary_item_id_ref"],
                }
                for item in pictures[offset:offset + limit]
            ],
            "next_offset": (
                offset + limit if offset + limit < len(pictures) else None
            ),
            "media_item_count": result["media_item_count"],
            "object_structure_sha256": result["object_structure_sha256"],
        }

    @core.mcp.tool()
    def list_document_tables(
        document_id: str, offset: int = 0, limit: int = 10,
        expected_revision: int | None = None,
    ) -> dict:
        """Read real HWPX table grids, merged-cell anchors and cell text."""
        if type(offset) is not int or offset < 0:
            raise ValueError("OFFSET_INVALID")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("LIMIT_INVALID")
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 1):
            raise ValueError("EXPECTED_REVISION_INVALID")
        _metadata, row = _owned(document_id)
        if expected_revision is not None and expected_revision != row["revision"]:
            raise ValueError("DOCUMENT_REVISION_CONFLICT: restart table listing at offset 0")
        from hwpx_mcp.document.p27_tables import build_table_map
        with tempfile.TemporaryDirectory(prefix="p425-tables-") as tmp:
            path = Path(tmp) / "owned.hwpx"
            path.write_bytes(row["bytes"])
            mapped = build_table_map(path)
        tables = mapped["tables"]
        return {
            "ok": True, "document_id": document_id,
            "revision": row["revision"], "source_sha256": row["sha256"],
            "table_count": len(tables),
            "tables": [{
                "locator": table["locator"],
                "table_index": table["table_index"],
                "rows": table["rows"], "cols": table["cols"],
                "caption_text": table["caption_text"],
                "cells": [{
                    "locator": cell["locator"],
                    "row": cell["row"], "col": cell["col"],
                    "row_span": cell["row_span"], "col_span": cell["col_span"],
                    "text": cell["text"],
                } for cell in table["cells"]],
            } for table in tables[offset:offset + limit]],
            "next_offset": offset + limit if offset + limit < len(tables) else None,
        }

    @core.mcp.tool()
    def edit_table_and_deliver(
        document_id: str,
        expected_revision: int,
        operations: list[dict],
    ):
        """Change table cells, merged cells, rows and columns in one call.

        Operations use the existing P2.7 table/cell locators returned by
        list_document_tables. Applies the established atomic HWPX table
        editor, commits one owned revision and returns an MCP ResourceLink.
        """
        _metadata, row = _owned(document_id)
        if type(expected_revision) is not int or row["revision"] != expected_revision:
            raise RuntimeError("REVISION_CONFLICT_REFRESH_AND_LIST_TABLES")
        from hwpx_mcp.document.p27_tables import apply_table_edits_atomic
        from hwpx_mcp.delivery.p333_file_delivery import export_revision, handoff
        with tempfile.TemporaryDirectory(prefix="p425-edit-table-") as tmp:
            path = Path(tmp) / "owned.hwpx"
            path.write_bytes(row["bytes"])
            receipt = apply_table_edits_atomic(
                path, operations, expected_revision=expected_revision,
                current_revision=expected_revision,
                validator=lambda item: core.validate_hwpx_package(item, ingress=False),
            )
            modified = path.read_bytes()
        digest = hashlib.sha256(modified).hexdigest()
        metadata = dict(_metadata)
        metadata["revision"] = expected_revision + 1
        metadata["sha256"] = digest
        metadata["bytes"] = len(modified)
        metadata["last_table_operation_count"] = receipt["operation_count"]
        commit = core.DOCUMENT_STORE.put_revision(
            document_id=document_id, owner_subject=row["owner_subject"],
            revision=expected_revision + 1, expected_revision=expected_revision,
            data=modified, metadata=metadata,
            expires_at_epoch=row["expires_at_epoch"],
        )
        core._load_metadata(document_id)
        delivered = export_revision(
            core, document_id, link_ttl_seconds=900, revision=expected_revision + 1,
            expected_sha256=digest,
        )
        result = handoff({
            **delivered, "ok": True,
            "operation_count": receipt["operation_count"],
            "table_structure_changed": receipt["table_structure_changed"],
            "table_format_changed": receipt["table_format_changed"],
            "commit_receipt": commit,
        })
        return result

    @core.mcp.tool()
    def create_from_markdown_and_deliver(
        markdown: str, filename: str = "document.hwpx",
    ):
        """Create native HWPX from Markdown headings, lists and tables."""
        return create_rich_document_and_deliver(
            markdown_to_rich_plan(markdown), filename=filename,
        )

    @core.mcp.tool()
    def read_document_structure(
        document_id: str,
        offset: int = 0,
        limit: int = 50,
        include_text: bool = True,
        expected_revision: int | None = None,
        include_section_locators: bool = True,
        text_char_limit: int | None = None,
        paragraph_locators: list[str] | None = None,
    ) -> dict:
        """Read ordered HWPX paragraphs, including text inside table cells.

        Returns section/paragraph coordinates for follow-up edits. Pages
        are not inferred from XML structure; a native renderer is required
        for actual page layout. Pass the first response's revision in
        subsequent reads to reject offsets from a superseded revision. For large
        files set include_section_locators=False to omit the full locator index.
        """
        if paragraph_locators is not None and (
            not isinstance(paragraph_locators, list) or not 1 <= len(paragraph_locators) <= 20
            or any(not isinstance(item, str) for item in paragraph_locators)
            or len(set(paragraph_locators)) != len(paragraph_locators)
        ):
            raise ValueError("PARAGRAPH_LOCATORS_INVALID")
        if text_char_limit is not None and (type(text_char_limit) is not int or not 1 <= text_char_limit <= 10000):
            raise ValueError("TEXT_CHAR_LIMIT_INVALID")
        if type(offset) is not int or offset < 0:
            raise ValueError("OFFSET_INVALID")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("LIMIT_INVALID")
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 1):
            raise ValueError("EXPECTED_REVISION_INVALID")
        _metadata, row = _owned(document_id)
        if expected_revision is not None and row["revision"] != expected_revision:
            raise ValueError("DOCUMENT_REVISION_CONFLICT: restart inspection at offset 0")
        from hwpx_mcp.document.p2_document import build_document_map
        with tempfile.TemporaryDirectory(prefix="p425-read-") as tmp:
            source = Path(tmp) / "owned.hwpx"
            source.write_bytes(row["bytes"])
            document = build_document_map(source)
        selected = document["paragraphs"]
        if paragraph_locators is not None:
            requested = set(paragraph_locators)
            selected = [item for item in selected if item["locator"] in requested]
            if len(selected) != len(requested):
                raise ValueError("PARAGRAPH_LOCATOR_NOT_FOUND_REFRESH_REVISION")
        page = selected[offset:offset + limit]
        return {
            "ok": True, "document_id": document_id,
            "revision": row["revision"],
            "source_sha256": row["sha256"],
            "section_count": len(document["sections"]),
            "sections": document["sections"] if include_section_locators else [
                {k: v for k, v in section.items() if k != "paragraph_locators"}
                for section in document["sections"]
            ],
            "paragraph_count": document["paragraph_count"],
            "selected_paragraph_count": len(selected),
            "offset": offset, "limit": limit,
            "next_offset": offset + limit if offset + limit < len(selected) else None,
            "paragraphs": [
                {key: item[key] for key in (
                    "locator", "section_index", "paragraph_index",
                    "container", "text_sha256"
                )} | {
                    "explicit_page_break": item.get("explicit_page_break", False),
                    "cached_line_count": item.get("cached_line_count", 0),
                } | ({
                    "text": item["text"][:text_char_limit],
                    "text_chars": len(item["text"]),
                    "text_truncated": text_char_limit is not None and len(item["text"]) > text_char_limit,
                } if include_text else {})
                for item in page
            ],
            "semantic_sha256": document["semantic_sha256"],
            "pagination": "PARAGRAPH_OFFSET_NOT_NATIVE_PAGE_NUMBER",
        }

    @core.mcp.tool()
    def preview_template_fill(
        document_id: str,
        values: dict[str, str],
        require_each: bool = True,
        require_unique: bool = False,
    ) -> dict:
        """Preview {{placeholder}}/literal replacements before modifying an HWPX.

        Supports text in the existing inline editor's coordinate map,
        including any table-cell text represented there. Returns an edit
        count and match counts, not the entire original document.
        """
        metadata, row = _owned(document_id)
        with tempfile.TemporaryDirectory(prefix="p425-preview-") as tmp:
            template = Path(tmp) / "source.hwpx"
            template.write_bytes(row["bytes"])
            plan = plan_literal_placeholder_fill(
                template, values, require_each=require_each,
                require_unique=require_unique,
            )
        return {
            "ok": True, "document_id": document_id,
            "revision": row["revision"],
            "source_sha256": row["sha256"],
            "operation_count": plan["operation_count"],
            "matches": plan["matches"],
            "plan_sha256": plan["plan_sha256"],
            "committed": False,
        }

    @core.mcp.tool()
    def find_document_text(
        document_id: str, query: str,
        max_matches: int = 50,
        case_sensitive: bool = True,
        inline_coordinates: bool = False,
        expected_revision: int | None = None,
        match_offset: int = 0,
    ) -> dict:
        """Search body and table-cell paragraphs in document order.

        Offsets are zero-based Python character indexes in the original
        paragraph text by default. Set inline_coordinates to search the
        text indexed by apply_inline_edits, including its control markers.
        Use the returned revision and matched_text as expected_text when
        editing. Inline results report whether each range passes structural
        replacement checks. Pass expected_revision to keep multiple searches
        on the same document revision. Pass next_match_offset to fetch later hits. The edit call validates the replacement.
        """
        if not isinstance(query, str) or not query or len(query) > 256:
            raise ValueError("QUERY_MUST_BE_1_TO_256_CHARS")
        if type(max_matches) is not int or not 1 <= max_matches <= 100:
            raise ValueError("MATCH_LIMIT_INVALID")
        if type(match_offset) is not int or match_offset < 0:
            raise ValueError("MATCH_OFFSET_INVALID")
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 1):
            raise ValueError("EXPECTED_REVISION_INVALID")
        _metadata, row = _owned(document_id)
        if expected_revision is not None and row["revision"] != expected_revision:
            raise ValueError("DOCUMENT_REVISION_CONFLICT: re-read the document before searching")
        from hwpx_mcp.document.p2_document import build_document_map
        from hwpx_mcp.document.p24_inline import build_inline_map, inline_range_rejection

        map_document = build_inline_map if inline_coordinates else build_document_map
        text_key = "inline_text" if inline_coordinates else "text"
        with tempfile.TemporaryDirectory(prefix="p425-search-") as tmp:
            source = Path(tmp) / "owned.hwpx"
            source.write_bytes(row["bytes"])
            paragraphs = map_document(source)["paragraphs"]
        matches = []
        found = 0
        target = query if case_sensitive else query.casefold()
        for para in paragraphs:
            raw_text = para[text_key]
            haystack = raw_text if case_sensitive else raw_text.casefold()
            boundaries = None
            if not case_sensitive and len(haystack) != len(raw_text):
                boundaries = {0: 0}
                folded_end = 0
                for original_end, char in enumerate(raw_text, start=1):
                    folded_end += len(char.casefold())
                    boundaries[folded_end] = original_end
            start = 0
            while True:
                at = haystack.find(target, start)
                if at < 0:
                    break
                end = at + len(target)
                if boundaries is not None and (at not in boundaries or end not in boundaries):
                    start = at + 1
                    continue
                start = end
                if boundaries is not None:
                    at, end = boundaries[at], boundaries[end]
                found += 1
                if found > match_offset and len(matches) < max_matches:
                    match = {
                        "locator": para["locator"],
                        "section_index": para["section_index"],
                        "paragraph_index": para["paragraph_index"],
                        "container": para["container"],
                        "offset": at,
                        "end_offset": end,
                        "matched_text": raw_text[at:end],
                        "text_sha256": para[f"{text_key}_sha256"],
                        "context": raw_text[max(0, at - 60):end + 60],
                    }
                    if inline_coordinates:
                        rejection = inline_range_rejection(para, at, end)
                        match["inline_range_editable"] = rejection is None
                        if rejection is not None:
                            match["inline_range_rejection"] = rejection
                    matches.append(match)
        return {
            "ok": True, "document_id": document_id,
            "revision": row["revision"], "source_sha256": row["sha256"], "query": query,
            "total_matches": found, "matches": matches,
            "truncated": found > match_offset + len(matches),
            "next_match_offset": match_offset + max_matches if found > match_offset + max_matches else None,
            "includes_nested_paragraphs": True,
            "coordinate_space": "inline_text" if inline_coordinates else "paragraph_text",
        }

    @core.mcp.tool()
    def fill_template_and_deliver(
        document_id: str,
        values: dict[str, str],
        expected_revision: int,
        require_each: bool = True,
        require_unique: bool = False,
        expected_plan_sha256: str | None = None,
    ) -> dict:
        """Fill placeholders, save one durable HWPX revision, return its download.

        Pass the preview plan_sha256 as expected_plan_sha256 to bind the edit. The prior revision is retained.
        If another editor commits first, P3.0 revision CAS rejects this edit.
        An unchanged existing HWPX can be exported again without repeating
        a mutation.
        """
        metadata, row = _owned(document_id)
        if type(expected_revision) is not int or row["revision"] != expected_revision:
            raise RuntimeError("REVISION_CONFLICT_REFRESH_AND_PREVIEW")
        with tempfile.TemporaryDirectory(prefix="p425-fill-") as tmp:
            source = Path(tmp) / "template.hwpx"
            output = Path(tmp) / "filled.hwpx"
            source.write_bytes(row["bytes"])
            receipt = fill_template_atomic(
                source, output, values,
                require_each=require_each, require_unique=require_unique,
                expected_plan_sha256=expected_plan_sha256,
                validator=lambda path: core.validate_hwpx_package(path, ingress=False),
            )
            changed = output.read_bytes()
        digest = hashlib.sha256(changed).hexdigest()
        # Commit into the existing owner-specific durable document, never
        # produce a second anonymous file or write a user-supplied path.
        new_metadata = dict(metadata)
        new_metadata["revision"] = expected_revision + 1
        new_metadata["sha256"] = digest
        new_metadata["bytes"] = len(changed)
        new_metadata["last_template_fill_sha256"] = receipt["fill_sha256"]
        commit = core.DOCUMENT_STORE.put_revision(
            document_id=document_id,
            owner_subject=row["owner_subject"],
            revision=expected_revision + 1,
            expected_revision=expected_revision,
            data=changed,
            metadata=new_metadata,
            expires_at_epoch=row["expires_at_epoch"],
        )
        # Hydrate via the canonical document cache read path; a future
        # operation never sees stale cached bytes after an edit.
        core._load_metadata(document_id)
        from hwpx_mcp.delivery.p333_file_delivery import export_revision
        export = export_revision(
            core, document_id, link_ttl_seconds=900,
            revision=expected_revision + 1, expected_sha256=digest,
        )
        from hwpx_mcp.delivery.p333_file_delivery import handoff
        attachment = handoff({
            **export,
            "ok": True, "document_id": document_id,
            "revision": expected_revision + 1,
            "sha256": digest, "bytes": len(changed),
            "matches": receipt["matches"],
            "operation_count": receipt["operation_count"],
            "fill_receipt_sha256": receipt["fill_sha256"],
            "commit_receipt": commit,
            "source_template_mutated": False,
        })
        return attachment

    # Share the same rich-authoring closure with the preset frontend.
    # FastMCP registers this as a tool but does not automatically attach
    # the Python function as an attribute of its hosting server module.
    core._p425_create_rich_document_and_deliver = create_rich_document_and_deliver

    @core.mcp.tool()
    def replace_text_and_deliver(
        document_id: str,
        replacements: dict[str, str],
        expected_revision: int,
        require_each: bool = True,
        expected_plan_sha256: str | None = None,
    ) -> dict:
        """Batch search/replace in HWPX, commit one revision and deliver.

        Exact literal matching preserves the source inline run structure.
        This is the same verified engine as template filling; placeholders
        need not use any special braces.
        """
        return fill_template_and_deliver(
            document_id=document_id, values=replacements,
            expected_revision=expected_revision,
            require_each=require_each, require_unique=False,
            expected_plan_sha256=expected_plan_sha256,
        )
