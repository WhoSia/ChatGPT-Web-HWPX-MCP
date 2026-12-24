"""Document quality lint for HWPX packages.

Checks the package structure (zip/XML, required entries, font and media
references), unfinished placeholders, numbering continuity, date formats,
whitespace, a small set of common Korean misspellings, table hygiene and
outline structure. Every finding carries an address (paragraph locator or
table cell) that ``hwpx_edit`` / ``hwpx_patch`` can act on, and safe findings
carry an inline autofix operation.
"""
from __future__ import annotations

import datetime as _dt
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from hwpx_mcp.agentic.maps import load_maps

REQUIRED_ENTRIES = {
    "mimetype",
    "version.xml",
    "META-INF/container.xml",
    "Contents/content.hpf",
    "Contents/header.xml",
    "Contents/section0.xml",
}

ALL_CHECKS = (
    "package",
    "fonts",
    "media",
    "placeholders",
    "numbering",
    "dates",
    "whitespace",
    "typos",
    "tables",
    "structure",
)

MAX_FINDINGS = 200

_TYPO_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"할려고"), "하려고", "'할려고' → '하려고'"),
    (re.compile(r"될려고"), "되려고", "'될려고' → '되려고'"),
    (re.compile(r"됬"), "됐", "'됬' → '됐'"),
    (re.compile(r"몇일"), "며칠", "'몇일' → '며칠'"),
    (re.compile(r"오랫만"), "오랜만", "'오랫만' → '오랜만'"),
    (re.compile(r"오랬동안"), "오랫동안", "'오랬동안' → '오랫동안'"),
    (re.compile(r"금새"), "금세", "'금새' → '금세'"),
    (re.compile(r"역활"), "역할", "'역활' → '역할'"),
    (re.compile(r"웬지"), "왠지", "'웬지' → '와/왜' 구분: '왠지'"),
    (re.compile(r"왠일"), "웬일", "'왠일' → '웬일'"),
    (re.compile(r"안되요"), "안 돼요", "'안되요' → '안 돼요'"),
]

_PLACEHOLDER = re.compile(r"\{\{\s*[^{}]{1,40}\s*\}\}")
_CIRCLES = re.compile(r"○\s*○(?:\s*○)*")
_BLANK_PARENS = re.compile(r"\(\s{1,}\)|\[\s{1,}\]|\(\s*\)|\[\s*\]")
_BLANK_UNDERSCORE = re.compile(r"_{3,}")
_TODO = re.compile(r"(?<![A-Za-z])(?:TODO|TBD|FIXME|XXX)(?![A-Za-z])")

_DATE_DASH = re.compile(r"(?<!\d)(\d{4})([-./])(\d{1,2})\2(\d{1,2})(?!\d)")
_DATE_KOREAN = re.compile(r"(?<!\d)(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")

_NUMBERED_DOT = re.compile(r"^\s*(\d+)\.\s+\S")
_NUMBERED_GANADA = re.compile(r"^\s*([가-힣])\.\s+\S")
_ARTICLE = re.compile(r"^\s*제\s*(\d+)\s*(?:조|항)")
_CHAPTER = re.compile(r"^\s*제\s*\d+\s*(?:장|편|절)")
_GANADA_ORDER = "가나다라마바사아자차카타파하"


def _finding(check: str, code: str, severity: str, message: str, **extra) -> dict:
    return {"check": check, "code": code, "severity": severity, "message": message, **extra}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _check_package(path: Path) -> list[dict]:
    findings: list[dict] = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = set(archive.namelist())
            if archive.infolist()[0].filename != "mimetype":
                findings.append(
                    _finding("package", "MIMETYPE_NOT_FIRST", "error",
                             "mimetype must be the first zip entry for Hancom to open the file")
                )
            elif archive.read("mimetype") != b"application/hwp+zip":
                findings.append(
                    _finding("package", "MIMETYPE_INVALID", "error", "mimetype entry is not application/hwp+zip")
                )
            missing = sorted(REQUIRED_ENTRIES - names)
            if missing:
                findings.append(
                    _finding("package", "REQUIRED_ENTRY_MISSING", "error",
                             f"필수 HWPX 항목 누락: {', '.join(missing)}", entries=missing)
                )
            for name in sorted(names):
                if not name.lower().endswith(".xml"):
                    continue
                try:
                    ElementTree.fromstring(archive.read(name))
                except ElementTree.ParseError as exc:
                    findings.append(
                        _finding("package", "XML_BROKEN", "error",
                                 f"XML을 해석할 수 없음: {name} ({exc})", entry=name)
                    )
    except zipfile.BadZipFile:
        findings.append(_finding("package", "PACKAGE_UNREADABLE", "error", "HWPX zip을 열 수 없음"))
    return findings


