"""Semantic outline, section reading and located search for large HWPX documents.

A long official document should not be flushed into the model's context whole.
This module turns the existing document/table/formatting maps into a small table
of contents (numbered section ids, heading text, paragraph range, tables) so a
caller can read only the section it needs and still edit with real locators.
"""
from __future__ import annotations

import re

from hwpx_mcp.agentic.maps import (
    body_paragraphs,
    excerpt,
    inline_by_locator,
    table_anchor_body_index,
    table_grid,
)

MAX_HEADING_CHARS = 70
MAX_SECTIONS = 400

_STYLE_LEVEL = re.compile(r"(?:개요|outline|heading|제목)\s*(\d+)", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?:다|요|니다|습니다|이다|함|음|됨)\.?\s*$")
_TRAILING_PUNCT = re.compile(r"[,;:]\s*$")

_LEVEL_PATTERNS: list[tuple[int, str, re.Pattern[str]]] = [
    (1, "제N편", re.compile(r"^제\s*\d+\s*편(?:\s|$)")),
    (1, "제N장", re.compile(r"^제\s*\d+\s*장(?:\s|$)")),
    (2, "제N절", re.compile(r"^제\s*\d+\s*절(?:\s|$)")),
    (3, "제N조", re.compile(r"^제\s*\d+\s*조(?:\s|[(（])")),
    (1, "로마숫자", re.compile(r"^(?:[IVX]+|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ])\.\s+\S")),
    (4, "N.N.N", re.compile(r"^\d+\.\d+\.\d+(?![\d.])\s*\S?")),
    (3, "N.N", re.compile(r"^\d+\.\d+(?![\d.])\s+\S")),
    (2, "N.", re.compile(r"^\d+\.\s+\S")),
    (4, "가.", re.compile(r"^[가-힣]\.\s+\S")),
    (5, "(N)", re.compile(r"^\(\d+\)\s*\S")),
    (5, "N)", re.compile(r"^\d+\)\s*\S")),
    (6, "원문자", re.compile(r"^[①-⑳]\s*\S")),
    (1, "붙임", re.compile(r"^(?:붙임|첨부)\s*\d*\.?\s*$")),
]


def style_heading_level(style_property: dict | None) -> tuple[int, str]:
    """Heading level declared by the paragraph style name (개요 1 / Heading 1)."""
    if not isinstance(style_property, dict) or not style_property.get("resolved"):
        return 0, ""
    for key in ("name", "eng_name"):
        match = _STYLE_LEVEL.search(str(style_property.get(key) or ""))
        if match:
            return max(1, min(int(match.group(1)), 6)), f"style:{style_property.get(key)}"
    return 0, ""


def text_heading_level(text: str) -> tuple[int, str]:
    """Heading level suggested by Korean official/outline numbering in the text."""
    stripped = str(text or "").strip()
    if not stripped or len(stripped) > MAX_HEADING_CHARS:
        return 0, ""
    if _SENTENCE_END.search(stripped) or _TRAILING_PUNCT.search(stripped):
        return 0, ""
    for level, signal, pattern in _LEVEL_PATTERNS:
        if pattern.search(stripped):
            return level, f"text:{signal}"
    return 0, ""


def detect_heading(text: str, style_property: dict | None = None) -> dict | None:
    """Return ``{"level", "signal"}`` when a paragraph reads as a heading."""
    style_level, style_signal = style_heading_level(style_property)
    if style_level:
        return {"level": style_level, "signal": style_signal}
    level, signal = text_heading_level(text)
    if level:
        return {"level": level, "signal": signal}
    return None


