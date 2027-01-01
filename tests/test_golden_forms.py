"""Round trips on the three synthetic forms: see every story, edit a host cell, keep layout."""
from __future__ import annotations

import pytest
from golden_forms import SPECS, build

from hwpx_mcp.agentic.story_text import outside_body
from hwpx_mcp.document.p2_document import build_document_map
from hwpx_mcp.document.p28_tables import apply_table_edits_atomic, build_table_map


@pytest.mark.parametrize("name", list(SPECS))
def test_stories_are_visible_and_a_host_cell_edit_keeps_layout(name, tmp_path):
    path = build(name, tmp_path / f"{name}.hwpx")
    before = build_document_map(path)
    assert {s["in"] for s in outside_body(path, before)} == {"header", "footer", "textbox"}
    assert any(p["text"] == "제출일\t2027년 1월 1일" for p in before["paragraphs"])
    tables = build_table_map(path)["tables"]
    host = next(t for t in tables if t["cells"][0]["text"].startswith("세부 일정"))
    apply_table_edits_atomic(path, [{"op": "set_cell_text", "table": host["locator"],
                                     "cell": host["cells"][0]["locator"], "text": "세부 계획"}],
                             expected_revision=1, current_revision=1)
    after = build_table_map(path)["tables"]
    assert [t["locator"] for t in after] == [t["locator"] for t in tables]
    assert after[-1]["cells"] == tables[-1]["cells"]  # the inner schedule table is untouched
    assert sum(p["explicit_page_break"] for p in build_document_map(path)["paragraphs"]) == 1
