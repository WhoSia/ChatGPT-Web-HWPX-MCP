"""Form schema discovery and value gates for Korean HWPX forms.

Builds on the existing blank finder (cells beside labels, ``label:`` lines,
``{{placeholders}}``, □ boxes) and adds native click-here fields, guessed field
types/constraints, a JSON-Schema-like description, and a validation gate that
rejects wrong formats or missing required entries before any edit is committed.
"""
from __future__ import annotations

import re
from pathlib import Path

from hwpx_mcp.forms.blanks import find_blanks

_TYPE_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("email", re.compile(r"이메일|메일|e-?mail", re.IGNORECASE)),
    ("phone", re.compile(r"전화|연락처|휴대폰|핸드폰|tel|phone|mobile", re.IGNORECASE)),
    ("business_number", re.compile(r"사업자\s*(?:등록)?\s*번호|법인\s*번호")),
    ("postal_code", re.compile(r"우편\s*번호|우편번호")),
    ("account", re.compile(r"계좌\s*번호|계좌")),
    ("date", re.compile(r"생년\s*월일|생일|일자|날짜|일시|기간|기한|마감일|date", re.IGNORECASE)),
    ("time", re.compile(r"시간|시각|시\s*분|time", re.IGNORECASE)),
    ("signature", re.compile(r"서명|인감|날인|도장|signature", re.IGNORECASE)),
    ("address", re.compile(r"주소|소재지|거주지|address", re.IGNORECASE)),
    ("person_name", re.compile(r"성명|이름|성함|대표자|담당자|신청인|작성자|연락\s*책임자|name", re.IGNORECASE)),
    ("organization", re.compile(r"기관|부서|소속|회사|학교|업체|단체|기관명|organization", re.IGNORECASE)),
    ("money", re.compile(r"금액|예산|비용|단가|총액|합계|계\s*$|₩|원\)|won|price|amount|budget", re.IGNORECASE)),
    ("integer", re.compile(r"인원|수량|개수|건수|명수|학년|반|차시|회차|count|qty|quantity", re.IGNORECASE)),
    ("long_text", re.compile(r"사유|내용|비고|의견|목적|계획|설명|특기|remark|memo|detail", re.IGNORECASE)),
]

_FORMATS: dict[str, dict] = {
    "person_name": {"pattern": r"^[가-힣A-Za-z][가-힣A-Za-z .·-]{0,39}$", "description": "이름 (2~40자)", "max_length": 40},
    "organization": {"pattern": r"^\S.{0,79}$", "description": "기관·소속명", "max_length": 80},
    "date": {"pattern": r"^(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일)$",
             "description": "YYYY-MM-DD / YYYY.MM.DD / YYYY년 M월 D일", "max_length": 20},
    "time": {"pattern": r"^\d{1,2}:\d{2}(?:\s*[~-]\s*\d{1,2}:\d{2})?$", "description": "HH:MM", "max_length": 20},
    "phone": {"pattern": r"^[0-9+()\- ]{7,20}$", "description": "전화번호 (숫자·하이픈)", "max_length": 20},
    "email": {"pattern": r"^[^@\s]+@[^@\s]+\.[^@\s]+$", "description": "이메일 주소", "max_length": 60},
    "business_number": {"pattern": r"^\d{3}-?\d{2}-?\d{5}$", "description": "사업자등록번호 (000-00-00000)", "max_length": 12},
    "postal_code": {"pattern": r"^\d{5}$", "description": "우편번호 5자리", "max_length": 5},
    "account": {"pattern": r"^[0-9\- ]{6,25}$", "description": "계좌번호", "max_length": 25},
    "address": {"pattern": r"^\S.{0,119}$", "description": "주소", "max_length": 120},
    "money": {"pattern": r"^[\d,]+(?:\.\d+)?\s*(?:원|만원|천원)?$", "description": "금액 (숫자, 쉼표, 원)", "max_length": 20},
    "integer": {"pattern": r"^\d{1,9}\s*(?:명|개|건|회|일|차시|학년|반)?$", "description": "정수", "max_length": 12},
    "long_text": {"pattern": None, "description": "여러 줄 서술", "max_length": 1000},
    "text": {"pattern": None, "description": "일반 텍스트", "max_length": 200},
    "signature": {"pattern": None, "description": "서명/날인 (성명 텍스트로 입력)", "max_length": 40},
    "checkbox": {"pattern": None, "description": "□ 칸 선택 (true/false)", "max_length": 0},
}

_TRUE_WORDS = {"true", "1", "y", "yes", "checked", "v", "■", "✓", "예", "네", "선택", "t"}
_FALSE_WORDS = {"false", "0", "n", "no", "unchecked", "", "아니오", "아니요", "f", "해제"}
_REQUIRED_HINT = re.compile(r"\*|필수|반드시|required", re.IGNORECASE)


