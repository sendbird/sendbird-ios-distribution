# 공유 컬렉션과 전역 변수를 동시에 읽고 씀

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## CORE-07 — 여러 SDK가 함께 쓰는 세션이나 저장소를 한 SDK의 오류 처리가 지움

Desk와 Chat은 PersistentSessionProvider.shared 하나를 함께 씁니다. Desk 요청이 desk401106을 받으면 consumeError가 공유 세션을 nil로 지워, Chat 쪽은 갱신 중 상태가 아니라서 보류가 아니라 바로 실패합니다. Desk 갱신이 끝날 때까지 Chat 메시지 전송과 API가 실패하고 웹소켓이 다시 연결됩니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 session = nil, removeAll, clear처럼 세션과 공유 저장소를 지우는 줄을 찾습니다.
2. 그 저장소가 shared, PersistentSessionProvider처럼 Chat, Desk, AI Agent가 함께 쓰는 것인지 확인합니다.
3. 함께 쓴다면 지운 순간 다른 SDK의 요청이 보류(.refreshing)되는지 바로 실패하는지 RequestQueue와 세션 상태 계산을 따라가 적고, 실패하면 지적합니다.

나쁜 예:

```swift
case .sessionKeyExpired:
    if let session { self.lastExpiredSession = session }
    self.session = nil   // Chat과 함께 쓰는 세션을 Desk가 지움
    expirationHandler.refreshSessionKey(shouldRetry: true, expiresIn: expiresIn)
```

고친 예:

```swift
case .sessionKeyExpired:
    if let session { self.lastExpiredSession = session }
    guard canRefreshSession else {
        requestExternalRefresh()   // 공유 세션은 그대로 두고 소유자에게 갱신을 맡김
        return
    }
    self.session = nil
    expirationHandler.refreshSessionKey(shouldRetry: true, expiresIn: expiresIn)
```

## DB-01 — 로컬 DB의 읽기와 쓰기를 따로 잠그거나, 트랜잭션을 defer 없이 열거나, 0일 수 있는 id로 지움

fetch와 upsert를 서로 다른 database.sync로 부르면 그 사이 다른 쓰기가 끼어 한쪽 변경이 사라집니다. beginTransaction 뒤 쿼리 하나가 throw하면 트랜잭션이 열린 채 남아, 다음 쓰기의 END가 앞의 지우기만 커밋해 행이 사라집니다. 보내는 중과 실패 메시지는 messageId가 0이라 messageId로 지우면 같은 채널의 다른 대기 메시지까지 함께 지워집니다.

정적 규칙: DB-01

확인 절차:

1. diff에서 database?.fetch 뒤 database?.upsert를 부르는 함수를 찾고, 두 호출이 같은 database.sync 블록 안에 있는지 확인합니다. 나뉘어 있으면 지적합니다.
2. beginTransaction()이 있는 블록마다 같은 블록의 맨 앞에 defer로 endTransaction이나 ROLLBACK이 있는지 봅니다. 마지막 줄에서만 endTransaction을 부르면 지적하고, defer가 있어도 실패에 COMMIT하면 함께 적습니다.
3. delete(messageIds:)나 where(Column.messageId ...)로 지우는 줄에서, 그 id가 pending, failed, canceled 메시지처럼 0일 수 있는지 BaseMessage 기본값과 호출 경로를 따라가 확인합니다. 그렇다면 requestId로 지우라고 적습니다.
4. sqlite3_exec 반환값을 버리는 새 코드가 있으면 함께 지적합니다.

나쁜 예:

```swift
tryOrHandle {
    if let message = try database?.fetch(channelURL: channelURL, messageId: reactionEvent.messageId) {
        message.apply(reactionEvent)
        try database?.upsert(channelURL: channelURL, message: message)   // 다른 sync 블록
    }
}

try database.beginTransaction()   // 아래에서 throw하면 열린 채 남음
messageSource.delete(channelURL: channel.channelURL, messageIds: [pendingMessage.messageId])   // 0
```

고친 예:

