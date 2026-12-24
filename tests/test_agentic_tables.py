from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from agentic_support import FakeApp, build_budget_document, build_messy_document, call_tool, payload
from hwpx_mcp.agentic.maps import load_maps, table_grid
from hwpx_mcp.agentic.tables import (
    analyse_totals,
    fill_from_markdown_operations,
    format_number,
    parse_markdown_table,
    parse_number,
    sort_row_operations,
    to_markdown,
)


def test_parse_and_render_markdown_tables_roundtrip():
    markdown = "| 구분 | 1분기 | 2분기 |\n| --- | ---: | ---: |\n| 매출 | 100 | 200 |\n| 비용 | 50 | 60 |"
    parsed = parse_markdown_table(markdown)
    assert parsed["rows"] == [["구분", "1분기", "2분기"], ["매출", "100", "200"], ["비용", "50", "60"]]
    assert parsed["has_header"] is True
    assert to_markdown(parsed["rows"]).splitlines()[0] == "| 구분 | 1분기 | 2분기 |"
    with pytest.raises(ValueError, match="MARKDOWN_TABLE_REQUIRED"):
        parse_markdown_table("no table here")


def test_parse_number_handles_korean_units_and_parentheses():
    assert parse_number("1,200") == 1200
    assert parse_number("3,200원") == 3200
    assert parse_number("1.5만원") == 15000
    assert parse_number("(500)") == -500
    assert parse_number("30%") == 30
    assert parse_number("") is None
    assert parse_number("해당 없음") is None
    assert format_number(1200) == "1,200"
    assert format_number(1.5) == "1.5"


def test_totals_check_matches_and_mismatch():
    with tempfile.TemporaryDirectory() as tmp:
        budget = build_budget_document(Path(tmp) / "budget.hwpx")
        table = load_maps(budget)["tables"]["tables"][0]
        ok = analyse_totals(table)
        assert ok["all_totals_match"] is True
        assert ok["totals_check"][0]["computed"] == "600"
        assert ok["totals_check"][0]["stated"] == "600"
        assert ok["column_stats"][0]["avg"] == "200"

        messy = build_messy_document(Path(tmp) / "messy.hwpx")
        messy_table = load_maps(messy)["tables"]["tables"][0]
        mismatch = analyse_totals(messy_table)
        assert mismatch["all_totals_match"] is False
        assert mismatch["totals_check"][0]["computed"] == "1,000"
        assert mismatch["totals_check"][0]["stated"] == "2,500"


def test_sort_plan_and_fill_plan_generate_set_cell_operations():
    with tempfile.TemporaryDirectory() as tmp:
        budget = build_budget_document(Path(tmp) / "budget.hwpx")
        tables = load_maps(budget)["tables"]["tables"]
        budget_table, quarterly = tables
        plan = sort_row_operations(budget_table, 1, descending=False, header_rows=1)
        assert plan["order"] == [2, 3, 1]  # 100, 200, 300
        assert plan["write_count"] == 6
        assert all(op["op"] == "set_cell_text" for op in plan["operations"])

        markdown = "| 구분 | 1분기 | 2분기 |\n|---|---|---|\n| 매출 | 100 | 200 |\n| 비용 | 50 | 60 |"
        fill = fill_from_markdown_operations(quarterly, markdown)
        assert fill["write_count"] == 4
        assert fill["skipped_merged_cells"] == 0
        assert any("UNKNOWN" not in op for op in fill["operations"])
        with pytest.raises(ValueError, match="TABLE_TOO_SMALL"):
            fill_from_markdown_operations(quarterly, markdown + "\n| 추가 | 1 | 2 |")


def test_table_tool_markdown_totals_sort_fill():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_budget_document(Path(tmp) / "budget.hwpx"))
            tables = load_maps(app.path(document_id))["tables"]["tables"]
            budget_locator, quarterly_locator = tables[0]["locator"], tables[1]["locator"]

            exported = payload(call_tool(app, "hwpx_table", {
                "document_id": document_id, "table": budget_locator, "action": "markdown",
            }))
            assert exported["markdown"].splitlines()[0] == "| 구분 | 금액 |"
            assert "| 합계 | 600 |" in exported["markdown"]

            totals = payload(call_tool(app, "hwpx_table", {
                "document_id": document_id, "table": "0", "action": "totals",
            }))
            assert totals["all_totals_match"] is True

            preview = payload(call_tool(app, "hwpx_table", {
                "document_id": document_id, "table": budget_locator, "action": "sort", "column": 1,
            }))
            assert preview["dry_run"] is True and preview["applied"] is False
            assert app.docs[document_id]["revision"] == 1

            sorted_receipt = call_tool(app, "hwpx_table", {
                "document_id": document_id, "table": budget_locator, "action": "sort", "column": 1,
                "revision": 1,
            }).structured_content
            assert sorted_receipt["workflow"] == "hwpx_table_sort"
            assert sorted_receipt["revision"] == 2
            grid = table_grid(load_maps(app.path(document_id))["tables"]["tables"][0])
            assert [row[1] for row in grid[1:4]] == ["100", "200", "300"]
            assert grid[4][1] == "600"

            markdown = "| 구분 | 1분기 | 2분기 |\n|---|---|---|\n| 매출 | 100 | 200 |\n| 비용 | 50 | 60 |"
            fill_preview = payload(call_tool(app, "hwpx_table", {
                "document_id": document_id, "table": quarterly_locator, "action": "fill", "markdown": markdown,
            }))
            assert fill_preview["dry_run"] is True and fill_preview["write_count"] == 4

            fill_receipt = call_tool(app, "hwpx_table", {
                "document_id": document_id, "table": quarterly_locator, "action": "fill",
                "markdown": markdown, "revision": 2,
            }).structured_content
            assert fill_receipt["workflow"] == "hwpx_table_fill"
            assert fill_receipt["revision"] == 3
            filled = table_grid(load_maps(app.path(document_id))["tables"]["tables"][1])
            assert filled[1:] == [["매출", "100", "200"], ["비용", "50", "60"]]
        finally:
            app.close()