def guess_field_type(label: str, *, kind: str = "") -> str:
    if kind == "checkbox":
        return "checkbox"
    text = str(label or "")
    for field_type, pattern in _TYPE_RULES:
        if pattern.search(text):
            return field_type
    return "text"


def _unique_key(base: str, seen: dict[str, int]) -> str:
    base = (base or "field").strip() or "field"
    seen[base] = seen.get(base, 0) + 1
    return base if seen[base] == 1 else f"{base}#{seen[base]}"


def native_fields_from_path(path: Path) -> list[dict]:
    """Read native click-here fields with python-hwpx (names, current values)."""
    from hwpx import HwpxDocument

    document = HwpxDocument.open(str(path))
    try:
        fields = []
        for field in document.fields.all:
            fields.append(
                {
                    "name": str(getattr(field, "name", "") or ""),
                    "value": str(getattr(field, "value", "") or ""),
                    "placeholder": bool(getattr(field, "is_placeholder", False)),
                    "field_type": str(getattr(field, "field_type", "") or ""),
                    "field_id": str(getattr(field, "field_id", "") or ""),
                    "prompt": str(getattr(field, "prompt", "") or ""),
                }
            )
        return fields
    finally:
        document.close()


def discover_form_schema(maps: dict, *, native_fields: list[dict] | None = None, include_filled: bool = False) -> dict:
    """Return fillable fields with guessed types plus a JSON Schema description.

    ``maps`` is the load_maps() result. ``native_fields`` comes from
    :func:`native_fields_from_path` (or a list in the same shape).
    """
    inline_paragraphs = maps["inline"].get("paragraphs", [])
    tables = maps["tables"].get("tables", [])
    blanks = find_blanks(tables, inline_paragraphs)

    fields: list[dict] = []
    seen: dict[str, int] = {}
    covered_targets: set[tuple[str, int, int]] = set()
    for blank in blanks:
        key = _unique_key(blank["key"], seen)
        field_type = guess_field_type(blank["key"] + " " + str(blank.get("near") or ""), kind=blank["kind"])
        spec = _FORMATS.get(field_type, _FORMATS["text"])
        covered_targets.add((blank["target"], int(blank.get("start", -1)), int(blank.get("end", -1))))
        fields.append(
            {
                "key": key,
                "kind": blank["kind"],
                "field_type": field_type,
                "required": bool(_REQUIRED_HINT.search(str(blank.get("near") or "") + " " + blank["key"])),
                "target": blank["target"],
                "start": blank.get("start"),
                "end": blank.get("end"),
                "current_value": "",
                **({"table": blank["table"]} if blank.get("table") else {}),
                **({"near": blank.get("near")} if blank.get("near") else {}),
                "format": spec["description"],
                **({"pattern": spec["pattern"]} if spec.get("pattern") else {}),
                "max_length": spec["max_length"],
            }
        )

    fixed = {(f["target"], f.get("start"), f.get("end")) for f in fields}
    for native in native_fields or []:
        name = native.get("name") or f"field{len(fields) + 1}"
        paragraph = next(
            (p for p in inline_paragraphs if any(f.get("name") == native.get("name") for f in p.get("fields", []))),
            None,
        )
        span = None
        if paragraph is not None:
            span = next((f for f in paragraph.get("fields", []) if f.get("name") == native.get("name")), None)

        def _norm_key(value: str) -> str:
            return "".join(str(value).split()).rstrip("#0123456789")

        # A `label:` line in the same paragraph already named this click-here field:
        # describe it once as the native field instead of adding a duplicate blank.
        twin = next(
            (
                f for f in fields
                if f["kind"] == "line" and paragraph is not None and f["target"] == paragraph["locator"]
                and _norm_key(f["key"]) == _norm_key(name)
            ),
            None,
        )
        if twin is not None:
            twin.update({
                "kind": "field",
                "target": None if paragraph is None else paragraph["locator"],
                "start": None if span is None else span.get("start"),
                "end": None if span is None else span.get("end"),
                "current_value": "" if native.get("placeholder") else str(native.get("value") or ""),
                "prompt": native.get("prompt") or "",
                "field_id": native.get("field_id") or "",
                "native_name": name,
            })
            continue
        if span is not None:
            marker = (paragraph["locator"], int(span.get("start", -1)), int(span.get("end", -1)))
            if marker in fixed:
                continue
            if any(t == paragraph["locator"] and s <= int(span.get("end", -1)) and int(span.get("start", -1)) <= e
                   for t, s, e in covered_targets):
                continue
        key = _unique_key(name, seen)
        field_type = guess_field_type(name + " " + str(native.get("prompt") or ""))
        spec = _FORMATS.get(field_type, _FORMATS["text"])
        fields.append(
            {
                "key": key,
                "kind": "field",
                "field_type": field_type,
                "required": bool(_REQUIRED_HINT.search(str(native.get("prompt") or ""))),
                "target": None if paragraph is None else paragraph["locator"],
                "start": None if span is None else span.get("start"),
                "end": None if span is None else span.get("end"),
                "current_value": "" if native.get("placeholder") else str(native.get("value") or ""),
                "prompt": native.get("prompt") or "",
                "field_id": native.get("field_id") or "",
                "native_name": name,
                "format": spec["description"],
                **({"pattern": spec["pattern"]} if spec.get("pattern") else {}),
                "max_length": spec["max_length"],
            }
        )

    if not include_filled:
        fields = [f for f in fields if not str(f.get("current_value") or "").strip() or f["kind"] == "field"]

    properties = {}
    for field in fields:
        prop: dict = {
            "type": "boolean" if field["field_type"] == "checkbox" else "string",
            "description": field["format"],
        }
        if field.get("pattern"):
            prop["pattern"] = field["pattern"]
        if field.get("max_length"):
            prop["maxLength"] = field["max_length"]
        properties[field["key"]] = prop
    required = [f["key"] for f in fields if f.get("required")]
    return {
        "field_count": len(fields),
        "fields": fields,
        "required": required,
        "json_schema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


def _valid_date_text(text: str) -> bool:
    import datetime as _dt

    match = re.fullmatch(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", text)
    if match is None:
        match = re.fullmatch(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일", text)
    if match is None:
        return False
    try:
        _dt.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        return True
    except ValueError:
        return False


def _normalize_choice(value) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUE_WORDS:
        return True
    if text in _FALSE_WORDS:
        return False
    return None


def validate_form_values(schema: dict, values: dict, *, strict: bool = True) -> dict:
    """Validate submitted values against a discovered form schema.

    Returns errors (unknown key, format mismatch, missing required) and the
    normalized values to hand to the fill planner.
    """
    fields = {f["key"]: f for f in schema.get("fields", [])}
    errors: list[dict] = []
    warnings: list[dict] = []
    normalized: dict = {}
    if not isinstance(values, dict):
        raise ValueError("VALUES_REQUIRED: values must be an object mapping field keys to text")
    for key, raw in values.items():
        field = fields.get(key)
        if field is None:
            hint = ", ".join(list(fields)[:25])
            errors.append({"key": key, "code": "UNKNOWN_FIELD", "message": f"폼에 없는 항목: {key} (가능: {hint})"})
            continue
        if raw is None:
            continue
        if field["field_type"] == "checkbox":
            choice = _normalize_choice(raw)
            if choice is None:
                errors.append({"key": key, "code": "INVALID_BOOLEAN", "message": f"{key}: true/false 값이 필요함"})
                continue
            normalized[key] = choice
            continue
        text = str(raw).strip()
        if text == "":
            continue
        max_length = int(field.get("max_length") or 0)
        if max_length and len(text) > max_length:
            errors.append({"key": key, "code": "TOO_LONG", "message": f"{key}: {max_length}자 이하 ({len(text)}자)"})
            continue
        pattern = field.get("pattern")
        if pattern and not re.fullmatch(pattern, text):
            errors.append({
                "key": key, "code": "INVALID_FORMAT",
                "message": f"{key}: 형식 불일치 — {field['format']} (입력: {text[:40]!r})",
            })
            continue
        if field["field_type"] == "date" and not _valid_date_text(text):
            errors.append({
                "key": key, "code": "INVALID_FORMAT",
                "message": f"{key}: 존재하지 않는 날짜 — {field['format']} (입력: {text[:40]!r})",
            })
            continue
        normalized[key] = text

    if strict:
        for field in schema.get("fields", []):
            if field.get("required") and not str(normalized.get(field["key"], "")).strip():
                if field["key"] not in normalized or field["field_type"] != "checkbox":
                    errors.append({
                        "key": field["key"], "code": "MISSING_REQUIRED",
                        "message": f"필수 항목 누락: {field['key']}",
                    })
    remaining = [
        f["key"] for f in schema.get("fields", [])
        if f["kind"] != "checkbox" and not str(f.get("current_value") or "").strip() and f["key"] not in normalized
    ]
    if remaining:
        warnings.append({
            "code": "UNFILLED_FIELDS",
            "message": f"채우지 않은 항목 {len(remaining)}개: {', '.join(remaining[:20])}",
            "keys": remaining[:60],
        })
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "values": normalized,
        "missing_required": [e["key"] for e in errors if e["code"] == "MISSING_REQUIRED"],
    }
