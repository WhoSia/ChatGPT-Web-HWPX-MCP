"""Smaller answers for the model: drop defaults, sample repeats, map a document once."""
from __future__ import annotations

_FIELD_DEFAULTS = {"required": False, "current_value": "", "format": "일반 텍스트", "max_length": 200}
_ADDRESSES = {"target", "start", "end", "table"}  # hwpx_fill_form takes keys, not addresses
PER_CODE = 5


def compact_fields(fields: list[dict]) -> list[dict]:
    return [{k: v for k, v in field.items()
             if k not in _ADDRESSES and v is not None and not (k in _FIELD_DEFAULTS and v == _FIELD_DEFAULTS[k])}
            for field in fields]


def sample_findings(findings: list[dict]) -> tuple[list[dict], int]:
    """Keep every error and the first few of each other code; say how many were left out."""
    seen: dict[str, int] = {}
    kept = []
    for finding in findings:
        code = finding.get("code", "")
        seen[code] = seen.get(code, 0) + 1
        if finding.get("severity") == "error" or seen[code] <= PER_CODE:
            kept.append(finding)
    return kept, len(findings) - len(kept)


def form_map(outline: dict, tables: list[dict], blanks: list[dict]) -> dict:
    """Title, headings, data tables and fill-in keys in one small answer."""
    owner = {cell["locator"]: table["locator"] for table in tables for cell in table["cells"]}
    keys: dict[str, list[str]] = {}
    for blank in blanks:
        keys.setdefault(owner.get(blank.get("target"), ""), []).append(blank["key"])
    listed = []
    for table in tables:
        locator = table["locator"]
        if table["rows"] * table["cols"] == 1 and locator not in keys:
            continue  # a one-cell box is page layout, not a table to edit
        head = " | ".join(c["text"].strip().replace("\n", " ") for c in table["cells"] if c["row"] == 0)
        listed.append({"table": locator, "size": f'{table["rows"]}x{table["cols"]}', "first_row": head[:80],
                       **({"blanks": keys[locator]} if locator in keys else {})})
    return {
        "title": outline.get("title"),
        "headings": [f'{entry["id"]} {entry["heading"]}' for entry in outline["outline"][:80]],
        "tables": listed[:80], "layout_boxes_omitted": len(tables) - len(listed),
        **({"other_blanks": keys[""]} if "" in keys else {}),
        "next": "hwpx_fill(values={key: text}) for blanks; hwpx_read(section='s2') or hwpx_find for other text.",
    }
