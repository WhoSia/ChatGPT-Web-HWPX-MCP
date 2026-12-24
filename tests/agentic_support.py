"""Shared fixtures and an in-memory app double for the agentic HWPX tests.

The fixtures are real HWPX packages built with python-hwpx so every test runs
the same document maps and atomic edit engines the server uses. The app double
keeps revision/metadata semantics in memory and never touches PostgreSQL.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from hwpx import HwpxDocument
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from hwpx_mcp.document.p24_inline import apply_inline_edits_atomic
from hwpx_mcp.document.p28_tables import apply_table_edits_atomic
from hwpx_mcp.interfaces.compact_agentic import register_agentic_prompts, register_agentic_tools

REQUIRED_ENTRIES = (
    "mimetype",
    "version.xml",
    "Contents/content.hpf",
    "Contents/header.xml",
    "Contents/section0.xml",
    "META-INF/container.xml",
)


def _body(document, text: str):
    return document.add_paragraph(text, style=0, para_pr_id_ref=0, char_pr_id_ref=0)


def build_messy_document(path: Path) -> Path:
    """A document with lint problems of every kind this module checks."""
    document = HwpxDocument.new()
    _body(document, "2026년 사업 계획서")
    document.add_heading("제1장 총칙", level=1)
    _body(document, "1. 목적")
    _body(document, "이 사업은  지역 주민을  위한 것이다. ")
    _body(document, "2. 사업 개요")
    _body(document, "3. 추진 일정")
    _body(document, "4. 예산")
    _body(document, "6. 기대 효과")
    _body(document, "사업 기간: 2026-03-01 ~ 2026-04-30 / 제출일: 2026.5.3")
    _body(document, "만료일: 2026-13-45")
    _body(document, "예산을 할려고 몇일 동안 준비하였다. 역활 분담 필요.")
    _body(document, "담당자: {{담당자}} / 연락처: ○○○")
    _body(document, "□ 확인 완료   □ 미확인")
    table = document.add_table(rows=4, cols=2)
    rows = [("항목", "금액"), ("인건비", "1,000"), ("재료비", ""), ("합계", "2,500")]
    for row_index, (left, right) in enumerate(rows):
        table.set_cell_text(row_index, 0, left)
        table.set_cell_text(row_index, 1, right)
    document.save_to_path(str(path))
    document.close()
    return path


def build_form_document(path: Path) -> Path:
    """A form with labeled cells, label lines, checkboxes, placeholder and a native field."""
    document = HwpxDocument.new()
    _body(document, "참가 신청서")
    table = document.add_table(rows=4, cols=2)
    for row_index, label in enumerate(("성명 (필수)", "생년월일", "연락처", "이메일")):
        table.set_cell_text(row_index, 0, label)
        table.set_cell_text(row_index, 1, "")
    _body(document, "소속:")
    _body(document, "금액:")
    _body(document, "동의 여부: □ 동의 □ 미동의")
    _body(document, "비고: {{비고}}")
    holder = _body(document, "담당자: ")
    document.fields.add("담당자", prompt="", paragraph=holder)
    document.save_to_path(str(path))
    document.close()
    return path


def build_field_document(path: Path) -> Path:
    """A form whose two blanks are native click-here fields."""
    document = HwpxDocument.new()
    _body(document, "신청서")
    name_holder = _body(document, "성명: ")
    document.fields.add("이름", prompt="성명을 입력하세요", paragraph=name_holder)
    org_holder = _body(document, "소속: ")
    document.fields.add("소속", prompt="", paragraph=org_holder)
    document.save_to_path(str(path))
    document.close()
    return path


def build_budget_document(path: Path) -> Path:
    """Two tables: one for totals/sort (with 합계 row) and one for Markdown fill."""
    document = HwpxDocument.new()
    document.add_heading("제1장 예산", level=1)
    _body(document, "사업별 예산은 다음과 같다.")
    budget = document.add_table(rows=5, cols=2)
    for row_index, (label, amount) in enumerate(
        [("구분", "금액"), ("나항목", "300"), ("다항목", "100"), ("가항목", "200"), ("합계", "600")]
    ):
        budget.set_cell_text(row_index, 0, label)
        budget.set_cell_text(row_index, 1, amount)
    _body(document, "분기별 실적은 아래 표에 적는다.")
    quarterly = document.add_table(rows=3, cols=3)
    for row_index, row in enumerate([("구분", "1분기", "2분기"), ("매출", "", ""), ("비용", "", "")]):
        for col_index, value in enumerate(row):
            quarterly.set_cell_text(row_index, col_index, value)
    document.save_to_path(str(path))
    document.close()
    return path


def build_report_pair(directory: Path) -> tuple[Path, Path]:
    """Two versions of a short report: changed, added and removed paragraphs plus a table edit."""
    v1 = directory / "report_v1.hwpx"
    v2 = directory / "report_v2.hwpx"

    def build(path: Path, version: str) -> None:
        document = HwpxDocument.new()
        _body(document, "2026년 추진 보고서")
        document.add_heading("제1장 추진 배경", level=1)
        _body(document, "지역 주민의 의견을 수렴하였다.")
        if version == "v1":
            _body(document, "기존 사업은 2025년에 시작하였다.")
            _body(document, "이 문단은 v2에서 삭제된다.")
        else:
            _body(document, "기존 사업은 2025년 3월에 시작하였다.")
            _body(document, "추가로 온라인 설문을 진행하였다.")
        document.add_heading("제2장 사업 내용", level=1)
        _body(document, "사업 내용은 다음 표와 같다.")
        table = document.add_table(rows=2, cols=2)
        cells = [("항목", "값"), ("예산", "1,000" if version == "v1" else "1,500")]
        for row_index, (left, right) in enumerate(cells):
            table.set_cell_text(row_index, 0, left)
            table.set_cell_text(row_index, 1, right)
        document.save_to_path(str(path))
        document.close()

    build(v1, "v1")
    build(v2, "v2")
    return v1, v2


class _Core:
    def __init__(self, workdir: Path):
        self.mcp = MCPServer("agentic-test")
        self.OBJECT_DIR = workdir

    def _utc_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def validate_hwpx_package(self, path: Path, *, ingress: bool = False) -> dict:
        return validate_package(path)


def validate_package(path: Path) -> dict:
    """Lightweight package check mirroring the server validator's contract."""
    candidate = Path(path)
    with zipfile.ZipFile(candidate, "r") as archive:
        names = set(archive.namelist())
        missing = [name for name in REQUIRED_ENTRIES if name not in names]
        if missing:
            raise ValueError(f"missing entries: {missing}")
        for name in names:
            if name.lower().endswith(".xml"):
                ElementTree.fromstring(archive.read(name))
    raw = candidate.read_bytes()
    return {"valid": True, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


class FakeApp:
    """Server_p2 stand-in: same revision/metadata/delivery contract, memory only."""

    def __init__(self, workdir: Path | None = None):
        self._tmp = None
        if workdir is None:
            self._tmp = tempfile.TemporaryDirectory()
            workdir = Path(self._tmp.name)
        self.core = _Core(Path(workdir))
        self.docs: dict[str, dict] = {}
        self._counter = 0
        register_agentic_tools(self)
        register_agentic_prompts(self.core.mcp)

    def close(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()

    def add_document(self, source: Path, *, metadata: dict | None = None) -> str:
        self._counter += 1
        document_id = "doc_" + f"{self._counter:04d}" + "z" * 20
        path = self.path(document_id)
        path.write_bytes(Path(source).read_bytes())
        self.docs[document_id] = {
            "revision": 1,
            "source": "existing-ingress",
            "filename": Path(source).name,
            "owner_subject": "owner",
            **(metadata or {}),
        }
        return document_id

    def path(self, document_id: str) -> Path:
        return self.core.OBJECT_DIR / f"{document_id}.hwpx"

    def _owned_document(self, document_id: str):
        if document_id not in self.docs:
            raise FileNotFoundError("Unknown document_id")
        return self.docs[document_id], self.path(document_id)

    def _refresh_metadata(self, document_id: str, metadata: dict, validation: dict, *maps, **named):
        metadata["sha256"] = validation["sha256"]
        metadata["bytes"] = validation["bytes"]
        self.docs[document_id] = metadata
        return metadata

    def _delivery_after_commit(self, document_id: str, revision: int, link_ttl: int, workflow: str, extra=None):
        payload = {
            "document_id": document_id,
            "revision": revision,
            "workflow": workflow,
            "download_url": f"https://example.invalid/download/{document_id}/{revision}",
            "sha256": (extra or {}).get("sha256"),
            "extra": extra or {},
        }
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
            structuredContent=payload,
        )

    def apply_inline_edits(self, document_id: str, expected_revision: int, operations: list[dict], lease_token: str = ""):
        metadata, path = self._owned_document(document_id)
        current = int(metadata["revision"])
        transaction = apply_inline_edits_atomic(
            path, operations, expected_revision=int(expected_revision), current_revision=current,
            validator=self.core.validate_hwpx_package,
        )
        metadata["revision"] = current + 1
        self.core.validate_hwpx_package(path)
        return {"ok": True, "revision_after": int(metadata["revision"]), "transaction": transaction}

    def apply_table_edits(self, document_id: str, expected_revision: int, operations: list[dict], lease_token: str = ""):
        metadata, path = self._owned_document(document_id)
        current = int(metadata["revision"])
        transaction = apply_table_edits_atomic(
            path, operations, expected_revision=int(expected_revision), current_revision=current,
            validator=self.core.validate_hwpx_package,
        )
        metadata["revision"] = current + 1
        self.core.validate_hwpx_package(path)
        return {"ok": True, "revision_after": int(metadata["revision"]), "transaction": transaction}


def call_tool(app: FakeApp, name: str, arguments: dict) -> CallToolResult:
    return asyncio.run(app.core.mcp.call_tool(name, arguments))


def payload(result: CallToolResult) -> dict:
    """Parse the JSON a dict-returning tool put in its text content."""
    try:
        return json.loads(result.content[0].text)
    except (ValueError, IndexError):
        return {}
