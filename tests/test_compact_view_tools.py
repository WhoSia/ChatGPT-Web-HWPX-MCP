"""The registered tools return the slim shapes, with the full ones on request."""
from __future__ import annotations

from agentic_support import FakeApp, build_form_document, call_tool, payload

from hwpx_mcp.interfaces.compact_agentic import register_agentic_tools


def test_outline_map_and_form_schema_shapes(tmp_path):
    app = FakeApp(tmp_path)
    register_agentic_tools(app)
    doc = app.add_document(build_form_document(tmp_path / "f.hwpx"))
    view = payload(call_tool(app, "hwpx_outline", {"document_id": doc, "view": "map"}))
    assert view["revision"] == 1 and view["tables"]
    assert any("담당자" in key for key in view.get("other_blanks", []) + view["tables"][0].get("blanks", []))
    slim = payload(call_tool(app, "hwpx_form_schema", {"document_id": doc}))
    full = payload(call_tool(app, "hwpx_form_schema", {"document_id": doc, "include_json_schema": True}))
    assert "json_schema" not in slim and full["json_schema"]["properties"]
    assert all("target" not in field for field in slim["fields"])
