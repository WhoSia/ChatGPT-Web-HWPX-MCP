"""Text after a tab, line break or highlight mark inside hp:t must not vanish."""
from __future__ import annotations

from xml.etree import ElementTree

from hwpx_mcp.document.p2_document import _paragraph_text, _replace_paragraph_text

HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"


def _paragraph(inner: str):
    return ElementTree.fromstring(f'<p xmlns="{HP}"><run><t>{inner}</t></run></p>')


MIXED = ('가<tab width="100" leader="0" type="1"/>나<lineBreak/>다<fwSpace/>라<nbSpace/>마'
         '<markpenBegin color="#FF0"/>바<markpenEnd/>사')


def test_reading_keeps_every_character():
    assert _paragraph_text(_paragraph(MIXED)) == "가\t나\n다\u3000라\u00a0마바사"


def test_replacing_leaves_nothing_of_the_old_text():
    node = _paragraph(MIXED)
    _replace_paragraph_text(node, "새 글")
    assert "".join(node.itertext()) == "새 글"  # read raw: the reader may not hide leftovers
    assert node.find(f".//{{{HP}}}tab") is None


def test_tabs_and_breaks_in_new_text_become_elements_and_keep_tab_settings():
    node = _paragraph(MIXED)
    _replace_paragraph_text(node, "항목\t값\n끝")
    assert _paragraph_text(node) == "항목\t값\n끝"
    tab = node.find(f".//{{{HP}}}tab")
    assert tab.get("width") == "100"
    assert node.find(f".//{{{HP}}}lineBreak") is not None
