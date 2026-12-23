import unittest

from hwpx_mcp.interfaces import compact_surface as surface


class _App:
    def __init__(self, texts):
        self.paragraphs = [{"locator": f"p{i}", "inline_text": t} for i, t in enumerate(texts)]

    def _owned_document(self, document_id):
        return {}, None

    def build_inline_map(self, path):
        return {"paragraphs": self.paragraphs}


class FindReplaceTest(unittest.TestCase):
    def test_single_match_becomes_a_guarded_inline_operation(self):
        (operation,) = surface._find_replace(_App(["속도는 반복 측정"]), "d", [{"find": "반복", "replace": "3회"}])
        self.assertEqual((operation["target"], operation["start"], operation["end"]), ("p0", 4, 6))
        self.assertEqual(operation["expected_text"], "반복")

    def test_ambiguous_text_needs_all(self):
        app = _App(["가 나", "가"])
        with self.assertRaisesRegex(ValueError, "TEXT_NOT_UNIQUE"):
            surface._find_replace(app, "d", [{"find": "가", "replace": "다"}])
        self.assertEqual(len(surface._find_replace(app, "d", [{"find": "가", "replace": "다", "all": True}])), 2)

    def test_missing_text_is_reported(self):
        with self.assertRaisesRegex(ValueError, "TEXT_NOT_FOUND"):
            surface._find_replace(_App(["가"]), "d", [{"find": "하", "replace": "다"}])


class ParagraphEditTest(unittest.TestCase):
    def test_edit_shapes_map_to_engine_operations(self):
        self.assertEqual(surface._paragraph_op({"delete": "p1"})["op"], "delete_paragraph")
        self.assertEqual(surface._paragraph_op({"after": "p1", "insert": "x"})["op"], "insert_paragraph_after")
        self.assertEqual(surface._paragraph_op({"at": "p1", "text": "x"})["op"], "replace_paragraph_text")


if __name__ == "__main__":
    unittest.main()
