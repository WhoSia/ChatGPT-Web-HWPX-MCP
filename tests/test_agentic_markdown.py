"""Reading-order Markdown view (hwpx_read format="markdown") on real HWPX fixtures."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentic_support import build_messy_document
from hwpx_mcp.agentic.maps import body_paragraphs, load_maps
from hwpx_mcp.agentic.markdown_export import document_markdown, read_markdown
from hwpx_mcp.agentic.outline import build_outline


class MarkdownViewTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.maps = load_maps(build_messy_document(Path(self._tmp.name) / "messy.hwpx"), formatting=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_headings_text_and_table_in_reading_order(self):
        result = document_markdown(self.maps)
        md = result["markdown"]
        self.assertTrue(md.startswith("# 2026년 사업 계획서"))
        self.assertIn("## 제1장 총칙", md)
        self.assertIn("| 항목 | 금액 |", md)
        self.assertIn("| 합계 | 2,500 |", md)
        self.assertLess(md.index("□ 확인 완료"), md.index("| 항목 | 금액 |"))
        self.assertEqual(result["tables_included"], 1)
        self.assertIn("<!-- table ", md)
        self.assertNotIn("이 사업은  지역", md)  # whitespace runs are collapsed in the reading view

    def test_equations_are_inlined_with_their_script(self):
        body = body_paragraphs(self.maps["document"])
        target = next(p for p in body if "예산" in p.get("text", ""))
        equations = {"equations": [{"paragraph_locator": target["locator"], "script": "a over b"}]}
        md = document_markdown(self.maps, equation_map=equations)["markdown"]
        self.assertIn("[수식: a over b]", md)

    def test_equation_goes_where_it_sits_in_the_line(self):
        from hwpx_mcp.agentic.markdown_export import _splice_equations

        inline = {"inline_text": "속도를  로 구한다.", "boundaries": [{"offset": 4, "name": "equation"}]}
        text, rest = _splice_equations(inline, ["v = d / t", "extra"])
        self.assertEqual(" ".join(text.split()), "속도를 [수식: v = d / t] 로 구한다.")
        self.assertEqual(rest, ["extra"])
        self.assertIsNone(_splice_equations(None, ["x"]))

    def test_paging_and_section_views(self):
        first = read_markdown(self.maps, equation_map=None, offset=0, limit=3)
        self.assertTrue(first["more"])
        self.assertEqual(first["paragraph_range"], [0, 2])
        second = read_markdown(self.maps, equation_map=None, offset=first["next_offset"], limit=400)
        self.assertFalse(second["more"])
        self.assertIn("| 항목 | 금액 |", second["markdown"])
        outline = build_outline(self.maps)["outline"]
        section = read_markdown(self.maps, equation_map=None, section=outline[0]["id"], limit=400)
        self.assertIn(outline[0]["heading"], section["markdown"])


if __name__ == "__main__":
    unittest.main()


def test_registered_read_honors_query_and_table_omission(tmp_path):
    from agentic_support import FakeApp, call_tool, payload
    from hwpx_mcp.document.p2_document import build_document_map
    from hwpx_mcp.document.p28_tables import build_table_map
    from hwpx_mcp.document.p210_equations import build_equation_map
    from hwpx_mcp.interfaces.compact_surface import register_tools

    app = FakeApp(tmp_path)
    app.build_document_map = build_document_map
    app.build_table_map = build_table_map
    app.build_equation_map = build_equation_map
    register_tools(app)
    doc = app.add_document(build_messy_document(tmp_path / "query.hwpx"))
    for section in ("", "s1"):
        args = {"document_id": doc, "section": section, "query": "지역",
                "include_tables": False, "limit": 200}
        json_view = payload(call_tool(app, "hwpx_read", args))
        markdown = payload(call_tool(app, "hwpx_read", {**args, "format": "markdown"}))
        assert len(json_view["paragraphs"]) == 1
        assert "지역" in json_view["paragraphs"][0]["text"]
        assert json_view["tables"] == []
        assert "지역 주민" in markdown["markdown"]
        assert "담당자:" not in markdown["markdown"]
        assert not markdown["markdown"].startswith("#")
        assert markdown["tables_included"] == 0
