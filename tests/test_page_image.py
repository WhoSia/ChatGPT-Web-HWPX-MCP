import unittest
from pathlib import Path
import tempfile

from hwpx import HwpxDocument

from hwpx_mcp.render.page_image import PageRenderError, render_page_png, renderer_available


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

    def test_page_past_end_is_refused(self):
        with self.assertRaisesRegex(PageRenderError, "PAGE_OUT_OF_RANGE"):
            render_page_png(self._document(), page=9)


if __name__ == "__main__":
    unittest.main()
