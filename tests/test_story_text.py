"""Header, footer and note text is readable, each with the address that edits it."""
from __future__ import annotations

from hwpx import HwpxDocument

from hwpx_mcp.agentic.story_text import outside_body
from hwpx_mcp.document.p2_document import build_document_map


def _stories(tmp_path):
    document = HwpxDocument.new()
    document.page.set_header(text="2026년 계획")
    document.page.set_footer(text="꼬리말")
    paragraph = document.add_paragraph("본문")
    document.notes.add_footnote("각주 내용", paragraph=paragraph)
    path = tmp_path / "s.hwpx"
    document.save_to_path(str(path))
    return path, build_document_map(path)


def test_every_story_is_listed_with_its_kind_and_address(tmp_path):
    path, mapped = _stories(tmp_path)
    found = outside_body(path, mapped)
    assert {(s["in"], s["text"].strip()) for s in found} == {
        ("header", "2026년 계획"), ("footer", "꼬리말"), ("footnote", "각주 내용")}
    assert {s["at"] for s in found} <= {p["locator"] for p in mapped["paragraphs"]}


def test_query_narrows_the_list_and_body_text_never_appears(tmp_path):
    path, mapped = _stories(tmp_path)
    # python-hwpx stores a header twice; both copies are listed so neither goes stale unseen.
    assert {s["in"] for s in outside_body(path, mapped, query="2026")} == {"header"}
    assert outside_body(path, mapped, query="본문") == []