```swift
try database?.update(channelURL: channelURL, messageId: reactionEvent.messageId) { message in
    message.apply(reactionEvent)   // 읽기, 적용, 쓰기를 sync 하나 안에서
}

try database.withTransaction {   // 성공이면 COMMIT, throw면 ROLLBACK
    try database.execute(query: deleteQuery)
}
messageSource.delete(channelURL: channel.channelURL, requestIds: [pendingMessage.requestId])
```

## SHARED-01 — 잠금 없는 static var 컬렉션이나 공유 인스턴스를 고침

static 배열과 딕셔너리, SDK 인스턴스는 앱 전체가 함께 씁니다. 여러 스레드가 잠금 없이 append와 순회를 겹치면 힙이 오염되어 SIGBUS나 malloc trap으로 끝납니다.

정적 규칙: SHARED-01

확인 절차:

1. diff에서 static var 선언과 그 변수를 고치는 줄을 찾습니다. 화면, 테마, 리소스 코드처럼 메인에서만 쓰는 곳은 넘어갑니다.
2. 읽기, 쓰기, 순회가 모두 같은 NSLock이나 직렬 큐 안에 있는지 확인하고, 순회는 잠금 안에서 사본을 떠서 잠금 밖에서 부르는지 봅니다.
3. add 안에서 remove를 부르는 것처럼 같은 잠금을 다시 잡는 경로가 없는지도 봅니다(auth#166의 교착).

나쁜 예:

```swift
// auth Logger (고치기 전)
fileprivate static var observers: [Logger.ObserverInfo] = []
static func add(_ observer: LoggerObserver) { observers.append(/* 생략 */) }
static func log(/* 생략 */) { observers.forEach { $0.observer.log(/* 생략 */) } }

// chat
private static var sdkInstance: SendbirdChatMain?
```

고친 예:

```swift
private static let observersLock = NSLock()
fileprivate static var observers: [Logger.ObserverInfo] = []

static func log(/* 생략 */) {
    let snapshot = observersLock.withLock { observers }
    snapshot.forEach { $0.observer.log(/* 생략 */) }
}
```

## SHARED-02 — NSMapTable이나 NSMutable 컨테이너를 잠금 밖에서 고치거나 순회함

NSMapTable, NSHashTable, NSMutableOrderedSet은 스레드 안전하지 않습니다. 메인에서 순회하는 동안 다른 스레드가 delegate를 등록하거나, SafeDictionary에서 꺼낸 NSMutableOrderedSet을 잠금 밖에서 고치면 내부 버킷이 바뀌어 해제된 메모리를 읽거나 이중 해제로 끝납니다.

정적 규칙: SHARED-02

확인 절차:

1. diff에서 NSMapTable, NSHashTable, NSMutable* 타입의 프로퍼티와, Safe 컨테이너에서 꺼낸 그런 값을 찾습니다.
2. setObject, removeObject, addObjects, objectEnumerator, allObjects 호출이 모두 같은 잠금 안에 있는지 확인합니다.
3. 순회는 잠금 안에서 배열로 복사한 뒤 잠금 밖에서 부르는지, 꺼낸 가변 컨테이너를 제자리에서 고치지 않고 새로 만들어 바꿔 넣는지 봅니다.

나쁜 예:

```swift
// auth EventDispatcher
public func add(receiver: EventDelegate, forKey key: String) {
    delegates.setObject(receiver, forKey: key as NSString)
}
private var dispatchableDelegates: [any EventDelegate] {
    delegates.objectEnumerator()?.compactMap { $0 as? EventDelegate } ?? []
}

// chat ChannelSyncManager
guard let synced = syncedChannelURLs[order] else { return }
synced.addObjects(from: addedChannels.map { $0.channelURL })
```

고친 예:

```swift
// chat#1572 EventBroadcaster
delegateLock.withLock {
    delegates.setObject(delegate, forKey: key as NSString)
}
let snapshot = delegateLock.withLock { delegates.objectEnumerator()?.allObjects }
snapshot?.forEach { /* 생략 */ }

// 새 집합을 만들어 통째로 바꿔 넣음
syncedChannelURLs.mutate(forKey: order) { old in
    let next = NSMutableOrderedSet(orderedSet: old ?? []); next.addObjects(from: added); return next
}
```

## SHARED-03 — 공유 매니저나 캐시의 컬렉션 var를 잠금 없이 고침

싱글턴 매니저, 메모리 캐시, 동기화 매니저의 딕셔너리와 Set은 응답 콜백, 이벤트 Task, 메인 화면이 함께 씁니다. 잠금 없이 동시에 고치면 해시 테이블이 재배치되는 중에 읽어 종료합니다.

정적 규칙: SHARED-03

확인 절차:

1. diff에서 Manager, Cache, Storage, Collector, Repository 파일의 컬렉션 var와 그것을 고치는 줄을 찾습니다.
2. 고치는 함수의 호출처를 따라 실행 큐를 모두 적습니다. 모두 같은 직렬 큐나 메인이면 넘어가고, 그 근거가 된 호출 위치를 남깁니다.
3. 실행 큐가 둘 이상이면 SafeDictionary, @Atomic과 atomicMutate, 또는 한 직렬 큐로 모으라고 지적합니다. @Atomic 딕셔너리에 여러 스레드가 값을 넣는 경우는 값이 빠지므로 SafeDictionary를 권합니다.

나쁜 예:

```swift
// chat OpenChannelManager
var enteredChannels: Set<String>
func addEnteredChannel(_ url: String) { enteredChannels.insert(url) }   // 응답 콜백 여러 개가 동시에

// v1 SBACacheManager.MemoryCacheForTemplate
var templateList: [String: MessageTemplate]?
func set(key: String, template: MessageTemplate) { self.templateList?[key] = template }
```

고친 예:

```swift
@Atomic var enteredChannels: Set<String> = []
func addEnteredChannel(_ url: String) { $enteredChannels.atomicMutate { $0.insert(url) } }

// 또는 SafeDictionary (chat#746)
private let templateList = SafeDictionary<String, MessageTemplate>()
```

## SHARED-04 — 여러 스레드가 쓰는 큐, 세션, 중복 제거기를 lazy var로 만듦

Swift lazy var 초기화는 스레드 안전하지 않아 처음 접근이 겹치면 객체가 둘 만들어집니다. 보호용 큐가 둘이 되면 그 큐가 지키던 상태를 두 큐가 따로 고쳐 딕셔너리 동시 변경으로 종료할 수 있고, 같은 identifier의 백그라운드 세션이 둘 생기면 이벤트가 한쪽으로만 갑니다.

정적 규칙: SHARED-04

확인 절차:

1. diff에서 lazy var 중 타입이나 초기값이 DispatchQueue, OperationQueue, SafeSerialQueue, URLSession, 잠금, Deduplicator인 것을 찾습니다.
2. 처음 접근하는 곳을 모두 찾아 실행 큐를 비교합니다. 화면 모듈처럼 메인에서만 쓰면 넘어갑니다.
3. 둘 이상이면 let으로 init에서 만들거나 잠금 안에서 한 번만 만들라고 지적합니다.

나쁜 예:

```swift
// v1 AIAgentBaseStats
internal lazy var instanceQueue = DispatchQueue(label: "com.sendbird.aa_stats.\(metric)")

// auth HTTPClient
public lazy var backgroundURLSession: URLSession = {
    return createBackgroundURLSession()
}()
```

고친 예:

```swift
internal let instanceQueue: DispatchQueue
init(metric: String) {
    self.instanceQueue = DispatchQueue(label: "com.sendbird.aa_stats.\(metric)")
}

private let sessionLock = NSLock()
private var _backgroundURLSession: URLSession?
var backgroundURLSession: URLSession {
    sessionLock.withLock { _backgroundURLSession ?? { let s = createBackgroundURLSession(); _backgroundURLSession = s; return s }() }
}
```

## SHARED-05 — 비동기 콜백이 함수 안의 지역 var 배열이나 카운터를 잠금 없이 고침

여러 파일을 고를 때 DispatchGroup으로 항목마다 로드를 시작하고, 콜백에서 캡처한 var 배열의 index 자리에 결과를 넣습니다. GIF 콜백은 백그라운드, 이미지 콜백은 메인에서 오면 같은 배열 저장소를 동시에 고쳐 copy-on-write 확인과 쓰기가 겹치고 버퍼가 깨집니다.

정적 규칙: SHARED-05

확인 절차:

1. diff에서 group.enter() 앞에 선언한 지역 var를 찾고, 그 var를 고치는 콜백 클로저를 찾습니다.
2. 콜백을 부르는 함수(loadFileRepresentation, 이미지 로더)를 열어 completion이 어느 스레드에서 불리는지 경로마다 적습니다. GIF와 이미지처럼 경로마다 다르면 표시합니다.
3. 둘 이상의 스레드에서 오면 결과 쓰기를 한 직렬 큐로 모으거나 completion을 메인으로 넘기라고 지적합니다. 카운터를 올리는 대신 DispatchGroup을 쓰라고도 적습니다.

나쁜 예:

```swift
var fileInfoList: [UploadableFileInfo?] = Array(repeating: nil, count: itemProviders.count)
for (index, itemProvider) in itemProviders.enumerated() {
    group.enter()
    self.loadGIFfile(itemProvider: itemProvider, index: index) { gifData, fileName, mimeType in
        defer { group.leave() }
        fileInfoList[index] = fileInfo   // loadFileRepresentation 콜백 스레드
    }
}
```

고친 예:

```swift
let resultQueue = DispatchQueue(label: "file-results")
var fileInfoList: [UploadableFileInfo?] = Array(repeating: nil, count: itemProviders.count)
for (index, itemProvider) in itemProviders.enumerated() {
    group.enter()
    self.loadGIFfile(itemProvider: itemProvider, index: index) { gifData, fileName, mimeType in
        resultQueue.async { fileInfoList[index] = fileInfo; group.leave() }
    }
}
group.notify(queue: .main) { /* 생략 */ }
```

## SHARED-06 — @Atomic 컬렉션을 제자리에서 고쳐 읽기와 쓰기가 한 동작으로 묶이지 않음

@Atomic은 get과 set을 따로 잠급니다. dict[key] = v나 array.append(x)는 읽고, 사본을 고치고, 다시 쓰는 세 단계라 두 스레드가 동시에 넣으면 한쪽 값이 빠집니다. 빠진 값 때문에 컬렉션과 화면이 어긋나거나, struct 안의 큐만 믿고 바깥 프로퍼티를 지키지 않으면 SortedArray destroy처럼 종료합니다. 지금 코드에서 걸린 곳은 모두 값이 빠지는 데서 그쳐 정적 검사는 두지 않습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 @Atomic, @InternalAtomic, @SBUAtomic, @SBAAtomic 컬렉션 프로퍼티에 대한 [key] =, append, remove, insert, += 를 찾습니다.
2. 그 줄이 atomicMutate 클로저 밖이면, 같은 프로퍼티를 다른 스레드가 고치는지 호출처로 확인합니다.
3. 고친다면 atomicMutate로 묶거나 SafeDictionary로 바꾸라고 지적합니다. 값이 빠지면 어떤 개수나 상태가 어긋나는지도 적습니다.

나쁜 예:

```swift
// chat CachedDataMap (고치기 전)
@Atomic var cachedDatas: [String: CachedData] = [:]
func add(_ data: CachedData, forKey key: String) {
    cachedDatas[key] = data          // 동시에 넣으면 일부가 빠짐
}

// GroupChannelCollection
cacheChannels.removeAll { $0.channelURL == url }
cacheChannels.append(channel)
```

고친 예:

```swift
private let cachedDatas = SafeDictionary<String, CachedData>()

$cacheChannels.atomicMutate {
    $0.removeAll { $0.channelURL == url }
    $0.append(channel)
}
```

## SHARED-07 — Dictionary(uniqueKeysWithValues:)에 중복 키가 들어올 수 있음

Dictionary(uniqueKeysWithValues:)는 키가 겹치면 런타임 trap으로 앱을 끝냅니다. 고객이 넘긴 고정 채널 URL 목록처럼 중복을 없애지 않은 입력에서 키를 만들면 같은 채널이 두 번 들어와 바로 종료합니다.

정적 규칙: SHARED-07

확인 절차:

1. diff에서 Dictionary(uniqueKeysWithValues:)를 찾고, 넘기는 시퀀스의 출처를 따라갑니다.
2. 출처가 딕셔너리 키, UNIQUE 인덱스가 있는 DB 열, 중복을 건너뛰는 루프처럼 겹치지 않음을 보장하면 그 위치를 적고 넘어갑니다.
3. 고객 입력, 서버 응답 배열, 다른 모듈이 준 배열이면 Dictionary(_:uniquingKeysWith:)로 바꾸라고 지적합니다.

나쁜 예:

```swift
// v1 SBAConversationListCollection
let pinnedMap = Dictionary(
    uniqueKeysWithValues: channels.map { ($0.channelURL, $0) }
)
return self.pinnedChannelURLs.compactMap { pinnedMap[$0] }
```

고친 예:

```swift
let pinnedMap = Dictionary(
    channels.map { ($0.channelURL, $0) },
    uniquingKeysWith: { first, _ in first }
)

// init에서 순서를 지켜 중복 제거
var seen = Set<String>()
self.pinnedChannelURLs = pinnedChannelURLs.filter { seen.insert($0).inserted }
```

## SHARED-08 — UserDefaults 래퍼와 통계 저장이 여러 스레드에서 겹침

CodableUserDefault는 get과 set이 큐를 거치지 않고 JSON 인코딩과 저장을 합니다. 통계를 하나씩 넣으며 저장하면 저장 횟수가 많아지고, 다른 스레드의 읽기와 겹쳐 JSON 인코딩 중 힙 손상으로 끝납니다. 통계 요청 인코딩 중 Swift 런타임 메타데이터 캐시에서 끝난 건(H-chat-d4f469)은 원인이 확인되지 않았고 같은 통계 경로라 이 규칙에 묶었습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 @CodableUserDefault, @UserDefault 프로퍼티를 읽거나 쓰는 줄을 찾고, 래퍼 구현(auth Common/PropertyWrappers)이 큐를 거치는지 확인합니다.
2. 쓰는 함수의 호출처 실행 큐를 모두 적고, 둘 이상이면 SafeSerialQueue로 감싸라고 지적합니다(chat#843).
3. 반복문 안에서 래퍼에 값을 넣으면 한 번에 만들어 한 번만 저장하라고 적습니다.

나쁜 예:

```swift
// auth CodableUserDefault
public var wrappedValue: Value? {
    get { /* 생략 */ try JSONDecoder().decode(Value.self, from: data) }
    set { /* 생략 */ userDefaults.setValue(try JSONEncoder().encode(newValue), forKey: key) }
}

// 통계를 하나씩 저장
stats.forEach { internalStatWrappers?[$0.key] = $0 }
```

고친 예:

```swift
// UserDefault 래퍼처럼 큐를 거침
private let queue = DispatchQueue(label: "CodableUserDefault_\(UUID().uuidString)")
public var wrappedValue: Value? {
    get { queue.sync { /* 생략 */ } }
    set { queue.sync { /* 생략 */ } }
}

// 한 번에 만들어 한 번만 저장 (chat#1290)
internalStatWrappers = Dictionary(stats.map { ($0.key, $0) }, uniquingKeysWith: { $1 })
```

## SHARED-09 — 고객이 넘긴 참조 값(Data 등)을 복사하지 않고 SDK 안에 들고 여러 곳에서 씀

registerDevicePushToken으로 받은 Data를 SDK가 그대로 저장소와 대기 값에 넣고 여러 스레드에서 쓰면, 고객 쪽에서 그 객체가 해제되거나 바뀌는 순간 SDK가 해제된 버퍼를 읽어 종료합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff의 공개 API 파라미터 중 Data, NSData, NSMutable*, 참조형 모델을 찾고, 함수 안에서 저장 프로퍼티나 다른 큐로 넘기는지 봅니다.
2. 넘긴다면 복사본을 만들었는지, 그리고 그 저장 프로퍼티가 큐나 잠금 안에서만 바뀌는지 확인합니다.
3. 둘 중 하나라도 없으면 지적합니다.

나쁜 예:

```swift
func registerDevicePushToken(_ devToken: Data, unique: Bool, completionHandler: /* 생략 */) {
    self.pendingPushToken = devToken      // 고객 객체를 그대로 보관
    storage.token = devToken
}
```

고친 예:

```swift
func registerDevicePushToken(_ devToken: Data, unique: Bool, completionHandler: /* 생략 */) {
    let token = Data(devToken)             // deep copy (chat#1025)
    queue.sync { pendingVariables.pendingPushToken = token }
    storage.token = token
}
```

## SHARED-10 — 직렬 큐가 지키는 상태를 큐 밖의 콜백(타이머, 응답, delegate)에서 바꿈

상태 머신이나 컬렉션의 상태는 대부분 한 직렬 큐에서 바뀌는데, 타이머 만료 콜백, API 응답 콜백, delegate 콜백이 그 큐로 넘기지 않고 바로 바꾸는 경로가 섞여 있습니다. 두 경로가 같은 existential이나 struct 안의 참조를 동시에 바꾸면 retain과 release가 꼬여 종료하고, connect completion이 두 번 불리기도 합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 타이머 만료, API 응답 completion, delegate 메서드 안의 self 상태 대입을 찾습니다.
2. 같은 상태를 고치는 다른 곳을 찾아 그쪽이 어느 직렬 큐(userConnectionQueue, collectionQueue, 상태 머신 큐) 안인지 확인합니다.
3. 콜백이 그 큐로 넘기지 않고 바로 바꾸면 지적하고, 넘긴 뒤 현재 상태가 콜백을 만든 상태와 같은지 확인하라고 적습니다. 가능하면 dispatchPrecondition(.onQueue(...))을 두라고 권합니다.
4. WebSocket 연결 파라미터와 runloop 스레드처럼 연결 객체가 여러 스레드에서 바뀌는 코드도 같은 방식으로 확인합니다.

나쁜 예:

```swift
// auth SBTimer, global 큐
case .running:
    self.state = .expired
    DispatchQueue.global(qos: .userInteractive).async {
        self.afterExpired?()          // ConnectingState가 바로 changeState
    }

// chat BaseMessageCollection, 응답 콜백
repository.messageChangeLogs(with: lastSyncedToken) { [weak self] _, token, _ in
    self?.lastSyncedToken = token
}
```

고친 예:

```swift
DispatchQueue.global(qos: .userInteractive).async {
    context.userConnectionQueue.async {
        guard context.state === expectedState else { return }
        self.afterExpired?()
    }
}

repository.messageChangeLogs(with: token) { [weak self] _, token, _ in
    self?.collectionQueue.async { self?.lastSyncedToken = token }
}
```

## SHARED-11 — description이나 로그가 다른 큐가 소유한 배열을 잠금 없이 읽음

객체의 description이 다른 큐에서 바뀌는 배열을 보간하면, 로그를 찍는 순간 worker의 removeFirst나 append와 겹칩니다. Equatable이나 Hashable이 같은 배열을 읽어도 같습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 description, debugDescription, ==, hash(into:) 구현을 찾습니다.
2. 읽는 저장값이 다른 메서드에서 큐나 잠금 안에서 바뀌면, description에서도 같은 보호를 거치는지 봅니다.
3. 그 description이 로그 보간에 쓰이는지(로그 레벨과 관계없이 실행되는지) 함께 적습니다.

나쁜 예:

```swift
var description: String {
    "MessageSync(channel: \(channel.channelURL), requestOrigins: \(requestOrigins))"
}
```

고친 예:

```swift
var description: String {
    let count = queue.sync { requestOrigins.count }
    return "MessageSync(channel: \(channel.channelURL), requests: \(count))"
}
```
