"""Agentic MCP prompt templates for everyday Korean document work.

Prompts are short workflow skeletons (not hidden state): they name the tools
in the order that keeps context small and edits safe, and leave the content to
the model and the person in the conversation.
"""
from __future__ import annotations

_COMMON_RULES = (
    "공통 원칙: 문서 ID는 도구가 돌려준 값만 사용하세요. 문서가 아직 없으면 hwpx_upload_link로 "
    "업로드 링크를 드리고 사람이 붙여넣은 document_id를 받으세요. 모든 수정 도구에는 직전에 읽은 "
    "revision을 그대로 넘기세요(어긋나면 다시 읽기). 원본 서식은 유지하고, 확인하지 않은 쪽수·"
    "인용·출처를 본문에 쓰지 말세요. 확실하지 않은 내용은 memo로 표시하세요."
)


def official_draft_to_form(topic: str = "", document_id: str = "") -> str:
    """공문서·기안문 양식에 초안 내용을 채워 완성본을 만드는 워크플로."""
    return (
        "다음 순서로 공문서/기안문을 완성해 주세요.\n"
        f"주제: {topic or '(대화에서 확인)'} / 양식 document_id: {document_id or '(없으면 hwpx_upload_link 안내)'}\n"
        "1) hwpx_outline으로 양식 구조(장·절·표)를 먼저 파악합니다.\n"
        "2) hwpx_form_schema로 채울 항목과 형식(날짜/금액/전화 등)을 확인합니다.\n"
        "3) 초안 문안을 항목 값에 맞게 작성하고, hwpx_fill_form(values, strict=true)으로 한 번에 채웁니다. "
        "형식 오류나 필수 누락이 나오면 값을 고친 뒤 다시 호출하세요.\n"
        "4) hwpx_lint로 미치환 자리표시자·번호 연속성·날짜 형식·공백을 점검하고, 안전한 수정만 fix=true로 적용합니다.\n"
        "5) hwpx_preview로 1쪽을 확인한 뒤 받은 다운로드 링크를 사람에게 전달하세요. 레이아웃은 한글과 다를 수 있음을 알리세요.\n"
        + _COMMON_RULES
    )


def form_review_checklist(document_id: str = "", form_purpose: str = "") -> str:
    """신청서·계약서를 채우거나 검토할 때 누락·형식 오류를 잡아내는 체크리스트."""
    return (
        "신청서/계약서를 점검해 주세요.\n"
        f"document_id: {document_id or '(없으면 hwpx_upload_link 안내)'} / 용도: {form_purpose or '(대화에서 확인)'}\n"
        "1) hwpx_form_schema로 항목 목록·형식·필수 후보를 뽑아 사람에게 표로 보여 주세요.\n"
        "2) 문서 본문에서 확인되지 않은 값은 절대 지어내지 말고 '미기재'로 표시하세요.\n"
        "3) 값을 받으면 hwpx_fill_form(strict=true)로 채우고, 오류 응답의 errors 목록을 그대로 사람에게 보고하세요.\n"
        "4) hwpx_lint(checks='placeholders,numbering,dates,tables')로 미기재 칸과 빈 표 칸을 확인하세요.\n"
        "5) 최종본은 hwpx_preview로 확인 후 다운로드 링크를 전달하고, 남은 미기재 항목을 목록으로 알려 주세요.\n"
        + _COMMON_RULES
    )


def report_version_diff(first_document_id: str = "", second_document_id: str = "") -> str:
    """보고서 v1↔v2(또는 두 문서)의 변경 내용을 요약하는 워크플로."""
    return (
        "두 문서의 변경 내용을 요약해 주세요.\n"
        f"이전 문서: {first_document_id or '(업로드 필요)'} / 이후 문서: {second_document_id or '(업로드 필요)'}\n"
        "1) 두 문서 모두 hwpx_outline으로 제목 구조를 확인합니다.\n"
        "2) hwpx_compare(first_document_id, second_document_id)로 문단·표 셀 단위 변경을 가져옵니다.\n"
        "3) 변경을 '주요 변경 / 수치·표 변경 / 문구 수정 / 삭제' 네 묶음으로 정리하고, 근거가 되는 문단이나 셀 주소를 함께 적으세요.\n"
        "4) 표의 합계가 바뀌었다면 hwpx_table(action='totals')로 합계 검산을 확인하세요.\n"
        "5) 요약은 한국어로 간결하게, 변경되지 않은 부분은 한 줄로만 언급하세요.\n"
        + _COMMON_RULES
    )


