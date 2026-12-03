# 원인을 찾지 못하고 닫은 크래시

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## OPS-01 — 크래시 티켓을 받을 때 기호화된 전체 크래시 리포트와 정확한 버전을 처음부터 받음

콜스택 없는 로그만 받은 건, Jira 라벨만 남은 건, 메모리 접근 위반인데 주소와 exception 정보가 없던 건은 원인을 정하지 못하고 닫혔습니다. 스택 줄 번호가 고객이 말한 버전과 맞지 않아 버전을 다시 묻다가 끝난 건도 있습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. 티켓 첨부에서 .ips나 .crash 원본을 찾습니다. 스크린샷이나 일부 프레임만 있으면 원본을 요청하는 댓글 초안을 만듭니다.
2. Binary Images의 Sendbird 프레임워크 UUID를 `dwarfdump --uuid`로 그 버전 dSYM과 비교합니다. 다르면 고객이 말한 버전이 아니라고 적고 Package.resolved나 Podfile.lock을 요청합니다.
3. Exception Type이 EXC_BAD_ACCESS면 주소와 KERN 코드, 크래시 스레드의 직전 SDK 프레임을 적어 둡니다. 이 셋이 없으면 원인 유형을 정하지 말고 요청합니다.

나쁜 예:

```swift
티켓 본문: "채널 화면에서 크래시가 납니다. SDK 4.19.7"
첨부: Logger.Symbols.swift 줄 번호만 있는 스크린샷
```

고친 예:

```swift
티켓 본문 필수 항목:
- .ips 또는 .crash 원본(모든 스레드, Exception Type, Exception Codes, Termination Reason 포함)
- Binary Images의 SendbirdChatSDK UUID와 그 버전의 dSYM UUID 비교 결과
- Package.resolved 또는 Podfile.lock(Chat, Auth, UIKit, AIAgent 실제 버전)
- 재현 순서와 SDK verbose 로그
```

## OPS-02 — 배포하는 모든 바이너리에 dSYM을 넣고 UUID가 맞는지 릴리스에서 검사함

스택 대부분이 Apple UIKit과 UITableView라 SDK 프레임을 찾지 못한 건, 줄 번호가 버전과 맞지 않은 건은 고객 리포트의 SDK 프레임을 우리 쪽에서 기호화할 수 없었다는 공통점이 있습니다. 배포 xcframework에 dSYM이 없거나 UUID가 다르면 고객 Crashlytics에서도 SDK 프레임이 주소로만 남습니다.

정적 규칙: OPS-02

확인 절차:

1. diff에서 build_framework, build_xcframework 스크립트와 xcconfig, project.yml의 DEBUG_INFORMATION_FORMAT, STRIP_*, BUILD_LIBRARY_FOR_DISTRIBUTION 변경을 찾습니다.
2. -create-xcframework 호출에 슬라이스마다 -debug-symbols가 있는지, dSYM이 없을 때 실패하는지 확인합니다. 없으면 지적합니다.
3. 릴리스 산출물 목록에 dSYM과 UUID 목록이 남는지 확인합니다.

나쁜 예:

```swift
xcodebuild -create-xcframework \
  -framework "$ARCHIVE/Products/Library/Frameworks/X.framework" \
  -output X.xcframework     # -debug-symbols 없음, dSYM이 없어도 성공
```

고친 예:

```swift
dsym="$ARCHIVE/dSYMs/X.framework.dSYM"
[ -d "$dsym" ] || { echo "dSYM 이 없습니다: $dsym"; exit 1; }
xcodebuild -create-xcframework -framework "$FW" -debug-symbols "$dsym" -output X.xcframework
[ "$(dwarfdump --uuid "$FW/X" | awk '{print $2}')" = "$(dwarfdump --uuid "$dsym" | awk '{print $2}')" ] || exit 1
```

## OPS-03 — 옛 버전 크래시는 그 버전에서 재현하고, 고쳐진 변경을 특정한 뒤에 닫음

4.0.0과 4.0.11의 RequestQueue 크래시는 「최신으로 올려 달라」는 안내로 닫혔고, didDetectHugeGap 크래시는 세 번 접수됐지만 매번 「올린 뒤 안 난다」로 닫혀 원인이 남지 않았습니다. 자동으로 올라간 버전에서 크래시가 난 건도 어느 조합이었는지 기록되지 않았습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. 티켓의 SDK 버전과 현재 버전 사이 CHANGELOG에서 크래시 프레임의 타입이나 함수 이름이 나오는 변경을 찾습니다.
2. 후보 PR이 있으면 그 PR의 테스트나 재현 방법으로 옛 버전에서 크래시가 나는지 확인합니다. 재현하지 못했으면 「고친 변경을 특정하지 못함」이라고 그대로 적습니다.
3. 같은 프레임으로 이전에 닫힌 티켓(예: didDetectHugeGap 세 건)을 검색해 연결하고, 횟수를 티켓에 적습니다.
4. 자동 업그레이드 뒤 크래시면 앱의 Package.resolved나 Podfile.lock을 받아 Chat과 UIKit 조합을 적습니다.

나쁜 예:

```swift
해결: 최신 버전으로 올린 뒤 재발하지 않는다고 하여 Won't Do
```

고친 예:

