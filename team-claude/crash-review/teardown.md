# 이미 해제됐거나 교체 중인 객체를 씀

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## AGENT-06 — 런처의 표시 상태와 연결, 사용자 상태를 따로 바꿔 한쪽 요청이 무시되면 어긋남

v1 런처는 버튼 상태, 대화 뷰 애니메이션, 웹소켓 연결, 처음 받은 사용자 정보를 서로 다른 곳에서 바꿉니다. 애니메이션 중이라 닫기 요청을 버리거나 completion을 부르지 않는데 소켓은 끊고, deauthenticate가 런처의 messengerInfo와 배지 상태를 그대로 두면, 버튼은 닫혔는데 대화 뷰는 연결 없이 열려 있거나 런처를 뗄 수 없거나 이전 사용자의 배지가 남습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 SBALauncherOverlayView, SBALauncherConversationView, LauncherUnreadBadgeHandler나 v2의 같은 파일을 바꾸면, `display(appear:)`의 early return(`transitioning`, `isHidden`, `setting == nil`, `alpha != 1`)마다 completion이 불리는지 확인합니다.
2. toggle에서 `disconnectWebSocket`이나 `reconnect`를 부르는 자리가 대화 뷰의 실제 표시 결과를 기다리는지, Auth가 connecting일 때 끊으면 Logout으로 가는 점을 처리하는지 봅니다.
3. deauthenticate나 사용자 전환 경로(`AIAgentMessengerMain.clear()`)에서 붙어 있는 런처의 messengerInfo, 설정 handler, `didInitialUnreadFetch` 같은 사용자별 상태를 초기화하는지 봅니다. 안 하면 지적합니다.

나쁜 예:

```swift
func display(appear: Bool, completion: (() -> Void)? = nil) {
    if appear == !self.isHidden { return }
    if self.transitioning == true { return }   // completion을 부르지 않고 요청을 버림
    ...
}

// 닫기: 대화 뷰가 실제로 닫혔는지와 상관없이 소켓을 끊음
SendbirdChat.disconnectWebSocket()

// clear: 버튼 애니메이션 completion에서만 뗌
self.button.display(appear: false) { self.removeFromSuperview() }
```

고친 예:

```swift
func display(appear: Bool, completion: (() -> Void)? = nil) {
    guard appear != !self.isHidden else { completion?(); return }
    if self.transitioning { self.layer.removeAllAnimations() }   // 마지막 요청 방향으로 맞춤
    ...
}

// clear는 애니메이션 결과를 기다리지 않고 바로 뗀다
self.button.display(appear: false)
self.removeFromSuperview()
// deauthenticate에서 붙은 런처의 messengerInfo, 설정 handler, 배지 상태를 초기화한다
```

## AGENT-08 — 화면마다 쓰는 자원을 공유 객체 하나로 두고, 시작한 화면을 확인하지 않고 정리하거나 정리하지 못함

통계 tracker는 metric 이름마다 하나뿐인데 옛 대화 뷰모델의 deinit이 늦게 와서 새 화면이 시작한 tracker를 dispose합니다. 창 전체를 덮는 Loading HUD는 시작과 끝을 세지 않아, 로딩을 시작한 뷰모델이 먼저 사라지면 HUD를 내리는 신호가 오지 않고 앱 전체가 터치를 받지 못합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 deinit, dispose, viewWillDisappear가 static이나 shared 객체(`AIAgentStatsTracker.*`, `Loading`, 공유 타이머)를 정리하는 곳을 찾습니다.
2. 그 객체가 화면마다 하나가 아니라 이름이나 싱글턴으로 하나뿐인지, 정리할 때 시작한 화면이나 conversation id를 비교하는지 봅니다.
3. 시작 신호가 ViewModel이나 delegate가 살아 있을 때만 끝나는 구조면, 그쪽이 먼저 해제되는 경로(런처 detach, 화면 교체)를 적고 끝내는 곳이 있는지 확인합니다.

나쁜 예:

