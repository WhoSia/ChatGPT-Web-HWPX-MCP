import unittest
from pathlib import Path
import tempfile

from hwpx import HwpxDocument

from hwpx_mcp.render.page_image import (
    PageRenderError, hwp_to_hwpx, render_page_png, render_pdf, renderer_available)


@unittest.skipUnless(renderer_available(), "rhwp renderer not installed (npm install in rhwp_wasm)")
class PageImageTest(unittest.TestCase):
    def _document(self) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.hwpx"
            document = HwpxDocument.new()
            document.add_paragraph("한글 쪽 그림 확인")
            document.save_to_path(str(path))
            return path.read_bytes()

    def test_renders_first_page_as_png(self):
        png, pages = render_page_png(self._document())
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(pages, 1)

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


if __name__ == "__main__":
    unittest.main()