def _check_fonts(path: Path) -> list[dict]:
    """Every charPr fontRef id must resolve to a declared fontface entry."""
    findings: list[dict] = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            if "Contents/header.xml" not in archive.namelist():
                return findings
            root = ElementTree.fromstring(archive.read("Contents/header.xml"))
    except (zipfile.BadZipFile, ElementTree.ParseError):
        return findings
    declared: dict[str, set[str]] = {}
    for face in root.iter():
        if _local(face.tag) != "fontface":
            continue
        lang = str(face.get("lang") or "").lower()
        ids = {str(f.get("id")) for f in face if _local(f.tag) == "font" and f.get("id") is not None}
        declared.setdefault(lang, set()).update(ids)
    missing: list[dict] = []
    for node in root.iter():
        if _local(node.tag) != "fontRef":
            continue
        for lang, value in node.attrib.items():
            key = _local(lang).lower()
            if not value or value in declared.get(key, set()):
                continue
            # A reference to a fontface list that is absent is reported once per (lang, id).
            missing.append({"lang": key, "id": value})
    seen: set[tuple[str, str]] = set()
    for item in missing:
        marker = (item["lang"], item["id"])
        if marker in seen:
            continue
        seen.add(marker)
        findings.append(
            _finding("fonts", "FONT_REF_MISSING", "error",
                     f"글꼴 참조 id={item['id']} ({item['lang']})가 header.xml fontfaces에 없음",
                     lang=item["lang"], font_id=item["id"])
        )
    return findings


def _check_media(path: Path) -> list[dict]:
    """Image binary references must exist in the package manifest and zip."""
    findings: list[dict] = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = set(archive.namelist())
            if "Contents/content.hpf" not in names:
                return findings
            package = ElementTree.fromstring(archive.read("Contents/content.hpf"))
            manifest: dict[str, str] = {}
            for item in package.iter():
                if _local(item.tag) == "item" and item.get("id"):
                    manifest[str(item.get("id"))] = str(item.get("href") or "")
            for entry_name in sorted(n for n in names if n.startswith("Contents/section") and n.endswith(".xml")):
                root = ElementTree.fromstring(archive.read(entry_name))
                for node in root.iter():
                    if _local(node.tag) != "img":
                        continue
                    ref = node.get("binaryItemIDRef")
                    if not ref:
                        findings.append(
                            _finding("media", "IMAGE_REF_EMPTY", "warning",
                                     f"{entry_name}의 이미지에 binaryItemIDRef가 없음", entry=entry_name)
                        )
                        continue
                    href = manifest.get(ref)
                    if href is None:
                        findings.append(
                            _finding("media", "IMAGE_REF_MISSING", "error",
                                     f"이미지 참조 {ref}가 content.hpf manifest에 없음", entry=entry_name, ref=ref)
                        )
                        continue
                    candidate = href if href in names else f"Contents/{href.lstrip('./')}"
                    if candidate not in names:
                        findings.append(
                            _finding("media", "MEDIA_FILE_MISSING", "error",
                                     f"이미지 파일 {href}가 패키지에 없음", entry=entry_name, ref=ref)
                        )
    except (zipfile.BadZipFile, ElementTree.ParseError):
        return findings
    return findings


def _paragraph_texts(maps: dict) -> list[dict]:
    return list(maps["inline"].get("paragraphs", []))


def _cell_entries(maps: dict) -> list[dict]:
    entries = []
    for table in maps["tables"].get("tables", []):
        for cell in table.get("cells", []):
            if str(cell.get("text", "")).strip():
                entries.append(
                    {"locator": cell["locator"], "text": cell["text"], "table": table["locator"],
                     "row": cell["row"], "col": cell["col"]}
                )
    return entries