```swift
deinit {
    AIAgentStatsTracker.streamStalled.dispose()   // 새로 열린 화면 것까지 지움
    AIAgentStatsTracker.userPerceivedResponseTime.dispose()
}

// ViewModel이 살아 있을 때만 로딩 종료를 알림
Loading.start()
...
self?.delegate(with: .didFinishLoading)
```

고친 예:

```swift
deinit {
    AIAgentStatsTracker.streamStalled.dispose(ownedBy: self.screenToken)
}

// 화면에 붙은 Loading을 쓰거나, 시작한 쪽이 사라질 때 반드시 내린다
let loading = Loading(customParentView: self.view)
loading.start()
defer 대신 deinit과 viewWillDisappear 모두에서 loading.stop()
```

## AGENT-10 — 세션을 바꿀 때 취소 대상을 await 뒤에 정해 새 세션 작업까지 취소하고 상태가 진행 중으로 남음

v2 ChannelManagerService는 세션 키 갱신에서 상태 초기화와 새 sessionLifetime을 먼저 세우고, 실제 큐 취소는 await 두 번 뒤에 합니다. 그 사이 스트림 재연결이 새 lifetime으로 접수한 동기화도 cancelAll이 구분 없이 거두고, 거둬진 작업은 결과를 돌려주지 않아 Reducer의 running이 풀리지 않습니다. 다음 세션 교체 전까지 대화 목록 동기화가 멈춥니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 sessionChanged, cancelSessionWork, cancelAll(sparing:), sessionLifetime을 다루면, 새 lifetime을 세우는 줄과 큐 취소 줄 사이에 await가 있는지 봅니다.
2. 그 await 사이에 다른 Task(스트림 루프, Manager 출력 루프)가 같은 큐에 작업을 넣을 수 있는지 확인합니다.
3. 취소된 작업(isDiscarded)이 Reducer에 아무 입력도 주지 않으면 running, loading 같은 상태가 남는지 확인하고 남으면 지적합니다.

나쁜 예:

```swift
private func acceptSessionInput(_ input: ChannelReducer.Input) async {
    let decision = self.reducer.reduce(state: self.state, input: input)
    self.apply(decision)                      // 새 lifetime 시작
    for effect in decision.effects {
        case .cancelSessionWork:
            _ = try? await self.perform(effect)   // await 뒤에 cancelAll: 새 작업도 거둠
    }
}
```

고친 예:

```swift
private func acceptSessionInput(_ input: ChannelReducer.Input) async {
    let decision = self.reducer.reduce(state: self.state, input: input)
    let staleLifetime = self.sessionLifetime
    self.scheduler.cancelSession(staleLifetime)   // await 전에 옛 lifetime만 취소
    self.apply(decision)
    ...
}
// 거둬진 sync는 lifetime이 같으면 .syncFailed를 돌려 running을 닫는다
```

## CORE-01 — Operation 하위 클래스가 큐가 시작하지 않은 작업을 끝내거나 상태 확인을 잠그지 않음

BlockingOperation.complete()는 시작 여부를 보지 않고 finished로 바꿔, OperationQueue가 시작하지 않은 작업이 끝났다고 알립니다. 큐가 해제된 작업을 읽어 앱이 끝날 수 있습니다. markReady()와 main()은 잠금 없이 didAttemptRun과 state를 읽고 써, 같은 순간에 돌면 작업이 영영 실행되지 않아 그 채널의 파일 전송이 모두 멈춥니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 Operation이나 BlockingOperation 하위 클래스의 state, isFinished, isExecuting, markReady, complete, main을 바꾸는 곳을 찾습니다.
2. complete()나 provisionalComplete()를 부르는 호출부(업로드 실패 분기 등)를 따라가, 그 시점에 작업이 큐에서 아직 시작 전일 수 있는지 확인합니다. 그렇다면 지적합니다.
3. markReady()와 main()이 다른 스레드에서 동시에 불릴 수 있는데 didAttemptRun과 state를 한 잠금으로 묶지 않았으면 지적합니다.

나쁜 예:

