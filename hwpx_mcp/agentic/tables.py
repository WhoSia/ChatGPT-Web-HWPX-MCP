"""Table analysis and bulk table helpers: Markdown export/import, totals, sort.

All writes are returned as ordinary ``hwpx_edit``-compatible table operations
(``set_cell_text``) so the caller commits through the same revision-guarded
engine; this module never writes a file itself.
"""
from __future__ import annotations

import re

from hwpx_mcp.agentic.maps import table_cell_lookup, table_grid

_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")
_TOTAL_LABEL = re.compile(r"합\s*계|총\s*계|소\s*계|계$")
_NUMBER = re.compile(r"^\(?\s*[-+]?[\d,]+(?:\.\d+)?\s*\)?\s*(?:원|만원|천원|억원|%|명|개|건|회|일|점)?$")


def parse_markdown_table(markdown: str) -> dict:
    """Parse a pipe table into a header flag plus rows (separator rows dropped)."""
    lines = [line.strip() for line in str(markdown or "").replace("\r\n", "\n").split("\n")]
    table_lines = [line for line in lines if line.startswith("|")]
    if not table_lines:
        raise ValueError("MARKDOWN_TABLE_REQUIRED: pipe table lines starting with '|'")

    def split_row(line: str) -> list[str]:
        body = line.strip()
        if body.startswith("|"):
            body = body[1:]
        if body.endswith("|"):
            body = body[:-1]
        cells = re.split(r"(?<!\\)\|", body)
        cleaned = []
        for cell in cells:
            value = cell.replace(r"\|", "|").strip()
            value = re.sub(r"^\*\*(.+)\*\*$", r"\1", value)
            value = re.sub(r"^`(.+)`$", r"\1", value)
            cleaned.append(value)
        return cleaned

    rows: list[list[str]] = []
    separator_seen = False
    for index, line in enumerate(table_lines):
        cells = split_row(line)
        if cells and all(_SEPARATOR_CELL.match(cell) for cell in cells):
            separator_seen = index == 1
            continue
        rows.append(cells)
    if not rows:
        raise ValueError("MARKDOWN_TABLE_EMPTY")
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    return {"rows": rows, "cols": width, "has_header": separator_seen or len(rows) > 1, "row_count": len(rows)}


def to_markdown(grid: list[list[str]]) -> str:
    if not grid:
        return ""
    width = max(len(row) for row in grid)
    padded = [[str(cell).replace("|", r"\|").replace("\n", " ") for cell in row] + [""] * (width - len(row)) for row in grid]

    def render(row: list[str]) -> str:
        return "| " + " | ".join(row) + " |"

    lines = [render(padded[0]), "| " + " | ".join(["---"] * width) + " |"]
    lines += [render(row) for row in padded[1:]]
    return "\n".join(lines)


def parse_number(text: str) -> float | None:
    """Parse a table number: commas, 원, %, parentheses-negative, 만/천/억 multipliers."""
    raw = str(text or "").strip()
    if not raw or not _NUMBER.match(raw):
        return None
    negative = raw.startswith("(") and raw.rstrip().endswith(")")
    body = raw.replace("(", "").replace(")", "").strip()
    multiplier = 1.0
    for unit, factor in (("억원", 100_000_000), ("만원", 10_000), ("천원", 1_000), ("원", 1), ("%", 1), ("명", 1),
                         ("개", 1), ("건", 1), ("회", 1), ("일", 1), ("점", 1)):
        if body.endswith(unit):
            body = body[: -len(unit)].strip()
            multiplier = float(factor)
            break
    body = body.replace(",", "").replace(" ", "")
    try:
        value = float(body) * multiplier
    except ValueError:
        return None
    return -value if negative else value


def format_number(value: float) -> str:
    rounded = round(value, 6)
    if abs(rounded - round(rounded)) < 1e-9:
        return f"{int(round(rounded)):,}"
    return f"{rounded:,.2f}".rstrip("0").rstrip(".")


def analyse_totals(table: dict, *, header_rows: int = 1) -> dict:
    """Column statistics and a check of declared 합계/총계 rows against data rows."""
    grid = table_grid(table)
    rows, cols = int(table["rows"]), int(table["cols"])
    if not 0 <= header_rows <= rows:
        raise ValueError("HEADER_ROWS_OUT_OF_RANGE")
    total_rows = {r for r in range(rows) if r >= header_rows and any(_TOTAL_LABEL.search(str(c)) for c in grid[r])}
    data_rows = [r for r in range(header_rows, rows) if r not in total_rows]

    column_stats = []
    numeric_cols = []
    for col in range(cols):
        values = []
        for row in data_rows:
            parsed = parse_number(grid[row][col])
            if parsed is not None:
                values.append((row, parsed))
        if values:
            numeric_cols.append(col)
            numbers = [v for _, v in values]
            column_stats.append(
                {
                    "col": col,
                    "header": grid[header_rows - 1][col] if header_rows and header_rows <= rows else "",
                    "count": len(numbers),
                    "sum": format_number(sum(numbers)),
                    "avg": format_number(sum(numbers) / len(numbers)),
                    "min": format_number(min(numbers)),
                    "max": format_number(max(numbers)),
                    "sum_raw": sum(numbers),
                }
            )

    totals_check = []
    for row in sorted(total_rows):
        label_col = next((c for c in range(cols) if _TOTAL_LABEL.search(str(grid[row][c]))), None)
        for stat in column_stats:
            col = stat["col"]
            if col == label_col:
                continue
            stated = parse_number(grid[row][col])
            if stated is None:
                continue
            # A total row in a column applies when the column holds numbers above it.
            column_values = [parse_number(grid[r][col]) for r in data_rows]
            if not any(v is not None for v in column_values):
                continue
            expected = sum(v for v in column_values if v is not None)
            totals_check.append(
                {
                    "row": row,
                    "col": col,
                    "label": str(grid[row][label_col]) if label_col is not None else "",
                    "stated": format_number(stated),
                    "computed": format_number(expected),
                    "match": abs(stated - expected) < 1e-6,
                }
            )

    for stat in column_stats:
        stat.pop("sum_raw", None)
    return {
        "table": table["locator"],
        "rows": rows,
        "cols": cols,
        "header_rows": header_rows,
        "data_row_count": len(data_rows),
        "total_rows": sorted(total_rows),
        "numeric_columns": numeric_cols,
        "column_stats": column_stats,
        "totals_check": totals_check,
        "all_totals_match": all(item["match"] for item in totals_check) if totals_check else None,
    }


