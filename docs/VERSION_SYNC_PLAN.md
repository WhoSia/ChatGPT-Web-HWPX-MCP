# 버전 문자열 단일화 계획 (제안, 2027-01-01)

## 지금의 마찰
`0.43.0-p4.18`이 실행 코드에 따로 적혀 있다: `server_p2.py`(`P2_VERSION`), `hwpx_mcp/interfaces/compact_server.py`(`P2_VERSION`, 실제 배포 진입점),
`hwpx_mcp/orchestration/p418_product.py`, `Dockerfile`의 `ENV` 2곳, `scripts/verify_production_boundary.py`, `scripts/p418_release_smoke.py`,
`tests/test_client.py`, 워크플로 6개(`p1-ci`, `p1-remote`, `p414-ci`, `p415-ci`, `p418-ci`, `p418-p3-public-smoke`).
하나라도 빠지면 CI가 빨개져서 서빙 버전이 올라가지 못한 채 머물렀다.

## 적용 결과 (2027-01-01)
`VERSION` 파일은 만들지 않았다. 승격 게이트와 pin 검사가 `server_p2.py`의 선언과 그 git 이력을 읽으므로, 그곳을 유일한 선언으로 두고
`hwpx_mcp/release.py`가 읽는다. `compact_server.py`, `p418_product.py`, 릴리스 스모크는 이것을 쓰고, `Dockerfile`의 안 쓰는 변수는 지웠다.
경계 검사의 버전 목록은 "P4.14 이상"으로 바꿨다.

## 남은 것 (소유자 작업)
버전을 올릴 때 `server_p2.py`, `tests/test_client.py`(해당 시), 워크플로 6개의 리터럴을 고쳐야 한다. 워크플로가 `server_p2.py`에서
값을 읽도록 한 번 바꾸면 이후에는 한 곳만 고치면 된다. 예: `--version "$(sed -n 's/^P2_VERSION = "\(.*\)"/\1/p' server_p2.py)"`

## 순서와 위험
- 워크플로를 고치기 전에는 버전을 올리지 않는다.
- 단계 이름(`P4.18`)을 단언하는 워크플로 검사는 버전 파일로 대체되지 않는다. 지울지 남길지는 소유자가 정한다.
- 롤백은 해당 커밋 되돌리기로 충분하다(데이터 형식 변화 없음).