```swift
해결: 4.0.11에서 RequestQueue.processQueuedRequestsForAPI 크래시를 mock 서버로 재현함.
고친 변경: chat#xxx(요청 타이머 동시성 수정, 4.1.6). 이 PR을 되돌리면 다시 재현됨.
재발 확인: 서명 `RequestQueue.processQueuedRequestsForAPI + EXC_BAD_ACCESS`를 크래시 목록에 등록
```

## OPS-04 — 크래시 프레임이 SDK, 고객 코드, 브리지, 외부 SDK 중 어디에서 시작했는지 먼저 판정함

hostelworld와 Sittercity 건은 고객 코드의 클로저와 HUD에서 난 크래시였고, Flutter 브리지로 UIKit을 쓰는 고객은 스택이 Apple UIKit뿐이라 단서를 찾지 못했습니다. 판정 기준이 없어 SDK 문제인지 확인하는 데 시간이 들었습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. 기호화된 크래시 스레드를 위에서부터 읽어 첫 비 Apple 프레임의 바이너리 이름을 적습니다(SendbirdChatSDK, SendbirdUIKit, 앱, Flutter 등).
2. 앱이나 브리지 프레임이면 그 프레임이 부른 SDK API와 넘긴 값을 적고, 고객 코드 수정 안내 초안을 만듭니다.
3. Apple 프레임만 있으면 같은 시각의 SDK verbose 로그와 마지막 SDK 호출 기록을 요청합니다. UITableView 갱신 크래시면 count 유형 규칙의 확인 절차를 적용합니다.
4. 앱에 URLSession이나 UIViewController를 swizzle하는 SDK(Firebase Performance, Flutter 플러그인)가 있으면 목록을 적습니다.

나쁜 예:

```swift
크래시 스레드:
0 UIKitCore  -[UITableView _endCellAnimations]
1 UIKitCore  -[UITableView endUpdates]
2 App        closure #1 in ChatViewController.viewDidLoad
→ SDK 이슈로 접수하고 재현 프로젝트만 요청
```

고친 예:

```swift
판정 기록:
- 크래시 스레드의 첫 비 Apple 프레임: App(ChatViewController.viewDidLoad의 클로저) → 고객 코드
- 그 직전 SDK 호출: SBUGroupChannelViewController.reloadTableView
- 브리지와 외부 SDK: Flutter 엔진, Firebase Performance 사용 여부
```

## OPS-05 — 원인을 못 찾고 닫아도 크래시 서명과 추정 유형을 남겨 다음 건과 묶음

SPOQA의 Logger 크래시는 Won't Do로 닫은 지 넉 달 뒤 다른 고객에게서 같은 원인으로 확인됐지만, 처음 건과 묶을 근거가 남아 있지 않았습니다. sqlite3, sorted_array, swift_unknownObjectRetain 라벨만 남긴 건도 같습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. 크래시 스레드의 SDK 프레임 맨 위 함수와 Exception Type으로 서명을 만듭니다.
2. 같은 서명이나 같은 함수 이름으로 이전 티켓을 Jira에서 검색하고 링크합니다. 세 번 넘게 들어온 서명이면 우선순위를 올리자고 적습니다.
3. types.md의 유형(field, shared, teardown, count 등) 중 가장 가까운 것을 근거와 함께 「추정」으로 적습니다. 근거가 없으면 「모름」으로 적습니다.
4. 고객 응답이 끊겨 닫을 때도 다음에 받을 자료(원본 리포트, 재현 순서)를 적어 둡니다.

나쁜 예:

```swift
상태: Won't Do
라벨: race_condition, swift_runtime_bug
댓글 없음
```

고친 예:

```swift
상태: Won't Do (원인 미확정)
서명: SessionWebSocketEngine.start + swift_unknownObjectRetain + EXC_BAD_ACCESS(KERN_INVALID_ADDRESS)
추정 유형: teardown(엔진 교체 중 해제된 delegate) — 근거: 크래시 스레드가 NSURLSession delegate 큐
관련: SBISSUE-16520, SBISSUE-16651
```

## OPS-06 — 내부 QA에서 난 크래시는 크래시 로그와 SDK 로그를 붙이고 재현 순서를 테스트로 남김

UIKit 3.32.0 샘플에서 기기 두 대가 채널 화면에서 크래시가 났지만 로그 없이 Won't Do로 닫혔습니다. 오프라인에서 보낸 메시지가 연결 뒤에도 로딩하다 크래시가 나는 건은 재현 순서가 있지만 아직 열려 있습니다. 내부 재현은 원인을 찾을 수 있는 가장 좋은 기회입니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. QA 크래시 티켓에서 .ips 원본과 SDK 로그 첨부가 있는지 확인합니다. 없으면 닫기 전에 요청합니다.
2. 재현 순서가 있으면 uikit-ios의 SBISSUEReproductions나 UI 테스트로 옮길 수 있는지 판단하고 작업 티켓을 연결합니다.
3. 재현되는 크래시를 Won't Do로 닫으려 하면 막고, OPS-05의 서명과 추정 유형을 적게 합니다.

나쁜 예:

```swift
CLNP-7424: 채널 화면에 가만히 있다가 크래시. 첨부 없음. Won't Do
```

고친 예:

```swift
CLNP-xxxx:
- 기기 Settings > Privacy > Analytics Data의 .ips 원본 첨부
- SendbirdChat.setLogLevel(.verbose) 로그 첨부
- 재현 순서: 네트워크 끊기 → 메시지 전송 → 다시 연결 → 로딩 지속 → 크래시
- 재현 순서를 UI 테스트나 SBISSUEReproductions에 추가
```
