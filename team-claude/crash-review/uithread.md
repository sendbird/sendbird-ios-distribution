# 메인 스레드 밖에서 UI를 고치거나 준비 안 된 뷰를 씀

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## UI-01 — Mirror로 프로퍼티를 돌면서 NSObject 캐스팅을 LayoutSlot 확인보다 먼저 함

의존성 주입이 Mirror.children을 돌며 `as? NSObject`를 먼저 시도하면, 하위 클래스 초기화 중이라 아직 nil인 @LayoutSlot 저장값이 NSObject로 브리징되면서 런타임이 null 포인터로 종료합니다. 캐스팅에 실패한 slot의 이전 값이 남거나 해제 때 핸들러를 정리하지 않는 문제도 같은 코드에 있었습니다.

정적 규칙: UI-01

확인 절차:

1. diff에서 `Mirror(reflecting:)`과 `.children` 순회를 찾고, 본문의 캐스팅 순서를 위에서부터 적습니다.
2. `as? NSObject`가 LayoutSlot이나 InjectableLayoutSlot 확인보다 앞이면 지적합니다. v1에서 고친 ai#583 순서와 비교합니다.
3. 이 순회를 부르는 곳(SBAView, SBACollectionViewCell, SBATableViewCell의 messengerInfo 설정, 대화 화면 viewDidLoad)이 하위 클래스 init 중에 불릴 수 있는지 확인합니다. 그렇다면 고객 커스텀 헤더에 @LayoutSlot을 선언한 시나리오를 테스트로 요구합니다.
4. LayoutSlot의 캐스팅이 실패했을 때 이전 값을 nil로 지우고 deinit에서 핸들러와 뷰를 정리하는지도 확인합니다(ai#303).

나쁜 예:

```swift
// v1 SBAMessengerInfo.swift:120-134, v2 MessengerInfo.swift:119-133
for child in mirror.children {
    if let object = child.value as? NSObject {
        processChild(object, messengerInfo: messengerInfo, visitedObjects: &visitedObjects)
        continue
    }
    if let object = child.value as? LayoutSlot {
        processChild(object, messengerInfo: messengerInfo, visitedObjects: &visitedObjects)
    }
}
```

고친 예:

```swift
// ai#583
for child in mirror.children {
    if let object = child.value as? LayoutSlot {
        processChild(object, messengerInfo: messengerInfo, visitedObjects: &visitedObjects)
        continue
    }
    if let object = child.value as? InjectableLayoutSlot {
        processChild(object, messengerInfo: messengerInfo, visitedObjects: &visitedObjects)
        continue
    }
    if let object = child.value as? NSObject {
        processChild(object, messengerInfo: messengerInfo, visitedObjects: &visitedObjects)
    }
}
```

## UI-02 — Task 안에서 completion을 메인으로 넘기지 않고 부름

@MainActor가 아닌 타입에서 만든 `Task { }`는 글로벌 executor에서 돕니다. 그 안에서 부른 completion은 백그라운드 스레드에서 실행되고, 호출자가 그 안에서 collection을 교체하거나 tableView를 갱신하면 메인의 읽기와 겹쳐 해제된 객체 접근이나 UIKit 예외로 종료됩니다.

정적 규칙: UI-02

확인 절차:

1. diff에서 `Task {`와 `Task(priority:) {`를 찾고, 감싼 타입이나 함수에 @MainActor가 있는지 선언까지 확인합니다.
2. Task 본문에서 completion, completionHandler, handler 호출을 찾고 MainActor.run, DispatchQueue.main, serviceQueue로 감쌌는지 봅니다.
3. 감싸지 않았다면 그 completion을 넘긴 호출자를 모두 찾습니다. 공개 래퍼가 serviceQueue로 넘기는 경로만 있으면 통과로 적고, 내부 호출자(예: SBAConversationListViewModel.loadInitalialChannelList)가 completion 안에서 UI나 collection을 바꾸면 지적합니다.

나쁜 예:

```swift
// v1 AIAgentMessengerMain.Authenticator.swift:313-323
Task {
    async let cpaSubmission: Void = self.submitCPAAuthorizationCodesIfNeeded(aiAgentId: id, codes: codes)
    async let resourceLoad: Void = self.loadAgentResources(setting: setting)
    _ = await (cpaSubmission, resourceLoad)
    completionHandler(.success(.connected(activeChannelURL: agentManager.activeChannelURL ?? "")))
}
```

고친 예:

```swift
Task {
    // async let 두 개는 쓰지 않는다(ABI-01, Core 1.24.2 크래시)
    await withTaskGroup(of: Void.self) { group in
        group.addTask { await self.submitCPAAuthorizationCodesIfNeeded(aiAgentId: id, codes: codes) }
        group.addTask { await self.loadAgentResources(setting: setting) }
    }
    await MainActor.run {
        completionHandler(.success(.connected(activeChannelURL: agentManager.activeChannelURL ?? "")))
    }
}
```

## UI-03 — 고객 앱 navigation controller의 interactivePopGestureRecognizer delegate를 nil로 바꾸고 되돌리지 않음

UINavigationController의 기본 delegate는 root 화면에서 뒤로 가기 제스처가 시작되지 않게 막습니다. SDK 화면이 이 delegate를 nil로 바꾸고 되돌리지 않으면, root로 돌아온 뒤 왼쪽 끝 스와이프가 pop할 화면 없이 시작돼 transition이 끝나지 않고 화면이 터치에 반응하지 않을 수 있습니다. 종료가 아니라 멈춤이며 기기 재현은 하지 못했습니다.

정적 규칙: UI-03

확인 절차:

1. diff에서 `navigationController?.`로 시작하는 대입을 찾습니다. interactivePopGestureRecognizer?.delegate, isModalInPresentation, navigationBar 설정이 대상입니다.
2. 같은 클래스의 viewWillDisappear나 deinit에서 원래 값을 되돌리는지 봅니다. 되돌리지 않으면 지적합니다.
3. delegate를 직접 넣는다면 gestureRecognizerShouldBegin에서 viewControllers.count > 1을 확인하는지 봅니다.

나쁜 예:

```swift
// UIKit SBUBaseChannelViewController.swift:189-195
open override func loadView() {
    super.loadView()
    self.navigationController?.interactivePopGestureRecognizer?.delegate = nil
    self.navigationController?.isModalInPresentation = true
}
```

고친 예:

```swift
private weak var savedPopDelegate: UIGestureRecognizerDelegate?

open override func viewWillAppear(_ animated: Bool) {
    super.viewWillAppear(animated)
    savedPopDelegate = navigationController?.interactivePopGestureRecognizer?.delegate
    navigationController?.interactivePopGestureRecognizer?.delegate = self   // count > 1일 때만 허용
}

open override func viewWillDisappear(_ animated: Bool) {
    super.viewWillDisappear(animated)
    navigationController?.interactivePopGestureRecognizer?.delegate = savedPopDelegate
}
```

## UI-04 — ObservableObject의 @Published 값을 메인 보장 없는 공개 함수에서 바꿈

@Published 값을 바꾸면 objectWillChange가 그 스레드에서 나가고, 관찰하는 SwiftUI 뷰의 갱신이 메인 밖에서 시작됩니다. 같은 때 메인이 그 값을 읽고 비우면 보호 없는 딕셔너리와 문자열을 두 스레드가 함께 바꿔 정의되지 않은 동작으로 이어집니다. 공개 static 함수는 고객이 어느 큐에서 부를지 SDK가 정하지 못합니다.

정적 규칙: UI-04

확인 절차:

1. diff에서 ObservableObject를 따르는 타입의 @Published 프로퍼티 이름을 모으고, 그 값을 대입하는 public, open, static 함수를 찾습니다.
2. 타입이나 함수에 @MainActor가 있는지, 본문에서 DispatchQueue.main이나 Thread.isMainThread로 스레드를 맞추는지 봅니다.
3. 없다면 그 함수를 고객이 부르는 경로(UNUserNotificationCenterDelegate 콜백, silent push 처리)를 적고, 같은 값을 메인에서 읽고 비우는 곳(GroupChannelListView.swift:83-89 같은 곳)이 있는지 함께 지적합니다.

나쁜 예:

```swift
// UIKit SendbirdSwiftUI/SendbirdUI+SwiftUI.swift:41-59
public class PushPayloadManager: ObservableObject {
    /// All published event should be received on main thread
    @Published private(set) var payload: [AnyHashable: Any] = [:]
    public static func save(userInfo: [AnyHashable: Any]) {
        shared.payload = sendbirdPayload        // 호출 스레드에서 바로 바꿈
        shared.channel = channel
        shared.channelURL = channel["channel_url"] as? String
    }
}
```

고친 예:

```swift
public static func save(userInfo: [AnyHashable: Any]) {
    let apply = {
        shared.payload = sendbirdPayload
        shared.channel = channel
        shared.channelURL = channel["channel_url"] as? String
    }
    if Thread.isMainThread { apply() } else { DispatchQueue.main.async(execute: apply) }
}
```

## UI-05 — superview에 붙이기 전에 다른 뷰와의 constraint를 검

공통 조상이 없는 두 뷰 사이에 constraint를 활성화하면 NSLayoutConstraint가 예외를 던져 종료합니다. 뷰를 addSubview하기 전에 sbu_constraint(equalTo:)나 anchor.constraint(equalTo:)를 부르면 생깁니다. 너비와 높이 상수 constraint는 superview가 없어도 됩니다.

정적 규칙: UI-05

확인 절차:

1. diff의 함수마다 `v.sbu_constraint`, `v.xxxAnchor.constraint(equalTo:)`가 나오는 줄과 `addSubview(v)`, `addArrangedSubview(v)`가 나오는 줄의 순서를 비교합니다.
2. constraint가 먼저이고 상대가 다른 뷰라면 지적합니다. equalToConstant나 width, height만 거는 경우는 통과입니다.
3. constraint 도우미(sbu_constraint 계열)를 고치는 diff라면 superview가 없을 때 바로 활성화하지 않는 방어가 남아 있는지 확인합니다(uikit#1069).

나쁜 예:

```swift
let view = UIView()
view.sbu_constraint(equalTo: parent, left: 0, right: 0)   // 아직 parent에 붙지 않음
parent.addSubview(view)
```

고친 예:

```swift
let view = UIView()
parent.addSubview(view)
view.sbu_constraint(equalTo: parent, left: 0, right: 0)
```

## UI-06 — OperationQueue 작업 블록 안에서 delegate나 UI를 메인으로 넘기지 않고 부름

일반 OperationQueue의 operation은 백그라운드 스레드에서 돕니다. 그 블록 안에서 alert만 main으로 감싸고 delegate는 그대로 부르면, 받는 화면이 그 스레드에서 첨부 목록을 바꾸고 UICollectionView를 갱신해 layout 엔진 예외나 메모리 손상으로 종료합니다.

정적 규칙: UI-06

확인 절차:

1. diff에서 `asyncTask: {`, `addOperation {`, `BlockOperation {` 블록을 찾고, 그 operation을 넣는 큐가 OperationQueue.main인지 일반 큐인지 선언까지 확인합니다.
2. 일반 큐라면 블록 안의 delegate 호출, reloadData, isHidden 변경, present가 DispatchQueue.main 블록 안에 있는지 봅니다.
3. markReady나 complete를 어느 스레드에서 부르는지 따라가, 같은 작업이 메인과 백그라운드 양쪽에서 실행될 수 있으면 그 경로를 적어 지적합니다.

나쁜 예:

```swift
// v1 SBAConversationModule.Input.swift:440-499, v2 ConversationModule.Input.swift:447-492
let operation = SBABlockingOperation(asyncTask: { operation in
    defer { operation.complete() }
    let attachFileInfoList = supportedFileInfoList.map { $0.convertToAttachmentFileInfo() }
    self.delegate(with: .didPickImageFiles(fileInfoList: attachFileInfoList, parentMessage: nil))
}, requireExplicity: true)
messageOperationQueue.addOperation(operation)
```

고친 예:

```swift
let operation = SBABlockingOperation(asyncTask: { operation in
    let attachFileInfoList = supportedFileInfoList.map { $0.convertToAttachmentFileInfo() }
    DispatchQueue.main.async {
        self.delegate(with: .didPickImageFiles(fileInfoList: attachFileInfoList, parentMessage: nil))
        operation.complete()
    }
}, requireExplicity: true)
```

## UI-07 — 공개 진입점과 SDK 콜백이 메인에서 불린다고 가정하고 UI를 바꿈

Chat SDK는 setCompletionHandlerDelegateQueue로 completion과 delegate 큐를 바꿀 수 있고, 한때는 네트워크 처리 뒤 핸들러를 메인으로 넘기지 않은 버전도 배포됐습니다. UIKit과 AI Agent의 ViewModel이 이 콜백이나 고객이 직접 부르는 공개 함수(handle(with:))에서 메인 확인 없이 목록을 바꾸고 화면을 갱신하면, 메인 밖 UIKit 변경과 데이터 경합으로 종료합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 public, open 함수와 Chat SDK completion, delegate 구현을 찾고, 본문이 tableView, collectionView, 뷰 속성, 화면용 배열을 바꾸는지 봅니다.
2. 첫 부분에 Thread.isMainThread 확인이나 DispatchQueue.main, Thread.executeOnMain, @MainActor가 있는지 확인합니다.
3. 없다면 그 함수를 부르는 경로를 적습니다. 고객이 직접 부를 수 있는 공개 함수, setCompletionHandlerDelegateQueue로 큐가 바뀐 Chat 콜백, Task나 OperationQueue 블록이 대상입니다.
4. ViewModel과 VC 경계에서 한쪽만 메인을 보장하면, 데이터는 먼저 바뀌고 reload만 메인으로 미뤄지는 COUNT-02 모양이 되는지도 함께 확인합니다.

나쁜 예:

```swift
// UIKit SBUBaseChannelViewController.swift:690
open func baseChannelViewModel(_ viewModel: SBUBaseChannelViewModel, didChangeMessageList messages: [BaseMessage], needsToReload: Bool, initialLoad: Bool, isEventMessageReceived: Bool) {
    guard let baseListComponent = baseListComponent else { return }
    baseListComponent.reloadTableView()   // 호출 스레드 그대로
}

// v1 SBAConversationViewModel.swift:211
public func handle(with event: HandleEvent) {
    switch event { case .sendUserMessage(let text, let parentMessage): self.sendUserMessage(text: text, parentMessage: parentMessage) }
}
```

고친 예:

```swift
public func handle(with event: HandleEvent) {
    guard Thread.isMainThread else {
        DispatchQueue.main.async { [weak self] in self?.handle(with: event) }
        return
    }
    switch event { case .sendUserMessage(let text, let parentMessage): self.sendUserMessage(text: text, parentMessage: parentMessage) }
}
```

## UI-08 — 화면 설정 코드가 준비되지 않은 뷰나 바뀌는 중인 상태를 씀

입력창 모드 변경, 키보드 처리, navigation bar 설정처럼 화면 생명주기 중간에 도는 코드가 아직 만들지 않은 constraint나 바뀌는 중인 입력 옵션을 쓰면 종료합니다. 오픈 채널 입력창을 누를 때 키보드 처리가 쓰는 bottom constraint를 레이아웃에서 만들지 않던 사례(uikit#307), 편집 모드를 취소할 때 모드 변경과 입력 옵션 쓰기가 엇갈린 사례(uikit#476), setupNavigationBar가 필요 없는 갱신까지 매번 돌던 사례(uikit#1386)가 있습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 setupLayouts, setupNavigationBar, 키보드 알림 처리, 입력 모드 변경(setMode, willChangeMode) 함수를 찾습니다.
2. 이 함수들이 쓰는 constraint와 뷰 프로퍼티가 어디서 만들어지는지 따라가, 화면 종류(그룹, 오픈, 스레드)마다 만들어지는지 비교합니다. 한 화면에서만 빠져 있으면 지적합니다.
3. 입력 모드를 바꾸는 diff라면 모드 변경 전 delegate가 불리는 순서와, 바뀌는 동안 외부에서 입력 옵션을 쓸 수 있는지(쓰기 가능한 공개 프로퍼티) 확인합니다.
4. navigation bar를 바꾸는 diff라면 같은 값이면 갱신을 건너뛰는지, viewWillAppear마다 appearance를 다시 만드는지 확인합니다.

나쁜 예:

```swift
// uikit#307 이전 SBUOpenChannelViewController.setupLayouts
inputComponent
    .sbu_constraint(equalTo: self.view, bottom: 0)   // 키보드 처리가 쓸 messageInputViewBottomConstraint를 만들지 않음
    .sbu_constraint(equalTo: self.listComponent ?? self.view, left: 0, right: 0)
```

고친 예:

```swift
// uikit#307
self.messageInputViewBottomConstraint = inputComponent.bottomAnchor.constraint(equalTo: self.view.bottomAnchor, constant: 0)
NSLayoutConstraint.activate([
    inputComponent.topAnchor.constraint(equalTo: self.listComponent?.bottomAnchor ?? self.view.bottomAnchor),
    messageInputViewBottomConstraint
])
```
