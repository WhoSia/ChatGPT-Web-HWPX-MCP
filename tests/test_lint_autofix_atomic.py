"""More than one chunk of fixes must land as one revision, or not at all."""
from __future__ import annotations

from pathlib import Path

import pytest
from hwpx import HwpxDocument
from mcp.server.mcpserver.exceptions import ToolError

from agentic_support import FakeApp, call_tool
from hwpx_mcp.interfaces import compact_agentic


def _app_with_many_typos(tmp_path: Path):
    document = HwpxDocument.new()
    document.add_paragraph(" ".join(["몇일"] * 150))
    source = tmp_path / "typos.hwpx"
    document.save_to_path(str(source))
    app = FakeApp()
    return app, app.add_document(source)


def test_every_fix_lands_in_a_single_new_revision(tmp_path):
    app, document_id = _app_with_many_typos(tmp_path)
    call_tool(app, "hwpx_lint", {"document_id": document_id, "fix": True})
    text = " ".join(p.text for p in HwpxDocument.open(str(app.path(document_id))).paragraphs)
    assert "몇일" not in text and text.count("며칠") == 150
    assert app.docs[document_id]["revision"] == 2


def test_a_failing_later_chunk_changes_nothing(tmp_path, monkeypatch):
    app, document_id = _app_with_many_typos(tmp_path)
    before = app.path(document_id).read_bytes()
    real, calls = compact_agentic.apply_inline_edits_atomic, []

    def fail_second(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise ValueError("boom")
        return real(*args, **kwargs)

    monkeypatch.setattr(compact_agentic, "apply_inline_edits_atomic", fail_second)
    with pytest.raises(ToolError):
        call_tool(app, "hwpx_lint", {"document_id": document_id, "fix": True})
    assert app.path(document_id).read_bytes() == before
    assert app.docs[document_id]["revision"] == 1
    assert list(app.path(document_id).parent.glob("*.agentic-*")) == []