def meeting_notes_to_table(notes: str = "") -> str:
    """회의록을 결정사항·담당·기한 표가 있는 HWPX로 정리하는 워크플로."""
    return (
        "회의록을 표 중심의 HWPX 문서로 정리해 주세요.\n"
        f"회의록: {notes or '(대화의 회의 내용을 사용)'}\n"
        "1) 표 구조를 먼저 정합니다: [안건 | 논의 내용 | 결정사항 | 담당 | 기한].\n"
        "2) hwpx_create에 Markdown으로 문서를 만드세요(제목, ## 일시·참석자, ## 논의 및 결정 표).\n"
        "3) 만들어진 document_id로 hwpx_table(action='totals') 등 표 점검과 hwpx_lint로 빈 칸을 확인하세요.\n"
        "4) 담당·기한이 회의록에 없으면 비워 두고 사람에게 확인 질문을 남기세요.\n"
        "5) hwpx_preview로 표가 잘린 곳이 없는지 확인한 뒤 다운로드 링크를 전달하세요.\n"
        + _COMMON_RULES
    )


def long_document_digest(document_id: str = "") -> str:
    """긴 공문서를 통째로 읽지 않고 아웃라인→섹션 단위로 요약하는 워크플로."""
    return (
        "긴 문서를 컨텍스트를 아끼며 요약해 주세요.\n"
        f"document_id: {document_id or '(없으면 hwpx_upload_link 안내)'}\n"
        "1) hwpx_outline으로 제목·섹션 ID(s1, s2, …)·표 목록을 뽑아 목차를 사람에게 보여 주세요.\n"
        "2) 요약이 필요한 섹션만 hwpx_read(section='sN', offset/limit)로 나눠 읽습니다. 전체 본문을 한 번에 읽지 마세요.\n"
        "3) 특정 용어·날짜·금액을 찾을 때는 hwpx_find(query, use_regex=…)로 위치와 섹션 ID를 먼저 확보하세요.\n"
        "4) 요약에는 섹션 ID를 붙이고, 원문에 없는 해석은 '해석'이라고 구분하세요.\n"
        "5) 문서에 대한 수정은 하지 말고, 고칠 곳이 보이면 주소와 함께 제안만 남기세요.\n"
        + _COMMON_RULES
    )


def safe_bulk_edit(document_id: str = "") -> str:
    """여러 종류의 수정을 한 번에 안전하게 적용하는 계획→미리보기→적용→검증 절차."""
    return (
        "대량/복합 수정을 안전하게 적용해 주세요.\n"
        f"document_id: {document_id or '(없으면 hwpx_upload_link 안내)'}\n"
        "1) hwpx_read(offset/limit) 또는 hwpx_find로 대상 위치(locator)를 확보하고 revision을 기억합니다.\n"
        "2) 바꿀 내용을 edits 목록(text/paragraph/table/memo 혼합 가능)으로 정리해 사람에게 먼저 보여 주세요.\n"
        "3) hwpx_patch(revision, edits, dry_run=true)로 미리보기 diff를 확인하세요. 의도한 변경만 있는지 점검하세요.\n"
        "4) 확인되면 같은 edits로 dry_run=false로 적용합니다. 실패하면 아무것도 바뀌지 않으므로 오류를 사람에게 그대로 보고하세요.\n"
        "5) 적용 후 hwpx_lint와 hwpx_preview로 검증하고, 문제가 있으면 hwpx_restore로 직전 revision을 되살리세요.\n"
        + _COMMON_RULES
    )


PROMPT_SPECS: list[dict] = [
    {
        "name": "official_draft_to_form",
        "title": "공문서·기안문 양식 채우기",
        "description": "양식 구조 파악 → 양식 항목 스키마 확인 → 일괄 채우기 → 품질 점검 → 미리보기·전달",
        "fn": official_draft_to_form,
    },
    {
        "name": "form_review_checklist",
        "title": "신청서·계약서 누락·형식 점검",
        "description": "신청서/계약서의 항목 스키마·미기재·형식 오류를 점검하는 체크리스트",
        "fn": form_review_checklist,
    },
    {
        "name": "report_version_diff",
        "title": "보고서 v1↔v2 변경 요약",
        "description": "두 문서의 문단·표 셀 단위 차이를 묶음으로 요약",
        "fn": report_version_diff,
    },
    {
        "name": "meeting_notes_to_table",
        "title": "회의록 → 표 정리",
        "description": "회의록을 결정사항·담당·기한 표가 있는 HWPX로 정리",
        "fn": meeting_notes_to_table,
    },
    {
        "name": "long_document_digest",
        "title": "긴 문서 아웃라인 요약",
        "description": "아웃라인 → 섹션 단위 읽기 → 위치 검색으로 컨텍스트를 아껴 요약",
        "fn": long_document_digest,
    },
    {
        "name": "safe_bulk_edit",
        "title": "안전한 복합 수정(미리보기→적용→검증)",
        "description": "hwpx_patch dry-run 미리보기와 되돌리기까지 포함한 수정 절차",
        "fn": safe_bulk_edit,
    },
]


def register_prompts(mcp) -> None:
    """Register every workflow prompt on an MCPServer instance."""
    for spec in PROMPT_SPECS:
        mcp.prompt(name=spec["name"], title=spec["title"], description=spec["description"])(spec["fn"])
