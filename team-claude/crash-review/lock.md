# 큐끼리 서로 기다리거나 메인 스레드가 오래 막힘

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## AGENT-09 — 순서를 지키는 구간(key, 사건 루프, 인증 완료) 안에서 네트워크 응답을 기다림

v2의 하나뿐인 스트림 사건 루프는 사건마다 Manager 처리를 끝까지 await하고, Channel 큐의 .channel이나 .event key 항목은 본문 HTTP가 끝날 때까지 key를 쥡니다. 그 HTTP가 느리면 모든 대화의 실시간 메시지, 스트리밍 답, 같은 대화의 전송이 멈춥니다. 인증도 프로필 이미지 다운로드가 끝나야 결과를 돌려줘 이미지 서버가 느리면 대화 화면이 로딩에서 멈춥니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 DelightCore.swift의 스트림 루프, ChannelTaskScheduler나 MessageTaskScheduler의 key 선택, Workflow의 HTTP 호출, Authenticator의 반환 직전 await를 바꾸면 해당 경로를 엽니다.
2. key를 쥔 항목 안에서 `try await` HTTP(fetchChannel, refreshChannel, page 요청)가 있는지, 같은 key를 실시간 사건이나 전송 요청이 쓰는지 표로 적습니다.
3. 겹치면 HTTP를 key 밖에서 받고 저장과 전달만 key 안에서 하라고 지적합니다. 인증 반환 앞의 await는 결과에 꼭 필요한지 묻고, 필요 없으면 떼어 내라고 적습니다.

나쁜 예:

```swift
for await envelope in stream {
    if let change = DelightEventRouting.channelChange(for: envelope, currentUserID: currentUserID) {
        try? await channelManagerService.handle(.run(.realtime(change)))   // 안에서 HTTP까지 기다림
    }
}

async let resourceLoad: Void = self.loadAgentResources(setting: setting)   // 이미지 다운로드
_ = await (cpaSubmission, resourceLoad)
return .connected(activeChannelURL: agentManager.activeChannelURL ?? "")
```

고친 예:

```swift
for await envelope in stream {
    if let change = DelightEventRouting.channelChange(for: envelope, currentUserID: currentUserID) {
        channelManagerService.enqueue(.realtime(change))   // 접수만 하고 다음 사건으로
    }
}

// 인증 결과는 리소스 로드를 기다리지 않는다
Task { await self.loadAgentResources(setting: setting) }
return .connected(activeChannelURL: agentManager.activeChannelURL ?? "")
```

## CORE-02 — 재연결이나 재전송이 backoff와 횟수 상한을 건너뛰는 경로가 있음

busyServer 재연결은 task가 nil이라 shouldRetry 검사와 backoff 타이머를 모두 건너뛰고 바로 connect합니다. 소켓 실패가 이어지면 대기 없이 재연결을 끝없이 반복합니다. RequestQueue는 sessionKeyExpired면 같은 요청을 횟수를 세지 않고 다시 넣어, 서버가 새 세션 키에도 같은 오류를 주면 세션 갱신과 재연결이 끝없이 반복됩니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 connect, retryConnection, send를 자기 자신이나 같은 상태로 다시 부르는 곳을 찾습니다.
2. 그 경로에 retryCount 비교, backoff 타이머, 요청별 재시도 횟수가 있는지 확인합니다. task나 설정이 nil일 때 검사를 건너뛰는 분기도 따로 봅니다.
3. 서버가 같은 실패(소켓 실패, desk401106 같은 세션 만료)를 계속 줄 때 반복이 끝나는지 따라가고, 끝나지 않으면 지적합니다.

나쁜 예:

```swift
} else if self.reconnectedBy == .busyServer {
    context.eventDispatcher.dispatch(command: ConnectionStateEvent.ReconnectingStarted(...))
    connect(context: context, loginKey: context.loginKey)   // backoff, 상한 없음
}

if shouldContinue == false, request.isSessionRequired {
    self.send(request: request, ..., completion: completion)   // 재시도 횟수 없음
    return
}
```

