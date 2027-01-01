"""Shape check for hwpx_edit / hwpx_patch edits, run before any file is touched."""
from __future__ import annotations

import re

_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_COUNTED = ("add_row_after", "delete_row", "delete_column", "add_column_after")


def _is_index(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_cell(value) -> bool:
    return isinstance(value, (list, tuple)) and len(value) == 2 and all(map(_is_index, value))


def _problem(edit: dict) -> str:
    def texts(*names):
        missing = [n for n in names if not isinstance(edit.get(n), str)]
        return f"{', '.join(missing)} must be text" if missing else ""

    if "find" in edit:
        return texts("find", "replace")
    if "table" in edit:
        for name in _COUNTED:
            if name in edit:
                return "" if _is_index(edit[name]) else f"{name} must be a whole number from 0"
        if "merge" in edit:
            pair = edit["merge"]
            ok = isinstance(pair, (list, tuple)) and len(pair) == 2 and all(map(_is_cell, pair))
            return "" if ok else "merge must be [[row, col], [row, col]]"
        if "split" in edit:
            return "" if _is_cell(edit["split"]) else "split must be [row, col]"
        if not (_is_index(edit.get("row")) and _is_index(edit.get("col"))):
            return "row and col must be whole numbers from 0"
        return texts("table", "shade" if "shade" in edit else "text")
    for keys in (("memo", "at"), ("delete",), ("after", "insert"), ("at", "text")):
        if keys[0] in edit:
            return texts(*keys)
    return "unknown shape; use find/replace, at/text, after/insert, delete, memo or table"


def check_text(value: str, where: str) -> None:
    if _NOT_XML.search(value):
        raise ValueError(f"INVALID_TEXT: {where} holds a control or unpaired character")


def check_edits(edits: list) -> None:
    for number, edit in enumerate(edits):
        problem = _problem(edit) if isinstance(edit, dict) else "must be an object"
        if problem:
            raise ValueError(f"INVALID_EDIT: edit {number}: {problem}")
        for value in edit.values():
            if isinstance(value, str):
                check_text(value, f"edit {number}")
