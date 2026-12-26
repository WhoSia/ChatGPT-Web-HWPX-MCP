from __future__ import annotations

import tempfile

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from pathlib import Path

from agentic_support import FakeApp, build_budget_document, build_messy_document, call_tool, payload
from hwpx_mcp.agentic.maps import load_maps
from hwpx_mcp.agentic.outline import build_outline, detect_heading, locate_matches, read_section
from hwpx_mcp.interfaces.compact_agentic import read_outline_section


def _fixture(tmp: str) -> Path:
    return build_messy_document(Path(tmp) / "messy.hwpx")


def test_detect_heading_recognises_korean_numbering_and_ignores_sentences():
    assert detect_heading("제1장 총칙")["level"] == 1
    assert detect_heading("제2절 세부")["level"] == 2
    assert detect_heading("제3조(목적)")["level"] == 3
    assert detect_heading("1. 목적")["level"] == 2
    assert detect_heading("1.1 세부 항목")["level"] == 3
    assert detect_heading("가. 추진 배경")["level"] == 4
    assert detect_heading("(1) 세부")["level"] == 5
    assert detect_heading("① 첫째")["level"] == 6
    assert detect_heading("이 사업은 지역 주민을 위한 것이다.") is None
    assert detect_heading("1. 이 계획은 업무 추진을 위한 것이다.") is None
    assert detect_heading("붙임")["level"] == 1


def test_style_heading_level_wins_over_text():
    style = {"resolved": True, "name": "개요 1", "eng_name": "Outline 1"}
    assert detect_heading("아무 문장", style) == {"level": 1, "signal": "style:개요 1"}


def test_outline_ranges_nest_and_attach_tables():
    with tempfile.TemporaryDirectory() as tmp:
        path = _fixture(tmp)
        maps = load_maps(path, formatting=True)
        outline = build_outline(maps)
        assert outline["title"]["text"] == "2026년 사업 계획서"
        headings = [(entry["heading"], entry["level"], entry["signal"].split(":")[0]) for entry in outline["outline"]]
        assert headings[0] == ("제1장 총칙", 1, "style")
        assert ("1. 목적", 2, "text") in headings
        chapter = outline["outline"][0]
        # 제1장 covers everything up to the last paragraph because no later level-1 heading exists.
        assert chapter["start_paragraph"] < chapter["end_paragraph"]
        assert any(table["rows"] == 4 and table["cols"] == 2 for table in chapter["tables"])
        assert [entry["id"] for entry in outline["outline"][:3]] == ["s1", "s2", "s3"]


def test_read_section_windows_paragraphs_and_tables():
    with tempfile.TemporaryDirectory() as tmp:
        path = _fixture(tmp)
        maps = load_maps(path, formatting=True)
        outline = build_outline(maps)
        target = next(entry for entry in outline["outline"] if entry["heading"] == "1. 목적")
        reading = read_section(maps, target["id"], offset=0, limit=2)
        assert reading["section"]["heading"] == "1. 목적"
        assert reading["paragraph_total"] == target["paragraph_count"]
        assert len(reading["paragraphs"]) == 2
        assert reading["has_more"] is (target["paragraph_count"] > 2)
        assert all(item["at"].startswith("p_") for item in reading["paragraphs"])


def test_locate_matches_reports_section_and_table_cells():
    with tempfile.TemporaryDirectory() as tmp:
        path = _fixture(tmp)
        maps = load_maps(path, formatting=True)
        found = locate_matches(maps, "지역 주민")
        paragraph_hit = next(hit for hit in found["hits"] if hit["kind"] == "paragraph")
        assert paragraph_hit["section"] is not None
        assert "지역 주민" in paragraph_hit["excerpt"]
        cell_hits = locate_matches(maps, "인건비")["hits"]
        assert cell_hits and cell_hits[0]["kind"] == "cell"
        assert (cell_hits[0]["row"], cell_hits[0]["col"]) == (1, 0)
        regex_hits = locate_matches(maps, r"제\d장", use_regex=True)
        assert any(hit["excerpt"].find("제1장") >= 0 for hit in regex_hits["hits"])