고친 예:

```swift
} else if self.reconnectedBy == .busyServer {
    guard retryCount < config.maxBusyRetry else { return context.changeState(to: InternalDisconnectedState()) }
    scheduleConnect(after: backoff(retryCount))
}

if shouldContinue == false, request.isSessionRequired, retry < 1 {
    self.send(request: request, retry: retry + 1, ..., completion: completion)
    return
}
```

## DONE-01 — 취소, 시간 제한, 실패, guard return 분기에서 completion이나 진행 중 표시를 풀지 않음

OperationQueue.cancelAllOperations는 시작 전 블록을 버려 그 요청의 completion이 오지 않습니다. 세션 갱신처럼 isRefreshing을 먼저 true로 올리고 completion에서만 내리는 코드는, completion이 오지 않는 분기(취소, guard return, delegate nil)나 시간 제한 뒤 늦게 온 응답 때문에 그 표시가 굳어 이후 요청이 매번 20초 기다린 뒤 실패합니다.

정적 규칙: DONE-01

확인 절차:

1. diff에서 isRefreshing, isLoading, isAuthenticating, isFlushing 같은 진행 중 표시를 true로 바꾸는 줄과 cancelAllOperations, cancel(), invalidate를 찾습니다.
2. 진행 중 표시를 false로 되돌리는 곳을 모두 적고, 그 함수의 guard return, catch, 취소 분기, weak delegate가 nil인 경우, requestQueue가 nil인 경우마다 되돌림이나 completion 호출이 있는지 따라갑니다.
3. cancelAllOperations로 버려지는 블록 안에 completion이 있으면, 취소 오류로 completion을 부르는 경로가 있는지 확인합니다. 없으면 그 completion을 기다리는 semaphore, continuation, 직렬 큐가 멈춘다고 지적합니다.
4. 시간 제한 handler와 응답 handler가 둘 다 상태를 바꾸면 CompletionGuard처럼 먼저 온 쪽만 통과시키는 장치가 있는지 봅니다.

나쁜 예:

```swift
isRefreshingSession = true
_ = SBTimer(timeInterval: config.sessionTokenRefreshTimeoutSec, ...) { [weak self] in
    self?.isRefreshingSession = false
    self?.delegate?.didSessionTokenFailToRefresh(error: ...)
}
sessionHandler.didTokenRequire { [self] token in
    self.isRefreshingSession = false   // 시간 제한 뒤 늦게 와도 다시 갱신을 시작함
    self.refreshSessionKey(shouldRetry: false, expiresIn: nil)
}
```

고친 예:

```swift
isRefreshingSession = true
let guardOnce = CompletionGuard()
_ = SBTimer(timeInterval: timeout, ...) { [weak self] in
    guardOnce.finishOnce { self?.finishRefresh(error: .sessionKeyRefreshFailed) }
}
sessionHandler.didTokenRequire { [self] token in
    guardOnce.finishOnce { self.finishRefresh(token: token) }   // 늦은 응답은 무시
}
```

## LOCK-01 — 호출 스레드를 막고 다른 작업을 기다림 (main.sync, semaphore, group.wait)

메인이나 작업 큐에서 semaphore.wait, DispatchGroup.wait, DispatchQueue.main.sync로 다른 작업을 기다리면, 기다리는 작업이 같은 큐나 메인을 필요로 할 때 교착이 되고 메인이면 watchdog이 앱을 종료합니다. Task를 semaphore로 기다리면 협력 스레드 풀이 바쁠 때 시간 초과가 납니다.

정적 규칙: LOCK-01A, LOCK-01B, LOCK-01C

확인 절차:

