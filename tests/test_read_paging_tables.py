"""Table grids travel once: on the first JSON page of hwpx_read, not on every page."""
from __future__ import annotations

from agentic_support import FakeApp, build_messy_document, call_tool, payload

from hwpx_mcp.document.p2_document import build_document_map
from hwpx_mcp.document.p28_tables import build_table_map
from hwpx_mcp.document.p210_equations import build_equation_map
from hwpx_mcp.interfaces.compact_surface import register_tools


def test_later_pages_do_not_repeat_the_tables(tmp_path):
    app = FakeApp(tmp_path)
    app.build_document_map = build_document_map
    app.build_table_map = build_table_map
    app.build_equation_map = build_equation_map
    register_tools(app)
    doc = app.add_document(build_messy_document(tmp_path / "page.hwpx"))
    first = payload(call_tool(app, "hwpx_read", {"document_id": doc, "limit": 2}))
    second = payload(call_tool(app, "hwpx_read", {"document_id": doc, "offset": 2, "limit": 2}))
    assert first["tables"] and "tables_on_first_page" not in first
    assert second["tables"] == []
    assert second["tables_on_first_page"] is True
    assert second["paragraphs"] and second["paragraphs"] != first["paragraphs"]
