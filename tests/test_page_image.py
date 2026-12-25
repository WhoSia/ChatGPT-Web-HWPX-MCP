import unittest
from pathlib import Path
import tempfile

from hwpx import HwpxDocument

from hwpx_mcp.render.page_image import (
    PageRenderError, hwp_to_hwpx, render_page_png, render_pdf, renderer_available)


@unittest.skipUnless(renderer_available(), "rhwp renderer not installed (npm install in rhwp_wasm)")
class PageImageTest(unittest.TestCase):
    def _document(self, text="한글 쪽 그림 확인") -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.hwpx"
            document = HwpxDocument.new()
            document.add_paragraph(text)
            document.save_to_path(str(path))
            return path.read_bytes()

    def test_renders_first_page_as_png(self):
        png, pages = render_page_png(self._document())
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(pages, 1)

    def test_distinct_korean_glyphs_are_drawn(self):
        self.assertNotEqual(render_page_png(self._document("가나다"))[0],
                            render_page_png(self._document("라마바"))[0])

    def test_equation_letters_are_drawn(self):
        # Unmapped HancomEQN code points would draw both equations as blanks.
        def draw(script):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "e.hwpx"
                document = HwpxDocument.new()
                document.shapes.add_equation(script)
                document.save_to_path(str(path))
                return render_page_png(path.read_bytes())[0]

        self.assertNotEqual(draw("abc"), draw("xyz"))

    def test_pdf_has_one_page_per_document_page(self):
        pdf, pages = render_pdf(self._document())
        self.assertEqual(pages, 1)
        self.assertTrue(pdf.startswith(b"%PDF-1.4") and pdf.endswith(b"%%EOF\n"))
        self.assertIn(b"/Count 1", pdf)
        # The cross-reference offset must point at the table.
        start = int(pdf.rsplit(b"startxref\n", 1)[1].split()[0])
        self.assertEqual(pdf[start:start + 4], b"xref")

    def test_broken_hwp_is_refused(self):
        with self.assertRaisesRegex(PageRenderError, "RENDER_FAILED"):
            hwp_to_hwpx(bytes.fromhex("d0cf11e0a1b11ae1") + b"not a document")

    def test_page_past_end_is_refused(self):
        with self.assertRaisesRegex(PageRenderError, "PAGE_OUT_OF_RANGE"):
            render_page_png(self._document(), page=9)


@unittest.skipUnless(renderer_available(), "rhwp renderer not installed")
class PageReviewTest(unittest.TestCase):
    def test_page_candidates_reference_the_rendered_source(self):
        from hwpx_mcp.render.page_image import render_page_review
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "review.hwpx"
            doc = HwpxDocument.new()
            text = "고유한 검증 문장의 실제 페이지 위치를 확인합니다."
            doc.add_paragraph(text)
            doc.save_to_path(str(path))
            png, pages, review = render_page_review(path.read_bytes())
            self.assertEqual(pages, 1)
            self.assertTrue(png.startswith(b"\x89PNG"))
            self.assertFalse(review["complete_page_mapping"])
            self.assertTrue(any(p["text"] == text and p["source_text_unique"]
                                for p in review["candidates"]), review)


    def test_registered_preview_binds_revision_and_bytes(self):
        import hashlib
        import json
        from mcp.server.mcpserver.exceptions import ToolError
        from agentic_support import FakeApp, build_budget_document, call_tool
        from hwpx_mcp.interfaces.compact_surface import register_tools
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = FakeApp(root)
            register_tools(app)
            source = build_budget_document(root / "budget.hwpx")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            doc = app.add_document(source, metadata={"sha256": digest})
            args = {"document_id": doc, "expected_revision": 1,
                    "include_paragraph_candidates": True}
            result = call_tool(app, "hwpx_preview", args)
            note = json.loads(result.content[0].text)
            self.assertEqual(note["source_sha256"], digest)
            self.assertEqual(note["revision"], 1)
            self.assertEqual(result.content[1].type, "image")
            with self.assertRaisesRegex(ToolError, "STALE_REVISION"):
                call_tool(app, "hwpx_preview", {**args, "expected_revision": 2})
            app.path(doc).write_bytes(b"mismatched revision")
            with self.assertRaisesRegex(ToolError, "REVISION_BYTES_MISMATCH"):
                call_tool(app, "hwpx_preview", args)


if __name__ == "__main__":
    unittest.main()
