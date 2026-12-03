# 콜백이나 continuation이 두 번 불림

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## CORE-03 — 재연결마다 다시 시작하는 작업에 진행 중 표시가 없어 같은 작업이 둘로 갈라짐

MessageResendManager.resume()은 Connected마다 resendAll을 새로 시작하고, processNextMessage는 보낸 메시지를 결과가 올 때까지 대기열에 두면서 진행 중 표시를 두지 않습니다. 재전송 중 연결이 끊겼다 다시 붙으면 같은 메시지를 같은 requestId로 한 번 더 보내고 재전송 흐름이 둘로 갈라져, 서버에 간 메시지가 화면에 실패로 남거나 뒤 메시지가 두 번 나갑니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 Connected, 재연결, 포그라운드 진입 같은 반복 이벤트마다 불리는 resume, start, restart 함수를 찾습니다.
2. 그 함수가 시작하는 작업에 진행 중 표시(inFlight id, isRunning)가 있고 resume이 그것을 확인하는지 봅니다. pause가 진행 중 요청을 멈추지 않는데 resume이 새로 시작하면 지적합니다.
3. 같은 requestId로 두 번 보낼 수 있는지, 결과 handler가 두 흐름에서 각각 다음 메시지를 시작하는지 따라가 적습니다.

나쁜 예:

```swift
func resume() {
    shouldHalt = false
    queue.async { [weak self] in self?.resendAll() }   // 진행 중이어도 새로 시작
}
private func processNextMessage() {
    guard shouldHalt == false, let (_, message) = waitingQueue.first else { return }
    resend(channel: channel, message: message) { ... }
}
```

고친 예:

```swift
func resume() {
    shouldHalt = false
    queue.async { [weak self] in
        guard let self, self.inFlightRequestId == nil else { return }
        self.resendAll()
    }
}
// processNextMessage: inFlightRequestId = message.requestId, 결과 처리에서 nil로 되돌림
```

## TWICE-01 — callback API를 withCheckedContinuation으로 직접 감쌈

callback이 재시도, 타이머, 취소 경로에서 두 번 불리면 CheckedContinuation이 두 번 resume되어 앱이 종료됩니다. 고객 래퍼와 SDK 내부 래퍼에서 모두 같은 신호(SWIFT TASK CONTINUATION MISUSE)가 났습니다. 지금 코드에서 withChecked*Continuation 전체를 잡으면 19곳 중 18곳이 actor 대기자 보관소나 한 번만 불리는 callback이라 정적 규칙은 두지 않고 리뷰로 봅니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 withCheckedContinuation이나 withCheckedThrowingContinuation이 새로 생기거나 바뀐 곳을 모두 찾습니다.
2. closure 안에서 부르는 callback API의 구현을 열어, completion을 부르는 줄을 모두 적습니다. 타이머 만료, 취소, 재시도(같은 함수를 다시 부름), clear나 invalidate 경로를 따로 확인합니다.
3. completion을 부르는 길이 둘 이상이고 CompletionGuard, finishOnce, 한 번만 통과시키는 상태값 중 어느 것도 없으면 지적합니다. actor 안에서 removeValue 뒤에 resume하는 모양(ContinuationWaiters)은 통과로 봅니다.
4. 지적할 때는 auth의 withSafeThrowingContinuation이나 같은 역할의 래퍼로 바꾸라고 적고, 두 번째 호출이 생기는 줄 번호를 함께 적습니다.

나쁜 예:

```swift
let (messageList, hasNext) = await withCheckedContinuation { continuation in
    self.messageSyncManager?.startSync(with: request, backSyncTarget: .collection(self)) { messages in
        guard let messages else {
            continuation.resume(returning: (nil, nil))
            return
        }
        continuation.resume(returning: self.filterBackSyncMessages(messages: messages))
    }
}
```

고친 예:

```swift
let (messageList, hasNext) = await withSafeContinuation { continuation in
    // 두 번째 resume은 무시하고 로그만 남기는 래퍼
    self.messageSyncManager?.startSync(with: request, backSyncTarget: .collection(self)) { messages in
        continuation.resume(returning: messages.map { self.filterBackSyncMessages(messages: $0) } ?? (nil, nil))
    }
}
```

