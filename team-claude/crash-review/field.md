# 여러 스레드가 모델 필드를 동시에 읽고 씀

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## AGENT-11 — main 전용 화면 값을 백그라운드 완료 블록이나 @MainActor 없는 async 메서드에서 읽음

v2 대화 화면의 사진 처리 완료 블록은 백그라운드에서 self.attachmentRules를 읽고, @MainActor가 없는 ViewModel async 메서드(closeConversation 등)는 Swift 5.10에서 전역 executor로 가 channelURL과 channelData를 읽습니다. main이 같은 순간 채널을 갱신하면 잠금 없는 참조를 반쯤 읽어 앱이 죽을 수 있습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 `loadFileRepresentation`, `loadObject`, `DispatchQueue.global`, `Task.detached`의 완료 블록과, `@MainActor`가 없는 class 안의 `func ... async` 선언을 찾습니다.
2. 그 안에서 읽는 `self.` 프로퍼티가 어디서 쓰이는지 검색해, 쓰는 곳이 main(ViewController, delegate 처리)에서만 도는지 확인합니다.
3. main에서만 쓰는 값을 다른 스레드에서 읽으면, 블록 밖에서 복사해 넘기거나 메서드에 @MainActor를 붙이라고 지적합니다.

나쁜 예:

```swift
provider.loadFileRepresentation(forTypeIdentifier: typeIdentifier) { url, error in
    // 백그라운드 스레드
    guard let originalData = try? Data(contentsOf: fileURL),
          let result = self.attachmentRules?.processImage(data: originalData, ...) else { return }
}

func closeConversation() async throws {   // @MainActor 없음
    guard let channelURL = self.channelURL else { return }
}
```

고친 예:

```swift
let rules = self.attachmentRules   // main에서 복사해 넘긴다
provider.loadFileRepresentation(forTypeIdentifier: typeIdentifier) { url, error in
    guard let result = rules?.processImage(data: originalData, ...) else { return }
}

@MainActor
func closeConversation() async throws {
    guard let channelURL = self.channelURL else { return }
}
```

## CORE-04 — 목록 쿼리가 isLoading을 먼저 풀고 같은 응답 처리에서 token을 나중에 씀

목록 쿼리 18곳이 응답 클로저 맨 앞에서 isLoading을 false로 바꾸고, 채널 upsert 뒤에 잠금 없는 token(String?)을 씁니다. 그 사이 앱이 isLoading만 보고 loadNextPage나 copy를 부르면 같은 페이지를 다시 받거나, 응답 스레드와 앱 스레드가 같은 문자열 참조를 동시에 건드려 앱이 끝날 수 있습니다.

정적 규칙: CORE-04

확인 절차:

1. diff에서 Query 파일의 loadNextPage 응답 클로저를 찾고, isLoading = false 줄과 token, hasNext 대입 줄의 순서를 적습니다.
2. isLoading을 푼 뒤 token을 쓰면 지적합니다. token 선언이 @Atomic이나 잠금 접근자가 아니면 문자열 경합도 함께 적습니다.
3. copy(with:), description처럼 token을 읽는 다른 진입점이 앱 스레드에서 불릴 수 있는지 확인합니다.

나쁜 예:

```swift
) { (res: Result<GroupChannelListQueryResponse, AuthError>) in
    let result = res.mapToSBError()
    self.isLoading = false   // 여기서 다음 호출이 들어올 수 있음
    guard result.failure == nil, let res = result.success else { ... }
    let channels = self.channelManager?.upsert(res.channels, isDirty: false, timestamp: res.timestamp)
    self.token = res.token   // 잠금 없는 String? 대입
    self.hasNext = res.hasNext
}
```

고친 예:

```swift
) { (res: Result<GroupChannelListQueryResponse, AuthError>) in
    let result = res.mapToSBError()
    guard result.failure == nil, let res = result.success else {
        self.isLoading = false
        return ...
    }
    let channels = self.channelManager?.upsert(res.channels, isDirty: false, timestamp: res.timestamp)
    self.$token.mutate { $0 = res.token }   // @Atomic, 또는 쿼리 직렬 큐
    self.hasNext = res.hasNext
    self.isLoading = false   // 상태를 다 바꾼 뒤에 해제
}
```

## CORE-08 — hash와 isEqual을 바뀌는 값(닉네임, 프로필)으로 계산함