```swift
public func markReady() {
    state = .ready
    if didAttemptRun { execute() }
}
public override func main() {
    if state == .ready { execute() } else { didAttemptRun = true }   // 잠금 없음
}
public func complete() {
    if !isFinished { provisionalComplete() }   // 시작 전이어도 finished
}
```

고친 예:

```swift
public func markReady() {
    let run = lock.withLock { state = .ready; return didAttemptRun }
    if run { execute() }
}
public override func main() {
    let run = lock.withLock { state == .ready ? true : { didAttemptRun = true; return false }() }
    if run { execute() }
}
public func complete() {
    lock.withLock { didStart ? finish() : (finishWhenStarted = true) }
}
```

## CORE-10 — 파일에서 읽은(매핑될 수 있는) Data를 같은 파일에 다시 씀

FileCacheManager.read는 큰 파일을 .mappedIfSafe로 읽습니다. 실패한 파일 메시지를 재전송하면 그 Data를 같은 requestId 이름의 캐시 파일에 다시 써, 쓰는 동안 매핑된 메모리를 읽는 업로드 본문 생성에서 앱이 끝나거나 캐시 파일이 빌 수 있습니다. 여러 파일 메시지 재전송도 같은 이름을 다시 씁니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 FileCacheManager.write, data.write(to:)를 부르는 곳을 찾고 쓰는 이름(requestId, requestId.appendIndex)을 적습니다.
2. 같은 이름으로 FileCacheManager.read나 Data(contentsOf:options: .mappedIfSafe)를 하는 경로(재전송, params decode)를 찾습니다.
3. 읽은 Data가 같은 파일에 다시 쓰일 수 있으면 지적하고, write 한 곳에서 막으라고 적습니다.

나쁜 예:

```swift
// 재전송: params.file은 같은 캐시 파일을 매핑한 Data
FileCacheManager.write(data: params.file, name: params.requestId)

class func write(data: Data?, name: String) {
    Self.shared.queue.async {
        guard let data, let url = Self.shared.fileCacheDirectoryURL?.appendingPathComponent(name) else { return }
        try? data.write(to: url)   // 읽은 파일을 그대로 덮어씀
    }
}
```

고친 예:

```swift
class func write(data: Data?, name: String) {
    Self.shared.queue.async {
        guard let data, let url = Self.shared.fileCacheDirectoryURL?.appendingPathComponent(name) else { return }
        if FileManager.default.fileExists(atPath: url.path) { return }   // 같은 이름이면 다시 쓰지 않음
        try? data.write(to: url, options: .atomic)
    }
}
```

## DB-02 — DB 핸들을 닫은 뒤 저장한 포인터를 nil로 비우지 않음

sqlite3_close로 핸들을 닫고 프로퍼티에 포인터를 그대로 두면, 같은 Database 객체를 쓰는 다른 테이블 코드가 닫힌 핸들로 prepare나 step을 부릅니다. sqlite3_db_readonly로 유효성을 확인하는 코드도 이미 해제된 메모리를 읽는 것이라 결과를 믿을 수 없습니다. 로그아웃처럼 닫기(vacuum)와 쓰기(clear)가 연달아 도는 경로에서 libsqlite3 안에서 앱이 종료합니다.

정적 규칙: DB-02

확인 절차:

1. diff에서 sqlite3_close나 sqlite3_close_v2를 부르는 줄을 찾고, 넘기는 값이 저장 프로퍼티이거나 저장 프로퍼티를 guard let, if let으로 꺼낸 이름인지 봅니다.
2. 같은 함수의 같은 sync 블록 안에 그 프로퍼티에 nil을 넣는 줄이 있는지 확인합니다. 없으면 지적합니다.
3. 닫은 뒤에도 같은 Database 인스턴스를 쓰는 호출(로그아웃 순서의 clear, vacuum 뒤 다른 테이블 정리)을 SendbirdChatMain.reset 같은 정리 함수에서 따라가, 다시 여는 경로(openIfNeeded)가 nil 확인으로 동작하는지 적습니다.

나쁜 예:

