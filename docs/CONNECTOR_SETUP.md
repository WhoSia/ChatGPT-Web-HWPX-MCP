# 커넥터 연결 가이드 (Claude · ChatGPT · 로컬 실행)

이 서버는 원격 MCP(Model Context Protocol) 서버로, 한글 `.hwpx` 문서를 만들고 읽고 고치고 내려받는 기능을 제공합니다.
`HWPX_SURFACE=compact`(배포 이미지 기본값) 표면은 아래 **도구 18개**와 **워크플로 프롬프트 6개**를 노출합니다.

| 구분 | 도구 |
| --- | --- |
| 기본 9개 | `hwpx_create` · `hwpx_upload_link` · `hwpx_read` · `hwpx_edit` · `hwpx_form` · `hwpx_fill` · `hwpx_preview` · `hwpx_download` · `hwpx_restore` |
| 에이전틱 9개 | `hwpx_outline` · `hwpx_find` · `hwpx_form_schema` · `hwpx_fill_form` · `hwpx_patch` · `hwpx_lint` · `hwpx_compare` · `hwpx_table` · `hwpx_extract` |

| 프롬프트 | 용도 |
| --- | --- |
| `official_draft_to_form` | 공문서·기안문 양식 채우기 (구조 → 스키마 → 일괄 채우기 → 검수) |
| `form_review_checklist` | 신청서·계약서 누락·형식 오류 점검 |
| `report_version_diff` | 보고서 v1↔v2 변경 요약 |
| `meeting_notes_to_table` | 회의록 → 결정사항 표 정리 |
| `long_document_digest` | 긴 문서 아웃라인→섹션 읽기→요약 (컨텍스트 절약) |
| `safe_bulk_edit` | 복합 수정 미리보기(`hwpx_patch` dry-run) → 적용 → 검증 → 되돌리기 |

---

## 1. 주소와 인증 방식

- **MCP 엔드포인트**: `https://chatgpt-web-hwpx-mcp-p0.onrender.com/mcp` (Streamable HTTP)
- **인증**: OAuth 2.1 (Authorization Code + PKCE `S256`, 동적 클라이언트 등록 DCR)
  - 보호 리소스 메타데이터: `/.well-known/oauth-protected-resource/mcp` (RFC 9728 경로형)
  - 인가 서버 메타데이터: `/.well-known/oauth-authorization-server`
  - scope: `hwpx`, `offline_access` (리프레시 토큰 회전·재사용 유예 120초)
  - 무인증 `POST /mcp`는 `401` + `WWW-Authenticate` 챌린지를 돌려줍니다.
- **승인 비밀번호**: 최초 승인 페이지에서 서버의 `P11_OAUTH_PASSPHRASE` 값을 한 번 입력합니다.
- **문서 보관**: 무료 인스턴스 기본 `P1_DOC_TTL_SECONDS=1800`(30분) 뒤 문서·다운로드 링크가 만료됩니다.

> 참고: 경로 없는 `GET /.well-known/oauth-protected-resource` 도 같은 문서를 돌려줍니다. Claude는 401의 `resource_metadata` 를 쓰지 못하면 경로형 다음으로 이 주소를 찾습니다(12/24 로그에서 실제로 요청함).

---

## 2. Claude 커스텀 커넥터 연결

Claude의 커넥터 서버는 발견(`/.well-known/...`)·등록(`/register`)·토큰(`/token`) 응답을 **10초**, 리프레시를 **30초**까지만 기다립니다. 무료 Render 인스턴스는 15분 동안 외부 요청이 없으면 잠들고, 깨어나는 데 30~60초가 걸립니다. 그래서 잠든 서버에 바로 **연결**을 누르면 "MCP 서버에 연결할 수 없음" 또는 "인증 실패"가 납니다.

1. 브라우저에서 `https://chatgpt-web-hwpx-mcp-p0.onrender.com/health` 를 열고 JSON(`"status": "ok"`)이 보일 때까지 기다립니다. 이것이 서버를 깨우는 단계입니다.
2. claude.ai(또는 Claude 앱) → **설정 → 커넥터 → 사용자 지정 커넥터 추가**. 이미 추가돼 있으면 그 커넥터의 **연결 끊기** 후 다시 **연결**.
3. 이름(예: `HWPX 문서`)과 URL `https://chatgpt-web-hwpx-mcp-p0.onrender.com/mcp` 를 입력합니다 (끝 `/` 없이).
4. **연결은 한 번만** 누릅니다. 창이 늦게 떠도 다시 누르지 마세요. 두 번 누르면 승인 요청이 두 개 생기고, 앞의 것을 승인하면 Claude가 그 결과를 버립니다.
5. 열린 승인 창에 "승인하면 브라우저가 **claude.ai** 로 돌아갑니다"가 보이는지 확인하고, `P11_OAUTH_PASSPHRASE` 를 넣어 **승인**합니다. 비밀번호는 미리 복사해 두세요 (Claude 쪽 대기 시간이 깁니다).
6. 대화에서 **+ → 커넥터 → HWPX 문서** 를 켜고 요청합니다. 예: "이 양식 채워 줘" + 파일 업로드 링크 응답.