User.hash가 AuthUser.hash를 그대로 쓰고, AuthUser.hash는 닉네임 같은 바뀌는 값까지 섞습니다. 앱이 User나 Member를 Set이나 사전 키로 쥐고 있는 동안 SDK가 같은 객체를 갱신하면 hash가 바뀌어, 다음 insert에서 Swift가 중복 원소를 발견하고 앱을 끝낼 수 있습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 override var hash, func hash(into:), isEqual, == 구현을 찾습니다.
2. 섞는 필드마다 update, apply, 이벤트 처리에서 바뀌는지 확인합니다. 바뀐다면 SDK가 캐시 객체를 제자리에서 갱신하는지도 봅니다.
3. 둘 다 맞으면 앱이 Set이나 사전 키로 쥔 상태에서 hash가 바뀐다고 지적하고, 식별자만 쓰라고 적습니다.

나쁜 예:

```swift
open override var hash: Int {
    authUser.hash   // 닉네임, 프로필 URL 같은 바뀌는 값을 섞음
}
```

고친 예:

```swift
open override var hash: Int {
    userId.hashValue   // 바뀌지 않는 식별자만
}
// isEqual은 필요한 비교를 하되, 같은 객체면 hash가 바뀌지 않게 둠
```

## FIELD-01 — 로그 보간에 chat 채널 객체를 통째로 넣어 레벨과 상관없이 채널 전체를 인코딩함

BaseChannel.description은 toDictionary()로 members, lastMessage까지 채널 전체를 JSON으로 인코딩합니다. chat과 UIKit의 Log 함수는 @autoclosure가 아니라서 로그 레벨이 꺼져 있어도 보간이 실행되고, 그 사이 다른 스레드가 같은 채널의 Member나 메시지 필드를 바꾸면 해제된 값을 읽어 EXC_BAD_ACCESS로 끝납니다.

정적 규칙: FIELD-01

확인 절차:

1. diff에서 Log.verbose/debug/info/warning/error 호출의 문자열 보간을 모두 찾고, 보간된 각 값의 타입을 선언까지 따라가 확인합니다.
2. 타입이 BaseChannel 계열(GroupChannel, OpenChannel, FeedChannel)이거나 그것을 담은 배열, Optional, Result, enum 연관 값, Any이면, 그 저장소의 Log 함수가 @autoclosure인지 봅니다(chat Extensions/Logger+Chat.swift, UIKit Util/Logger+UIKit.swift는 아님, v1 Util/Logger+AIAgent.swift는 맞음).
3. @autoclosure가 아니면 무조건 지적하고, @autoclosure여도 로그 레벨을 켠 고객에서 같은 문제가 생기므로 channelURL이나 Log.safeDescription(of:)로 바꾸라고 적습니다.
4. 잠금이나 큐 안의 컬렉션을 보간하면, 그 줄이 잠금 구간 안에 있는지 unlock() 위치와 비교해 밖이면 지적합니다.

나쁜 예:

```swift
// UIKit, 메인 스레드
Log.info("[Succeed] Load channel request: \(String(describing: self.channel))")

// chat, getChannel 경로
Log.debug(category: .main, "currentQueueResult: \(String(describing: currentQueueResult))")

// chat, 잠금을 푼 뒤
self.pendingsLock.unlock()
Log.debug(category: .localCache, "pendings: \(pendings), faileds: \(faileds)")
```

고친 예:

```swift
Log.info("[Succeed] Load channel request: \(self.channel?.channelURL ?? "")")

// v1처럼 이벤트 로그는 요약만 찍음
Log.debug("Delegate event: \(Log.safeDescription(of: event))")

// 잠금 안에서 개수만 읽음
let pendingCount = pendings.count
self.pendingsLock.unlock()
Log.debug(category: .localCache, "pendings: \(pendingCount)")
```

## FIELD-02 — update(with:) 같은 갱신 함수가 잠금 없는 참조형 저장 필드를 바꿔 끼움

캐시 모델이나 공유 상태의 String, 배열, 딕셔너리, class 참조 필드를 갱신 함수가 잠금 없이 새 값으로 바꾸면 옛 값이 해제됩니다. 같은 순간 다른 스레드가 그 필드를 읽거나 객체를 인코딩하면 해제된 버퍼를 쥐고 종료합니다. 값이 다를 때만 바꾸는 chat#1811 방식이나 fieldLock 안의 대입은 걸리지 않습니다.