## TWICE-02 — DispatchGroup의 enter와 leave 짝이 맞지 않음

enter 없이 leave를 부르거나 한 작업에서 leave를 두 번 부르면 libdispatch가 Unbalanced call to dispatch_group_leave()로 앱을 종료합니다. 조기 종료 분기와 completion 중복 호출에서 생깁니다.

정적 규칙: TWICE-02

확인 절차:

1. diff에서 DispatchGroup, enter(), leave()가 있는 함수를 엽니다.
2. enter()와 leave()를 부르는 줄을 짝지어 표로 만듭니다. leave()가 enter()보다 위에 있거나, return과 continue로 enter를 건너뛰고 leave에 닿는 길이 있는지 봅니다.
3. leave()를 부르는 callback이 두 번 불릴 수 있는지 그 callback의 구현을 열어 확인합니다(재시도, 타이머, clear).
4. 짝이 맞지 않는 길을 찾으면 지적하고, enter 수를 세는 SafeDispatchGroup이나 group.notify 한 곳에서 판단하는 구조를 제안합니다.

나쁜 예:

```swift
let group = DispatchGroup()
for result in results {
    if !areAllFileSizesValid {
        group.leave()
        completion(false)
        return
    }
    group.enter()
    checkImageSize(result) { valid in
        if !valid { areAllFileSizesValid = false }
        group.leave()
    }
}
```

고친 예:

```swift
let group = DispatchGroup()
let results = SafeArray<Bool>()
for result in results {
    group.enter()
    checkImageSize(result) { valid in
        results.append(valid)
        group.leave()
    }
}
group.notify(queue: .main) { completion(results.allSatisfy { $0 }) }
```

## TWICE-03 — 목록에 넣은 handler를 바로 부르고 목록에서는 빼지 않음

handler를 대기 목록에 먼저 넣고, 조기 실패 분기에서 그 handler를 직접 부른 뒤 목록에 남겨 둡니다. 다음 응답이 목록 전체를 부를 때 같은 handler가 한 번 더 불려 continuation 이중 resume으로 종료됩니다.

정적 규칙: TWICE-03

확인 절차:

1. diff에서 Handlers, handlers, callbacks 같은 배열에 append하는 줄을 찾습니다.
2. 같은 함수에서 append 뒤에 같은 handler를 직접 부르는 분기를 찾고, 그 분기에 remove나 removeAll이 있는지 봅니다.
3. 목록을 비우는 쪽(응답 처리 함수)을 열어 목록 전체를 복사해 부르는지 확인합니다. 그렇다면 직접 부른 handler가 다시 불리므로 지적합니다.

나쁜 예:

```swift
self.authenticateHandlers.append(loginHandler)
...
guard case .active(_, let userId) = self.credential else {
    self.isAuthenticating = false
    loginHandler?(nil, AuthClientError.notResolved.asAuthError)
    return
}
```

고친 예:

```swift
guard case .active(_, let userId) = self.credential else {
    self.isAuthenticating = false
    let handlers = self.authenticateHandlers
    self.authenticateHandlers.removeAll()
    handlers.forEach { $0?(nil, AuthClientError.notResolved.asAuthError) }
    return
}
```

## TWICE-04 — catch에서 이미 부르거나 다른 객체에 넘긴 completion을 다시 부름

do 블록이나 그 앞에서 completion을 부르거나 다른 객체에 넘긴 뒤, 남은 try가 throw하면 catch가 같은 completion을 한 번 더 부릅니다. completion이 continuation을 resume하면 두 번째에서 종료됩니다.

정적 규칙: TWICE-04

확인 절차:

1. diff의 do-catch 블록에서 catch가 부르는 completion 이름을 적습니다.
2. 같은 함수에서 그 completion을 다른 객체 생성자나 함수 인자로 넘긴 줄, do 안에서 직접 부른 줄을 찾습니다.
3. 그 줄이 do 안 마지막 try보다 앞에 있고 once 가드가 없으면 지적합니다. 받은 쪽 객체가 completion을 언제 부르는지(MessageSync.run 같은 곳)를 열어 근거로 적습니다.