def _check_placeholders(maps: dict) -> list[dict]:
    findings: list[dict] = []
    for paragraph in _paragraph_texts(maps):
        text = paragraph.get("inline_text", "")
        locator = paragraph["locator"]
        for pattern, code, label in (
            (_PLACEHOLDER, "UNFILLED_PLACEHOLDER", "미치환 {{...}} 자리표시자"),
            (_CIRCLES, "PLACEHOLDER_CIRCLES", "○○○ 자리표시자"),
            (_BLANK_PARENS, "BLANK_PARENS", "빈 괄호 ( ) / [ ]"),
            (_BLANK_UNDERSCORE, "BLANK_UNDERSCORE", "빈 밑줄 ___"),
            (_TODO, "TODO_MARKER", "TODO/TBD 표시"),
        ):
            for match in pattern.finditer(text):
                findings.append(
                    _finding("placeholders", code, "warning", label,
                             at=locator, excerpt=text[max(0, match.start() - 15):match.end() + 15])
                )
    for entry in _cell_entries(maps):
        text = entry["text"]
        for pattern, code, label in (
            (_PLACEHOLDER, "UNFILLED_PLACEHOLDER", "미치환 {{...}} 자리표시자"),
            (_CIRCLES, "PLACEHOLDER_CIRCLES", "○○○ 자리표시자"),
            (_TODO, "TODO_MARKER", "TODO/TBD 표시"),
        ):
            if pattern.search(text):
                findings.append(
                    _finding("placeholders", code, "warning", label,
                             table=entry["table"], row=entry["row"], col=entry["col"],
                             at=entry["locator"], excerpt=text[:60])
                )
    return findings


def _check_numbering(maps: dict) -> list[dict]:
    findings: list[dict] = []
    paragraphs = [p for p in _paragraph_texts(maps) if p.get("container") == "section-body"]
    # "1. " sequence, reset at every 제N장/제N편/제N절 heading.
    expected = 1
    last_locator = None
    for paragraph in paragraphs:
        text = paragraph.get("inline_text", "")
        if _CHAPTER.match(text):
            expected = 1
            continue
        match = _NUMBERED_DOT.match(text)
        if not match:
            continue
        number = int(match.group(1))
        if number == expected:
            expected += 1
            last_locator = paragraph["locator"]
            continue
        if number == 1:  # a new numbered list begins inside the same chapter
            expected = 2
            last_locator = paragraph["locator"]
            continue
        code = "NUMBERING_DUPLICATE" if number < expected else "NUMBERING_GAP"
        findings.append(
            _finding("numbering", code, "warning",
                     f"번호 연속성: {expected} 다음에 {number}. 이 나옴",
                     at=paragraph["locator"], excerpt=text[:60], expected=expected, found=number)
        )
        expected = number + 1
        last_locator = paragraph["locator"]
    del last_locator

    # 제N조 sequence must increase by one.
    expected_article = None
    for paragraph in paragraphs:
        text = paragraph.get("inline_text", "")
        match = _ARTICLE.match(text)
        if not match:
            continue
        number = int(match.group(1))
        if expected_article is not None and number != expected_article:
            code = "ARTICLE_DUPLICATE" if number < expected_article else "ARTICLE_GAP"
            findings.append(
                _finding("numbering", code, "warning",
                         f"조문 번호 연속성: 제{expected_article}조 다음에 제{number}조",
                         at=paragraph["locator"], excerpt=text[:60], expected=expected_article, found=number)
            )
        expected_article = number + 1

    # 가./나./다. within the same parent "N." heading.
    expected_index = 0
    for paragraph in paragraphs:
        text = paragraph.get("inline_text", "")
        if _NUMBERED_DOT.match(text) or _CHAPTER.match(text):
            expected_index = 0
            continue
        match = _NUMBERED_GANADA.match(text)
        if not match or match.group(1) not in _GANADA_ORDER:
            continue
        index = _GANADA_ORDER.index(match.group(1))
        if index == 0:
            expected_index = 1
            continue
        if index != expected_index:
            findings.append(
                _finding("numbering", "SUBITEM_ORDER",
                         "warning",
                         f"하위 항목 순서: '{_GANADA_ORDER[expected_index] if expected_index < len(_GANADA_ORDER) else '?'}.' 다음에 '{match.group(1)}.'",
                         at=paragraph["locator"], excerpt=text[:60])
            )
        expected_index = index + 1
    return findings