```swift
func close() {
    guard let database = database else { return }   // 큐 밖에서 읽음
    self.sync {
        _ = sqlite3_close(database)   // self.database는 닫힌 포인터 그대로
    }
}
```

고친 예:

```swift
func close() {
    self.sync {
        guard let database = database else { return }
        _ = sqlite3_close(database)
        self.database = nil   // 다음 사용은 openIfNeeded에서 새로 염
    }
}
```

## LIFE-01 — 로그아웃이나 사용자 전환 뒤 늦게 도착한 응답이나 늦게 도는 정리 작업이 새 사용자 상태를 바꿈

로그아웃 처리는 저장소와 캐시를 비우지만, 그 전에 보낸 요청의 응답과 Task로 미룬 정리 작업은 계속 돕니다. 응답 처리가 요청 때의 사용자와 지금 사용자를 비교하지 않으면 이전 사용자의 채널, 메시지, 페이지 token이 새 사용자 저장소에 다시 써집니다. 정리 Task가 실행 시점에 router.webSocketManager 같은 참조를 다시 읽으면, 그사이 새 사용자가 만든 연결을 닫아 연결 상태가 멈춥니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 API 응답 클로저, sync 반복, Task { } 안에서 DB, 캐시, localCachePreference, 연결 객체를 쓰거나 닫는 줄을 모두 찾습니다.
2. 그 작업이 시작될 때 사용자 id나 매니저 참조를 지역 값으로 잡는지 봅니다. 쓰기 직전에 그 값과 지금 stateData.currentUser(또는 currentSessionInfo)를 비교하는 guard가 없으면 지적합니다.
3. Task나 async 블록이 self.router.webSocketManager, self.sessionManager처럼 교체될 수 있는 참조를 실행 시점에 다시 읽으면, 예약 시점에 잡아 넘기라고 지적합니다.
4. 로그아웃 reset(ChannelSyncManager.clear, MessageSyncManager, ChannelDataSource.flush)이 진행 중인 반복과 대기 작업을 멈추는지 확인합니다. 저장소만 비우고 반복을 멈추지 않으면 지적합니다.

나쁜 예:

```swift
case is ConnectionStateEvent.Logout:
    reset()
    Task {
        // 실행될 때의 router.webSocketManager를 다시 읽어 새 연결을 닫을 수 있음
        await router.reset()
    }

// 응답 클로저: 요청 때 사용자와 비교하지 않고 DB에 씀
channels = self.channelManager?.upsert(res.channels, isDirty: false, timestamp: res.timestamp)
```

고친 예:

```swift
case is ConnectionStateEvent.Logout:
    reset()
    let manager = router.webSocketManager   // 로그아웃 시점의 대상을 잡아 둠
    Task { await router.reset(webSocketManager: manager) }

let requestUserId = stateData.currentUser?.userId   // 요청 때 사용자
// 응답 클로저
guard requestUserId == self.stateData?.currentUser?.userId else { return }
channels = self.channelManager?.upsert(res.channels, isDirty: false, timestamp: res.timestamp)
```

## TEAR-01 — unowned 참조

다시 초기화나 교체로 대상 객체가 먼저 해제되면 unowned를 읽는 순간 Attempted to read an unowned reference but object was already deallocated로 종료됩니다.

정적 규칙: TEAR-01

확인 절차:

1. diff에서 unowned를 찾습니다.
2. 대상 객체를 만드는 곳과 해제하는 곳(initialize, reset, 교체 대입)을 찾아 이 객체보다 먼저 사라질 수 있는지 봅니다.
3. 다시 초기화나 교체 경로가 하나라도 있으면 weak로 바꾸라고 지적합니다.

나쁜 예:

```swift
final class MessageRepository {
    unowned let requestQueue: RequestQueue
    init(requestQueue: RequestQueue) { self.requestQueue = requestQueue }
}
```

고친 예:

```swift
final class MessageRepository {
    weak var requestQueue: RequestQueue?
    init(requestQueue: RequestQueue) { self.requestQueue = requestQueue }
}
```

