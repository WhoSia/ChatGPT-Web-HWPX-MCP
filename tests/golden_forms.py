"""Three synthetic public/academic forms: cover, tables, merges, text box, header, page break."""
from __future__ import annotations

from hwpx import HwpxDocument

from hwpx_mcp.document.p2_document import build_document_map
from hwpx_mcp.document.p39_textbox import inject_textbox

SPECS = {
    "application": ("2027 창의과학 캠프 참가 신청서", "접수처 안내 상자",
                    [["신청인", "", "", ""], ["성명", "", "연락처", ""], ["학교", "", "학년", ""]]),
    "plan": ("2027 지역문제 해결 사업계획서", "사업 요약 상자",
             [["예산 내역", "", "", ""], ["항목", "인건비", "재료비", "합계"], ["금액", "", "", ""]]),
    "paper": ("과학 탐구 결과 보고서", "초록 상자",
              [["연구 정보", "", "", ""], ["연구 주제", "", "지도교사", ""], ["탐구 기간", "", "분야", ""]]),
}


def build(name: str, path):
    title, box, rows = SPECS[name]
    document = HwpxDocument.new()
    document.page.set_header(text=f"{title} 머리말")
    document.page.set_footer(text="꼬리말 제출용")
    document.add_paragraph(title)
    document.add_paragraph("제출일\t2027년 1월 1일")
    document.add_paragraph("1. 작성 내용", pageBreak="1")
    table = document.add_table(len(rows), 4)
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            if text:
                table.set_cell_text(r, c, text)
    table.merge_cells(0, 0, 0, 3)
    host = document.add_table(1, 2)
    host.set_cell_text(0, 0, "세부 일정")
    host.set_cell_text(0, 1, "비고")
    inner = host.cell(0, 0).paragraphs[0].add_table(2, 2)
    inner.set_cell_text(0, 0, "1주차")
    inner.set_cell_text(1, 0, "2주차")
    document.add_paragraph("담당자: ")
    document.add_paragraph("□ 개인정보 수집 동의")
    document.save_to_path(str(path))
    document.close()
    anchor = build_document_map(path)["paragraphs"]
    target = next(p for p in anchor if p["text"] == title)["locator"]
    inject_textbox(path, anchor_locator=target, paragraphs=[box], width=20000, height=5000, treat_as_char=False,
                   vertical_offset=4000)
    return path
