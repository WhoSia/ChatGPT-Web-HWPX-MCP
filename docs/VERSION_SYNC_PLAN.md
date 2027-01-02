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

## 남은 것
- 워크플로 리터럴 정리는 다른 변경(84368d0~ca410a3, `server_p2.py` 읽기)으로 끝났다. 이 상태를 `test_workflows_do_not_hardcode_the_served_version`이 지킨다.
- 다른 단계의 고유 pin(예: P4.17 코퍼스 제품 `0.42.0-p4.17`)은 의도된 것이라 검사 대상이 아니다.
- 다음 버전 올리기는 `server_p2.py`의 `P2_VERSION`/`core.PHASE` 두 줄과 `docs/` 변경 이력만 고치면 된다.
- 셸에서 버전을 읽을 때는 빈 값을 실패로 처리한다(2027-01-02 실행 검증, 현재 값 `0.43.0-p4.18`):

```sh
V=$(sed -n 's/^P2_VERSION = "\(.*\)"/\1/p' server_p2.py); test -n "$V" || exit 1
```

## 순서와 위험
- 버전을 올리기 전에는 워크플로 검사(`test_workflows_do_not_hardcode_the_served_version`)가 통과하는지 확인한다.
- 단계 이름(`P4.18`)을 단언하는 워크플로 검사는 버전 파일로 대체되지 않는다. 지울지 남길지는 소유자가 정한다.
- 롤백은 해당 커밋 되돌리기로 충분하다(데이터 형식 변화 없음).
