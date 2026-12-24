"""Batch extraction of form fields and tables from one or more HWPX documents."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from hwpx_mcp.agentic.maps import inline_by_locator, load_maps, table_grid
from hwpx_mcp.forms.blanks import find_blanks

_LABEL_VALUE = re.compile(r"^\s*(?:[-·○□◦]\s*)?([^:：]{1,24}?)\s*[:：]\s*(.+?)\s*$")
_CHECKED = re.compile(r"[■☑✅✓]\s*([^■☑✅✓□☐,/|\[\]()]{1,30})")
_GENERIC_HEADER_LABELS = {"항목", "구분", "번호", "연번", "명칭", "단위", "제목", "값"}


def _value_after_label(text: str) -> str:
    match = _LABEL_VALUE.match(text)
    return match.group(2).strip() if match else ""


del _value_after_label  # kept for callers that imported it before filled values became first-class


def extract_field_values(maps: dict, native_fields: list[dict] | None = None) -> dict:
    """Read current field values (label→value) from a filled form.

    Label lines (``소속: 한국고등학교``), two-cell label/value table rows
    (``성명 | 홍길동``), empty blanks, checked boxes and native click-here fields
    are all reported, so a filled form and an empty one extract the same keys.
    """
    inline_paragraphs = maps["inline"].get("paragraphs", [])
    inline = inline_by_locator(maps["inline"])
    tables = maps["tables"].get("tables", [])
    cell_text: dict[str, str] = {}
    for table in tables:
        for cell in table.get("cells", []):
            cell_text[cell["locator"]] = str(cell.get("text", ""))

    values: dict[str, str] = {}
    entries: list[dict] = []
    seen: dict[str, int] = {}

    def add(key: str, value: str, kind: str, **extra) -> None:
        base = str(key).strip()
        if not base:
            return
        seen[base] = seen.get(base, 0) + 1
        unique = base if seen[base] == 1 else f"{base}#{seen[base]}"
        values[unique] = value
        entries.append({"key": unique, "kind": kind, "value": value, "filled": bool(str(value).strip()), **extra})

    # 1) Empty blanks (label lines with no value, {{placeholders}}, unchecked □).
    for blank in find_blanks(tables, inline_paragraphs):
        paragraph = inline.get(blank["target"], {})
        if blank["kind"] in {"placeholder", "checkbox"}:
            add(blank["key"], "", blank["kind"], at=blank["target"])
            continue
        if blank["kind"] == "line":
            norm_key = "".join(str(blank["key"]).split())
            if any(
                (f.get("name") or "") and "".join(str(f.get("name")).split()) == norm_key
                for f in (paragraph.get("fields") or [])
            ):
                continue
            add(blank["key"], "", "line", at=blank["target"])

    # 2) Filled `label: value` paragraph lines.
    for paragraph in inline_paragraphs:
        if paragraph.get("container") != "section-body":
            continue
        text = paragraph.get("inline_text", "")
        match = _LABEL_VALUE.match(text)
        if match:
            label, value = match.group(1).strip(), match.group(2).strip()
            if label and value:
                add(label, value, "line", at=paragraph["locator"])

    # 3) Two-cell label/value rows in tables (skipping generic header rows).
    for table in tables:
        rows: dict[int, list[dict]] = {}
        for cell in table.get("cells", []):
            rows.setdefault(int(cell["row"]), []).append(cell)
        for row_index in sorted(rows):
            cells = sorted(rows[row_index], key=lambda c: int(c["col"]))
            if len(cells) != 2 or any(int(c.get("col_span", 1)) != 1 for c in cells):
                continue
            label = str(cells[0].get("text", "")).strip()
            value = str(cells[1].get("text", "")).strip()
            if not label or label in _GENERIC_HEADER_LABELS:
                continue
            if label in values and not value:
                continue
            add(label, value, "cell", table=table["locator"], at=cells[1]["locator"], row=row_index)

    # 4) Checked boxes.
    for paragraph in inline_paragraphs:
        text = paragraph.get("inline_text", "")
        for match in _CHECKED.finditer(text):
            option = match.group(1).strip()
            if option:
                add(option, "checked", "checkbox", at=paragraph["locator"])

    # 5) Native click-here fields.
    for field in native_fields or []:
        name = field.get("name") or ""
        if not name:
            continue
        value = "" if field.get("placeholder") else str(field.get("value") or "")
        add(name, value, "field", field_id=field.get("field_id"), prompt=field.get("prompt") or "")

    return {"values": values, "entries": entries, "field_count": len(entries)}


def extract_documents(
    documents: list[dict],
    *,
    include_fields: bool = True,
    include_tables: bool = False,
    include_outline: bool = False,
    native_fields_reader=None,
) -> dict:
    """Extract records from several documents.

    ``documents`` is a list of ``{"document_id": str, "path": Path, ...}``.
    ``native_fields_reader`` defaults to :func:`native_fields_from_path`.
    """
    from hwpx_mcp.agentic.form_schema import native_fields_from_path
    from hwpx_mcp.agentic.outline import build_outline

    reader = native_fields_reader or native_fields_from_path
    records: list[dict] = []
    for item in documents:
        document_id = str(item["document_id"])
        path = Path(item["path"])
        maps = load_maps(path, formatting=include_outline)
        record: dict = {"document_id": document_id}
        if item.get("filename"):
            record["filename"] = item["filename"]
        if include_fields:
            native = reader(path) if reader else []
            fields = extract_field_values(maps, native)
            record["fields"] = fields["values"]
            record["field_entries"] = fields["entries"]
        if include_tables:
            tables = []
            for table in maps["tables"].get("tables", []):
                tables.append(
                    {
                        "table": table["locator"],
                        "rows": table["rows"],
                        "cols": table["cols"],
                        "caption": table.get("caption_text") or table.get("preceding_paragraph_text") or "",
                        "grid": table_grid(table),
                    }
                )
            record["tables"] = tables
        if include_outline:
            outline = build_outline(maps)
            record["outline"] = outline["outline"]
            record["title"] = outline["title"]
        records.append(record)

    columns: list[str] = []
    for record in records:
        for key in (record.get("fields") or {}).keys():
            if key not in columns:
                columns.append(key)
    return {"record_count": len(records), "columns": columns, "records": records}


def records_to_csv(result: dict) -> str:
    """Serialize extract_documents() fields to CSV text (document_id + field columns)."""
    columns = ["document_id", "filename", *result.get("columns", [])]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for record in result.get("records", []):
        row = {"document_id": record.get("document_id"), "filename": record.get("filename", "")}
        row.update(record.get("fields") or {})
        writer.writerow({key: row.get(key, "") for key in columns})
    return buffer.getvalue()
