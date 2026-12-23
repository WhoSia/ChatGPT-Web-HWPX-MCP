import unittest

from hwpx_mcp.forms.blanks import find_blanks, plan_fill


def _cell(row, col, text):
    return {"locator": f"c{row}{col}", "row": row, "col": col, "text": text}


def _paragraph(locator, text):
    return {"locator": locator, "inline_text": text}


FORM = [{"locator": "t", "cells": [_cell(0, 0, "성 명"), _cell(0, 1, ""),
                                   _cell(1, 0, "연락처"), _cell(1, 1, "")]}]
GRID = [{"locator": "g", "cells": [_cell(0, 0, "항목"), _cell(0, 1, "확인"),
                                   _cell(1, 0, "비상 연락망과 비상조치 매뉴얼을 마련하였는가?"), _cell(1, 1, "")]}]


class FindBlanksTest(unittest.TestCase):
    def test_empty_cells_take_the_label_on_their_left(self):
        self.assertEqual([b["key"] for b in find_blanks(FORM, [])], ["성명", "연락처"])

    def test_long_row_text_falls_back_to_the_column_header(self):
        (blank,) = find_blanks(GRID, [])
        self.assertEqual((blank["key"], blank["near"]), ("확인", "비상 연락망과 비상조치 매뉴얼을 마련하였는가?"))

    def test_text_blanks(self):
        blanks = find_blanks([], [_paragraph("p", "소속:"), _paragraph("q", "{{날짜}} □ 동의함 □ 거부")])
        self.assertEqual([(b["key"], b["kind"]) for b in blanks],
                         [("소속", "line"), ("날짜", "placeholder"), ("동의함", "checkbox"), ("거부", "checkbox")])

    def test_repeated_labels_get_distinct_keys(self):
        self.assertEqual([b["key"] for b in find_blanks(FORM + FORM, [])],
                         ["성명", "연락처", "성명#2", "연락처#2"])

    def test_filled_document_has_no_line_blank(self):
        self.assertEqual(find_blanks([], [_paragraph("p", "소속: 과학고")]), [])


class PlanFillTest(unittest.TestCase):
    def test_operations(self):
        blanks = find_blanks(FORM, [_paragraph("p", "소속:"), _paragraph("q", "□ 동의함")])
        inline, table = plan_fill(blanks, {"성명": "홍길동", "소속": "과학고", "동의함": True})
        self.assertEqual([o["text"] for o in inline], [": 과학고", "■"])
        self.assertEqual(table, [{"op": "set_cell_text", "table": "t", "cell": "c01", "text": "홍길동"}])

    def test_false_leaves_a_box_alone(self):
        blanks = find_blanks([], [_paragraph("q", "□ 동의함")])
        self.assertEqual(plan_fill(blanks, {"동의함": False}), ([], []))

    def test_unknown_key_lists_what_exists(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN_BLANK.*성명"):
            plan_fill(find_blanks(FORM, []), {"이름": "x"})


if __name__ == "__main__":
    unittest.main()
