"""Real native HWPX table authoring and repeat header regression."""
from hwpx_mcp.document.p321_document_composer import compose_document_plan
from hwpx_mcp.document.p323_advanced_tables import build_advanced_table_map
from hwpx_mcp.document.p22_formatting import build_formatting_map
from hwpx_mcp.interfaces.p425_competitive_workflows import markdown_to_rich_plan
from hwpx_mcp.orchestration.p338_rich_builder import compile_rich_document_plan


def test_markdown_table_has_semantic_and_visible_header(tmp_path):
    source = "# 사업 보고서\n\n| 구분 | 목표 |\n| --- | --- |\n| 참여 | 120 |"
    rich = markdown_to_rich_plan(source)
    assert rich["sections"][0]["blocks"][1]["first_row_header"] is True
    out = tmp_path / "styled.hwpx"
    compose_document_plan(out, compile_rich_document_plan(rich)["plan"])
    table = build_advanced_table_map(out)["tables"][0]
    assert table["repeat_header"] in (True, "1", 1)
    for cell in table["cells"]:
        assert cell["margin"] == {"left": 400, "right": 400, "top": 250, "bottom": 250}
        assert str(cell["header"]) == ("1" if cell["row"] == 0 else "0")
    header, body = table["cells"][0], table["cells"][2]
    assert header["border_fill_id_ref"] != body["border_fill_id_ref"]
    paragraphs = build_formatting_map(out)["paragraphs"]
    styles = {p["direct_text"]: p["runs"][0]["style"] for p in paragraphs if p["runs"]}
    assert styles["구분"]["bold"] is True
    assert styles["참여"]["bold"] is False
