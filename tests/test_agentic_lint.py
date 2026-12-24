from __future__ import annotations

import io
import shutil
import tempfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from agentic_support import FakeApp, build_messy_document, call_tool, payload
from hwpx import HwpxDocument
from hwpx_mcp.agentic.lint import lint_document, plan_autofix_operations
from hwpx_mcp.agentic.maps import load_maps
from hwpx_mcp.document.p24_inline import apply_inline_edits_atomic


def _codes(report: dict) -> list[str]:
    return [finding["code"] for finding in report["findings"]]


def test_lint_reports_the_expected_findings_without_errors_of_its_own():
    with tempfile.TemporaryDirectory() as tmp:
        path = build_messy_document(Path(tmp) / "messy.hwpx")
        report = lint_document(path)
        codes = set(_codes(report))
        assert {"INVALID_DATE", "NUMBERING_GAP", "UNFILLED_PLACEHOLDER", "PLACEHOLDER_CIRCLES",
                "TYPO_SUSPECTED", "DATE_FORMAT_MIXED", "EMPTY_TABLE_CELLS",
                "WHITESPACE_MULTI", "WHITESPACE_TRAILING"} <= codes
        assert report["counts"]["error"] == 1  # only the impossible date
        assert not report["clean"]
        typo = next(f for f in report["findings"] if f["code"] == "TYPO_SUSPECTED")
        assert typo["autofix"] is True and typo["range"] and typo["replacement"]
        gap = next(f for f in report["findings"] if f["code"] == "NUMBERING_GAP")
        assert (gap["expected"], gap["found"]) == (5, 6)
        date_finding = next(f for f in report["findings"] if f["code"] == "DATE_FORMAT_MIXED")
        assert date_finding["formats"] == {"YYYY-MM-DD": 3, "YYYY.MM.DD": 1}


def test_check_filter_limits_findings_and_rejects_unknown_checks():
    with tempfile.TemporaryDirectory() as tmp:
        path = build_messy_document(Path(tmp) / "messy.hwpx")
        only = lint_document(path, checks=["placeholders"])
        assert {f["check"] for f in only["findings"]} == {"placeholders"}
        assert only["checks_run"] == ["placeholders"]
        with pytest.raises(ValueError, match="UNKNOWN_LINT_CHECK"):
            lint_document(path, checks=["nope"])


def test_broken_xml_and_missing_required_entry_are_package_errors():
    with tempfile.TemporaryDirectory() as tmp:
        source = build_messy_document(Path(tmp) / "messy.hwpx")
        maps = load_maps(source)
        broken = Path(tmp) / "broken.hwpx"
        shutil.copyfile(source, broken)
        with zipfile.ZipFile(source) as src, zipfile.ZipFile(broken, "w") as dst:
            for info in src.infolist():
                payload_bytes = src.read(info.filename)
                if info.filename == "Contents/section0.xml":
                    payload_bytes = b"<hs:sec><hp:p></hs:sec>"
                if info.filename == "version.xml":
                    continue
                dst.writestr(info, payload_bytes)
        report = lint_document(broken, maps, checks=["package"])
        assert {"XML_BROKEN", "REQUIRED_ENTRY_MISSING"} <= set(_codes(report))


def test_missing_font_reference_and_missing_media_are_reported():
    with tempfile.TemporaryDirectory() as tmp:
        image_buffer = io.BytesIO()
        Image.new("RGB", (8, 8), "white").save(image_buffer, format="PNG")
        document = HwpxDocument.new()
        document.add_paragraph("사진 첨부")
        document.add_picture(image_buffer.getvalue(), "PNG")
        good = Path(tmp) / "picture.hwpx"
        document.save_to_path(str(good))
        document.close()
        assert [f for f in lint_document(good, checks=["media", "fonts"])["findings"] if f["severity"] == "error"] == []

        without_media = Path(tmp) / "no_media.hwpx"
        with zipfile.ZipFile(good) as src, zipfile.ZipFile(without_media, "w") as dst:
            for info in src.infolist():
                if info.filename.startswith("BinData/"):
                    continue
                dst.writestr(info, src.read(info.filename))
        media = lint_document(without_media, checks=["media"])
        assert any(f["code"] == "MEDIA_FILE_MISSING" and f["ref"] == "BIN0001" for f in media["findings"])

        bad_font = Path(tmp) / "bad_font.hwpx"
        with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad_font, "w") as dst:
            for info in src.infolist():
                data = src.read(info.filename)
                if info.filename == "Contents/header.xml":
                    text = data.decode("utf-8")
                    text = text.replace('hangul="1"', 'hangul="9"', 1)
                    data = text.encode("utf-8")
                dst.writestr(info, data)
        fonts = lint_document(bad_font, checks=["fonts"])
        assert any(f["code"] == "FONT_REF_MISSING" and f["font_id"] == "9" for f in fonts["findings"])


def test_autofix_operations_apply_and_clear_safe_findings():
    with tempfile.TemporaryDirectory() as tmp:
        path = build_messy_document(Path(tmp) / "messy.hwpx")
        maps = load_maps(path)
        plan = plan_autofix_operations(maps)
        assert plan["operation_count"] == 7
        result = apply_inline_edits_atomic(
            path, plan["operations"], expected_revision=1, current_revision=1,
        )
        assert result["inline_text_changed"]
        after = lint_document(path)
        codes = _codes(after)
        assert "TYPO_SUSPECTED" not in codes
        assert "WHITESPACE_MULTI" not in codes and "WHITESPACE_TRAILING" not in codes
        # Non-autofix findings remain for the author.
        assert "INVALID_DATE" in codes and "UNFILLED_PLACEHOLDER" in codes
        text = after_text(path)
        assert "하려고" in text and "며칠" in text and "역할" in text
        assert "  " not in text.split("사업 기간")[0]


def after_text(path: Path) -> str:
    return load_maps(path)["document"]["text"]


def test_lint_tool_is_read_only_by_default_and_commits_only_with_fix():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_messy_document(Path(tmp) / "messy.hwpx"))
            before = app.path(document_id).read_bytes()
            report = payload(call_tool(app, "hwpx_lint", {"document_id": document_id, "checks": "typos,whitespace"}))
            assert report["fixed"] is False
            assert app.docs[document_id]["revision"] == 1
            assert app.path(document_id).read_bytes() == before

            fixed = call_tool(app, "hwpx_lint", {"document_id": document_id, "checks": "typos,whitespace", "fix": True})
            result = fixed.structured_content
            assert result["workflow"] == "hwpx_lint"
            assert result["revision"] == 2
            assert result["extra"]["fixes_applied"] >= 7
            assert result["extra"]["findings_after"]["warning"] == 0
            assert "document_id=" in fixed.content[-1].text
            assert app.docs[document_id]["revision"] == 2
            assert "하려고" in after_text(app.path(document_id))
        finally:
            app.close()