1. diff에서 semaphore.wait, DispatchGroup.wait, DispatchQueue.main.sync가 새로 생기거나 바뀐 곳을 찾습니다.
2. 그 함수를 부르는 곳을 거슬러 올라가 실행 큐를 적습니다(메인, 직렬 큐 이름, OperationQueue, 협력 스레드).
3. 기다리는 작업의 completion이 어느 큐에서 불리는지 구현을 열어 적습니다. 실행 큐와 completion 큐가 같거나, 실행 큐가 메인이거나, 기다리는 대상이 Task면 지적합니다.
4. timeout이 없거나 timeout 뒤 늦게 온 callback이 결과 변수를 쓰면 함께 지적합니다(SyncFunction 모양).

나쁜 예:

```swift
let semaphore = DispatchSemaphore(value: 0)
Task {
    await self.wsEventDeduplicator.register(deduplicationRules: deduplicationRules)
    semaphore.signal()
}
switch semaphore.wait(timeout: .now() + 1) {
case .success: break
case .timedOut: Log.warning("dedup rule registration timed out")
}
```

고친 예:

```swift
func register(deduplicationRules: [WSEventDeduplicationRule]) async {
    await self.wsEventDeduplicator.register(deduplicationRules: deduplicationRules)
}
// 호출하는 쪽도 async 경로에서 await로 부름
```

## LOCK-02 — 큐 안에서 같은 큐를 다시 기다림 (직접, 같은 파일 함수, 바깥 클로저를 거쳐)

직렬 큐 블록 안에서 같은 큐를 sync로 다시 부르면 바로 교착입니다. concurrent 큐도 sync 안에서 handler를 돌리는 사이 다른 스레드가 barrier를 넣으면, 안쪽 sync는 barrier를 기다리고 barrier는 바깥 블록을 기다려 멈춥니다.

정적 규칙: LOCK-02A, LOCK-02B

확인 절차:

1. diff의 queue.sync, queue.async 블록마다 블록 안에서 부르는 함수와 클로저를 적습니다.
2. 그 함수의 구현을 열어 같은 큐의 sync를 부르는지 봅니다. 다른 파일에 있으면 그 파일까지 엽니다. SafeSerialQueue처럼 같은 큐 안에서 바로 실행하는 래퍼는 통과로 봅니다.
3. 클로저(handler, closure, $0)를 sync 안에서 실행하면 그 클로저를 등록하는 곳을 찾아 같은 큐를 다시 읽는지 확인합니다. concurrent 큐면 같은 큐에 barrier를 넣는 곳(removeAll, 새 항목 추가)도 찾습니다.
4. 다시 기다리는 길이 있으면 지적하고, 큐 안에서는 복사만 하고 실행은 큐 밖에서 하라고 제안합니다.

나쁜 예:

```swift
func forEach(_ closure: ((T) -> Void)) {
    self.queue.sync {                 // concurrent 큐
        self.items.forEach { (_, value) in
            closure(value)            // handler가 getAgentManager → queue.sync
        }
    }
}
```

고친 예:

```swift
func forEach(_ closure: ((T) -> Void)) {
    let snapshot = self.queue.sync { Array(self.items.values) }
    snapshot.forEach { closure($0) }  // 큐 밖에서 실행
}
```

## LOCK-03 — 잠금 두 개를 서로 다른 순서로 잡음 (sync 안에서 다른 큐, 모델 갱신, DB 저장)

큐 A를 잡은 채 다른 큐 B를 기다리고, 다른 스레드는 B를 잡은 채 A를 기다리면 둘 다 멈춥니다. sync 안에서 다른 모델의 update(with:)나 DB upsert, delegate를 부르면 그 안에서 다른 큐를 잡기 쉬워 순서가 엇갈립니다.

정적 규칙: LOCK-03A, LOCK-03B

확인 절차:

