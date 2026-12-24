from __future__ import annotations

import tempfile
from pathlib import Path

from agentic_support import (
    FakeApp,
    build_field_document,
    build_form_document,
    call_tool,
    payload,
)
from hwpx_mcp.agentic.form_schema import (
    discover_form_schema,
    guess_field_type,
    native_fields_from_path,
    validate_form_values,
)
from hwpx_mcp.agentic.maps import load_maps


def test_guess_field_type_covers_korean_form_labels():
    assert guess_field_type("연락처") == "phone"
    assert guess_field_type("생년월일") == "date"
    assert guess_field_type("이메일") == "email"
    assert guess_field_type("사업비 금액") == "money"
    assert guess_field_type("신청 인원") == "integer"
    assert guess_field_type("사업자등록번호") == "business_number"
    assert guess_field_type("서명") == "signature"
    assert guess_field_type("동의", kind="checkbox") == "checkbox"
    assert guess_field_type("기타") == "text"


def test_schema_discovery_types_required_and_native_field_merge():
    with tempfile.TemporaryDirectory() as tmp:
        path = build_form_document(Path(tmp) / "form.hwpx")
        maps = load_maps(path)
        schema = discover_form_schema(maps, native_fields=native_fields_from_path(path))
        by_key = {field["key"]: field for field in schema["fields"]}
        assert by_key["성명 (필수)"]["field_type"] == "person_name"
        assert by_key["성명 (필수)"]["required"] is True
        assert by_key["생년월일"]["field_type"] == "date"
        assert by_key["연락처"]["field_type"] == "phone"
        assert by_key["이메일"]["field_type"] == "email"
        assert by_key["소속"]["field_type"] == "organization"
        assert by_key["금액"]["field_type"] == "money"
        assert by_key["동의"]["field_type"] == "checkbox"
        assert by_key["미동의"]["field_type"] == "checkbox"
        assert by_key["비고"]["kind"] == "placeholder"
        # The native click-here field named 담당자 replaces the "담당자:" line blank once.
        assert by_key["담당자"]["kind"] == "field"
        assert by_key["담당자"]["field_id"]
        assert [k for k in by_key if k.startswith("담당자")] == ["담당자"]
        assert "성명 (필수)" in schema["json_schema"]["required"]
        assert schema["json_schema"]["properties"]["동의"]["type"] == "boolean"
        assert schema["json_schema"]["properties"]["생년월일"]["pattern"]


def test_validation_gate_reports_format_unknown_boolean_and_missing_required():
    with tempfile.TemporaryDirectory() as tmp:
        path = build_form_document(Path(tmp) / "form.hwpx")
        maps = load_maps(path)
        schema = discover_form_schema(maps, native_fields=native_fields_from_path(path))
        gate = validate_form_values(
            schema,
            {
                "성명 (필수)": "홍길동",
                "생년월일": "2026/13/40",
                "연락처": "전화번호없음",
                "이메일": "not-an-email",
                "금액": "많이",
                "동의": "maybe",
                "없는항목": "x",
            },
            strict=True,
        )
        assert gate["ok"] is False
        codes = {(e["key"], e["code"]) for e in gate["errors"]}
        assert ("생년월일", "INVALID_FORMAT") in codes
        assert ("연락처", "INVALID_FORMAT") in codes
        assert ("이메일", "INVALID_FORMAT") in codes
        assert ("금액", "INVALID_FORMAT") in codes
        assert ("동의", "INVALID_BOOLEAN") in codes
        assert ("없는항목", "UNKNOWN_FIELD") in codes

        missing = validate_form_values(schema, {"연락처": "010-1234-5678"}, strict=True)
        assert ("성명 (필수)", "MISSING_REQUIRED") in {(e["key"], e["code"]) for e in missing["errors"]}
        lenient = validate_form_values(schema, {"연락처": "010-1234-5678"}, strict=False)
        assert lenient["ok"] is True
        assert lenient["warnings"][0]["code"] == "UNFILLED_FIELDS"


