"""A cell that holds a table: its own words change, the inner table does not."""
from __future__ import annotations

import pytest
from hwpx import HwpxDocument
from lxml import etree

from hwpx_mcp.document.host_cell_text import set_host_cell_text

TBL = "{http://www.hancom.co.kr/hwpml/2011/paragraph}tbl"


def _host(words="안내"):
    document = HwpxDocument.new()
    outer = document.add_table(1, 1)
    outer.set_cell_text(0, 0, words)
    inner = outer.cell(0, 0).paragraphs[0].add_table(1, 1)
    inner.set_cell_text(0, 0, "속 내용")
    return document, outer.cell(0, 0)


def _inner(cell):
    return [etree.tostring(table) for table in cell.element.iter(TBL)]


def test_own_text_changes_and_the_inner_table_is_byte_identical():
    document, cell = _host()
    before = _inner(cell)
    set_host_cell_text(cell.element, "새 안내")
    assert cell.paragraphs[0].text == "새 안내"
    assert _inner(cell) == before
    document.close()


def test_tabs_are_kept_as_elements_and_clearing_is_allowed():
    document, cell = _host()
    set_host_cell_text(cell.element, "가\t나")
    assert cell.element.find(".//{*}t/{*}tab") is not None
    set_host_cell_text(cell.element, "")
    assert cell.paragraphs[0].text == ""
    assert len(_inner(cell)) == 1
    document.close()


def test_a_different_number_of_lines_is_refused_without_changes():
    document, cell = _host()
    before = etree.tostring(cell.element)
    with pytest.raises(ValueError, match="NESTED_TABLE_HOST_CELL_LINE_COUNT"):
        set_host_cell_text(cell.element, "한 줄\n두 줄")
    assert etree.tostring(cell.element) == before
    document.close()


def test_an_empty_host_cell_gets_its_text_before_the_inner_table():
    document, cell = _host("")
    set_host_cell_text(cell.element, "제목")
    paragraph = cell.element.find("{*}subList/{*}p")
    flow = [node.tag.split("}")[1] for node in paragraph.iter() if node.tag.split("}")[1] in ("t", "tbl")]
    assert flow.index("t") < flow.index("tbl")
    assert cell.paragraphs[0].text == "제목"
    document.close()