def build_outline(maps: dict, *, max_sections: int = MAX_SECTIONS) -> dict:
    """Create a numbered outline over section-body paragraphs.

    ``maps`` is the result of :func:`hwpx_mcp.agentic.maps.load_maps` with
    formatting enabled when available (style headings are detected from it).
    """
    document_map = maps["document"]
    table_map = maps["tables"]
    formatting = {p["locator"]: p for p in (maps.get("formatting") or {}).get("paragraphs", [])}

    body = body_paragraphs(document_map)
    tables_by_anchor: dict[int, list[dict]] = {}
    for table in table_map.get("tables", []):
        anchor = table_anchor_body_index(document_map, table)
        if anchor is not None:
            tables_by_anchor.setdefault(anchor, []).append(table)

    entries: list[dict] = []
    title = None
    for index, paragraph in enumerate(body):
        text = str(paragraph.get("text", ""))
        if not text.strip():
            continue
        style_property = (formatting.get(paragraph["locator"]) or {}).get("style_property")
        heading = detect_heading(text, style_property)
        if title is None and heading is None and not entries:
            title = {"text": " ".join(text.split()), "locator": paragraph["locator"]}
        if heading is None:
            continue
        entries.append(
            {
                "index": index,
                "level": heading["level"],
                "heading": " ".join(text.split()),
                "locator": paragraph["locator"],
                "signal": heading["signal"],
            }
        )

    truncated = len(entries) > max_sections
    entries = entries[:max_sections]

    outline: list[dict] = []
    for position, entry in enumerate(entries):
        level = entry["level"]
        end = len(body) - 1
        for later in entries[position + 1 :]:
            if later["level"] <= level:
                end = later["index"] - 1
                break
        span = body[entry["index"] : end + 1]
        table_locators = [
            {"table": table["locator"], "rows": table["rows"], "cols": table["cols"],
             "caption": table.get("caption_text") or ""}
            for anchor in range(entry["index"], end + 1)
            for table in tables_by_anchor.get(anchor, [])
        ]
        preview = ""
        for paragraph in body[entry["index"] + 1 : end + 1]:
            text = str(paragraph.get("text", "")).strip()
            if text:
                preview = text[:120]
                break
        outline.append(
            {
                "id": f"s{position + 1}",
                "level": level,
                "heading": entry["heading"],
                "locator": entry["locator"],
                "signal": entry["signal"],
                "start_paragraph": entry["index"],
                "end_paragraph": end,
                "paragraph_count": end - entry["index"] + 1,
                "char_count": sum(len(str(p.get("text", ""))) for p in span),
                "tables": table_locators,
                "preview": preview,
            }
        )

    return {
        "title": title,
        "outline": outline,
        "outline_count": len(outline),
        "truncated": truncated,
        "paragraph_count": len(body),
        "table_count": len(table_map.get("tables", [])),
        "text_chars": len(document_map.get("text", "")),
    }


def _section_for_index(outline: list[dict], index: int) -> dict | None:
    """Innermost outline entry whose range contains a body paragraph index."""
    owner = None
    for entry in outline:
        if entry["start_paragraph"] <= index <= entry["end_paragraph"]:
            if owner is None or entry["level"] >= owner["level"]:
                owner = entry
    return owner


def resolve_section(maps: dict, section_id: str) -> tuple[dict, dict]:
    """Return (outline data, outline entry) for ``section_id`` ("s3")."""
    outline_data = build_outline(maps)
    wanted = str(section_id or "").strip().lower()
    entry = next((item for item in outline_data["outline"] if item["id"] == wanted), None)
    if entry is None:
        available = [item["id"] for item in outline_data["outline"][:40]]
        raise ValueError(f"UNKNOWN_SECTION: {section_id!r}; call hwpx_outline for ids (e.g. {available[:10]})")
    return outline_data, entry


