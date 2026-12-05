# 크래시 아님

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## HYG-01 — 배포 코드에 print가 남음

SDK 소스의 print는 고객이 정한 로그 수준과 상관없이 고객 앱 콘솔에 찍힙니다. 재연결마다 상태를 찍거나 메시지 본문을 찍는 print는 성능과 개인정보 문제로 이어집니다.

정적 규칙: HYG-01

확인 절차:

1. diff의 SDK 소스(테스트와 샘플 제외)에서 print( 추가를 찾습니다.
2. 로거 구현(ChatLoggerObserver, OSLogSink)이나 초기화 경고처럼 의도한 출력이면 지적하지 않습니다.
3. 그 밖에는 Log 함수로 바꾸거나 지우라고 지적하고, 메시지 본문이나 사용자 정보가 들어가면 우선순위를 올립니다.

나쁜 예:

```swift
return queue.sync {
    print("WebSocketManager.reconnect() > queue.sync { state.reconnect } / state=\(state) ⭐️")
    return state.reconnect(
        context: self,
        sessionKey: sessionKey,
```

고친 예:

```swift
return queue.sync {
    Log.debug(category: .connection, "reconnect state=\(state)")
    return state.reconnect(
        context: self,
        sessionKey: sessionKey,
```

## HYG-02 — 자격 증명이 든 객체를 통째로 로그에 넣음

설정 객체나 세션 키를 문자열 보간으로 로그에 넣으면 기본 description이 session_token 같은 값을 그대로 찍습니다. 고객 로그 수집기에 자격 증명이 남습니다.

정적 규칙: HYG-02

확인 절차:

1. diff에서 Log.*( 안에 settings, token, sessionKey, credential 객체를 통째로 보간한 곳을 찾습니다.
2. 그 타입이 CustomStringConvertible로 민감 값을 가리는지(reseat AutoCreatedUser처럼 <redacted>) 확인합니다.
3. 가리지 않으면 식별자만 찍거나 description을 정의하라고 지적합니다.

나쁜 예:

```swift
func syncMessengerInfoSetting() {
    guard let messengerSettings else { return }
    Log.info("Syncing messenger info setting - messengerSettings: \(messengerSettings)")
    self.messengerInfo.setting = messengerSettings
}
```

고친 예:

```swift
func syncMessengerInfoSetting() {
    guard let messengerSettings else { return }
    Log.info("Syncing messenger info setting - aiAgentId: \(messengerSettings.aiAgentId)")
    self.messengerInfo.setting = messengerSettings
}
```

## HYG-03 — 클로저를 만들고 let _로 버림

let _: (...) -> Void = { ... }는 클로저를 만들기만 하고 실행하지 않습니다. 공개 API 본문이 통째로 이렇게 되면 요청을 보내지 않고 completion도 부르지 않아 호출자가 영원히 기다립니다.

정적 규칙: HYG-03

확인 절차:

1. diff에서 let _: (...) -> ... = { 모양을 찾습니다.
2. 그 클로저가 함수 본문의 유일한 동작이면 공개 API가 아무 일도 하지 않는다고 지적합니다.
3. 의도가 다른 호출의 completion이었다면 그 호출에 넘기라고 적습니다.

나쁜 예:

```swift
public static func unregisterPushToken(completionHandler: @escaping (_ success: Bool) -> Void) {
    let _: ((User?, SBError?) -> Void) = { _, error in
        guard error == nil else {
            AIAgentMessenger.serviceQueue { completionHandler(false) }
            return
        }
        SendbirdChat.unregisterPushToken(pendingPushToken) { error in ... }
    }
}
```

고친 예:

```swift
public static func unregisterPushToken(completionHandler: @escaping (_ success: Bool) -> Void) {
    SendbirdChat.unregisterPushToken(pendingPushToken) { error in
        AIAgentMessenger.serviceQueue { completionHandler(error == nil) }
    }
}
```

## HYG-04 — 취소용 task 속성에 값을 넣지 않음

셀이 가진 imageDownloadTask를 prepareForReuse에서 cancel하지만 값을 넣는 곳이 없으면 취소가 동작하지 않습니다. 늦게 끝난 이미지가 재사용된 다른 메시지 셀에 그려집니다.

정적 규칙: HYG-04

확인 절차:

1. diff에서 URLSessionTask? 속성과 그 속성의 cancel() 호출을 찾습니다.
2. repo 전체에서 그 속성에 값을 넣는 곳(속성 = ...)을 grep합니다.
3. 없으면 이미지 요청 함수가 돌려주는 task를 저장하고, 도착 때 URL이 같은지 확인하라고 지적합니다.

나쁜 예:

```swift
var imageDownloadTask: URLSessionTask?   // 어디에서도 값을 넣지 않음
...
// SBABaseMessageCell.prepareForReuse
self.profileView?.imageDownloadTask?.cancel()
```

고친 예:

```swift
var imageDownloadTask: URLSessionTask?
...
func setImage(urlString: String) {
    imageDownloadTask?.cancel()
    imageDownloadTask = imageView.loadImage(urlString: urlString) { [weak self] image in
        guard self?.urlString == urlString else { return }
        self?.imageView.image = image
    }
}
```

## HYG-05 — 완료 표시 defer보다 앞에 return이 있음

operation.markReady()를 defer로 두었지만 그보다 앞에서 guard ... return으로 빠지면 완료 표시가 불리지 않습니다. 직렬 큐의 다음 작업이 영원히 기다려 첨부 전송이 멈춥니다.

정적 규칙: HYG-05

확인 절차:

1. diff에서 defer { ... markReady/leave/resume/signal ... }를 찾습니다.
2. 같은 클로저나 함수 안에서 그 defer보다 앞에 있는 return(guard else 포함)을 찾습니다.
3. 있으면 defer를 맨 앞으로 옮기라고 지적합니다.

나쁜 예:

```swift
itemProvider.loadFileRepresentation(forTypeIdentifier: UTType.movie.identifier) { url, error in
    guard let videoURL = url else { return }
    do {
        defer {
            operation.markReady()
        }
```

고친 예:

```swift
itemProvider.loadFileRepresentation(forTypeIdentifier: UTType.movie.identifier) { url, error in
    defer { operation.markReady() }
    guard let videoURL = url else { return }
    do {
```

## HYG-06 — C API가 돌려준 문자열 버퍼를 free하지 않아 누수

cmark_render_* 함수는 호출자가 해제해야 하는 버퍼를 돌려줍니다. String(cString:)으로 복사만 하고 free하지 않으면 부를 때마다 누수됩니다.

정적 규칙: HYG-06

확인 절차:

1. diff에서 C 함수 반환값을 String(cString:)이나 Data(bytes:)로 바로 감싸는 곳을 찾습니다.
2. 그 C 함수의 헤더 주석에 호출자가 해제한다고 적혀 있는데 free가 없으면 지적합니다.

나쁜 예:

```swift
String(cString: cmark_render_html(document, CMARK_OPT_DEFAULT, nil))
```

고친 예:

```swift
guard let buffer = cmark_render_html(document, CMARK_OPT_DEFAULT, nil) else { return "" }
defer { free(buffer) }
return String(cString: buffer)
```