def test_fill_form_rejects_bad_values_and_changes_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_form_document(Path(tmp) / "form.hwpx"))
            before = app.path(document_id).read_bytes()
            result = payload(call_tool(app, "hwpx_fill_form", {
                "document_id": document_id, "revision": 1,
                "values": {"성명 (필수)": "홍길동", "생년월일": "잘못된날짜"},
            }))
            assert result["ok"] is False and result["applied"] is False
            assert any(e["code"] == "INVALID_FORMAT" for e in result["errors"])
            assert app.docs[document_id]["revision"] == 1
            assert app.path(document_id).read_bytes() == before
        finally:
            app.close()


def test_fill_form_commits_all_kinds_and_verifies_values():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_form_document(Path(tmp) / "form.hwpx"))
            schema = payload(call_tool(app, "hwpx_form_schema", {"document_id": document_id}))
            assert schema["field_count"] >= 10
            assert "담당자" in {field["key"] for field in schema["fields"]}

            values = {
                "성명 (필수)": "홍길동",
                "생년월일": "2008-05-14",
                "연락처": "010-1234-5678",
                "이메일": "hong@example.com",
                "소속": "한국고등학교",
                "금액": "1,000원",
                "동의": True,
                "비고": "없음",
                "담당자": "김철수",
            }
            result = call_tool(app, "hwpx_fill_form", {
                "document_id": document_id, "revision": 1, "values": values,
            })
            receipt = result.structured_content
            assert receipt["workflow"] == "hwpx_fill_form"
            assert receipt["revision"] == 2
            assert receipt["extra"]["verified"] is True
            assert set(receipt["extra"]["verified_keys"]) == set(values)
            assert app.docs[document_id]["revision"] == 2

            maps = load_maps(app.path(document_id))
            text = maps["document"]["text"]
            assert "소속: 한국고등학교" in text
            assert "금액: 1,000원" in text
            assert "비고: 없음" in text
            assert "■ 동의" in text
            assert "담당자: 김철수" in text
            cells = {c["text"] for c in maps["tables"]["tables"][0]["cells"]}
            assert {"홍길동", "2008-05-14", "010-1234-5678", "hong@example.com"} <= cells
        finally:
            app.close()


def test_fill_form_noop_and_missing_required_do_not_commit():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_form_document(Path(tmp) / "form.hwpx"))
            before = app.path(document_id).read_bytes()
            missing = payload(call_tool(app, "hwpx_fill_form", {
                "document_id": document_id, "revision": 1, "values": {"연락처": "010-1234-5678"},
            }))
            assert missing["ok"] is False
            assert any(e["code"] == "MISSING_REQUIRED" for e in missing["errors"])
            noop = payload(call_tool(app, "hwpx_fill_form", {
                "document_id": document_id, "revision": 1, "values": {"동의": False}, "strict": False,
            }))
            assert noop["ok"] is False and "NOTHING_TO_FILL" in noop["hint"]
            assert app.docs[document_id]["revision"] == 1
            assert app.path(document_id).read_bytes() == before
        finally:
            app.close()


def test_native_click_here_fields_are_discovered_and_filled():
    with tempfile.TemporaryDirectory() as tmp:
        app = FakeApp(Path(tmp))
        try:
            document_id = app.add_document(build_field_document(Path(tmp) / "fields.hwpx"))
            schema = payload(call_tool(app, "hwpx_form_schema", {"document_id": document_id}))
            by_key = {field["key"]: field for field in schema["fields"]}
            assert by_key["이름"]["kind"] == "field"
            assert by_key["소속"]["kind"] == "field"
            assert by_key["이름"]["field_type"] == "person_name"

            result = call_tool(app, "hwpx_fill_form", {
                "document_id": document_id, "revision": 1,
                "values": {"이름": "홍길동", "소속": "한국고등학교"},
            })
            receipt = result.structured_content
            assert receipt["revision"] == 2
            assert receipt["extra"]["verified"] is True
            text = load_maps(app.path(document_id))["document"]["text"]
            assert "성명: 홍길동" in text and "소속: 한국고등학교" in text
        finally:
            app.close()
