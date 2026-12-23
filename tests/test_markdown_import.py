import unittest

from hwpx_mcp.interfaces.p425_competitive_workflows import markdown_to_rich_plan


def blocks(markdown):
    return markdown_to_rich_plan(markdown)["sections"][0]["blocks"]


class MarkdownImportTest(unittest.TestCase):
    def test_leading_h1_is_title_and_markers_are_removed(self):
        result = blocks("# 보고서\n\n## 목적\n\n**품질** `x` 확인\n\n> 가상 자료\n")
        self.assertEqual([b["type"] for b in result], ["title", "heading", "paragraph", "paragraph"])
        self.assertEqual(result[2]["text"], "품질 x 확인")
        self.assertEqual(result[3]["text"], "가상 자료")

    def test_inline_and_display_math_become_equations(self):
        result = blocks("속도는 $v = k[S]$ 이다.\n\n$$\n\\frac{a}{b}\n$$\n")
        self.assertEqual(result[0]["type"], "equation_line")
        self.assertEqual(result[0]["parts"][1], {"latex": "v = k[S]"})
        self.assertEqual(result[1], {"type": "equation", "latex": "\\frac{a}{b}"})

    def test_prices_and_broken_latex_stay_text(self):
        for text in ("가격은 $5 또는 $10 이다.", "식 $\\frac{x}$ 확인"):
            self.assertEqual(blocks(text)[0], {"type": "paragraph", "text": text})


if __name__ == "__main__":
    unittest.main()