def test_outline_and_section_tools_through_registered_surface():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_budget_document(Path(tmp) / "budget.hwpx"))
            outline = payload(call_tool(app, "hwpx_outline", {"document_id": document_id}))
            assert outline["revision"] == 1
            assert outline["outline"][0]["heading"] == "제1장 예산"
            assert outline["table_count"] == 2
            section_id = outline["outline"][0]["id"]
            reading = read_outline_section(app, document_id, section_id)
            assert reading["section"]["id"] == section_id
            assert any("사업별 예산" in item["text"] for item in reading["paragraphs"])
            assert len(reading["tables"]) == 2
            found = payload(call_tool(app, "hwpx_find", {"document_id": document_id, "query": "합계"}))
            assert found["match_count"] >= 1
        finally:
            app.close()


def test_find_continuation_includes_cells_and_rejects_stale_revision():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            doc = app.add_document(build_budget_document(Path(tmp) / "budget.hwpx"))
            args = {"document_id": doc, "query": "예산|구분", "use_regex": True, "max_results": 1}
            whole = payload(call_tool(app, "hwpx_find", {**args, "max_results": 100}))["hits"]
            assert len(whole) > 1
            first = payload(call_tool(app, "hwpx_find", args))
            assert first["truncated"] and first["next_match_offset"] == 1
            with pytest.raises(ToolError, match="Stale revision"):
                call_tool(app, "hwpx_find", {**args, "match_offset": 1, "expected_revision": 2})
            with pytest.raises(ToolError, match="MATCH_CONTINUATION_REQUIRES_EXPECTED_REVISION"):
                call_tool(app, "hwpx_find", {**args, "match_offset": 1})
            hits = first["hits"]
            offset = first["next_match_offset"]
            while offset is not None:
                page = payload(call_tool(app, "hwpx_find", {**args, "match_offset": offset, "expected_revision": 1}))
                hits += page["hits"]
                offset = page["next_match_offset"]
            assert hits == whole
        finally:
            app.close()


def test_find_refuses_bytes_from_a_different_revision():
    import hashlib

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app = FakeApp(root)
        source = build_budget_document(root / "budget.hwpx")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        doc = app.add_document(source, metadata={"sha256": digest})
        args = {"document_id": doc, "query": "예산", "expected_revision": 1}
        assert payload(call_tool(app, "hwpx_find", args))["source_sha256"] == digest
        app.path(doc).write_bytes(b"not the same revision")
        with pytest.raises(ToolError, match="REVISION_BYTES_MISMATCH"):
            call_tool(app, "hwpx_find", args)


def test_find_uses_same_style_based_sections_as_outline(tmp_path):
    from hwpx import HwpxDocument

    path = tmp_path / "headings.hwpx"
    document = HwpxDocument.new()
    document.add_paragraph("검증 보고서", style=0, para_pr_id_ref=0, char_pr_id_ref=0)
    document.add_heading("현황 분석", level=2)
    document.add_paragraph("첫 번째 검증 문장입니다.", style=0, para_pr_id_ref=0, char_pr_id_ref=0)
    document.add_heading("향후 계획", level=2)
    document.add_paragraph("마지막 검증 문장입니다.", style=0, para_pr_id_ref=0, char_pr_id_ref=0)
    table = document.add_table(rows=2, cols=2)
    table.set_cell_text(0, 0, "검증 지표")
    document.save_to_path(str(path))
    document.close()
    app = FakeApp(tmp_path)
    doc = app.add_document(path)
    outline = payload(call_tool(app, "hwpx_outline", {"document_id": doc}))
    assert outline["outline"][-1]["heading"] == "향후 계획"
    last = outline["outline"][-1]
    assert last["tables"][0]["caption"] == ""
    matches = payload(call_tool(app, "hwpx_find", {"document_id": doc, "query": "검증"}))
    body = next(hit for hit in matches["hits"] if "마지막" in hit["excerpt"])
    cell = next(hit for hit in matches["hits"] if hit["kind"] == "cell")
    assert body["section"] == cell["section"] == last["id"]
    assert body["section_heading"] == cell["section_heading"] == last["heading"]
