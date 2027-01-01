"""Change the words of a table cell that also holds a table, leaving that table alone."""
from __future__ import annotations

from hwpx_mcp.document.p2_document import _inline_text, _set_inline_text

HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"


def _texts(paragraph) -> list:
    """The paragraph's own hp:t nodes; anything inside an inner table is not a direct child."""
    return [node for run in paragraph.findall(HP + "run") for node in run.findall(HP + "t")]


def _new_text_node(paragraph):
    """Add an empty hp:t in a new run ahead of the inner table."""
    first = paragraph.find(HP + "run")
    style = "0" if first is None else first.get("charPrIDRef", "0")
    run = paragraph.makeelement(HP + "run", {"charPrIDRef": style})
    paragraph.insert(0, run)
    node = run.makeelement(HP + "t", {})
    run.append(node)
    return node


def set_host_cell_text(cell_element, text: str) -> None:
    """One line per paragraph that already has words (or one line for an empty cell)."""
    paragraphs = cell_element.findall(f"{HP}subList/{HP}p")
    written = [p for p in paragraphs if any(_inline_text(node) for node in _texts(p))]
    targets = written or paragraphs[:1]
    lines = [line for line in text.split("\n") if line] or [""] * len(targets)
    if len(lines) != len(targets):
        raise ValueError(
            "NESTED_TABLE_HOST_CELL_LINE_COUNT: this cell also holds a table; "
            f"give exactly {len(targets)} line(s) of text, or edit the inner table by its own address")
    for paragraph, line in zip(targets, lines):
        nodes = _texts(paragraph) or [_new_text_node(paragraph)]
        for node, value in zip(nodes, [line] + [""] * (len(nodes) - 1)):
            _set_inline_text(node, value)
        for cached in paragraph.findall(HP + "linesegarray"):
            paragraph.remove(cached)