나쁜 예:

```swift
let sync = MessageSync(..., apiCompletionHandler: completionHandler)
...
do {
    try sync.run { origin, result in ... }   // 첫 origin에서 completionHandler 호출
} catch {
    Log.debug(category: .localCache, "failed while running sync \(sync): \(error)")
    completionHandler?(nil)                  // 남은 origin이 실패하면 한 번 더
}
```

고친 예:

```swift
let once = CompletionGuard()
let sync = MessageSync(..., apiCompletionHandler: { messages in
    once.finishOnce { completionHandler?(messages) }
})
do {
    try sync.run { origin, result in ... }
} catch {
    once.finishOnce { completionHandler?(nil) }
}
```

## TWICE-05 — 재시도가 받은 completion을 자기 자신에게 그대로 넘김

send가 재인증이나 재시도 때 같은 completion으로 자신을 다시 부르면, 호출마다 새 guard와 타이머가 생겨 앞 호출의 타이머와 뒤 호출의 응답이 모두 completion을 부릅니다.

정적 규칙: TWICE-05

확인 절차:

1. diff에서 함수가 분기나 callback 안에서 자기 자신을 다시 부르는 줄을 찾습니다.
2. 다시 부를 때 completion을 그대로 넘기는지, 그 함수 첫머리에서 CompletionGuard나 타이머를 새로 만드는지 봅니다.
3. 둘 다 해당하면 앞 호출의 타이머나 늦게 온 응답이 같은 completion을 부를 수 있으므로 지적하고, guard를 인자로 넘기는 구조를 제안합니다.

나쁜 예:

```swift
func send(request: Request, completion: Handler?) {
    let completionGuard = CompletionGuard()
    timer.onTimeout { completionGuard.finishOnce { completion?(nil, .timeout) } }
    router.send(request) { response, error in
        if needsReauth {
            self.send(request: request, completion: completion)  // guard가 새로 생김
            return
        }
        completionGuard.finishOnce { completion?(response, error) }
    }
}
```

고친 예:

```swift
func send(request: Request, completion: Handler?) {
    send(request: request, guard: CompletionGuard(), completion: completion)
}
private func send(request: Request, guard completionGuard: CompletionGuard, completion: Handler?) {
    router.send(request) { response, error in
        if needsReauth {
            self.send(request: request, guard: completionGuard, completion: completion)
            return
        }
        completionGuard.finishOnce { completion?(response, error) }
    }
}
```

## TWICE-06 — 한 요청에 끝나는 길이 둘 이상 (타이머와 응답, 취소와 응답, clear와 invalidate)

타이머 만료와 응답, dataTask 취소와 완료, 목록 clear와 세션 invalidate처럼 끝나는 길이 둘인 곳에서 둘 다 completion을 부르면 continuation 이중 resume이나 group.leave 초과로 종료됩니다. 정적 검사로 경로 수를 셀 수 없어 리뷰로 봅니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff가 타이머, cancel(), invalidateAndCancel(), clear(), 재시도 중 하나를 바꾸면 해당 요청의 completion을 부르는 줄을 모두 찾습니다.
2. 각 줄이 어떤 사건(응답 도착, 타이머 만료, 취소, clear)에서 실행되는지 표로 적습니다.
3. 두 사건이 같은 요청에서 함께 일어날 수 있고 CompletionGuard나 상태값으로 막지 않으면 지적합니다. 취소한 dataTask의 completion handler도 한 번 불린다는 점을 근거로 씁니다.

나쁜 예:

```swift
func clear() {
    tasks.values.forEach { $0.completion(nil, .cancelled) }  // 먼저 completion
    tasks.removeAll()
    session.invalidateAndCancel()   // 취소된 dataTask의 completion handler가 한 번 더 돎
}
```

고친 예:

```swift
func clear() {
    let pending = tasks.values
    tasks.removeAll()
    pending.forEach { $0.guard.finishOnce { $0.completion(nil, .cancelled) } }
    session.invalidateAndCancel()   // 늦게 온 completion은 guard에서 버림
}
```
