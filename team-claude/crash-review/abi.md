# 배포 구성, ABI, 빌드 도구가 맞지 않음

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## ABI-01 — 한 scope에서 async let을 둘 넘게 써, 컴파일러가 작업 메모리를 정리하는 순서를 틀려 런타임이 중단됨

한 scope에 `async let`이 둘 넘게 있으면 컴파일러가 만든 정리 코드가 작업 메모리를 만든 순서의 반대로 풀어야 합니다. 이 순서를 틀리는 컴파일러 버그가 두 번 났습니다. Swift 6.3 debug 빌드에서 두 `async let`이 모두 오류로 끝나면 「freed pointer was not the last allocation」으로 중단됐고(ai#784), AIAgentCore 1.24.2 배포본에서는 오류를 던지지 않는 `async let x: Void` 두 개도 `asyncLet_finish_after_task_completion` → `swift_task_dealloc`에서 SIGABRT로 죽었습니다. 1.24.2는 CI 배포 빌드(Xcode 26.3, Release 최적화, BUILD_LIBRARY_FOR_DISTRIBUTION)에서만 났고, 같은 소스를 Debug나 Xcode 26.6 Release로 빌드하면 나지 않았습니다. 우리 로직은 맞고 인자 하나를 더한 정상 변경에서 최적화 결과가 깨진 것이라, 코드 리뷰와 소스 빌드 테스트로는 보이지 않습니다.

정적 규칙: ABI-01

확인 절차:

1. diff에서 `async let`을 찾고 같은 scope에 두 개 넘게 있는지 셉니다. 초기식에 try가 있는지와 상관없이 셉니다(Core 1.24.2는 오류를 던지지 않는 `async let x: Void` 두 개에서 죽었습니다).
2. 두 개 넘게 있으면 task group(`withTaskGroup`, `withThrowingTaskGroup`)으로 바꾸거나, 동시에 돌 필요가 없으면 차례로 await하라고 지적합니다(ai#784, Core 1.24.2 hotfix).
3. 이미 있던 `async let` 쌍에 인자만 더한 diff도 지적합니다. 1.24.2는 7월부터 있던 `async let` 쌍에 `owner` 인자 하나를 더한 변경에서 최적화 결과가 깨졌습니다.
4. 고친 diff라면 검증을 소스 빌드가 아니라 CI가 만든 Release 배포 xcframework를 넣은 앱으로 했는지 확인하고, 아니면 그렇게 확인하라고 적습니다.

나쁜 예:

```swift
// AIAgentMessengerMain.Authenticator.swift (Core 1.24.2, 채팅 화면 진입 직후 크래시)
async let cpaSubmission: Void = self.submitCPAAuthorizationCodesIfNeeded(aiAgentId: id, codes: codes)
async let resourceLoad: Void = self.loadAgentResources(setting: setting, owner: connectionInfo.mediaOwner)
_ = await (cpaSubmission, resourceLoad)

// ai#784 (Swift 6.3 debug 빌드 중단)
async let messages = try fetchMessages()
async let members = try fetchMembers()
let (m, u) = try await (messages, members)
```

고친 예:

```swift
// 오류가 없는 두 작업: task group
await withTaskGroup(of: Void.self) { group in
    group.addTask { await self.submitCPAAuthorizationCodesIfNeeded(aiAgentId: id, codes: codes) }
    group.addTask { await self.loadAgentResources(setting: setting, owner: connectionInfo.mediaOwner) }
}

// 오류를 던지는 두 작업: throwing task group
try await withThrowingTaskGroup(of: Part.self) { group in
    group.addTask { .messages(try await fetchMessages()) }
    group.addTask { .members(try await fetchMembers()) }
    for try await part in group { apply(part) }
}

// 동시에 돌 필요가 없으면 차례로 await 해도 된다
```

## ABI-02 — 공개 클래스 메서드를 본체와 extension 사이에서 옮기거나 extension에 overload로 둠

Chat 4.0.12에서 deprecated `add(_:identifier:)` overload 세 개를 extension 파일로 옮겼더니 UIKit에서 부를 때 크래시가 났고, 클래스 본체로 되돌리자 사라졌습니다(chat#441). 당시 원인은 밝히지 못했지만, 바이너리로 배포하는 클래스에서 메서드 위치를 바꾸면 다른 모듈의 호출이 깨질 수 있다는 기록입니다.

정적 규칙: ABI-02

확인 절차:

1. diff에서 public, open 메서드가 지워진 파일과 같은 이름으로 추가된 파일을 짝지어, 클래스 본체에서 extension으로(또는 반대로) 옮겨진 메서드를 찾습니다.
2. extension 안에 같은 이름으로 overload한 deprecated class func나 static func가 있으면 지적합니다.
3. 옮긴 것이 맞으면 ABI 검사 workflow(chat-ios의 check-abi-compatibility.yml, `/abi` 댓글로 실행)를 돌렸는지, UIKit 바이너리에서 그 메서드를 부르는 확인을 했는지 묻습니다.

나쁜 예:

```swift
extension SendbirdChat {
    @available(*, deprecated, renamed: "addUserEventDelegate")
    public class func add(_ delegate: UserEventDelegate, identifier: String) { addUserEventDelegate(delegate, identifier: identifier) }
    @available(*, deprecated, renamed: "addConnectionDelegate")
    public class func add(_ delegate: ConnectionDelegate, identifier: String) { addConnectionDelegate(delegate, identifier: identifier) }
}
```

고친 예:

```swift
public class SendbirdChat: NSObject {
    @available(*, deprecated, message: "This method is deprecated in 4.0.12.", renamed: "addUserEventDelegate(_:identifier:)")
    public class func add(_ delegate: UserEventDelegate, identifier: String) {
        main.addUserEventDelegate(delegate, identifier: identifier)
    }
}
```

## ABI-03 — 공개 심볼을 모듈 사이로 옮겨 이전 버전 바이너리와 ABI가 맞지 않음

Auth 모듈 분리로 User, Stat, delegate의 공개 심볼이 바뀌었고, SDKInfo를 Auth로 옮겨 ABI가 맞지 않고 Info 타입의 인코딩 브리지가 깨졌습니다. Chat이 하위 호환을 깨자 UIKit 3.3.1은 첫 화면에서 크래시가 났습니다. 이런 변경은 Swift 파일 diff만 봐서는 드러나지 않고, 이전 바이너리와 비교해야 보입니다.

정적 규칙: ABI-03

확인 절차:

1. diff에서 지워진 public, open 선언과 추가된 public, open 선언을 이름으로 짝짓습니다. 같은 이름이 다른 repo나 모듈(chat-ios와 auth-ios)로 옮겨졌으면 지적합니다.
2. NSObject를 상속하거나 NSCoding, Codable로 저장되는 타입이면 저장된 데이터를 읽는 쪽(인코딩 브리지, NSKeyedUnarchiver 클래스 이름)이 함께 바뀌었는지 확인합니다. InfoBridgingTests 같은 테스트가 없으면 요청합니다.
3. PR 본문이나 댓글에 check-abi-compatibility workflow 결과가 없으면 `/abi` 실행을 요청합니다.

나쁜 예:

```swift
// chat-ios에서 삭제
public class SendbirdSDKInfo: NSObject, Codable { }

// auth-ios에 추가
public class SendbirdSDKInfo: NSObject, Codable { }   // 모듈 이름이 바뀌어 mangled name과 NSCoding 클래스 이름이 달라짐
```

고친 예:

```swift
// Chat에 남겨 공개 심볼을 그대로 둠 (chat#1543)
public class SendbirdSDKInfo: NSObject, Codable { }

// 옮겨야 하면 이전 모듈 이름을 남김
@_originallyDefinedIn(module: "SendbirdChatSDK", iOS 13)
public class SendbirdSDKInfo: NSObject, Codable { }
```

## ABI-04 — UIKit이 적은 Chat 최소 버전이 실제로 빌드에 쓴 버전보다 낮음

UIKit이 요구하는 Chat 최소 버전을 실제로 필요한 버전보다 낮게 적어, 낮은 Chat을 쓰는 앱이 시작할 때 missing symbol로 종료됐습니다. 의존 규칙 때문에 UIKit이 3.20.0에서 3.21.0으로 자동으로 올라간 뒤 채널을 열 때 크래시가 난 건도 있었는데, 그때 resolve된 Chat 버전은 기록되지 않았습니다. 같은 소스로 여러 제품을 배포하면 제품마다 최소 버전이 갈라질 수 있습니다. 2026-11에 UIKit은 Chat 4.39.12를 요구하는데, SendbirdUIKit 폴더 전체를 함께 빌드하는 SendbirdSwiftUI는 4.39.6에 머물러 있었습니다. 그래서 쿠팡 크래시를 고친 Chat 수정(4.39.9, 4.39.12)이 SwiftUI 앱에는 보장되지 않았습니다.

정적 규칙: ABI-04, ABI-04B

확인 절차:

1. uikit-ios diff에서 Chat SDK 심볼(SendbirdChat., GroupChannel., BaseMessage. 등)을 새로 쓰는 줄을 찾습니다.
2. chat-ios의 CHANGELOG나 `- Since:` 주석에서 그 심볼이 생긴 버전을 찾아 Base.xcconfig의 SENDBIRD_CHAT_SDK_VERSION과 비교합니다. 최소 버전이 더 낮으면 지적합니다.
3. Base.xcconfig의 버전이 바뀌었으면 Package.swift와 podspec에 같은 값이 들어가는지(update_versions.sh 실행) 확인합니다.

나쁜 예:

```swift
# uikit-ios/Configurations/Base.xcconfig
SENDBIRD_CHAT_SDK_VERSION = 4.39.6     # Package.swift의 from:, podspec의 >=로 들어감

# uikit-ios/project.yml (CI 빌드)
sendbird-chat-sdk-ios:
  from: 4.39.6                         # CI는 가장 최신 Chat으로 빌드하고 테스트함
```

고친 예:

```swift
# CI에 최소 버전 고정 job을 더함
sendbird-chat-sdk-ios:
  exactVersion: ${SENDBIRD_CHAT_SDK_VERSION}   # 선언한 최소 버전으로 빌드와 테스트
# 새 Chat API를 쓴 PR은 SENDBIRD_CHAT_SDK_VERSION을 그 API가 생긴 버전으로 올림
```

## ABI-05 — 여러 Sendbird 패키지를 한 앱에 함께 넣었을 때 같은 SDK를 다르게 resolve함

Chat 패키지에 Wrapper가 추가된 뒤 SendbirdSwiftUI와 SendbirdUIMessageTemplate이 SendbirdChatSDK를 서로 다르게 resolve해 Library not loaded로 종료됐습니다. AIAgentMessenger와 ChatSDK를 함께 import하면 크래시가 난다는 건(Just Eat Takeaway)은 티켓에 원인 기록이 없습니다. 패키지 하나씩 빌드하는 CI로는 이런 조합이 보이지 않습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 Package.swift, *.podspec, project.yml, *.xcconfig의 dependencies, products, binaryTarget, s.dependency, type 변경을 찾습니다.
2. 바뀐 패키지를 의존하는 다른 Sendbird 패키지(SwiftUI, MessageTemplate, AIAgentMessenger)가 같은 SDK를 다른 경로로 받는지 봅니다. 두 경로가 생기면 지적합니다.
3. PR 본문에 조합 앱 실행 결과가 없으면 요청합니다.

나쁜 예:

```swift
dyld: Library not loaded: @rpath/SendbirdChatSDK.framework
  Referenced from: SendbirdSwiftUI, SendbirdUIMessageTemplate
// UIKit, SwiftUI 타깃이 SendbirdChatSDK를 직접 의존하고 Wrapper도 같은 SDK를 들고 옴
```

고친 예:

```swift
// UIKit, SwiftUI 타깃에서 SendbirdChatSDK 직접 의존을 빼고 한 경로로만 받음 (uikit#1357, uikit#1360)
.target(name: "SendbirdSwiftUI", dependencies: ["SendbirdUIKit"])
```

## ABI-06 — URLSession을 가로채는 외부 SDK가 있는 앱에서 SDK 네트워크 경로가 깨짐

Paytm 4.25.8은 Firebase Performance Monitoring이 URLSession 작업을 계측하는 경로의 `_CFNetworkSetHSTSStoragePath`에서 크래시가 났고 원인을 찾지 못했습니다. 같은 고객의 SessionWebSocketEngine.start, NSURLSession delegate 크래시도 Won't Do로 닫혔습니다. 우리 테스트 앱에는 이런 계측 SDK가 없어 재현할 환경이 없었습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 URLSession(configuration:delegate:delegateQueue:)와 URLSessionDelegate 구현 변경을 찾습니다.
2. 엔진이나 세션을 바꿀 때 이전 세션을 invalidate하고, delegate 콜백에서 그 세션이 현재 세션인지 확인하는지 봅니다. 없으면 지적합니다.
3. PR 본문에 Firebase Performance를 넣은 앱으로 확인한 기록이 없으면 요청합니다.

나쁜 예:

```swift
let session = URLSession(configuration: config, delegate: self, delegateQueue: queue)
// 외부 SDK가 URLSession 생성과 delegate 메서드를 swizzle함
// 엔진 교체 중 이전 세션의 delegate 콜백이 해제 중인 self로 들어옴
```

고친 예:

```swift
let session = URLSession(configuration: config, delegate: WeakSessionDelegate(owner: self), delegateQueue: queue)
// 엔진을 바꿀 때 이전 세션을 invalidateAndCancel하고 콜백에서 세션이 현재 세션인지 확인
```

## ABI-07 — 동적 Core를 CocoaPods로 배포할 때 하위 Pod의 library evolution과 embedding을 같이 바꾸지 않음

Core xcframework를 동적으로 바꾸면 하위 Pod(MarkdownUI, NetworkImage)도 library evolution과 embedding 조건을 맞춰야 합니다. 맞지 않으면 dyld가 protocol descriptor를 찾지 못하거나 Library not loaded로 앱이 켜지지 않습니다. 지금 배포에는 해당하지 않습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 binary-frameworks.yml, *.podspec, Package.swift의 linkage나 BUILD_LIBRARY_FOR_DISTRIBUTION을 바꾸는지 봅니다.
2. 바꾸면 하위 Pod와 Core 의존 관계, 소비자 앱 실행 확인이 PR 본문에 있는지 확인하고 없으면 「확인 필요」로 남깁니다.

나쁜 예:

```swift
# binary-frameworks.yml: Core를 dynamic + library evolution으로 빌드
# SendbirdMarkdownUI.podspec: BUILD_LIBRARY_FOR_DISTRIBUTION 없음, Core가 하위 Pod를 직접 의존하지 않음
```

고친 예:

```swift
# 동적 Core를 Pod에 채택하는 릴리스에서
# 1. 하위 podspec에 BUILD_LIBRARY_FOR_DISTRIBUTION = YES
# 2. Core podspec이 하위 Pod를 dependency로 선언
# 3. use_frameworks! 소비자 앱과 SPM 소비자 앱으로 실행 확인 (otool -L, nm)
```

## VIEW-01 — 앱이 고정한 MarkdownUI revision이 크래시 수정보다 오래됨

AI Agent v2는 reseat-project.yml에서 sendbird-ios-distribution을 커밋 2ebdc26으로 고정합니다. 그 뒤 distribution에 머리글보다 칸이 적은 표 행 방어(dist#124)와 inline 조각을 균형 있게 잇는 수정(dist#125)이 들어갔지만 v2 빌드에는 들어오지 않습니다. 그래서 이미 고친 크래시가 v2 대화 화면에서는 그대로 납니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff와 저장소에서 reseat-project.yml, project.yml, Package.swift, podspec의 revision, exact, branch 고정 줄을 모두 찾습니다.
2. 고정한 커밋과 그 저장소 main(또는 최신 릴리스 태그) 사이 커밋을 git log <고정 커밋>..origin/main으로 보고, 크래시 수정 커밋이나 크래시 규칙 항목에 적힌 PR(dist#124, dist#125처럼)이 있는지 확인합니다.
3. 그런 커밋이 있으면 고정을 올리라고 지적합니다. 올릴 수 없는 사정이 PR에 적혀 있으면, 호출부에서 그 입력을 막는 임시 방어(HTML 표를 일반 글로 바꿈 등)가 있는지 확인하고 없으면 지적합니다.

나쁜 예:

```swift
# reseat-project.yml
  # Temporary: head of the unmerged sendbird-ios-distribution#119 branch (AA-18604).
  # Switch to a release tag once the renderer product is released.
  SendbirdDistribution:
    url: https://github.com/sendbird/sendbird-ios-distribution
    revision: 2ebdc26881f6426c5d87b2b6811317f05850bd59
```

고친 예:

```swift
# reseat-project.yml
  # 크래시 수정(dist#124 표 칸 방어, dist#125 inline 균형 연결)이 든 릴리스 이상으로 고정합니다.
  SendbirdDistribution:
    url: https://github.com/sendbird/sendbird-ios-distribution
    from: <dist#124, #125가 든 릴리스 버전>
```

## VIEW-04 — C 의존성 빌드 설정에 NDEBUG가 없어 배포 빌드에 assert가 남음

binary-frameworks.yml의 SendbirdMarkdownUI 타깃은 cmark-gfm C 소스를 함께 빌드하는데 GCC_PREPROCESSOR_DEFINITIONS에 NDEBUG가 없습니다. 그래서 Release xcframework에도 cmark의 assert가 살아 있어, 파서 전제가 한 번이라도 어긋나면 표시가 깨지는 대신 앱이 종료됩니다.

정적 규칙: VIEW-04

확인 절차:

1. diff에서 C 소스를 포함한 타깃 설정(binary-frameworks.yml, project.yml, podspec의 pod_target_xcconfig, Package.swift의 cSettings)을 찾습니다.
2. Release 구성의 GCC_PREPROCESSOR_DEFINITIONS나 cSettings의 .define에 NDEBUG가 있는지 봅니다.
3. 없으면 지적하고, 만든 xcframework 바이너리에 nm -u로 ___assert_rtn 참조가 남았는지 확인하라고 적습니다.

나쁜 예:

```swift
settings:
  base:
    PRODUCT_NAME: SendbirdMarkdownUI
    GCC_PREPROCESSOR_DEFINITIONS: "$(inherited) CMARK_GFM_STATIC_DEFINE=1 CMARK_THREADING=1"
```

고친 예:

```swift
settings:
  base:
    PRODUCT_NAME: SendbirdMarkdownUI
    GCC_PREPROCESSOR_DEFINITIONS: "$(inherited) CMARK_GFM_STATIC_DEFINE=1 CMARK_THREADING=1"
  configs:
    Release:
      GCC_PREPROCESSOR_DEFINITIONS: "$(inherited) CMARK_GFM_STATIC_DEFINE=1 CMARK_THREADING=1 NDEBUG=1"
```

## VIEW-07 — UIKit 비공개 키를 KVC로 읽음

value(forKey: "searchField")처럼 UIKit이 공개하지 않은 키를 KVC로 읽으면, iOS가 그 키를 없애거나 이름을 바꾸는 날 NSUnknownKeyException으로 앱이 종료됩니다. 지금 iOS에서는 동작해 테스트로는 드러나지 않습니다.

정적 규칙: VIEW-07

확인 절차:

1. diff에서 value(forKey:)와 setValue(_:forKey:) 호출을 찾습니다.
2. 받는 객체가 UIKit 뷰나 컨트롤러이고 키가 문서화된 프로퍼티가 아니면(searchField, cancelButton, _로 시작하는 키 등) 지적합니다.
3. 같은 일을 하는 공개 API(searchTextField, appearance(whenContainedInInstancesOf:))가 있는지 함께 적습니다.

나쁜 예:

```swift
if let textField = searchBar.value(forKey: "searchField") as? UITextField {
    // ...
}
if let searchBar = self.titleView as? UISearchBar,
   let cancelButton = searchBar.value(forKey: "cancelButton") as? UIButton {
    cancelButton.isEnabled = true
}
```

고친 예:

```swift
let textField = searchBar.searchTextField   // iOS 13 이상 공개 API
// 취소 버튼은 비공개 키 대신 공개 appearance로 바꿉니다
UIButton.appearance(whenContainedInInstancesOf: [UISearchBar.self]).isEnabled = true
```