승인 직후 창이 Claude로 돌아가지 않았다면, 같은 승인 창에서 비밀번호를 다시 넣고 승인하면 같은 일회용 코드로 다시 돌려보냅니다(5분 안).

Claude Code / Claude Desktop(로컬 stdio)은 [5장](#5-로컬에서-실행하기)을 보세요.

---

## 3. ChatGPT 커스텀 커넥터 연결

1. ChatGPT 설정 → **커넥터(Connectors)** → 개발자 모드/고급 → **새 커넥터 만들기**.
2. URL `https://chatgpt-web-hwpx-mcp-p0.onrender.com/mcp` 를 입력합니다.
3. OAuth 승인 페이지에서 `P11_OAUTH_PASSPHRASE` 를 입력하고 승인합니다.
4. 새 대화에서 커넥터를 켜고 요청합니다.

> 무료 Render 인스턴스는 유휴 시 잠들 수 있습니다. 첫 요청이 30~60초 걸리거나 한 번 실패하면 같은 요청을 한 번 더 보내 보세요.

---

## 4. 흔한 OAuth 실패 트러블슈팅

| 증상 | 흔한 원인 | 조치 |
| --- | --- | --- |
| 연결 직후 `401 invalid_token` | 액세스 토큰(60분) 만료 후 리프레시 실패 | 커넥터를 **다시 연결**(재승인). 재승인 직후 새로고침하면 정상 |
| 승인 버튼을 누른 뒤 "서버에 연결할 수 없음" | Render 무료 인스턴스 슬립/콜드 스타트 | 30~60초 뒤 다시 시도. `curl -s https://chatgpt-web-hwpx-mcp-p0.onrender.com/health` 로 기상 확인 |
| Claude에서 "Couldn't reach the MCP server" / "Authorization ... failed" | 서버가 잠든 상태에서 연결(Claude는 10초만 기다림) | `/health` 를 먼저 열어 깨운 뒤 연결을 한 번만 누르기 |
| 한동안 잘 되다가 갑자기 다시 연결하라고 함 | 리프레시 토큰이 동시에 두 번 쓰여 거절된 경우(2026-12-24 이전 서버) | 지금 서버는 120초 안의 재시도에 같은 토큰을 돌려줌. 이미 끊긴 연결은 **연결 끊기 → 연결**로 한 번 다시 승인 |
| 승인했는데 Claude가 계속 "연결" 버튼을 보여 줌 | 연결을 두 번 눌러 생긴 앞쪽 요청을 승인함, 또는 승인 창이 Claude로 돌아가지 못함 | 연결 끊기 → 연결 한 번 → 가장 최근 창에서 승인 |
| 승인 링크가 "만료됨" | 대기 중 승인은 15분 유효 | 커넥터에서 연결을 다시 시작 |
| 승인은 됐는데 도구 목록이 비어 있음 | 호스트가 연결 시점의 도구 목록을 캐시 | 커넥터 삭제 후 다시 추가. 대화 화면 새로고침 |
| URL을 넣자마자 "지원하지 않는 서버" | URL 끝 슬래시·경로 오타 | 정확히 `…/mcp` (끝 `/` 없음)인지 확인 |
| `redirect_uri` 오류 | 호스트 콜백이 달라짐 | 커넥터를 삭제하고 다시 추가(DCR이 새 클라이언트를 등록). 서버 로그의 `/register`·`/authorize` 응답 확인 |
| 예전에 되던 문서 ID가 404 | 문서 TTL 만료(무료 기본 30분) | 파일을 다시 업로드(`hwpx_upload_link`) |
| 업로드 링크가 403 | 링크 유효 10분 만료 또는 이미 사용 | `hwpx_upload_link` 다시 호출 |
| 업로드가 422 | 8MB 초과·암호/배포용 `.hwp`·HWPX 형식 오류 | 한글에서 `.hwpx`로 저장 후 재시도 |
| 배포 직후 갑자기 401/404 | 배포 중 재시작 | 1분 뒤 재시도. `…/health` 의 `release_commit` 확인 |

서버 로그(Render → Logs)에서 `connector` 로 시작하는 줄이 커넥터 요청 한 건입니다. 비밀값은 남기지 않고 원인만 남깁니다.

```text
connector POST /token status=400 ms=812 grant=refresh_token client=532ad6ae-f6c ua="..."
connector POST /mcp status=401 ms=35 mcp=2025-06-18 tok=5a5d026b64 why=revoked ua="..."
```

- `why=missing|expired|revoked|wrong_resource` : 거절된 액세스 토큰의 실제 이유.
- `ms=` 가 8000 이상이거나 `status=none` 이면 호스트(Claude 10초 제한)가 먼저 끊었을 가능성이 큽니다.
- `tok=` 은 토큰 자체가 아니라 SHA-256 앞 10자리라서 같은 토큰을 줄끼리 맞춰 볼 때만 씁니다.

서버 상태 확인:

```bash
curl -s https://chatgpt-web-hwpx-mcp-p0.onrender.com/health
curl -si https://chatgpt-web-hwpx-mcp-p0.onrender.com/.well-known/oauth-protected-resource/mcp | head
curl -si -X POST https://chatgpt-web-hwpx-mcp-p0.onrender.com/mcp | head -n 8   # 401 + WWW-Authenticate 확인
```

---

## 5. 로컬에서 실행하기

공통으로 필요한 환경 변수입니다. 값은 절대 코드·이슈·로그에 남기지 마세요.

| 변수 | 필수 | 설명 |
| --- | --- | --- |
| `P12_AUTH_DATABASE_URL` | 예 | PostgreSQL 연결 문자열 (OAuth 상태·문서 리비전 저장) |
| `P12_STATE_SECRET` | 예 | 32자 이상 암호화 키 |
| `P1_DOWNLOAD_SECRET` | 예 | 다운로드/업로드 링크 서명 키 |
| `P11_OAUTH_PASSPHRASE` | HTTP 모드 예 | 브라우저 승인 비밀번호 |
| `P1_PUBLIC_BASE_URL` | HTTP 모드 | 예: `http://localhost:8000` |
| `P1_OBJECT_DIR` | 선택 | 로컬 캐시 경로 (기본 `/tmp/chatgpt-web-hwpx-mcp-p1`) |
| `P1_DOC_TTL_SECONDS` | 선택 | 문서 보관 초 (기본 604800, 배포 이미지 1800) |
| `HWPX_SURFACE` | 선택 | `compact` 면 위 18개 도구만 노출 (배포 이미지 기본값) |

### 5.1 Docker 한 줄 실행 (권장 — Node·렌더러 포함)

```bash
docker build -t hwpx-mcp . && docker run --rm -p 8000:8000 \
  -e P12_AUTH_DATABASE_URL=postgresql://USER:PASS@HOST:5432/hwpx \
  -e P12_STATE_SECRET="32자 이상 아무 문자열" -e P1_DOWNLOAD_SECRET="임의 비밀" \
  -e P11_OAUTH_PASSPHRASE="승인 비밀번호" -e P1_PUBLIC_BASE_URL=http://localhost:8000 hwpx-mcp
```

이미지에는 Node(렌더러 WASM), 컴파일된 TypeScript 런타임, `HWPX_SURFACE=compact` 가 포함됩니다.

### 5.2 로컬 HTTP (직접 실행)

```bash
python -m pip install -r requirements.txt
P12_AUTH_DATABASE_URL=postgresql://USER:PASS@localhost:5432/hwpx P12_STATE_SECRET="32자 이상" \
P1_DOWNLOAD_SECRET="임의 비밀" P11_OAUTH_PASSPHRASE="승인 비밀번호" P1_PUBLIC_BASE_URL=http://localhost:8000 \
python -m hwpx_mcp.interfaces.compact_server
```

배포 이미지의 `CMD` 와 같은 진입점(`hwpx_mcp.interfaces.compact_server`)이 컴팩트 표면(도구 18개)을 콜드 스타트 때 옛 `server_p2` 도구 목록(시작 시 약 6만 줄)을 불러오지 않고 띄웁니다. 직접 실행에는 Node.js(렌더·`.hwp` 변환)가 필요합니다. 옛 전체 도구 목록은 `python server_p2.py`(CI·회귀용)로 돌리며, 그 경우에만 P3.45~P3.49 TypeScript 런타임(`.tmp/p345-ts` 등)이 필요합니다. Docker 이미지를 쓰는 편이 더 빠릅니다.

### 5.3 로컬 stdio (Claude Desktop · Claude Code · Codex 등)

`scripts/hwpx_local_stdio.py` 가 위와 같은 환경 변수로 컴팩트 표면을 stdio 에서 실행합니다. stdio 에는 OAuth 전송이 없으므로 `HWPX_LOCAL_STDIO_OWNER`(기본 `local-stdio`) 이름의 로컬 사용자로 동작합니다. HTTP 서버에는 영향이 없습니다.

```json
{
  "mcpServers": {
    "hwpx": {
      "command": "python",
      "args": ["/절대경로/ChatGPT-Web-HWPX-MCP/scripts/hwpx_local_stdio.py"],
      "env": {
        "P12_AUTH_DATABASE_URL": "postgresql://USER:PASS@localhost:5432/hwpx",
        "P12_STATE_SECRET": "32자 이상 아무 문자열",
        "P1_DOWNLOAD_SECRET": "임의 비밀",
        "P11_OAUTH_PASSPHRASE": "승인 비밀번호",
        "P1_PUBLIC_BASE_URL": "http://127.0.0.1:8000"
      }
    }
  }
}
```

실행 전 확인: Node.js 가 PATH 에 있고, TS 런타임이 빌드되어 있습니다(`.github/workflows/p1-ci.yml` 의 `tsc` 단계). Docker 이미지 안에서 실행하려면 `docker run --rm -i hwpx-mcp python scripts/hwpx_local_stdio.py` 도 같은 방식으로 동작합니다.

---

## 6. 빠른 시작 예제 3종

### 예제 A — 받은 양식 채우기 (가장 흔한 흐름)

사용자: "첨부한 신청서 양식에 이름 홍길동, 생년월일 2008-05-14, 연락처 010-1234-5678, 소속 한국고등학교로 채워 줘."

1. `hwpx_upload_link` → 링크를 열어 파일 업로드 → 반환된 `document_id`.
2. `hwpx_outline` → 양식 구조(장·표) 확인.
3. `hwpx_form_schema` → 채울 항목·형식(날짜·전화·금액·필수 후보) 확인, 사용자에게 누락 값 질문.
4. `hwpx_fill_form(document_id, revision, values, strict=true)` → 형식 오류·필수 누락이면 아무것도 바뀌지 않고 오류 목록 반환. 통과하면 한 번에 채우고 검증 후 다운로드 링크 반환.
5. `hwpx_lint` → 남은 `{{...}}`·`○○○`·번호·날짜 형식 점검. `fix=true` 로 안전한 공백/오타만 정리.
6. `hwpx_preview` 로 1쪽 확인 후 링크 전달 (한글 레이아웃과 다를 수 있음 안내).

### 예제 B — 보고서 v1 / v2 변경 요약

1. 두 버전을 각각 업로드해 `document_id` 두 개 확보.
2. `hwpx_compare(v1_id, v2_id)` → 문단 변경·추가·삭제, 표 셀 변경, 표 추가/삭제/크기 변경, 목차 비교.
3. 표의 합계가 바뀌었다면 `hwpx_table(table, action="totals")` 로 합계 검산.
4. 변경을 "주요 변경 / 수치·표 / 문구 / 삭제" 로 묶어 보고 (프롬프트 `report_version_diff`).

### 예제 C — 긴 공문서 읽기·검색·복합 수정

1. `hwpx_outline` → 섹션 ID(`s1`, `s2`…)와 제목·표 목록. 전체 본문을 읽지 않습니다.
2. `hwpx_read(document_id, section="s3")` → 그 섹션 문단(주소 포함)과 표만 읽기.
3. `hwpx_find(document_id, query="예산|금액", use_regex=true)` → 문단/셀 위치와 섹션 ID.
4. 수정할 곳이 여러 종류면 `hwpx_patch(revision, edits, dry_run=true)` 로 문단·표·메모 변경 미리보기 →
   `dry_run=false` 로 한 번에 커밋(어느 하나라도 실패하면 전체 롤백).
5. 문제가 있으면 `hwpx_restore` 로 직전 revision 복원. 여러 문서의 필드는 `hwpx_extract(document_ids)` 로 CSV 추출.

---

## 7. 개발자 검증 명령

```bash
python -m pytest tests --ignore=tests/test_client.py -q
python scripts/p419_layout_audit.py
```

에이전트 도구 전용 테스트: `tests/test_agentic_*.py` (실제 HWPX 픽스처로 아웃라인·린트·양식 스키마·패치·표·비교·추출·프롬프트 등록을 검증).