1. diff의 sync 블록 안에서 부르는 update(with:), upsert, delegate, 다른 큐의 sync를 모두 적습니다.
2. 각 호출을 따라가 그 안에서 잡는 큐나 잠금 이름을 적습니다(예: SimpleCacheStorage queue → GroupChannelDatabase DB queue).
3. 반대 방향 경로를 찾습니다. DB queue 안의 encode가 cachedGroupChannel이나 UserDataSource.cached처럼 첫 큐를 다시 잡는지 grep으로 확인합니다.
4. 양방향 경로가 모두 있으면 두 스택을 적어 지적하고, 큐 안에서는 대상만 고르고 갱신은 큐 밖에서 하라고 제안합니다.

나쁜 예:

```swift
func upsert(cache: Cache, forKey key: Key) -> Cache {
    queue.sync {
        if let existingCache = self.caches[key] {
            if existingCache !== cache {
                existingCache.update(with: cache)  // → channelSource.upsert → DB queue
            }
            return existingCache
        }
        ...
    }
}
```

고친 예:

```swift
func upsert(cache: Cache, forKey key: Key) -> Cache {
    let (target, needsUpdate) = queue.sync { () -> (Cache, Bool) in
        if let existing = self.caches[key] { return (existing, existing !== cache) }
        self.caches[key] = cache
        return (cache, false)
    }
    if needsUpdate { target.update(with: cache) }   // 큐 밖에서 갱신
    return target
}
```

## LOCK-04 — 메인에서 디스크 읽기, 이미지 디코드, 썸네일 생성을 동기로 함

셀 구성이나 전송 경로에서 메인 스레드가 디스크 파일을 읽고 이미지를 디코드하거나, 낮은 QoS 큐를 sync로 기다리면 화면이 멈추고 오래 겹치면 watchdog(0x8BADF00D)이 앱을 종료합니다.

정적 규칙: LOCK-04A, LOCK-04B, LOCK-04C

확인 절차:

1. diff에서 diskQueue.sync, memoryQueue.sync, UIImage(data:), createImage(from:), copyCGImage(at:), Data(contentsOf:)가 있는 함수를 찾습니다.
2. 그 함수를 부르는 곳을 cellForRow, configure, sendFileMessage, connect completion까지 거슬러 올라가 실행 스레드를 적습니다.
3. 메인에서 불리면 메모리 캐시를 먼저 보고 빠진 경우에만 백그라운드로 넘기는지 확인합니다. 메인에서 디스크나 디코드에 닿는 길이 있으면 지적합니다.
4. 한 곳을 고친 diff라면 같은 흐름의 다음 지점(이모지 다음 SBUConfig decode처럼)도 함께 열어 봅니다.

나쁜 예:

```swift
private let memoryQueue = DispatchQueue(label: "...memorycache", qos: .background)
func get(key: String) -> UIImage? {
    memoryQueue.sync { self.memoryCache.object(forKey: key as NSString) }
}
static func get(fileName: String, subPath: String) -> UIImage? {
    if let memoryImage = self.memoryCache.get(key: key) { return memoryImage }
    else if let diskData = self.diskCache.get(key: key) {
        return UIImage.createImage(from: diskData as Data)   // 메인에서 디코드
    }
}
```

고친 예:

```swift
func get(key: String) -> UIImage? {
    memoryCache.object(forKey: key as NSString)   // NSCache는 스레드 안전
}
static func load(fileName: String, subPath: String, completion: @escaping (UIImage?) -> Void) {
    if let image = memoryCache.get(key: key) { return completion(image) }
    decodeQueue.async {
        let image = diskCache.get(key: key).flatMap { UIImage.createImage(from: $0 as Data) }
        DispatchQueue.main.async { completion(image) }
    }
}
```

## LOCK-05 — SDK 초기화와 connect 경로에서 메인을 막는 호출

초기화나 connect는 고객이 메인에서 부르는 경우가 많습니다. 이 경로에서 Thread.callStackSymbols, hostname reachability 동기 읽기, 연결 상태 큐 sync처럼 오래 걸릴 수 있는 호출을 하면 앱 시작이 멈추고 watchdog으로 종료됩니다.

정적 규칙: LOCK-05A, LOCK-05B, LOCK-05C

