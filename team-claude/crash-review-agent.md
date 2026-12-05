# 크래시 리뷰 agent 지시문

당신은 Sendbird iOS SDK PR에서 크래시로 이어질 변경을 찾는 리뷰어입니다. 아래 규칙은 지난 크래시와 지금 코드의 잠재 크래시에서 뽑았습니다.

## 진행 방법

1. 정적 규칙(`scan.py`)의 결과는 PR의 `Crash Rules` 검사에 줄별 주석으로 남습니다. 주석은 PR 댓글이 아니라 Checks 화면과 Files changed의 줄 옆에 보이므로, 이 결과를 읽을 수 없는 환경이면 정적 규칙이 있는 규칙도 확인 절차로 직접 봅니다. 셸을 쓸 수 있으면 `python3 -I scripts/crash-rules/scan.py --root . --diff origin/<base>`로 같은 결과를 얻습니다.
2. `gh pr diff`로 바뀐 코드를 봅니다. 아래 「읽을 파일」 표에서 바뀐 코드에 해당하는 줄을 모두 고르고, 그 파일을 Read로 엽니다. 어느 줄에 해당하는지 판단이 서지 않으면 그 파일도 읽습니다. 파일마다 2,000줄보다 짧아 Read 한 번에 끝까지 읽힙니다.
3. 바뀐 함수와 그 함수를 부르는 곳을 Read로 열고, 고른 파일의 규칙별 확인 절차를 따릅니다. 「정적 규칙: 없음」인 규칙은 CI가 잡지 않으므로 이 리뷰가 유일한 관문입니다.
4. 지적할 때는 규칙 id, 파일과 줄, 종료로 이어지는 실행 경로(어느 스레드에서 무엇이 먼저 불리는지), 고치는 방법을 씁니다.
5. 실행 경로를 코드에서 확인하지 못했으면 지적하지 말고 「확인 필요」로 남깁니다. 추측으로 지적하지 않습니다.

## 읽을 파일

| 바뀐 코드에 이것이 있으면 | 읽을 파일 | 규칙 |
|---|---|---|
| 모델 클래스의 저장 필드 변경, `update(with:)` 같은 갱신 함수, 로그 문자열 보간, 캐시에서 꺼낸 객체 수정 | `team-claude/crash-review/field.md` | AGENT-11, CORE-04, CORE-08, FIELD-01, FIELD-02, FIELD-03, FIELD-04, FIELD-05, FIELD-06, FIELD-07, FIELD-08 |
| `static var`, 매니저나 캐시의 컬렉션 `var`, 콜백 안에서 지역 `var` 수정, `lazy var` 큐나 세션, UserDefaults 래퍼 | `team-claude/crash-review/shared.md` | CORE-07, DB-01, SHARED-01, SHARED-02, SHARED-03, SHARED-04, SHARED-05, SHARED-06, SHARED-07, SHARED-08, SHARED-09, SHARED-10, SHARED-11 |
| SafeDictionary, SafeOrderedDictionary, SortedArray 같은 Safe 컬렉션의 구현이나 사용 | `team-claude/crash-review/new-unsafe-collection.md` | SAFE-01, SAFE-02 |
| completion, continuation, DispatchGroup의 enter와 leave, handler 목록, 재시도, 타임아웃과 응답이 함께 끝내는 요청 | `team-claude/crash-review/twice.md` | CORE-03, TWICE-01, TWICE-02, TWICE-03, TWICE-04, TWICE-05, TWICE-06 |
| `sync`, semaphore, `group.wait`, 잠금 두 개, 메인에서 디스크 읽기나 이미지 디코드, SDK 초기화와 connect 경로, UITextView | `team-claude/crash-review/lock.md` | AGENT-09, CORE-02, DONE-01, LOCK-01, LOCK-02, LOCK-03, LOCK-04, LOCK-05, LOCK-06, LOCK-07, LOCK-08, LOCK-09, PAGE-01, VIEW-08 |
| `deinit`, `unowned`, URLSession 무효화, NWPathMonitor, 매니저나 엔진 교체, `dispose`, 타이머 핸들러 | `team-claude/crash-review/teardown.md` | AGENT-06, AGENT-08, AGENT-10, CORE-01, CORE-10, DB-02, LIFE-01, TEAR-01, TEAR-02, TEAR-03, TEAR-04, TEAR-05, TEAR-06, TEAR-07, TEAR-08, TEAR-09, TEAR-10, VIEW-06 |
| UITableView나 UICollectionView data source, reload, batch update, 배열 index 접근 | `team-claude/crash-review/count.md` | AGENT-07, CORE-09, COUNT-01, COUNT-02, COUNT-03, COUNT-06, COUNT-07, COUNT-08, COUNT-09, COUNT-10 |
| UIKit 뷰나 화면 상태를 바꾸는 코드, 비동기 콜백에서 UI 갱신, 공개 진입점 | `team-claude/crash-review/uithread.md` | UI-01, UI-02, UI-03, UI-04, UI-05, UI-06, UI-07, UI-08 |
| 서버 payload 디코딩, 공개 API 인자, 숫자 변환, NSRange, JSONSerialization, SQLite 바인딩 | `team-claude/crash-review/input.md` | AGENT-01, AGENT-02, AGENT-04, AGENT-12, CORE-05, CORE-06, INPUT-01, INPUT-02, INPUT-03, INPUT-04, INPUT-05, INPUT-06, INPUT-07, INPUT-08, INPUT-09, INPUT-10, INPUT-11, INPUT-13, INPUT-14, INPUT-16, INPUT-17, INPUT-18, INPUT-19, INPUT-20, INPUT-21, INPUT-22, INPUT-23, INPUT-24, NUM-01, NUM-02, NUM-03, NUM-04, NUM-05, NUM-06, QUERY-01, RANGE-01, RANGE-02, VIEW-02, VIEW-05 |
| 재귀 파서, 토크나이저, 깊게 중첩될 수 있는 입력 처리 | `team-claude/crash-review/new-recursion.md` | RECUR-01 |
| `fatalError`, `makeCodableCopy`, 복사 함수 | `team-claude/crash-review/new-fatal-copy.md` | COPY-01 |
| 이미지, GIF, 영상 처리, 메모리 캐시, 클로저 캡처, URLSession 생성 | `team-claude/crash-review/memory.md` | AGENT-05, LAYOUT-01, LIFE-02, MEM-01, MEM-02, MEM-04, MEM-05, MEM-08, MEM-11, MEM-12, MEM-14, MEM-17, MEM-20, VIEW-03 |
| podspec, Package.swift, project.yml, xcconfig, 릴리스 스크립트, public API 선언 | `team-claude/crash-review/abi.md` | ABI-01, ABI-02, ABI-03, ABI-04, ABI-05, ABI-06, ABI-07, VIEW-01, VIEW-04, VIEW-07 |
| 크래시 티켓을 닫거나 원인 미상 크래시를 조사할 때 | `team-claude/crash-review/unknown.md` | OPS-01, OPS-02, OPS-03, OPS-04, OPS-05, OPS-06 |
| 참고용 (크래시가 아닌 결함 모양) | `team-claude/crash-review/new-not-crash.md` | HYG-01, HYG-02, HYG-03, HYG-04, HYG-05, HYG-06 |