## TEAR-02 — deinit 안에서 self를 쓰는 비동기 작업을 예약함

deinit에서 async나 Task로 self의 정리 작업을 예약하면 작업이 도는 시점에 객체가 이미 해제돼 해제된 메모리를 건드립니다. 웹소켓 엔진의 forceStop이 이 모양으로 listen() 크래시를 냈습니다.

정적 규칙: TEAR-02

확인 절차:

1. diff의 deinit 블록에서 async, asyncAfter, Task, addOperation을 찾습니다.
2. 그 클로저가 self를 캡처하거나 self.필드를 쓰는지 봅니다. 지역 변수로 옮긴 다른 객체만 쓰면 통과로 봅니다.
3. self를 쓰면 지적하고, 교체 직전 willSet에서 동기로 멈추거나 정리 대상만 지역 변수로 넘기라고 제안합니다.

나쁜 예:

```swift
deinit {
    connectQueue.async { [weak self] in
        self?.forceStop()     // 항상 nil이거나, 해제 중인 객체를 건드림
    }
}
```

고친 예:

```swift
var engine: SessionWebSocketEngine? {
    willSet { engine?.stopSync() }   // 교체 직전에 동기로 멈춤
}
deinit {
    // 정리할 객체만 지역 변수로 넘김
    let task = runTask
    task?.cancel()
}
```

## TEAR-03 — URLSession을 무효화하는 순서와 교체가 어긋남

세션을 먼저 invalidateAndCancel한 뒤 작업을 취소하거나, 잠금 없이 세션을 바꾸는 사이 다른 스레드가 무효화된 세션으로 task를 만들면 Task created in a session that has been invalidated 예외로 종료됩니다.

정적 규칙: TEAR-03

확인 절차:

1. diff에서 invalidateAndCancel, finishTasksAndInvalidate, urlSession 대입을 찾습니다.
2. 같은 파일에서 urlSession을 읽어 dataTask나 uploadTask를 만드는 곳을 모두 찾고, 그 읽기가 어떤 큐나 잠금 아래에 있는지 적습니다.
3. 교체와 읽기가 같은 잠금이나 actor 아래에 있지 않으면 지적합니다. clear를 부르는 곳이 둘 이상(reset, router.reset)인지도 확인합니다.

나쁜 예:

```swift
public func clear() async {
    let tasks = uploadTaskStorage.clearAll()
    tasks.forEach { $0.abort() }
    let newSession = Self.createURLSession()
    let oldSession = urlSession       // 잠금 없는 var, clear가 두 번 동시에 돎
    urlSession = newSession
    oldSession.invalidateAndCancel()
}
```

고친 예:

```swift
public func clear() async {
    let tasks = uploadTaskStorage.clearAll()
    tasks.forEach { $0.abort() }
    let oldSession = sessionLock.withLock { () -> URLSession in
        let old = urlSession
        urlSession = Self.createURLSession()
        return old
    }
    oldSession.finishTasksAndInvalidate()
}
// 요청 쪽: let session = sessionLock.withLock { urlSession } 를 한 번 읽어 씀
```

## TEAR-04 — 취소한 NWPathMonitor를 같은 객체로 다시 시작함

NWPathMonitor는 cancel 뒤 다시 start할 수 없습니다. let 프로퍼티로 한 번만 만든 monitor를 stop에서 cancel하고 start에서 다시 쓰면 재연결 뒤 경로 변경 감지가 사라집니다.

정적 규칙: TEAR-04

확인 절차:

1. diff에서 NWPathMonitor, Timer, AsyncStream처럼 cancel 뒤 재사용할 수 없는 객체의 cancel과 start를 찾습니다.
2. 그 객체가 let 프로퍼티이거나 start에서 새로 만들지 않으면 지적합니다.

나쁜 예:

```swift
private let monitor: NWPathMonitor
func stop() { monitor.cancel() }
private func startNetworkMonitoring() {
    monitor.pathUpdateHandler = { [weak self] path in ... }
    monitor.start(queue: monitorQueue)
}
```