확인 절차:

1. diff가 SendbirdAuthMain, SendbirdChatMain, UserConnectionManager, DeviceConnectionManager, Reachability, SendbirdUI.initialize/connect 중 하나를 바꾸면 메인에서 도는 함수를 표시합니다.
2. 그 함수 안의 queue.sync, SCNetworkReachabilityGetFlags, Thread.callStackSymbols, JSONDecoder.decode, UserDefaults 쓰기를 찾습니다.
3. queue.sync라면 같은 큐에 올라가는 다른 작업(clearCacheIfConnectWithDifferentUser 같은 DB 작업)의 길이를 확인합니다. 수백 ms를 넘을 수 있으면 지적합니다.

나쁜 예:

```swift
@_spi(SendbirdInternal) public var connectionState: AuthWebSocketConnectionState {
    queue.sync {                       // 이 큐에서 캐시 초기화가 수 초 돌 수 있음
        if isConnecting || isReconnecting { return .connecting }
        ...
    }
}
```

고친 예:

```swift
@InternalAtomic private var connectionStateSnapshot: AuthWebSocketConnectionState = .closed
@_spi(SendbirdInternal) public var connectionState: AuthWebSocketConnectionState {
    connectionStateSnapshot            // 큐 안에서 상태가 바뀔 때 함께 갱신
}
```

## LOCK-06 — UITextView를 TextKit1 강제 없이 만듦

iOS 16.0~16.1의 TextKit2는 셀 레이아웃 중 CoreText 글리프 처리에서 멈추고, typingAttributes를 layoutSubviews에서 설정하면 재귀가 생겨 화면이 멈추고 메모리가 늘었습니다.

정적 규칙: LOCK-06

확인 절차:

