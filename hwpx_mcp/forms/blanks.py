"""Find the places a Korean form expects someone to write in.

Pure functions over the document, table and inline maps, so detection is
testable without a server. Four kinds: ``{{name}}`` placeholders, empty table
cells next to a label, ``label:`` lines with nothing after the colon, and
unchecked boxes.
"""
from __future__ import annotations

import re

from hwpx_mcp.interfaces.edit_contract import check_text

_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]{1,40}?)\s*\}\}")
_LABEL_LINE = re.compile(r"^\s*(?:[-·○□◦]\s*)?([^:：{}□☐■☑]{1,20}?)\s*([:：])\s*$")
_CHECKBOX = re.compile(r"[□☐]\s*([^□☐■☑,/|\[\]()]{1,30})")
_MAX_LABEL = 20


def _label(text: str) -> str:
    """'성 명 :' and '성명' name the same blank."""
    text = text.strip().rstrip(":：").strip()
    if not text or len(text) > _MAX_LABEL or "{{" in text:
        return ""
    # Letter-spaced Korean labels such as "성 명" collapse; real phrases keep spaces.
    if all(len(word) == 1 for word in text.split()):
        return "".join(text.split())
    return " ".join(text.split())


def find_blanks(tables: list[dict], inline_paragraphs: list[dict]) -> list[dict]:
    """Return blanks in reading order, each with a unique ``key``."""
    blanks: list[dict] = []

    for paragraph in inline_paragraphs:
        text, target = paragraph["inline_text"], paragraph["locator"]
        for match in _PLACEHOLDER.finditer(text):
            blanks.append({"name": match.group(1), "kind": "placeholder", "target": target,
                           "start": match.start(), "end": match.end(), "old": match.group(0)})
        line = _LABEL_LINE.match(text)
        if line and _label(line.group(1)):
            blanks.append({"name": _label(line.group(1)), "kind": "line", "target": target,
                           "start": line.start(2), "end": line.end(2), "old": line.group(2)})
        for match in _CHECKBOX.finditer(text):
            option = match.group(1).strip()
            if option:
                blanks.append({"name": option, "kind": "checkbox", "target": target,
                               "start": match.start(), "end": match.start() + 1,
                               "old": text[match.start()]})

    for table in tables:
        cells = {(c["row"], c["col"]): c for c in table["cells"]}
        for (row, col), cell in sorted(cells.items()):
            if cell["text"].strip():
                continue
            left = next((cells[row, c] for c in range(col - 1, -1, -1) if (row, c) in cells), None)
            name = _label(left["text"]) if left else ""
            if not name:  # data-entry grid: the column header names the blank
                head = cells.get((0, col))
                name = _label(head["text"]) if row and head else ""
            if name:
                # The longest text in the row tells "확인#5" apart from "확인#6".
                near = max((c["text"].strip() for (r, _), c in cells.items() if r == row),
                           key=len, default="")
                blanks.append({"name": name, "kind": "cell", "target": cell["locator"],
                               "table": table["locator"], "near": " ".join(near.split())[:60]})

    seen: dict[str, int] = {}
    for blank in blanks:
        name = blank.pop("name")
        seen[name] = seen.get(name, 0) + 1
        blank["key"] = name if seen[name] == 1 else f"{name}#{seen[name]}"
    return blanks


def _fill_value(key: str, kind: str, value):
    """Refuse values that would be written as junk; booleans only tick boxes."""
    if kind == "checkbox":
        from hwpx_mcp.agentic.form_schema import _normalize_choice  # imports this module

        choice = _normalize_choice(value)
        if choice is not None:
            return choice
    elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
        check_text(str(value), repr(key))
        return value
    raise ValueError(f"INVALID_VALUE: {key!r} needs "
                     + ("true or false" if kind == "checkbox" else "text or a number"))


def plan_fill(blanks: list[dict], values: dict) -> tuple[list[dict], list[dict]]:
    """Turn ``{key: value}`` into (inline operations, table operations)."""
    by_key = {blank["key"]: blank for blank in blanks}
    unknown = [key for key in values if key not in by_key]
    if unknown:
        raise ValueError(f"UNKNOWN_BLANK: {unknown}; available keys: {list(by_key)[:80]}")
    inline, table = [], []
    for key, value in values.items():
        blank = by_key[key]
        if value is None:  # the same as not sending the key
            continue
        value = _fill_value(key, blank["kind"], value)
        if blank["kind"] == "cell":
            table.append({"op": "set_cell_text", "table": blank["table"],
                          "cell": blank["target"], "text": str(value)})
            continue
        if blank["kind"] == "checkbox":
            if not value:
                continue
            text = "■"
        elif blank["kind"] == "line":
            text = f"{blank['old']} {value}"
        else:
            text = str(value)
        inline.append({"op": "replace_inline_text", "target": blank["target"],
                       "start": blank["start"], "end": blank["end"], "text": text,
                       "expected_text": blank["old"]})
    return inline, table