def _valid_date(year: int, month: int, day: int) -> bool:
    try:
        _dt.date(year, month, day)
        return True
    except ValueError:
        return False


def _check_dates(maps: dict) -> list[dict]:
    findings: list[dict] = []
    formats: dict[str, list[dict]] = {}
    targets = [(p["locator"], p.get("inline_text", ""), None) for p in _paragraph_texts(maps)]
    targets += [(e["locator"], e["text"], e) for e in _cell_entries(maps)]
    seen: set[tuple[str, str]] = set()
    for locator, text, entry in targets:
        for match in _DATE_DASH.finditer(text):
            year, sep, month, day = int(match.group(1)), match.group(2), int(match.group(3)), int(match.group(4))
            name = {"-": "YYYY-MM-DD", ".": "YYYY.MM.DD", "/": "YYYY/MM/DD"}[sep]
            marker = (locator, match.group(0))
            if marker in seen:
                continue
            seen.add(marker)
            formats.setdefault(name, []).append({"at": locator, "value": match.group(0)})
            if not _valid_date(year, month, day):
                findings.append(
                    _finding("dates", "INVALID_DATE", "error", f"존재하지 않는 날짜: {match.group(0)}",
                             at=locator, value=match.group(0))
                )
        for match in _DATE_KOREAN.finditer(text):
            year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
            marker = (locator, match.group(0))
            if marker in seen:
                continue
            seen.add(marker)
            formats.setdefault("YYYY년 M월 D일", []).append({"at": locator, "value": match.group(0)})
            if not _valid_date(year, month, day):
                findings.append(
                    _finding("dates", "INVALID_DATE", "error", f"존재하지 않는 날짜: {match.group(0)}",
                             at=locator, value=match.group(0))
                )
    if len(formats) > 1:
        summary = ", ".join(f"{name}×{len(items)}" for name, items in sorted(formats.items()))
        example = next(iter(formats.values()))[0]
        findings.append(
            _finding("dates", "DATE_FORMAT_MIXED", "info",
                     f"문서 안 날짜 표기가 섞여 있음: {summary}",
                     formats={k: len(v) for k, v in formats.items()}, at=example["at"], example=example["value"])
        )
    return findings


def _is_editable_range(paragraph: dict, start: int, end: int) -> bool:
    """Mirror the inline engine's range rules so autofix plans are applicable."""
    if start < 0 or end <= start or end > int(paragraph.get("inline_text_length", 0)):
        return False
    spans = paragraph.get("spans", [])
    overlapping = [s for s in spans if int(s["end"]) > start and int(s["start"]) < end]
    if not overlapping:
        return False
    if any(s.get("kind") != "text" for s in overlapping):
        return False
    if int(overlapping[0]["start"]) > start or int(overlapping[-1]["end"]) < end:
        return False
    contexts = {
        (tuple((f.get("type"), f.get("name"), f.get("id")) for f in s.get("field_stack", [])))
        for s in overlapping
    }
    if len(contexts) != 1:
        return False
    if any(start < int(b["offset"]) < end for b in paragraph.get("boundaries", [])):
        return False
    return True