def _simple_cells(table: dict) -> dict[tuple[int, int], dict]:
    return table_cell_lookup(table)


def _write_operations(table: dict, writes: list[tuple[int, int, str]]) -> list[dict]:
    lookup = _simple_cells(table)
    operations = []
    for row, col, text in writes:
        cell = lookup.get((row, col))
        if cell is None:
            raise ValueError(f"NO_CELL at row {row} col {col} (merged or out of range)")
        operations.append(
            {"op": "set_cell_text", "table": table["locator"], "cell": cell["locator"], "text": text}
        )
    return operations


def sort_row_operations(
    table: dict, column: int, *, descending: bool = False, header_rows: int = 1
) -> dict:
    """Build set_cell_text operations that reorder data rows by one column."""
    rows, cols = int(table["rows"]), int(table["cols"])
    column = int(column)
    if not 0 <= column < cols:
        raise ValueError(f"COLUMN_OUT_OF_RANGE: 0..{cols - 1}")
    if header_rows < 0 or header_rows >= rows:
        raise ValueError("HEADER_ROWS_OUT_OF_RANGE")
    lookup = _simple_cells(table)
    for row in range(header_rows, rows):
        for col in range(cols):
            cell = lookup.get((row, col))
            if cell is None or int(cell.get("row_span", 1)) != 1 or int(cell.get("col_span", 1)) != 1:
                raise ValueError("MERGED_CELLS_UNSUPPORTED_FOR_SORT: 데이터 행에 병합된 셀이 있음")
    grid = table_grid(table)
    total_rows = {r for r in range(rows) if any(_TOTAL_LABEL.search(str(c)) for c in grid[r])}
    data_rows = [r for r in range(header_rows, rows) if r not in total_rows]

    def sort_key(row: int):
        value = grid[row][column]
        number = parse_number(value)
        if number is not None:
            return (0, number, "")
        return (1, 0.0, str(value).strip())

    ordered = sorted(data_rows, key=sort_key, reverse=descending)
    writes: list[tuple[int, int, str]] = []
    for position, source_row in enumerate(ordered):
        target_row = data_rows[position]
        for col in range(cols):
            if grid[target_row][col] != grid[source_row][col]:
                writes.append((target_row, col, grid[source_row][col]))
    return {
        "table": table["locator"],
        "column": column,
        "descending": bool(descending),
        "order": ordered,
        "total_rows_kept": sorted(total_rows),
        "operations": _write_operations(table, writes),
        "write_count": len(writes),
    }


def fill_from_markdown_operations(
    table: dict, markdown: str, *, start_row: int = 0, include_header_row: bool = True
) -> dict:
    """Map a Markdown pipe table onto an existing table's cells (set_cell_text)."""
    parsed = parse_markdown_table(markdown)
    rows, cols = parsed["rows"], parsed["cols"]
    target_rows, target_cols = int(table["rows"]), int(table["cols"])
    offset = int(start_row)
    if offset < 0:
        raise ValueError("START_ROW_OUT_OF_RANGE: start_row counts from 0")
    if offset + len(rows) > target_rows:
        raise ValueError(
            f"TABLE_TOO_SMALL: Markdown {len(rows)}행 × {cols}열이 대상 표의 남은 {target_rows - offset}행 × {target_cols}열을 넘음"
        )
    if cols > target_cols:
        raise ValueError(f"TABLE_TOO_NARROW: Markdown {cols}열 > 표 {target_cols}열")
    lookup = _simple_cells(table)
    writes: list[tuple[int, int, str]] = []
    skipped = 0
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            if r == 0 and not include_header_row and offset + r == 0:
                continue
            cell = lookup.get((offset + r, c))
            if cell is None or int(cell.get("row_span", 1)) != 1 or int(cell.get("col_span", 1)) != 1:
                skipped += 1
                continue
            if str(cell.get("text", "")) != value:
                writes.append((offset + r, c, value))
    return {
        "table": table["locator"],
        "markdown_rows": len(rows),
        "markdown_cols": cols,
        "operations": _write_operations(table, writes),
        "write_count": len(writes),
        "skipped_merged_cells": skipped,
    }
