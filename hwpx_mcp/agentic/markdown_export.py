"""Whole-document (or one-section) Markdown view of an HWPX in reading order.

The JSON view of hwpx_read lists paragraphs and tables separately, which costs
the model tokens and loses where each table sits. This view interleaves them
the way the page reads: headings as ``#`` lines, tables as pipe tables right
after the paragraph that holds them, equations as ``[수식: …]`` with their
Hancom EqEdit script. It is a reading view; edits still use the locators of the
JSON view, so every heading and table line carries its locator in a comment.
"""
from __future__ import annotations

from hwpx_mcp.agentic.maps import body_paragraphs, inline_by_locator, table_anchor_body_index, table_grid
from hwpx_mcp.agentic.outline import build_outline, detect_heading, resolve_section
from hwpx_mcp.agentic.tables import to_markdown


def _equations_by_locator(equation_map: dict | None) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for equation in (equation_map or {}).get("equations", []):
        locator = equation.get("paragraph_locator")
        script = " ".join(str(equation.get("script") or "").split())
        if locator and script:
            found.setdefault(locator, []).append(script)
    return found


def _splice_equations(inline: dict | None, scripts: list[str]) -> tuple[str, list[str]] | None:
    """Put each equation at its own place in the paragraph text.

    Returns the spliced text and the scripts that had no position; ``None`` when
    the inline map does not describe the paragraph.
    """
    if not inline:
        return None
    text = str(inline.get("inline_text", ""))
    offsets = [int(b.get("offset", 0)) for b in inline.get("boundaries", []) if b.get("name") == "equation"]
    placed = list(zip(offsets, scripts))
    rest = scripts[len(placed):]
    for offset, script in sorted(placed, key=lambda item: item[0], reverse=True):
        offset = max(0, min(offset, len(text)))
        text = f"{text[:offset]} [수식: {script}] {text[offset:]}"
    return text, rest


def document_markdown(
    maps: dict,
    *,
    equation_map: dict | None = None,
    start: int = 0,
    end: int | None = None,
    with_locators: bool = True,
    query: str = "",
    include_tables: bool = True,
) -> dict:
    """Markdown for body paragraphs ``start..end`` (inclusive), tables in place."""
    document_map = maps["document"]
    formatting = {p["locator"]: p for p in (maps.get("formatting") or {}).get("paragraphs", [])}
    body = body_paragraphs(document_map)
    end = len(body) - 1 if end is None else min(end, len(body) - 1)
    math = _equations_by_locator(equation_map)
    inline = inline_by_locator(maps.get("inline") or {})

    anchored: dict[int, list[dict]] = {}
    floating: list[dict] = []
    for table in maps["tables"].get("tables", []) if include_tables else []:
        anchor = table_anchor_body_index(document_map, table)
        if anchor is None:
            floating.append(table)
        else:
            anchored.setdefault(anchor, []).append(table)

    title_index = next((i for i, p in enumerate(body) if str(p.get("text", "")).strip()), -1)
    lines: list[str] = []
    tables_written = 0
    for index in range(max(0, start), end + 1):
        paragraph = body[index]
        text = " ".join(str(paragraph.get("text", "")).split())
        locator = paragraph["locator"]
        equations = math.get(locator, [])
        if (text or equations) and (not query or query in str(paragraph.get("text", ""))):
            style = (formatting.get(locator) or {}).get("style_property")
            heading = detect_heading(text, style) if text else None
            unplaced = equations
            if equations:
                spliced = _splice_equations(inline.get(locator), equations)
                if spliced is not None:
                    text = " ".join(spliced[0].split())
                    unplaced = spliced[1]
            suffix = "".join(f" [수식: {script}]" for script in unplaced)
            tag = f" <!-- {locator} -->" if with_locators else ""
            if heading is not None:
                level = min(6, int(heading["level"]) + 1)
                lines.append(f"{'#' * level} {text}{suffix}{tag}")
            elif index == title_index and start == 0 and text:
                lines.append(f"# {text}{suffix}{tag}")
            else:
                lines.append(f"{text}{suffix}")
            lines.append("")
        global_index = paragraph.get("body_global_index")
        for table in anchored.get(int(global_index) if global_index is not None else -1, []):
            if with_locators:
                lines.append(f"<!-- table {table['locator']} {table['rows']}x{table['cols']} -->")
            lines.append(to_markdown(table_grid(table)))
            lines.append("")
            tables_written += 1
    if start == 0 and (end >= len(body) - 1):
        for table in floating:
            if with_locators:
                lines.append(f"<!-- table {table['locator']} {table['rows']}x{table['cols']} (position unknown) -->")
            lines.append(to_markdown(table_grid(table)))
            lines.append("")
            tables_written += 1
    markdown = "\n".join(lines).strip() + "\n"
    return {
        "markdown": markdown,
        "paragraph_range": [max(0, start), end],
        "paragraph_total": len(body),
        "tables_included": tables_written,
        "chars": len(markdown),
    }


def read_markdown(maps: dict, *, equation_map: dict | None, section: str = "", offset: int = 0,
                  limit: int = 80, query: str = "", include_tables: bool = True) -> dict:
    """Paging rules match the JSON view: ``offset``/``limit`` count body paragraphs."""
    limit = max(1, min(int(limit), 400))
    offset = max(0, int(offset))
    if section:
        _outline, entry = resolve_section(maps, section)
        start = int(entry["start_paragraph"]) + offset
        stop = int(entry["end_paragraph"])
    else:
        start = offset
        stop = len(body_paragraphs(maps["document"])) - 1
    end = min(stop, start + limit - 1)
    result = document_markdown(maps, equation_map=equation_map, start=start, end=end, query=query, include_tables=include_tables)
    result["more"] = end < stop
    if result["more"]:
        result["next_offset"] = (end + 1) - (int(entry["start_paragraph"]) if section else 0)
    return result


__all__ = ["document_markdown", "read_markdown", "build_outline"]