고친 예:

```swift
private var monitor: NWPathMonitor?
func stop() { monitor?.cancel(); monitor = nil }
private func startNetworkMonitoring() {
    let monitor = NWPathMonitor()
    monitor.pathUpdateHandler = { [weak self] path in ... }
    monitor.start(queue: monitorQueue)
    self.monitor = monitor
}
```

## TEAR-05 — 오래 사는 매니저, 엔진, 세션 참조를 init 밖에서 바꿔 끼움

connect를 다시 하거나 사용자를 바꿀 때 sessionManager, webSocketManager, 통계 수집기 같은 참조를 잠금 없이 새 객체로 바꾸면, 다른 스레드가 쓰던 옛 객체가 마지막 참조를 잃고 해제되는 순간 EXC_BAD_ACCESS로 끝나거나 옛 객체의 남은 작업이 해제된 delegate를 건드립니다.

정적 규칙: TEAR-05

확인 절차:

1. diff에서 init 밖의 sessionManager, webSocketManager, engine, urlSession, statCollector, messageSyncManager, resendManager, database 대입을 찾습니다.
2. 그 프로퍼티를 읽는 곳을 모두 찾아 실행 큐를 적습니다. 대입하는 큐와 다르면 경합입니다.
3. 옛 객체가 timer, 소켓, 작업 큐를 가지고 있으면 대입 전에 동기로 멈추는지 봅니다. 자주 바뀌는 설정 때문에 새로 만드는 것이면 객체는 두고 설정만 바꾸라고 제안합니다.

나쁜 예:

```swift
self.sessionManager = sessionManager
self.sessionManager.delegate = self
self.sessionManager.requestHeaderDataSource = self
requestQueue.sessionValidator = sessionManager
...
router.webSocketManager = webSocketManager
deviceConnectionManager.webSocketManager = router.webSocketManager
```

고친 예:

```swift
let oldState = connectionStateLock.withLock { () -> ConnectionObjects in
    let old = self.objects
    self.objects = ConnectionObjects(sessionManager: sessionManager, webSocketManager: webSocketManager)
    return old
}
await oldState.webSocketManager.stop()   // 옛 객체를 멈춘 뒤 놓음
```

## TEAR-06 — UserDefaults에 KVO를 붙임

UserDefaults.standard는 앱과 다른 라이브러리가 함께 쓰는 공유 객체입니다. KVO를 붙인 객체가 떼지 않고 해제되면 다른 쪽이 값을 바꿀 때 해제된 observer로 알림이 가서 종료됩니다.

정적 규칙: TEAR-06

확인 절차:

1. diff에서 UserDefaults의 addObserver와 observe를 찾습니다.
2. observer 객체의 해제 경로에서 removeObserver나 invalidate가 불리는지 봅니다. UserDefaults.standard를 쓰면 SDK 전용 suite로 바꾸라고 지적합니다.

나쁜 예:

```swift
UserDefaults.standard.addObserver(self, forKeyPath: key, options: .new, context: nil)
// deinit에서 removeObserver를 빠뜨림
```

고친 예:

```swift
let defaults = UserDefaults(suiteName: "com.sendbird.sdk")!   // SDK 전용 저장소
// 값 변경 알림이 필요하면 SDK 안에서 직접 알림을 보냄
```

## TEAR-07 — dispose와 진행 중인 작업 사이에 배제가 없음

dispose 상태를 잠금 없는 Bool로 두면 isLive 검사를 지난 작업이 다른 큐에서 이어지는 동안 dispose가 끝나, 해제 중인 컬렉션의 캐시와 delegate를 건드립니다. 대화를 끝낸 직후 사용자가 다음 동작을 누르는 경우도 같은 틈입니다.

정적 규칙: TEAR-07

확인 절차:

