"""Shared helpers over the existing document, inline, table and formatting maps."""
from __future__ import annotations

import re
from pathlib import Path

from hwpx_mcp.document.p2_document import build_document_map
from hwpx_mcp.document.p22_formatting import build_formatting_map
from hwpx_mcp.document.p24_inline import build_inline_map
from hwpx_mcp.document.p28_tables import build_table_map


def load_maps(path: Path, *, formatting: bool = False) -> dict:
    """Build the maps the agentic tools read, once per call."""
    document = build_document_map(path)
    inline = build_inline_map(path)
    tables = build_table_map(path)
    result = {
        "document": document,
        "inline": inline,
        "tables": tables,
    }
    if formatting:
        result["formatting"] = build_formatting_map(path)
    return result


def body_paragraphs(document_map: dict) -> list[dict]:
    """Section-body paragraphs in reading order (cell/note paragraphs excluded)."""
    return [p for p in document_map["paragraphs"] if p.get("container") == "section-body"]


def inline_by_locator(inline_map: dict) -> dict:
    return {p["locator"]: p for p in inline_map.get("paragraphs", [])}


def formatting_by_locator(formatting_map: dict | None) -> dict:
    if not formatting_map:
        return {}
    return {p["locator"]: p for p in formatting_map.get("paragraphs", [])}


def table_grid(table: dict, *, filler: str = "") -> list[list[str]]:
    """Return a rows x cols text grid.

    A merged cell's text sits at its anchor position; covered positions carry
    ``filler`` (the default empty string) so the grid stays rectangular.
    """
    rows, cols = int(table["rows"]), int(table["cols"])
    grid = [[filler] * cols for _ in range(rows)]
    for cell in table.get("cells", []):
        row, col = int(cell["row"]), int(cell["col"])
        if 0 <= row < rows and 0 <= col < cols:
            grid[row][col] = cell.get("text", "")
    return grid


def table_cell_lookup(table: dict) -> dict[tuple[int, int], dict]:
    return {(int(c["row"]), int(c["col"])): c for c in table.get("cells", [])}


def paragraph_body_index(document_map: dict) -> dict[str, int]:
    """locator -> body_global_index for section-body paragraphs."""
    return {
        p["locator"]: int(p["body_global_index"])
        for p in body_paragraphs(document_map)
        if p.get("body_global_index") is not None
    }


def table_anchor_body_index(document_map: dict, table: dict) -> int | None:
    """Body paragraph index that contains the table, when it can be resolved.

    ``table_map`` numbers the paragraph holding a table among the section's
    direct body paragraphs (body_paragraph_index), not among all hp:p nodes.
    """
    target = table.get("paragraph_index")
    if target is None:
        return None
    for paragraph in document_map["paragraphs"]:
        if paragraph.get("container") != "section-body":
            continue
        if paragraph.get("section") != table.get("section_path"):
            continue
        if int(paragraph.get("body_paragraph_index", -1)) == int(target):
            value = paragraph.get("body_global_index")
            return None if value is None else int(value)
    return None


_WORD = re.compile(r"[0-9A-Za-z가-힣]+")


def compact_ws(text: str) -> str:
    return " ".join(str(text).split())


def excerpt(text: str, start: int, length: int, context: int = 30) -> str:
    left = max(0, start - context)
    right = min(len(text), start + length + context)
    prefix = "…" if left > 0 else ""
    suffix = "…" if right < len(text) else ""
    return f"{prefix}{text[left:right]}{suffix}"