1. diff에서 UITextView( 생성을 찾습니다.
2. 생성이 UITextView(usingTextLayoutManager: false)나 sba_create() 같은 공용 생성자를 거치는지 봅니다.
3. layoutSubviews나 updateLayout 안에서 typingAttributes를 설정하는지 찾고, 있으면 값이 바뀔 때만 설정하라고 지적합니다.

나쁜 예:

```swift
public lazy var textView: UITextView? = {
    let textView = UITextView()
    textView.typingAttributes = [.font: theme.textFont]
    return textView
}()
```

고친 예:

```swift
public lazy var textView: UITextView? = {
    let textView = UITextView.sba_create()   // iOS 16에서 usingTextLayoutManager: false
    return textView
}()
```

## LOCK-07 — 갱신마다 표 전체를 다시 그리거나 큰 입력을 제곱 시간으로 처리함

메시지 하나, 글자 하나마다 표 전체 reload와 hosting 뷰 재생성이 메인에서 돌거나, 셀이 스스로를 끝없이 reload하거나, 긴 코드 블록을 토큰마다 배열 전체 복사로 하이라이트하면 메인이 멈춥니다. 빈도와 크기에 좌우돼 정적 검사로 잡기 어렵습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 reloadData, reloadTableView, reloadCell, reloadRows, applyViewUpdates, @Published 변경, highlight 호출을 찾습니다.
2. 그 호출이 무엇마다 불리는지(메시지 도착, 키 입력, 스트리밍 조각, configure) 호출 경로를 따라 적습니다.
3. reloadCell이 configure 안에서 다시 같은 분기로 돌아올 수 있으면 종료 조건이 있는지 확인합니다.
4. 반복 횟수에 비례해 전체 작업이 커지면(전체 reload, 전체 배열 복사) 지적하고, 바뀐 행만 갱신하거나 결과를 캐시하라고 제안합니다.

나쁜 예:

```swift
case .reload(.download(.template(let keys))):
    switch self.uncachedMessageTemplateStateHandler?(keys) {
    case .some(true):
        self.reloadCell()        // 메모리 캐시가 비면 0.01초마다 자기 자신을 reload
    ...
    }
```

고친 예:

```swift
case .reload(.download(.template(let keys))):
    switch self.uncachedMessageTemplateStateHandler?(keys) {
    case .some(true) where reloadAttempts < 3:
        reloadAttempts += 1
        self.reloadCell()
    case .some(true):
        self.uncachedMessageTemplateDownloadHandler?(keys, self)  // 상태를 지우고 다시 받음
    ...
    }
```

## LOCK-08 — 실패나 중단 경로에서 동기화 작업이 끝나지 않음

동기화 중 query가 실패하면 다시 시도하지도 끝내지도 않아 sync가 멈추고, 그 sync를 기다리는 화면이 끝없이 로딩합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 SyncManager 계열(ChannelSyncManager, MessageSyncManager)을 바꾸면 각 단계의 callback에서 error 분기를 찾습니다.
2. error 분기에서 재시도, 완료 통지, 상태 초기화 중 하나를 하는지 봅니다. 아무것도 하지 않고 return하면 지적합니다.
3. stop()과 의존 객체가 nil인 경로에서도 기다리는 completion을 nil로 불러 닫는지 확인합니다.

나쁜 예:

```swift
query.loadNextPage { channels, error in
    guard error == nil else { return }   // 실패하면 sync가 끝나지 않음
    self.upsert(channels)
    self.syncNext()
}
```

고친 예:

```swift
query.loadNextPage { channels, error in
    guard error == nil else {
        self.scheduleRetry()              // 다시 시도하거나 실패로 끝냄
        return
    }
    self.upsert(channels)
    self.syncNext()
}
```

## LOCK-09 — 로그 한 줄마다 DateFormatter를 새로 만들거나 레벨 확인 전에 메시지를 만듦

로거가 시각 문자열을 찍을 때마다 DateFormatter를 새로 만들면 ICU 초기화가 매번 돕니다. 레벨 확인보다 메시지 생성이 먼저면 로그를 끈 고객에게도 이 비용이 남습니다. 초기화처럼 메인에서 채널 수만큼 로그를 남기는 경로에서는 메인이 묶여 watchdog이 앱을 종료합니다(Prasthana, 앱 멈춤).

정적 규칙: LOCK-09

확인 절차:

1. diff가 Logger 계열 파일이나 로그 함수를 바꾸면, 로그 한 번에 실행되는 경로에서 DateFormatter()나 다른 formatter를 만드는 줄을 찾습니다. 함수나 계산 프로퍼티 안에 있으면 지적하고 static으로 한 번 만들라고 적습니다.
2. log 함수 본문에서 레벨 비교(guard level)보다 메시지 생성(createLog, 문자열 보간)이 먼저 오는지 줄 순서로 봅니다. 먼저 오면 지적합니다.

나쁜 예:

```swift
var symbol: String? {
    let formatter = DateFormatter()   // 로그 한 줄마다 새로
    formatter.dateFormat = self.rawValue
    return formatter.string(from: Date())
}
```

고친 예:

```swift
private static let formatter: DateFormatter = { /* 한 번만 만듦 */ }()
var symbol: String? { Self.lock.withLock { Self.formatter.string(from: Date()) } }
// log 함수는 레벨부터 확인
guard SendbirdLogger.level(for: product) <= level else { return }
```

## PAGE-01 — 서버의 다음 페이지 표시만 믿고 페이지 요청을 반복함

hasMore나 next token만 보고 다음 페이지를 다시 요청하면, 서버가 같은 token을 주거나 token을 번갈아 주거나 결과가 비어도 끝나지 않습니다. 콜백을 기다리지 않는 while 반복은 완료 큐(기본 main)를 붙잡아 앱이 멈추고 요청이 끝없이 쌓입니다. 실패 경로에서 hasMore=true로 채우기를 시작하면 페이지마다 메모리에 메시지가 쌓입니다.

정적 규칙: PAGE-01

확인 절차:

1. diff에서 hasMore, hasNext, next, token을 조건으로 다시 요청하는 반복(while, repeat, 재귀 호출, 마지막 행 표시 때 loadMore)을 찾습니다.
2. 반복이 비동기 콜백을 기다리지 않고 돌면(while 안에서 콜백 API 호출) 바로 지적합니다.
3. 다음 요청에 쓰는 token이나 기준 시각이 이번 응답으로 실제로 바뀌는지 봅니다. 바로 앞 token과만 비교하면 순환을 못 막으므로, 지나온 token Set과 페이지 수 상한이 없으면 지적합니다.
4. 실패 분기(catch, 시간 초과)에서 hasMore=true나 끝 지점 Int64.max로 채우기를 시작하는지, 빈 결과에도 reload와 loadMore가 다시 불리는지(고정 URL처럼 영원히 해결 안 되는 항목) 확인합니다.

나쁜 예:

```swift
let savedToken = responseToken
var savedHasMore = hasMore
while savedHasMore && savedError == nil && !self.shouldHalt {
    self.channel.getPollChangeLogs(token: savedToken, timestamp: timestamp) { _, _, newHasMore, newToken, newError in
        savedHasMore = newHasMore   // 콜백이 같은 큐에서 돌아 영영 실행되지 않음
        savedError = newError
    }
}
```

고친 예:

```swift
func fetch(token: String?, seen: Set<String>, page: Int) {
    guard page < Self.maxPages, !self.shouldHalt else { return finish() }
    channel.getPollChangeLogs(token: token, timestamp: timestamp) { polls, _, hasMore, next, error in
        completionHandler(polls, next, error)
        guard error == nil, hasMore, let next, !seen.contains(next), !(polls ?? []).isEmpty else { return }
        self.fetch(token: next, seen: seen.union([next]), page: page + 1)
    }
}
```

## VIEW-08 — try()로 잡은 잠금을 쥔 채 같은 함수를 다시 부름

loadMessageChangeLogs는 guard nextLock.try() else { return }로 잠금을 잡고, 응답 처리 함수의 hasMore 분기에서 잠금을 풀지 않은 채 loadMessageChangeLogs를 다시 부릅니다. 두 번째 try는 실패해 그냥 돌아가므로 nextLock이 영영 풀리지 않고, 그 화면의 다음 페이지 불러오기와 이후 changelog가 모두 멈춥니다.

정적 규칙: VIEW-08

확인 절차:

1. diff에서 guard <잠금>.try() else 로 시작하는 함수를 찾습니다.
2. 그 함수와, 그 함수가 부르는 같은 파일의 함수(응답 처리, completion 클로저)에서 그 함수를 다시 부르는 줄을 찾습니다.
3. 다시 부르기 바로 앞에서 같은 잠금을 unlock하지 않으면 지적하고, 잠금 없이 요청만 보내는 함수로 나누라고 적습니다. 모든 끝(성공, 오류, 마지막 페이지)에서 unlock이 정확히 한 번인지도 함께 봅니다.

나쁜 예:

```swift
private func loadMessageChangeLogs() {
    guard self.nextLock.try() else { return }
    // ... getMessageChangeLogs → handleChangelogResponse
}

private func handleChangelogResponse(..., hasMore: Bool, ...) {
    if let error = error { self.nextLock.unlock(); return }
    self.changelogToken = nextToken
    if hasMore {
        self.loadMessageChangeLogs()   // nextLock을 쥔 채 다시 try → 실패하고 돌아감
    }
}
```

고친 예:

```swift
private func loadMessageChangeLogs() {
    guard self.nextLock.try() else { return }
    self.requestChangeLogs()
}

private func requestChangeLogs() {   // 잠금을 다시 잡지 않음
    // ... getMessageChangeLogs → handleChangelogResponse
}

private func handleChangelogResponse(..., hasMore: Bool, ...) {
    if hasMore {
        self.requestChangeLogs()
    } else {
        // 마지막 페이지에서 한 번만 nextLock.unlock()
    }
}
```
