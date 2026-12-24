from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from agentic_support import FakeApp, build_budget_document, call_tool, payload, validate_package
from hwpx_mcp.agentic.maps import body_paragraphs, load_maps
from hwpx_mcp.agentic.patch import (
    apply_patch_to_candidate,
    classify_edits,
    patch_plan_sha256,
    preview_patch,
)


def _edits(path: Path) -> list[dict]:
    maps = load_maps(path)
    body = body_paragraphs(maps["document"])
    table = maps["tables"]["tables"][0]
    return [
        {"find": "사업별 예산", "replace": "사업별 세부 예산", "all": True},
        {"table": table["locator"], "row": 4, "col": 1, "text": "650"},
        {"after": body[-1]["locator"], "insert": "이상."},
        {"at": body[1]["locator"], "memo": "단위 확인 필요"},
    ]


def test_classify_edits_splits_four_kinds_and_rejects_unknown_shape():
    buckets = classify_edits([
        {"find": "a", "replace": "b"},
        {"table": "t", "row": 0, "col": 0, "text": "x"},
        {"at": "p", "text": "y"},
        {"after": "p", "insert": "z"},
        {"delete": "p"},
        {"at": "p", "memo": "m"},
    ])
    assert [len(buckets[k]) for k in ("text", "table", "paragraph", "memo")] == [1, 1, 3, 1]
    with pytest.raises(ValueError, match="UNKNOWN_EDIT_SHAPE"):
        classify_edits([{"nonsense": 1}])
    with pytest.raises(ValueError, match="EDITS_REQUIRED"):
        classify_edits([])


def test_preview_patch_reports_diff_without_writing():
    with tempfile.TemporaryDirectory() as tmp:
        path = build_budget_document(Path(tmp) / "budget.hwpx")
        before = path.read_bytes()
        outcome = preview_patch(path, _edits(path), validator=validate_package)
        assert path.read_bytes() == before
        assert outcome["phases"] == ["text", "table", "paragraph", "memo"]
        diff = outcome["diff"]
        assert diff["changed"] is True
        assert any("세부 예산" in change["after"] for change in diff["paragraph_changes"])
        assert any(cell["row"] == 4 and cell["col"] == 1 and cell["after"] == "650"
                   for cell in diff["cell_changes"])
        assert any(item["text"] == "이상." for item in diff["paragraphs_inserted"])
        assert outcome["verification"]["validation_ok"] is True
        assert outcome["verification"]["no_op"] is False


def test_apply_patch_commits_one_revision_with_all_four_phases():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_budget_document(Path(tmp) / "budget.hwpx"))
            edits = _edits(app.path(document_id))
            dry = payload(call_tool(app, "hwpx_patch", {
                "document_id": document_id, "revision": 1, "edits": edits, "dry_run": True,
            }))
            assert dry["dry_run"] is True and dry["applied"] is False
            assert dry["phases"] == ["text", "table", "paragraph", "memo"]
            assert app.docs[document_id]["revision"] == 1
            assert dry["plan_sha256"] == patch_plan_sha256(edits, 1)

            applied = call_tool(app, "hwpx_patch", {
                "document_id": document_id, "revision": 1, "edits": edits, "dry_run": False,
            })
            receipt = applied.structured_content
            assert receipt["workflow"] == "hwpx_patch"
            assert receipt["revision"] == 2
            assert receipt["extra"]["plan_sha256"] == dry["plan_sha256"]
            assert receipt["extra"]["phases"] == ["text", "table", "paragraph", "memo"]
            assert app.docs[document_id]["revision"] == 2

            maps = load_maps(app.path(document_id))
            assert "사업별 세부 예산" in maps["document"]["text"]
            assert "이상." in maps["document"]["text"]
            assert any(cell["text"] == "650" for cell in maps["tables"]["tables"][0]["cells"])
            assert "단위 확인 필요" in maps["document"]["text"]
        finally:
            app.close()


def test_failed_patch_rolls_back_everything():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_budget_document(Path(tmp) / "budget.hwpx"))
            before = app.path(document_id).read_bytes()
            edits = [
                {"find": "사업별 예산", "replace": "바뀜", "all": True},
                {"find": "존재하지 않는 문구", "replace": "x"},
            ]
            with pytest.raises(ToolError, match="TEXT_NOT_FOUND"):
                call_tool(app, "hwpx_patch", {
                    "document_id": document_id, "revision": 1, "edits": edits, "dry_run": False,
                })
            assert app.path(document_id).read_bytes() == before
            assert app.docs[document_id]["revision"] == 1
            # A failure in the table phase also discards the earlier text phase.
            with pytest.raises(ToolError, match="UNKNOWN_TABLE"):
                call_tool(app, "hwpx_patch", {
                    "document_id": document_id, "revision": 1, "dry_run": False,
                    "edits": [{"find": "사업별 예산", "replace": "바뀜", "all": True},
                              {"table": "tbl_missing", "row": 0, "col": 0, "text": "x"}],
                })
            assert app.path(document_id).read_bytes() == before
            assert app.docs[document_id]["revision"] == 1
        finally:
            app.close()


def test_stale_revision_and_noop_patch_are_handled():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_budget_document(Path(tmp) / "budget.hwpx"))
            with pytest.raises(ToolError, match="Stale revision"):
                call_tool(app, "hwpx_patch", {
                    "document_id": document_id, "revision": 7, "dry_run": True,
                    "edits": [{"find": "사업별 예산", "replace": "x", "all": True}],
                })
            noop = payload(call_tool(app, "hwpx_patch", {
                "document_id": document_id, "revision": 1, "dry_run": False,
                "edits": [{"find": "사업별 예산", "replace": "사업별 예산", "all": True}],
            }))
            assert noop["applied"] is False and noop["no_op"] is True
            assert app.docs[document_id]["revision"] == 1
        finally:
            app.close()


def test_candidate_helper_rejects_empty_edits_before_copying():
    with tempfile.TemporaryDirectory() as tmp:
        path = build_budget_document(Path(tmp) / "budget.hwpx")
        with pytest.raises(ValueError, match="EDITS_REQUIRED"):
            apply_patch_to_candidate(path, [])
