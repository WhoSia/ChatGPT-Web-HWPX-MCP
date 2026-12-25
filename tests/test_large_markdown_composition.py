"""Regression: the user-facing Markdown compiler may produce >100 trusted style ops."""
from pathlib import Path

import pytest

from hwpx_mcp.document.p22_formatting import build_formatting_map
from hwpx_mcp.document.p23_richtext import apply_rich_formatting_atomic
from hwpx_mcp.document.p28_tables import build_table_map
from hwpx_mcp.document.p321_document_composer import compose_document_plan
from hwpx_mcp.interfaces.p425_competitive_workflows import markdown_to_rich_plan
from hwpx_mcp.orchestration.p338_rich_builder import compile_rich_document_plan


def test_large_report_formats_tail_and_retains_public_mutation_limit(tmp_path: Path):
    paragraphs = [f"연구 결과 {i:03d}의 세부 분석 및 검증 자료입니다." for i in range(80)]
    sections = ["# 종합 연구 보고서"]
    for i in range(8):
        sections.extend([f"## 연구 분야 {i+1}", *paragraphs[i*10:(i+1)*10],
                         "| 항목 | 값 |\n| --- | --- |\n| 표본 | 20 |"])
    plan = compile_rich_document_plan(markdown_to_rich_plan("\n\n".join(sections)))["plan"]
    path = tmp_path / "report.hwpx"
    receipt = compose_document_plan(path, plan)
    assert receipt["atomic_commit"]
    stage = next(s for s in receipt["stages"] if s["stage"] == "formatting")
    assert stage["operations"] > 100
    formatted = build_formatting_map(path)["paragraphs"]
    by_text = {p["direct_text"]: p for p in formatted}
    assert all(p in by_text for p in paragraphs)
    assert len(build_table_map(path)["tables"]) == 8
    first, last = (by_text[paragraphs[i]] for i in (0, -1))
    assert last["paragraph_property"] == first["paragraph_property"]
    assert last["runs"][0]["style"] == first["runs"][0]["style"]
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Too many formatting operations"):
        apply_rich_formatting_atomic(path, [{"op": "normalize_formatting"}] * 101,
                                     expected_revision=1, current_revision=1)
    assert path.read_bytes() == before