def _paragraph_fixes(paragraph: dict) -> tuple[list[dict], list[dict]]:
    """Return (findings, inline autofix operations) for one paragraph."""
    findings: list[dict] = []
    fixes: list[tuple[int, int, str]] = []
    text = paragraph.get("inline_text", "")
    locator = paragraph["locator"]

    def record(check: str, code: str, severity: str, message: str, start: int, end: int,
               replacement: str | None = None, suggestion: str | None = None) -> None:
        extra = {"at": locator, "excerpt": text[max(0, start - 12):end + 12]}
        if replacement is not None:
            if _is_editable_range(paragraph, start, end):
                extra["autofix"] = True
                extra["range"] = [start, end]
                extra["replacement"] = replacement
                extra["suggestion"] = suggestion or f"'{text[start:end]}' → '{replacement}'"
                fixes.append((start, end, replacement))
            else:
                extra["suggestion"] = (suggestion or f"'{text[start:end]}' → '{replacement}'") + " (자동수정 불가: 구조 경계)"
        findings.append(_finding(check, code, severity, message, **extra))

    for match in re.finditer(r" {2,}", text):
        record("whitespace", "WHITESPACE_MULTI", "info", "연속 공백 2칸 이상", match.start(), match.end(), " ")
    for match in re.finditer(r" +$", text):
        record("whitespace", "WHITESPACE_TRAILING", "info", "문단 끝 공백", match.start(), match.end(), "")
    for match in re.finditer(r" [,.;:!?]", text):
        record("whitespace", "WHITESPACE_BEFORE_PUNCT", "info", "문장부호 앞 공백",
               match.start(), match.end(), match.group(0)[1])
    for match in re.finditer(r"(?<!\.)\.\.(?!\.)|(?<!,),,|(?<!;);;", text):
        findings.append(
            _finding("whitespace", "REPEATED_PUNCTUATION", "info", "중복 문장부호",
                     at=locator, excerpt=text[max(0, match.start() - 12):match.end() + 12])
        )
    for match in re.finditer(r"\t", text):
        findings.append(
            _finding("whitespace", "TAB_CHARACTER", "info", "탭 문자 포함 (스타일 확인 권장)",
                     at=locator, excerpt=text[max(0, match.start() - 12):match.end() + 12])
        )
    for pattern, replacement, label in _TYPO_RULES:
        for match in pattern.finditer(text):
            record("typos", "TYPO_SUSPECTED", "warning", label, match.start(), match.end(), replacement)
    return findings, [{"start": s, "end": e, "text": r} for s, e, r in fixes]


def _check_paragraph_text(maps: dict) -> list[dict]:
    findings: list[dict] = []
    for paragraph in _paragraph_texts(maps):
        paragraph_findings, _ = _paragraph_fixes(paragraph)
        findings.extend(paragraph_findings)
    return findings


def _check_tables(maps: dict) -> list[dict]:
    findings: list[dict] = []
    for table in maps["tables"].get("tables", []):
        cells = table.get("cells", [])
        if not cells:
            continue
        empty = [c for c in cells if not str(c.get("text", "")).strip()]
        covered = sum(
            max(1, int(c.get("row_span", 1))) * max(1, int(c.get("col_span", 1))) - 1 for c in cells
        )
        anchor_cells = int(table["rows"]) * int(table["cols"]) - covered
        if empty and anchor_cells:
            ratio = len(empty) / anchor_cells
            findings.append(
                _finding("tables", "EMPTY_TABLE_CELLS", "info",
                         f"표 {table['locator']}: 빈 칸 {len(empty)}/{anchor_cells}개",
                         table=table["locator"], empty_cells=len(empty), anchor_cells=anchor_cells,
                         ratio=round(ratio, 3),
                         sample=[c["locator"] for c in empty[:8]],
                         caption=(table.get("caption_text") or table.get("preceding_paragraph_text") or "")[:60])
            )
        widths = {int(c.get("col_span", 1)) for c in cells}
        spans = {(c["row"], c["col"]) for c in cells}
        for row in range(int(table["rows"])):
            missing = [col for col in range(int(table["cols"])) if (row, col) not in spans]
            if missing and not widths & {2, 3}:
                findings.append(
                    _finding("tables", "TABLE_GRID_GAP", "warning",
                             f"표 {table['locator']} {row}행에 셀 주소가 비어 있음: {missing[:5]}",
                             table=table["locator"], row=row)
                )
                break
    return findings


def _check_structure(maps: dict) -> list[dict]:
    from hwpx_mcp.agentic.outline import build_outline

    findings: list[dict] = []
    body = [p for p in _paragraph_texts(maps) if p.get("container") == "section-body"]
    run = 0
    run_start = None
    for paragraph in body:
        if not paragraph.get("inline_text", "").strip():
            run += 1
            run_start = run_start or paragraph["locator"]
            continue
        if run >= 3:
            findings.append(
                _finding("structure", "EMPTY_PARAGRAPH_RUN", "info", f"빈 문단 {run}개 연속",
                         at=run_start, count=run)
            )
        run = 0
        run_start = None
    if run >= 3:
        findings.append(
            _finding("structure", "EMPTY_PARAGRAPH_RUN", "info", f"빈 문단 {run}개 연속",
                     at=run_start, count=run)
        )
    outline = build_outline(maps)["outline"]
    seen: dict[str, str] = {}
    for entry in outline:
        key = entry["heading"].strip()
        if key in seen:
            findings.append(
                _finding("structure", "DUPLICATE_HEADING", "info", f"같은 제목이 두 번 나옴: {key[:40]}",
                         at=entry["locator"], first_at=seen[key])
            )
        else:
            seen[key] = entry["locator"]
    if not outline and len(body) >= 30:
        findings.append(
            _finding("structure", "NO_OUTLINE_DETECTED", "info",
                     "긴 문서인데 제목/번호 구조를 찾지 못했습니다 (hwpx_outline 확인 권장)")
        )
    return findings