1. diff에서 isLive, isDisposed, isClosed 같은 상태값을 바꾸는 곳과 읽는 곳을 찾습니다.
2. 읽고 나서 다른 큐로 작업을 넘기는 곳(queue.async, Task)이 있는지, 넘긴 뒤 큐 안에서 상태를 다시 확인하는지 봅니다.
3. actor 안의 상태값은 통과로 봅니다. class에서 잠금 없이 바꾸고 다른 큐에서 읽으면 지적합니다.
4. 화면 쪽 diff라면 대화 종료나 화면 닫힘 직후 버튼 동작이 이미 정리된 대화 객체를 쓰는지도 봅니다.

나쁜 예:

```swift
func dispose() {
    isLive = false            // 잠금 없는 Bool
    updateLifeCycle(.disposed)
    repository.dispose()
    DispatchQueue.global(qos: .background).async { ... self.cachedMessages ... }
}
func channel(_ channel: BaseChannel, didReceive message: BaseMessage) {
    guard isLive else { return }
    queue.async { self.cachedMessages.insert(message) }   // 검사와 작업 사이에 dispose
```

고친 예:

```swift
func dispose() {
    queue.async {             // 콜백과 같은 직렬 큐
        self.isLive = false
        self.updateLifeCycle(.disposed)
        self.repository.dispose()
    }
}
func channel(_ channel: BaseChannel, didReceive message: BaseMessage) {
    queue.async {
        guard self.isLive else { return }   // 큐 안에서 다시 확인
        self.cachedMessages.insert(message)
    }
}
```

## TEAR-08 — SDK 초기화를 여러 번, 또는 순서가 매번 다르게 부름

initialize를 여러 SDK(UIKit, Desk, Live)나 여러 시점에서 부르면 Chat이 다시 초기화되며 앞서 주입된 의존 객체, delegate, 로컬 캐시 DB가 교체됩니다. 남은 작업이 옛 객체를 쓰면 EXC_BAD_ACCESS나 SQLite 크래시로 끝납니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 initialize, setupLocalCache, setupForLocalCaching, InitParams 기본값을 바꾸면 다시 초기화되는 조건을 적습니다.
2. 다시 초기화될 때 교체되는 객체(database, messageSyncManager, resendManager, delegate 목록)를 적고, 그 객체를 쓰는 작업 큐가 교체 전에 멈추는지 봅니다.
3. 여러 SDK가 같은 Chat 인스턴스를 초기화하는 경로(UIKit, Live, Desk)에서 기본 InitParams가 다르면 지적합니다.

나쁜 예:

```swift
func setupLocalCache() -> SBError? {
    ...
    channelSource.setupForLocalCaching(database: database, clearDatabase: shouldClearDatabase)
    messageSource.setupForLocalCaching(database: database, clearDatabase: shouldClearDatabase)
    messageSyncManager = isLocalCachingEnabled ? MessageSyncManager(...) : nil  // 옛 sync 작업이 남은 채 교체
    try groupChannelManager.setupForLocalCaching(messageSyncManager: messageSyncManager)
}
```

고친 예:

```swift
func setupLocalCache() -> SBError? {
    guard configChanged(from: currentConfig) else { return nil }   // 설정이 같으면 다시 만들지 않음
    messageSyncManager?.stopAllSync()                              // 옛 작업을 멈춘 뒤
    messageSyncManager = MessageSyncManager(...)                   // 새 객체로 바꿈
}
```

## TEAR-09 — 웹소켓 엔진의 start, stop, 재연결이 직렬화되지 않음

소켓 연결의 가장 아래 단계에서 start, stop, listen 결과 처리, ping 타이머가 서로 다른 큐에서 돌면 재연결이 몰릴 때 이전 작업의 receive나 타이머가 해제된 엔진과 delegate로 들어갑니다. 여러 차례 고친 뒤에도 다른 지점에서 다시 났습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 SessionWebSocketEngine, ChatWebSocketClient, WebSocketManager, 재연결 상태를 바꾸면 start, stop, listen, ping 타이머를 실행하는 큐를 표로 적습니다.
2. 서로 다른 큐가 섞여 있으면 지적합니다. 엔진과 세션, delegate 사이에 서로를 강하게 잡는 참조가 있는지도 봅니다.
3. 타이머 핸들러가 [weak self] 없이 self를 잡거나, 넘겨받은 timer를 다시 부르는지 확인합니다.

