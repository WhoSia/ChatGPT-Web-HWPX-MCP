from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from agentic_support import (
    FakeApp,
    build_form_document,
    build_report_pair,
    call_tool,
    payload,
)
from hwpx_mcp.agentic.diff import compare_documents


def test_compare_documents_reports_paragraph_and_cell_changes():
    with tempfile.TemporaryDirectory() as tmp:
        v1, v2 = build_report_pair(Path(tmp))
        diff = compare_documents(v1, v2)
        assert diff["identical"] is False
        assert 0 < diff["similarity"] < 1
        kinds = {change["type"] for change in diff["changes"]}
        assert {"changed", "added", "removed"} <= kinds
        changed = next(change for change in diff["changes"]
                       if change["type"] == "changed" and "2025년" in change["after"])
        assert "2025년 3월" in changed["after"]
        assert any("온라인 설문" in change["after"] for change in diff["changes"] if change["type"] == "added")
        assert any("v2에서 삭제" in change["before"] for change in diff["changes"] if change["type"] == "removed")
        assert diff["table_cell_changes"][0]["before"] == "1,000"
        assert diff["table_cell_changes"][0]["after"] == "1,500"
        assert diff["outline_before"][0]["heading"] == "제1장 추진 배경"
        summary = diff["summary"]
        assert "문단 변경" in summary and "표 셀 변경 1" in summary


def test_compare_tool_requires_two_different_documents():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            v1, v2 = build_report_pair(Path(tmp))
            first = app.add_document(v1)
            second = app.add_document(v2)
            result = payload(call_tool(app, "hwpx_compare", {
                "document_id": first, "other_document_id": second,
            }))
            assert result["before"]["document_id"] == first and result["after"]["document_id"] == second
            assert result["identical"] is False
            assert result["change_total"] >= 4
            with pytest.raises(ToolError, match="SAME_DOCUMENT"):
                call_tool(app, "hwpx_compare", {"document_id": first, "other_document_id": first})
        finally:
            app.close()


def test_extract_returns_values_and_csv_across_documents():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            first = app.add_document(build_form_document(Path(tmp) / "a.hwpx"))
            second = app.add_document(build_form_document(Path(tmp) / "b.hwpx"))
            for document_id, name in ((first, "홍길동"), (second, "김영희")):
                call_tool(app, "hwpx_fill_form", {
                    "document_id": document_id, "revision": 1,
                    "values": {"성명 (필수)": name, "연락처": "010-1111-2222", "동의": True},
                })
            result = payload(call_tool(app, "hwpx_extract", {
                "document_ids": [first, second], "format": "csv",
            }))
            assert result["record_count"] == 2
            by_doc = {record["document_id"]: record["fields"] for record in result["records"]}
            assert by_doc[first]["성명 (필수)"] == "홍길동"
            assert by_doc[second]["성명 (필수)"] == "김영희"
            assert by_doc[first]["연락처"] == "010-1111-2222"
            assert by_doc[first]["동의"] == "checked"
            assert result["revisions"] == {first: 2, second: 2}
            csv_lines = result["csv"].strip().splitlines()
            assert csv_lines[0].startswith("document_id,filename,")
            assert any("홍길동" in line for line in csv_lines) and any("김영희" in line for line in csv_lines)

            with_tables = payload(call_tool(app, "hwpx_extract", {
                "document_ids": [first], "include_tables": True,
            }))
            assert with_tables["records"][0]["tables"][0]["rows"] == 4
            with pytest.raises(ToolError, match="DOCUMENT_IDS_REQUIRED"):
                call_tool(app, "hwpx_extract", {"document_ids": []})
        finally:
            app.close()
