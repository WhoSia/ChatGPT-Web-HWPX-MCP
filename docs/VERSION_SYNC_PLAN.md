# 버전 문자열 단일화 계획 (제안, 2027-01-01)

## 지금의 마찰
`0.43.0-p4.18`이 실행 코드에 따로 적혀 있다: `server_p2.py`(`P2_VERSION`), `hwpx_mcp/interfaces/compact_server.py`(`P2_VERSION`, 실제 배포 진입점),
`hwpx_mcp/orchestration/p418_product.py`, `Dockerfile`의 `ENV` 2곳, `scripts/verify_production_boundary.py`, `scripts/p418_release_smoke.py`,
`tests/test_client.py`, 워크플로 6개(`p1-ci`, `p1-remote`, `p414-ci`, `p415-ci`, `p418-ci`, `p418-p3-public-smoke`).
하나라도 빠지면 CI가 빨개져서 서빙 버전이 올라가지 못한 채 머물렀다.

## 제안
1. 저장소 루트에 `VERSION` 한 줄 파일을 둔다.
2. 파이썬 코드는 그 파일을 읽는다(`Dockerfile`은 `COPY VERSION`). 값은 그대로라 동작 변화가 없다.
3. `verify_production_boundary.py`의 `--version` 기본값을 그 파일로 바꾸고, 버전 목록 조건은 "durable evidence를 항상 확인"으로 바꾼다.
4. **소유자 작업:** 워크플로의 리터럴을 한 번만 `"$(cat VERSION)"`로 바꾼다. 예: `p1-remote.yml`의 `--version "0.43.0-p4.18"`.
5. `contracts/version_pins.ts` 검사는 "리터럴이 남아 있으면 실패"로 뒤집는다.
6. 그 뒤의 버전 올리기는 `VERSION` 한 줄과 CHANGELOG만 고친다.

## 순서와 위험
- 1~3은 에이전트가 할 수 있고, 4 전에는 버전을 올리지 않는다.
- 단계 이름(`P4.18`)을 단언하는 워크플로 검사는 버전 파일로 대체되지 않는다. 지울지 남길지는 소유자가 정한다.
- 롤백은 해당 커밋 되돌리기로 충분하다(데이터 형식 변화 없음).