정적 규칙: FIELD-02

확인 절차:

1. diff에서 update, merge, apply로 시작하는 함수가 self의 저장 프로퍼티에 대입하는 줄을 모두 찾습니다.
2. 대입되는 프로퍼티 선언을 열어 타입이 String, 배열, 딕셔너리, Set, class나 protocol 참조인지 봅니다. Int, Bool, 연관 값 없는 enum이면 넘어갑니다.
3. 그 함수를 부르는 곳을 찾아 실행 큐(이벤트 Task, 응답 콜백, actor executor)를 적고, 같은 프로퍼티를 읽는 곳(공개 getter, encode, description, UI)의 실행 큐와 비교합니다. 함수에만 붙은 @DeskActor나 @MainActor는 읽는 쪽을 지키지 못하므로 보호로 치지 않습니다.
4. 두 큐가 다르고 프로퍼티에 @Atomic, @InternalAtomic, fieldLock, NSLock이 없으면 지적합니다. 고칠 때는 값이 다를 때만 바꾸거나 새 객체를 통째로 바꿔 끼우고, 필드는 잠금 안에서 읽고 쓰라고 적습니다.

나쁜 예:

```swift
// v1 DeskTicket, DeskActor에서 실행
@DeskActor
func update(with other: DeskTicket) {
    self.title = other.title
    self.agent = other.agent
    self.customFields = other.customFields   // 고객은 메인에서 읽음
}

// auth
public func update(eKey: String?) { self.eKey = eKey }
```

고친 예:

```swift
// chat BaseChannel: 저장소는 fieldLock 안에서만 다룸
var inviter: User? {
    get { withFieldLock { _inviter } }
    set { withFieldLock { _inviter = newValue } }
}

// 값이 같으면 다시 넣지 않음 (chat#1811)
if channelURL != newValue.channelURL { channelURL = newValue.channelURL }

@InternalAtomic public private(set) var eKey: String?
```

## FIELD-03 — 컬렉션에서 꺼낸 캐시 객체의 참조형 필드를 그 자리에서 바꿈

SafeDictionary는 딕셔너리 접근만 지키고, 꺼낸 Member나 CachedData 객체 안의 필드는 지키지 않습니다. 이벤트 Task가 dict[key]?.restrictionInfo = 값 모양으로 참조를 바꾸는 사이 DB 큐의 GroupChannel.encode가 같은 필드를 읽으면 옛 객체가 해제된 뒤라 종료합니다.

정적 규칙: FIELD-03

확인 절차:

1. diff에서 이름[키]?.필드 = 값 모양의 대입을 찾고, Bool이나 숫자 대입은 넘어갑니다.
2. 컬렉션의 값 타입이 class인지 선언을 열어 확인합니다. struct면 넘어갑니다.
3. 같은 객체를 다른 스레드가 읽는 곳(encode, description, 공개 getter)을 찾아 실행 큐를 비교하고, 필드에 잠금이 없으면 새 인스턴스로 바꿔 넣으라고 지적합니다.

나쁜 예:

```swift
// chat GroupChannelManager+EventReceiver, 이벤트 Task
channel.memberMap[event.user.userId]?.isMuted = true
channel.memberMap[event.user.userId]?.restrictionInfo = event.user.restrictionInfo
channelSource?.upsert(channel: channel)

// chat CachedMetaData
cachedDatas[key]?.value = data.value
```

고친 예:

```swift
// 새 인스턴스를 만들어 통째로 바꿔 넣음
if let old = channel.memberMap[userId] {
    let updated = old.copy(isMuted: true, restrictionInfo: event.user.restrictionInfo)
    channel.memberMap[userId] = updated
}

// 값 객체를 바꾸지 않고 새 CachedData를 넣음
cachedDatas[key] = CachedData(value: data.value, updatedAt: data.updatedAt)
```

## FIELD-04 — 직렬 큐 블록 안에서 Task를 만들어 이벤트 처리가 직렬화되지 않음

queue.async { Task { /* 생략 */ } }에서 큐가 지키는 것은 Task를 만드는 순서뿐이고, Task 본문은 협력 스레드 풀에서 이벤트마다 따로 돕니다. 같은 채널 이벤트가 서로 다른 스레드에서 같은 GroupChannel 필드를 동시에 바꿔 EXC_BAD_ACCESS로 끝납니다.