나쁜 예:

```swift
func start() {
    connectionQueue.async { [weak self] in
        self?.task = self?.session.webSocketTask(with: request)
        self?.listen()
    }
}
func stop() {
    task?.cancel()            // start와 다른 스레드에서 돎
}
```

고친 예:

```swift
actor SessionWebSocketEngine {
    func start(with request: URLRequest) {
        invalidateSession()   // 이전 세션과 작업을 먼저 정리
        ...
    }
    func stop() { ... }       // 모든 상태 변경이 actor 안에서 차례로 돎
}
```

## TEAR-10 — 타이머 핸들러가 해제됐거나 만료된 타이머와 객체를 다시 씀

타이머가 만료된 뒤 핸들러가 넘겨받은 timer를 다시 부르거나, 핸들러가 self를 강하게 잡아 해제 뒤에도 돌면 런루프 안에서 해제된 객체를 건드려 종료됩니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 SBTimer, Timer.scheduledTimer, DispatchSourceTimer의 핸들러를 찾습니다.
2. 핸들러가 self를 강하게 잡는지, 넘겨받은 timer를 다시 부르는지 봅니다. 해당하면 지적합니다.

나쁜 예:

```swift
pingTimer = SBTimer(timeInterval: interval) { timer in
    self.sendPing()
    timer.restart()           // 만료된 timer를 다시 씀
}
```

고친 예:

```swift
pingTimer = SBTimer(timeInterval: interval) { [weak self] in
    guard let self else { return }
    self.sendPing()
    self.schedulePing()       // 새 타이머를 만듦
}
```

## VIEW-06 — 이전 컬렉션을 dispose하지 않고 새 컬렉션으로 바꿈

「맨 아래로」, 인용 메시지 이동, 카테고리 변경으로 다시 불러올 때 새 MessageCollection이나 NotificationCollection을 만들면서 이전 것을 dispose하지 않으면, 이전 컬렉션의 초기화 작업과 delegate가 살아 있습니다. 결과 핸들러와 delegate 콜백이 지금 컬렉션인지 확인하지 않으면, 늦게 온 이전 결과가 새 목록을 지우거나 다른 구간 메시지로 채워 메시지가 섞이거나 알림이 빠져 보입니다.

정적 규칙: VIEW-06

확인 절차:

1. diff에서 self.<이름>Collection = ...create...Collection( 대입을 찾습니다.
2. 같은 함수 안에서 그 줄보다 앞에 <이름>Collection?.dispose()나 nil 확인이 있는지 봅니다.
3. 같은 파일의 startCollection 결과 핸들러와 MessageCollectionDelegate, NotificationCollectionDelegate 메서드 첫 부분에 collection === self.<이름>Collection 확인이 있는지 봅니다(v1 SBAConversationViewModel의 결과 핸들러 모양).
4. dispose와 identity 확인이 둘 다 없으면 대입 줄 번호와 확인이 빠진 콜백 이름을 함께 적어 지적합니다.

나쁜 예:

```swift
private func createCollectionIfNeeded(startingPoint: Int64) {
    guard let channel = self.channel as? GroupChannel else { return }
    self.messageCollection = SendbirdChat.createMessageCollection(
        channel: channel,
        startingPoint: startingPoint,
        params: self.messageListParams
    )
    self.messageCollection?.delegate = self
}
```

고친 예:

```swift
private func createCollectionIfNeeded(startingPoint: Int64) {
    guard let channel = self.channel as? GroupChannel else { return }
    self.messageCollection?.delegate = nil
    self.messageCollection?.dispose()
    self.messageCollection = SendbirdChat.createMessageCollection(
        channel: channel,
        startingPoint: startingPoint,
        params: self.messageListParams
    )
    self.messageCollection?.delegate = self
}
// 결과 핸들러와 delegate 콜백 첫 줄
guard collection === self.messageCollection else { return }
```
