"""Masking identifiers in a document. Every number below is made up."""
from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path

import pytest

from agentic_support import FakeApp, call_tool, payload
from hwpx import HwpxDocument
from hwpx_mcp.agentic.pii import mask_pii, scan_pii

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is required")

RAW = ("900101-1234567", "010-1234-5678", "123-456-789012")


def _document() -> Path:
    document = HwpxDocument.new()
    document.add_paragraph(f"주민번호 {RAW[0]} 연락처 {RAW[1]}")
    table = document.add_table(2, 2)
    table.set_cell_text(0, 0, "항목")
    table.set_cell_text(0, 1, "값")
    table.set_cell_text(1, 0, "입금 계좌")
    table.set_cell_text(1, 1, RAW[2])
    path = Path(tempfile.mkdtemp()) / "pii.hwpx"
    document.save_to_path(path)
    return path


def _all_bytes(path: Path) -> bytes:
    with zipfile.ZipFile(path) as package:
        return b"".join(package.read(name) for name in package.namelist())


def test_scan_reports_masked_values_and_uses_the_cell_label():
    report = scan_pii(_document())
    assert report["by_kind"] == {"resident_id": 1, "phone": 1, "account": 1}
    assert not any(raw in str(report) for raw in RAW)


def test_mask_removes_every_copy_and_the_package_still_opens():
    source = _document()
    target = source.with_name("masked.hwpx")
    outcome = mask_pii(source, target)
    assert outcome == {"masked": 3, "rescan_total": 0, "residual_parts": []}
    assert not any(raw.encode() in _all_bytes(target) for raw in RAW)
    assert "010-****-5678" in HwpxDocument.open(target).text.plain()


def test_lint_tool_masks_only_with_fix():
    app = FakeApp()
    document_id = app.add_document(_document())
    preview = payload(call_tool(app, "hwpx_lint", {"document_id": document_id, "checks": "pii"}))
    assert preview["total"] == 3 and preview["revision"] == 1
    fixed = payload(call_tool(app, "hwpx_lint", {"document_id": document_id, "checks": "pii", "fix": True}))
    assert fixed["extra"]["masked"] == 3 and fixed["revision"] == 2