정적 규칙: FIELD-04

확인 절차:

1. diff에서 .async { 바로 안에 Task { 나 Task.detached가 오는 곳을 찾습니다.
2. Task 본문이 공유 상태(채널, 컬렉션, delegate 목록)를 고치는지, 그리고 그 본문에 await이 있어 다음 이벤트의 Task와 겹칠 수 있는지 봅니다.
3. 주석이나 이름이 직렬화를 약속하는데 Task로 빠져나가면 지적하고, AsyncStream 소비자나 직렬 actor 루프로 바꾸라고 적습니다.

나쁜 예:

```swift
// NOTE: queue.async assures serialized dispatches of events.
queue.async {
    Task { [weak self] in
        for delegate in self.dispatchableDelegates {
            await delegate.didReceiveSBCommandEvent(command: sbCommand)
        }
    }
}
```

고친 예:

```swift
// 하나의 소비자가 앞 이벤트 처리가 끝난 뒤 다음 이벤트를 꺼냄
private let events = AsyncStream<Command>.makeStream()

func dispatch(command: Command) { events.continuation.yield(command) }

private func startConsumer() {
    Task {
        for await command in events.stream {
            for delegate in dispatchableDelegates { await delegate.didReceiveSBCommandEvent(command: command) }
        }
    }
}
```

## FIELD-05 — chat 캐시 채널의 channelURL을 다시 읽어 자기 프로퍼티나 딕셔너리 키로 씀

ai-agent가 self.channel?.channelURL을 메인에서 읽거나 복사하는 사이 chat이 콜백 스레드에서 같은 문자열을 바꿔 끼우면 해제된 문자열을 쥡니다. 화면을 닫을 때 그 문자열을 한 번 더 해제하며 종료합니다(AA-19443).

정적 규칙: FIELD-05

확인 절차:

1. diff에서 self.channel?.channelURL이나 xxxChannel.channelURL을 읽는 곳을 찾습니다.
2. 같은 타입에 이미 channelURL을 들고 있는 프로퍼티가 있는지 봅니다. 있으면 그것을 쓰라고 지적합니다.
3. chat 쪽에서 그 필드를 값이 다를 때만 바꾸는지(BaseChannel.update(with:)) 확인하고, 지원하는 최소 chat 버전이 그 수정을 포함하는지 Package 설정에서 확인해 심각도를 적습니다.

나쁜 예:

```swift
// v1 SBAConversationViewModel, 메인
self.channelURL = channel?.channelURL

self.pendingMessageManager.upsertPendingMessage(
    channelURL: self.channel?.channelURL,
    message: message,
    forMessageThread: self.isThreadMessageMode
)
```

고친 예:

```swift
// 요청에 쓴 값이나 뷰모델이 이미 가진 값을 씀 (ai#867, ai#868)
let channelURL = self.channelURL
self.pendingMessageManager.upsertPendingMessage(
    channelURL: channelURL,
    message: message,
    forMessageThread: self.isThreadMessageMode
)
```

## FIELD-06 — 캐시 인스턴스에 같은 인스턴스로 update(with:)를 불러 자기 필드를 다시 넣음

GroupChannelManager.upsert가 캐시에 있는 바로 그 인스턴스에 update(with:)를 한 번 더 부르면, 필드를 같은 값으로 다시 넣으며 옛 버퍼를 해제합니다. 그 순간 다른 스레드가 인코딩하거나 channelURL을 비교하면 해제된 값을 읽어 SIGSEGV로 끝납니다. 정적 검사는 캐시에서 꺼낸 cached나 existing 값에 update(with:)나 updatedChannel(with:)를 부르면서 앞 네 줄 안에 ===나 !== 확인이 없는 곳을 잡습니다. 2026-11에 FeedChannelManager.upsert가 걸렸습니다. BaseChannel+Features의 updateChannel(self)가 캐시 인스턴스 자신을 넘기므로 실제로 닿고, 4.39.12부터는 채널 필드가 잠금 안에 있어 위험이 줄었을 뿐입니다.

정적 규칙: FIELD-06

확인 절차:

1. diff에서 x.update(with: y) 호출을 찾고, x와 y가 같은 캐시에서 나올 수 있는지 호출 경로를 따라갑니다.
2. 앞에 x !== y 확인이 없고 update(with:)가 잠금 없는 참조형 필드를 다시 넣으면 지적합니다. AuthUser처럼 상대 값을 스냅숏으로 먼저 뜨는 구현이면 넘어갑니다.
3. 두 채널을 channelURL로 비교하는 코드에는 === 확인을 먼저 두라고 적습니다.

나쁜 예:

```swift
// chat GroupChannelManager.upsert
if let cached = cache[channel.channelURL] {
    cached.update(with: channel)   // channel === cached 일 수 있음
}

// EventBroadcaster
return lhs.channelURL == rhs.channelURL
```

고친 예:

```swift
// chat#1783, SimpleCacheStorage
if existingCache !== cache {
    existingCache.update(with: cache)
}

// chat#1784: 같은 인스턴스면 필드를 읽지 않고 바로 판정
if lhs === rhs { return true }
```

## FIELD-07 — 일부 필드를 이미 잠금으로 지키는 모델에 잠금 없는 컬렉션이나 참조형 필드가 남음

같은 모델의 다른 필드가 @Atomic이나 SafeDictionary인 것은 그 모델이 여러 스레드에서 쓰인다는 뜻입니다. 남은 [String] 같은 필드를 이벤트가 바꾸는 사이 화면이나 DB 인코딩이 읽으면 배열 버퍼가 해제돼 종료합니다.

정적 규칙: FIELD-07

확인 절차:

1. diff가 chat Message, User, Channel/Model, auth Common/Model, v1 Desk 모델 파일의 저장 var를 더하거나 바꾸면 같은 클래스에 @Atomic, SafeDictionary, fieldLock이 있는지 봅니다.
2. 있으면 새 필드의 타입이 값 타입인지 보고, 참조형이나 컬렉션이면 init과 디코딩 밖에서 바꾸는 곳을 저장소 전체에서 찾습니다(확장 파일 포함).
3. 바꾸는 곳의 실행 큐와 읽는 곳(encode, 공개 getter)의 실행 큐가 다르면 지적합니다.

나쁜 예:

```swift
// chat BaseMessage
@Atomic @objc open internal(set) var metaArrays: [MessageMetaArray]?
let reactionMap: SafeDictionary<String, Reaction>
var reactionKeys: [String]          // addReaction이 append, 메인과 DB 큐가 읽음
@objc public internal(set) var poll: Poll?
```

고친 예:

```swift
@Atomic var reactionKeys: [String]

func addReaction(_ reaction: Reaction) {
    reactionMap[reaction.key] = reaction
    $reactionKeys.atomicMutate { $0.append(reaction.key) }
}
```

## FIELD-08 — 오래 사는 매니저가 참조형 필드에 새 객체를 잠금 없이 바꿔 끼움

SessionManager.expirationHandler, 요청 헤더 객체, 통계 설정 객체처럼 요청마다 다른 큐가 읽는 참조를 connect나 LOGI 때 새 객체로 바꾸면, 읽던 쪽이 막 해제된 옛 객체를 부르게 되어 EXC_BAD_ACCESS로 끝납니다.

정적 규칙: FIELD-08

확인 절차:

1. diff에서 Manager, Main, Collector, Client, Configuration, Router 파일의 self.필드 = 새객체(/* 생략 */)나 create/* 생략 */() 대입을 찾습니다.
2. 필드를 읽는 곳을 모두 찾아 실행 큐를 적고, 대입하는 함수의 실행 큐와 비교합니다.
3. 다르면 InternalAtomic으로 감싸거나 교체를 한 직렬 큐로 모으라고 지적하고, 값이 같을 때 다시 만들지 않는지도 봅니다.

나쁜 예:

```swift
// auth SessionManager, userConnectionQueue
self.expirationHandler = UserSessionExpirationHandler(
    sessionToken: authToken, sessionHandler: sessionHandler, config: config)

// RequestQueue, service 큐
if expirationHandler.isRefreshingSession { /* 생략 */ }

// auth SendbirdAuthMain
requestHeaderContext = createRequestHeadersContext()
```

고친 예:

```swift
@InternalAtomic public var expirationHandler: SessionExpirable

// 읽는 쪽은 한 번 읽은 값을 지역 변수로 씀
let handler = expirationHandler
if handler.isRefreshingSession { /* 생략 */ }

// 값이 바뀔 때만 헤더를 다시 만듦 (chat#1410)
guard appVersion != version else { return }
```