def read_section(
    maps: dict,
    section_id: str,
    *,
    offset: int = 0,
    limit: int = 120,
    include_tables: bool = True,
    query: str = "",
) -> dict:
    """Read one outline section: its paragraphs (with locators) and tables."""
    outline_data, entry = resolve_section(maps, section_id)
    document_map = maps["document"]
    body = body_paragraphs(document_map)
    inline = inline_by_locator(maps["inline"])
    body_index = {p["locator"]: i for i, p in enumerate(body)}
    start, end = entry["start_paragraph"], entry["end_paragraph"]
    span = body[start : end + 1]

    paragraphs = []
    for paragraph in span:
        locator = paragraph["locator"]
        inline_text = inline.get(locator, {}).get("inline_text", paragraph.get("text", ""))
        if query and query not in inline_text:
            continue
        paragraphs.append(
            {
                "at": locator,
                "index": body_index[locator],
                "text": inline_text,
                "heading": next(
                    (o["id"] for o in outline_data["outline"] if o["locator"] == locator), None
                ),
            }
        )
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), 200))
    window = paragraphs[offset : offset + limit]

    tables = []
    if include_tables:
        for table in maps["tables"].get("tables", []):
            anchor = table_anchor_body_index(document_map, table)
            if anchor is not None and start <= anchor <= end:
                tables.append(
                    {
                        "table": table["locator"],
                        "rows": table["rows"],
                        "cols": table["cols"],
                        "caption": table.get("caption_text") or "",
                        "grid": table_grid(table),
                    }
                )

    return {
        "section": {
            "id": entry["id"],
            "level": entry["level"],
            "heading": entry["heading"],
            "locator": entry["locator"],
            "start_paragraph": start,
            "end_paragraph": end,
            "paragraph_count": len(paragraphs),
        },
        "paragraphs": window,
        "paragraph_total": len(paragraphs),
        "has_more": offset + len(window) < len(paragraphs),
        "next_offset": offset + len(window) if offset + len(window) < len(paragraphs) else None,
        "tables": tables,
    }


def locate_matches(
    maps: dict,
    query: str,
    *,
    use_regex: bool = False,
    case_sensitive: bool = False,
    max_results: int = 30,
    context_chars: int = 40,
    include_tables: bool = True,
    match_offset: int = 0,
) -> dict:
    """Find text in body paragraphs and table cells with their section id."""
    needle = str(query or "")
    if not needle:
        raise ValueError("QUERY_REQUIRED")
    flags = 0 if case_sensitive else re.IGNORECASE
    if use_regex:
        try:
            pattern = re.compile(needle, flags)
        except re.error as exc:
            raise ValueError(f"INVALID_REGEX: {exc}") from exc
    else:
        pattern = re.compile(re.escape(needle), flags)

    outline_data = build_outline(maps)
    outline = outline_data["outline"]
    document_map = maps["document"]
    body = body_paragraphs(document_map)
    inline = inline_by_locator(maps["inline"])
    limit = max(1, min(int(max_results), 100))
    context = max(0, min(int(context_chars), 200))

    if type(match_offset) is not int or match_offset < 0:
        raise ValueError("MATCH_OFFSET_INVALID")

    def iter_hits():
        for index, paragraph in enumerate(body):
            text = str(inline.get(paragraph["locator"], {}).get("inline_text", paragraph.get("text", "")))
            for match in pattern.finditer(text):
                if match.end() == match.start():
                    continue
                owner = _section_for_index(outline, index)
                yield {
                    "kind": "paragraph",
                    "at": paragraph["locator"],
                    "section": None if owner is None else owner["id"],
                    "section_heading": None if owner is None else owner["heading"],
                    "start": match.start(),
                    "length": match.end() - match.start(),
                    "excerpt": excerpt(text, match.start(), match.end() - match.start(), context),
                }

        if include_tables:
            for table in maps["tables"].get("tables", []):
                anchor = table_anchor_body_index(document_map, table)
                owner = None if anchor is None else _section_for_index(outline, anchor)
                for cell in table.get("cells", []):
                    text = str(cell.get("text", ""))
                    for match in pattern.finditer(text):
                        if match.end() == match.start():
                            continue
                        yield {
                            "kind": "cell",
                            "table": table["locator"],
                            "cell": cell["locator"],
                            "row": cell["row"],
                            "col": cell["col"],
                            "section": None if owner is None else owner["id"],
                            "section_heading": None if owner is None else owner["heading"],
                            "start": match.start(),
                            "length": match.end() - match.start(),
                            "excerpt": excerpt(text, match.start(), match.end() - match.start(), context),
                        }

    hits = []
    for index, hit in enumerate(iter_hits()):
        if index < match_offset:
            continue
        hits.append(hit)
        if len(hits) > limit:
            break
    truncated = len(hits) > limit
    hits = hits[:limit]
    return {
        "query": needle,
        "use_regex": bool(use_regex),
        "match_count": len(hits),
        "truncated": truncated,
        "next_match_offset": match_offset + len(hits) if truncated else None,
        "sections_hit": sorted({h["section"] for h in hits if h.get("section")}),
        "hits": hits,
    }