def lint_document(path: Path, maps: dict | None = None, checks: list[str] | None = None) -> dict:
    """Run the requested lint checks (default: all) on an HWPX package."""
    selected = [c.strip() for c in (checks or ALL_CHECKS) if str(c).strip()]
    unknown = [c for c in selected if c not in ALL_CHECKS]
    if unknown:
        raise ValueError(f"UNKNOWN_LINT_CHECK: {unknown}; available: {list(ALL_CHECKS)}")
    if maps is None:
        maps = load_maps(path)

    findings: list[dict] = []
    runners = {
        "package": lambda: _check_package(path),
        "fonts": lambda: _check_fonts(path),
        "media": lambda: _check_media(path),
        "placeholders": lambda: _check_placeholders(maps),
        "numbering": lambda: _check_numbering(maps),
        "dates": lambda: _check_dates(maps),
        "whitespace": lambda: _check_paragraph_text(maps),
        "typos": lambda: [],  # folded into the paragraph text scan
        "tables": lambda: _check_tables(maps),
        "structure": lambda: _check_structure(maps),
    }
    for check in selected:
        if check == "typos":
            continue  # typos and whitespace come from the same paragraph scan
        findings.extend(runners[check]())

    # Keep only findings for the selected checks (whitespace+typos come from one scan).
    allowed = set(selected)
    findings = [f for f in findings if f["check"] in allowed]

    severity_rank = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (severity_rank.get(f["severity"], 9), f["check"], str(f.get("at") or "")))
    counts = {"error": 0, "warning": 0, "info": 0}
    by_check: dict[str, int] = {}
    for finding in findings:
        counts[finding["severity"]] = counts.get(finding["severity"], 0) + 1
        by_check[finding["check"]] = by_check.get(finding["check"], 0) + 1
    truncated = len(findings) > MAX_FINDINGS
    return {
        "checks_run": selected,
        "counts": counts,
        "by_check": by_check,
        "total": len(findings),
        "truncated": truncated,
        "clean": counts["error"] == 0 and counts["warning"] == 0,
        "findings": findings[:MAX_FINDINGS],
    }


def plan_autofix_operations(maps: dict, checks: list[str] | None = None) -> dict:
    """Collect safe inline fixes (whitespace, common typos) as inline operations."""
    selected = set(checks or ALL_CHECKS)
    fixes: dict[str, list[tuple[int, int, str]]] = {}
    texts: dict[str, str] = {}
    for paragraph in _paragraph_texts(maps):
        locator = paragraph["locator"]
        paragraph_findings, ops = _paragraph_fixes(paragraph)
        for finding in paragraph_findings:
            if finding["check"] not in selected:
                continue
            rng = finding.get("range")
            if finding.get("autofix") and rng:
                fixes.setdefault(locator, []).append((int(rng[0]), int(rng[1]), finding["replacement"]))
                texts[locator] = paragraph.get("inline_text", "")
        del ops
    operations: list[dict] = []
    for locator, ranges in fixes.items():
        # Merge overlaps deterministically: earliest range wins, later overlapping ones are dropped.
        deduped = sorted(set(ranges), key=lambda r: (r[0], -r[1]))
        accepted: list[tuple[int, int, str]] = []
        last_end = -1
        for start, end, replacement in deduped:
            if start < last_end:
                continue
            accepted.append((start, end, replacement))
            last_end = end
        text = texts[locator]
        for start, end, replacement in accepted:
            operations.append(
                {
                    "op": "replace_inline_text",
                    "target": locator,
                    "start": start,
                    "end": end,
                    "text": replacement,
                    "expected_text": text[start:end],
                }
            )
    operations.sort(key=lambda op: (op["target"], op["start"]))
    return {
        "operations": operations,
        "operation_count": len(operations),
        "paragraph_count": len({op["target"] for op in operations}),
    }
