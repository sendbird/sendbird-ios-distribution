# 메모리를 너무 많이 쓰거나 객체가 해제되지 않음

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## AGENT-05 — 서버나 기기 데이터를 받는 버퍼, DB 조회, 압축 해제에 크기 상한이 없음

이벤트 스트림 parser의 buffer는 줄바꿈이 올 때까지 끝없이 커지고, gzip 해제는 결과 크기 상한 없이 출력 버퍼를 늘리며, 로그인 직후 pending과 failed 행을 limit: Int.max로 한 번에 디코드합니다. 서버나 중간 장비가 이상한 데이터를 보내거나 기기에 행이 많이 쌓이면 메모리가 계속 늘어 iOS가 앱을 종료합니다.

정적 규칙: AGENT-05

확인 절차:

1. diff에서 `limit: Int.max`, 상한 없는 `append`를 반복하는 parser buffer, `inflate`나 `decompress` 출력 버퍼 증가를 찾습니다.
2. 그 크기를 정하는 값이 서버 응답, 스트림, 기기 DB 행 수처럼 SDK가 정하지 못하는 값인지 확인합니다.
3. 상한 상수와 넘었을 때의 오류 경로가 없으면 지적합니다.

나쁜 예:

```swift
let unsent = try await self.messageDAO.messages(withSendingStatus: status, limit: Int.max)

package mutating func consume(_ chunk: Data) -> [SSEEvent] {
    buffer.append(chunk)   // 줄바꿈이 없으면 상한 없이 커짐
    ...
}

if Int(totalOut + stream.total_out) >= data.count {
    data.count += Swift.max(1, count / 2)   // 해제 결과 상한 없음
}
```

고친 예:

```swift
var offset = 0
while true {
    let page = try await self.messageDAO.messages(withSendingStatus: status, limit: 100, offset: offset)
    if page.isEmpty { break }
    offset += page.count
}

buffer.append(chunk)
guard buffer.count <= Self.maxPendingBytes else { throw SSEError.lineTooLong }

guard data.count <= GzipCodec.maxInflatedBytes else { throw GzipError.tooLarge }
```

## LAYOUT-01 — layoutSubviews 안에서 constraint를 새로 활성화해 부를 때마다 쌓임

layoutSubviews는 화면이 그려질 때마다 여러 번 불립니다. 그 안에서 constraint를 새로 만들어 활성화하면 같은 제약이 계속 쌓여 layout이 느려지고 메모리가 늘어납니다. 같은 제약끼리는 충돌하지 않아 바로 종료되지는 않습니다.

정적 규칙: LAYOUT-01

확인 절차:

1. diff에서 layoutSubviews, viewDidLayoutSubviews 본문의 `.constraint(...).isActive = true`와 `NSLayoutConstraint.activate`를 찾습니다.
2. 저장해 둔 constraint를 재사용하지 않으면 지적합니다.

나쁜 예:

```swift
public override func layoutSubviews() {
    super.layoutSubviews()
    body.centerXAnchor.constraint(equalTo: parentXAnchor).isActive = true
}
```

고친 예:

```swift
private var centerXConstraint: NSLayoutConstraint?
public override func layoutSubviews() {
    super.layoutSubviews()
    if centerXConstraint == nil, let parentXAnchor = parentView?.centerXAnchor {
        centerXConstraint = body.centerXAnchor.constraint(equalTo: parentXAnchor)
        centerXConstraint?.isActive = true
    }
}
```

## LIFE-02 — 공유 관리자나 배열에 화면이나 요청마다 더하기만 하고 빼는 곳이 없음

handler 목록, EventBindings, 대기 메시지 관리자, 디버그 기록 배열처럼 오래 사는 객체에 화면이나 요청마다 항목을 더하고, 화면을 닫거나 요청이 끝나도 빼지 않으면 앱을 다시 켤 때까지 계속 쌓입니다. 정리 함수가 있어도 weak 참조가 nil이 된 항목 일부만 지우면 같은 결과입니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 static, shared, 사용자 그래프, 매니저에 있는 배열이나 사전에 append, insert, add, register를 하는 줄을 찾습니다.
2. 같은 저장소에서 항목을 빼는 함수(remove, removeAll, cancel, clear)를 찾고, 그 함수를 부르는 곳이 화면 해제, 요청 완료, 로그아웃 경로에 있는지 확인합니다.
3. 빼는 조건이 weak 참조 하나만 보거나 cancelAll처럼 마지막에 한 번만 불리면, 화면을 1,000번 열고 닫았을 때 개수가 늘어나는지 따져 지적합니다.
4. #if !RELEASE 같은 디버그 조건 안의 배열이면 배포 빌드 설정(project.yml의 SWIFT_ACTIVE_COMPILATION_CONDITIONS)에 그 조건이 실제로 정의돼 있는지도 확인합니다.

나쁜 예:

```swift
private func removeInvalidHandlers() {
    // source가 해제된 항목은 남음
    self.handlers.removeAll { $0.owner == nil }
}

func add(_ task: Task<Void, Never>) {
    tasks.append(task)   // 끝난 Task도 cancelAll 전까지 남음
}
```

고친 예:

```swift
private func removeInvalidHandlers() {
    self.handlers.removeAll { $0.owner == nil || $0.source == nil }
}

func add(id: UUID, _ task: Task<Void, Never>) {
    tasks[id] = task
}
func finish(id: UUID) { tasks[id] = nil }   // Task 끝에서 부름
```

## MEM-01 — 화면이나 상위 객체를 weak 없이 저장해 화면을 닫아도 해제되지 않음

parent, delegate, Main 객체처럼 자신을 들고 있는 쪽을 strong으로 저장하면 순환 참조가 생깁니다. 쿠팡이츠에서는 SBAImagePicker.parent가 대화 화면 전체(약 523MB)를 잡아 두었고, 남은 화면이 메인에서 스트리밍과 레이아웃을 계속 돌려 watchdog 종료로 이어졌습니다.

정적 규칙: MEM-01, MEM-16

확인 절차:

1. diff에서 class나 actor에 추가된 저장 프로퍼티 중 타입이 UIViewController, *Delegate, *DataSource, *Main인 것을 모두 찾습니다.
2. 그 프로퍼티에 값을 넣는 곳을 찾아, 넣는 객체가 이 객체를 저장하고 있는지(present한 화면, 자기를 만든 Main, 자기를 subview로 둔 뷰) 확인합니다. 서로 저장하는데 한쪽도 weak나 unowned가 아니면 지적합니다.
3. CADisplayLink(target: self)나 Timer(target: self)를 만든 경우 invalidate가 deinit에만 있는지 봅니다. deinit에만 있으면 deinit이 불리지 않으므로 화면이 사라질 때(viewDidDisappear, removeFromSuperview, stop 함수)에서 invalidate하도록 지적합니다.
4. 고친 diff라면 화면을 닫은 뒤 weak 참조가 nil이 되는지 확인하는 테스트가 함께 있는지 봅니다. 없으면 ConversationImagePickerLeakTests처럼 만들라고 요청합니다.

나쁜 예:

```swift
final class SBAImagePicker {
    var parent: UIViewController?
}

final class DependencyWrapper {
    var main: SendbirdChatMain?   // SendbirdChatMain도 이 wrapper를 잡음
}
```

고친 예:

```swift
final class SBAImagePicker {
    private weak var parent: UIViewController?
}

final class DependencyWrapper {
    weak var main: SendbirdChatMain?
}
```

## MEM-02 — 객체에 저장하는 클로저가 그 객체나 self를 strong으로 캡처해 순환 참조가 생김

셀이나 뷰의 handler 프로퍼티에 넣은 클로저가 그 셀(뷰) 자신이나 그 뷰를 하위 뷰로 둔 self를 strong으로 잡으면 셀과 템플릿 뷰가 해제되지 않습니다. 메시지 셀에서는 템플릿이 아닌 셀까지 모두 남았고, 템플릿 Renderer에서는 layout마다 constraint가 쌓여 메모리와 CPU가 함께 늘어납니다.

정적 규칙: MEM-02, MEM-03

확인 절차:

1. diff에서 `x.someHandler = {`, `x.onTap = {`처럼 객체 프로퍼티에 클로저를 넣는 줄을 모두 찾습니다.
2. 클로저 본문에 `x`가 나오는데 캡처 목록에 `weak x`나 `unowned x`가 없으면 지적합니다. 같은 모듈의 다른 화면(예: SBUGroupChannelModule.List의 `[weak self, weak cell]`)과 캡처 목록이 다르면 그 차이를 함께 적습니다.
3. 클로저 본문에 `self`가 나오고 캡처 목록에 `weak self`가 없으면, `x`가 self의 하위 뷰이거나 self가 저장하는 객체인지 확인합니다(addSubview, 저장 프로퍼티). 그렇다면 순환 참조로 지적합니다.
4. layout 콜백(layoutSubviews, updateLayoutHandler) 안에서 constraint 배열에 `+=`로 더하기만 하고 이전 것을 빼지 않으면 layout마다 배열이 커지는지 함께 지적합니다.

나쁜 예:

```swift
messageCell.messageTemplateActionHandler = { [weak self] action in
    messageCell.handle(action)          // 셀이 자기 자신을 캡처
}

label.updateLayoutHandler = { constraints, deactivatedConstraints in
    NSLayoutConstraint.deactivate(self.rendererConstraints)
    self.rendererConstraints += constraints   // Renderer -> label -> 클로저 -> Renderer
    NSLayoutConstraint.activate(self.rendererConstraints)
}
```

고친 예:

```swift
messageCell.messageTemplateActionHandler = { [weak self, weak messageCell] action in
    messageCell?.handle(action)
}

label.updateLayoutHandler = { [weak self] constraints, deactivatedConstraints in
    guard let self else { return }
    self.replaceConstraints(of: label, with: constraints)
}
```

## MEM-04 — 요청마다 URLSession을 새로 만들고 invalidate하지 않음

URLSession은 invalidate하기 전까지 연결 풀, 큐, 저장소를 들고 남습니다. 웹소켓 엔진은 세션을 정리하지 않아 메모리가 샜고, 지금 UIKit과 AI Agent의 이미지와 파일 다운로드도 요청마다 세션을 만듭니다. 이미지가 많은 대화를 오래 스크롤하면 세션 수만큼 메모리가 늘어납니다.

정적 규칙: MEM-04

확인 절차:

1. diff에서 `URLSession(configuration:`를 모두 찾고, 그 줄이 static let이나 한 번만 만드는 저장 프로퍼티인지 확인합니다.
2. 함수 본문, 클로저, 기본 인자(`session: URLSession = URLSession(configuration:`)에서 만들면, 같은 파일에 finishTasksAndInvalidate나 invalidateAndCancel 호출이 있는지 봅니다. 없으면 지적합니다.
3. delegate를 넘기는 세션이면 delegate가 세션에 strong으로 잡히므로, 소유 객체가 사라질 때 invalidate하는 곳이 있는지도 확인합니다.

나쁜 예:

```swift
func downloadImage(from url: URL, completion: @escaping (Data?, Error?) -> Void) -> URLSessionDataTask? {
    URLSession(configuration: .ephemeral).dataTask(with: url) { data, _, error in
        completion(data, error)
    }
}
```

고친 예:

```swift
private static let session = URLSession(configuration: .ephemeral)

func downloadImage(from url: URL, completion: @escaping (Data?, Error?) -> Void) -> URLSessionDataTask? {
    Self.session.dataTask(with: url) { data, _, error in
        completion(data, error)
    }
}
```

## MEM-05 — 이미지와 GIF 프레임을 원본 해상도로 디코드하고 캐시 비용을 주지 않음

UIImage(data:)와 CGImageSourceCreateImageAtIndex는 원본 픽셀 수만큼 메모리를 씁니다. 4000x3000 사진 한 장이 약 48MB이고, 큰 GIF는 프레임 수만큼 곱해집니다. NSCache에 cost를 넘기지 않으면 totalCostLimit이 동작하지 않아 countLimit 개수만큼 큰 이미지를 함께 들고 있게 됩니다.

정적 규칙: MEM-05, MEM-06

확인 절차:

1. diff에서 UIImage(data:), CGImageSourceCreateImageAtIndex, preparingForDisplay를 찾고, 입력이 네트워크나 사용자 첨부에서 온 Data인지 확인합니다.
2. 그렇다면 같은 경로에 CGImageSourceCreateThumbnailAtIndex와 kCGImageSourceThumbnailMaxPixelSize(표시 폭 x 화면 배율)가 있는지 봅니다. 없으면 지적합니다. GIF는 프레임 수 상한이 있는지도 봅니다.
3. 보낼 이미지를 메인 스레드에서 UIImage(data:)로 디코드하면 백그라운드 다운샘플로 옮기라고 지적합니다(ai#592).
4. totalCostLimit을 둔 NSCache의 setObject 호출에 cost:가 있는지 봅니다. 없으면 지적합니다.

나쁜 예:

```swift
(0..<count).forEach {
    if let image = CGImageSourceCreateImageAtIndex(source, $0, nil) {
        images.append(image)
    }
}
self.memoryCache.setObject(image, forKey: key as NSString)   // totalCostLimit 10MB가 의미 없음
```

고친 예:

```swift
let options = [kCGImageSourceCreateThumbnailFromImageAlways: true,
               kCGImageSourceThumbnailMaxPixelSize: maxPixel] as CFDictionary
if let frame = CGImageSourceCreateThumbnailAtIndex(source, index, options) {
    images.append(frame)
}
let cost = frame.bytesPerRow * frame.height
self.memoryCache.setObject(image, forKey: key as NSString, cost: cost)
```

## MEM-08 — 첨부 파일 전체를 메모리로 읽거나 한 번 더 만들어 큰 파일에서 메모리가 넘침

100MB 동영상을 연달아 보낼 때 큰 파일을 메모리에 올려 크래시가 났습니다. 지금도 업로드 body를 requestId 하나를 얻으려고 한 번 더 만들고, 파일 메시지 파라미터를 decode할 때마다 첨부 파일 전체를 읽고, 썸네일이 없는 영상은 썸네일 한 장을 위해 영상 전체를 받습니다.

정적 규칙: MEM-08, MEM-09, MEM-10

확인 절차:

1. diff에서 Data(contentsOf:), FileCacheManager.read, FileManager.default.contents, multipartBody(), getAVAsset()을 찾습니다.
2. 각 호출이 어떤 함수 안에 있는지 확인합니다. init(from:), copy(), makeCodableCopy, copyWithFailedState처럼 사본마다 지나는 경로면 지적합니다.
3. 결과 튜플의 일부만 쓰려고 body를 만드는 경우(`let (_, requestId) =`)는 필요한 값을 request에서 직접 꺼내라고 지적합니다.
4. 다운로드 completion에서 받은 Data로 AVAsset을 만들면 AVURLAsset(url:)로 원격 URL을 직접 열라고 지적합니다. 임시 파일을 쓰면 사용 뒤 removeItem이 있는지도 봅니다.

나쁜 예:

```swift
let (_, requestId) = request.multipartBody()     // 파일 전체로 body를 만들고 버림

required init(from decoder: Decoder) throws {
    try super.init(from: decoder)
    if self.file == nil {
        self.file = FileCacheManager.read(name: self.requestId)   // decode마다 파일 전체
    }
}

downloadImage(from: url) { data, _ in let asset = data?.getAVAsset() }
```

고친 예:

```swift
let requestId = request.requestId

required init(from decoder: Decoder) throws {
    try super.init(from: decoder)
    self.fileURL = FileCacheManager.url(name: self.requestId)   // 경로만 들고 업로드 직전에 읽음
}

let asset = AVURLAsset(url: remoteURL)   // 필요한 구간만 읽음
```

## MEM-11 — 로그 메시지를 레벨과 무관하게 먼저 만들어 큰 응답마다 다시 직렬화함

Log 함수가 메시지를 `Any?`로 받으면 로그 레벨이 꺼져 있어도 호출하는 순간 문자열 보간이 실행됩니다. 응답 전체를 prettyPrinted JSON으로 다시 만드는 로그가 수 MB 응답마다 돌면, 원본과 파싱 객체와 다시 만든 문자열이 동시에 메모리에 올라 jetsam 종료로 이어질 수 있습니다.

정적 규칙: MEM-11, MEM-19

확인 절차:

1. diff에 Log 래퍼 정의가 있으면 메시지 인자가 `@autoclosure () -> Any?`인지 확인합니다. v1과 v2 AIAgent의 Logger+AIAgent.swift가 이미 그렇게 되어 있으니 비교합니다.
2. diff의 Log.debug, Log.verbose 호출 문자열 안에 prettyPrintedJSONString, String(data:), 응답이나 명령 객체 전체의 보간이 있는지 봅니다. 있으면 길이 상한을 두거나 debug 레벨일 때만 만들라고 지적합니다.
3. HTTP 응답과 WS 원문처럼 크기 상한이 없는 값이면 위험도를 높여 적습니다.

나쁜 예:

```swift
static func debug(category: Logger.Categories? = nil, _ object: Any? = nil, filepath: String = #file, line: Int = #line, funcName: String = #function) {
    Logger.auth.debug(category: category, filepath: filepath, line: line, funcName: funcName, "\(object ?? "")")
}

Log.debug(category: .http, "[Response] \(data.prettyPrintedJSONString)")
```

고친 예:

```swift
static func debug(category: Logger.Categories? = nil, _ object: @autoclosure () -> Any?, filepath: String = #file, line: Int = #line, funcName: String = #function) {
    guard Logger.auth.isEnabled(.debug) else { return }
    Logger.auth.debug(category: category, filepath: filepath, line: line, funcName: funcName, "\(object() ?? "")")
}
```

## MEM-12 — actor의 타이머와 Task를 바꾸는 사이에 재진입이나 빠른 stop이 끼어 옛 것이 남음

actor는 await에서 다른 호출을 받습니다. 옛 타이머를 await로 멈추고 새 타이머를 넣는 사이에 같은 함수가 다시 들어오면 한 타이머가 덮어써져 계속 돕니다. nonisolated run이 띄운 Task보다 stop이 먼저 들어오면 스트림이 끝나지 않아 Task가 영원히 남고, 반복문 안의 return이 정리 호출을 건너뛰면 쌓인 요청이 줄지 않습니다.

정적 규칙: MEM-12, MEM-13, MEM-15

확인 절차:

1. diff의 actor 함수에서 `await x?.abort()`, `await x?.cancel()` 뒤에 `x = 새 값`이 오는 순서를 찾습니다. 있으면 새 값을 먼저 넣고 옛 것을 멈추는 순서로 바꾸라고 지적합니다.
2. nonisolated 함수가 `Task { await self.start() }`처럼 시작을 Task로 미루면, stop이나 abort가 그 Task보다 먼저 실행될 때 start가 무엇을 하는지 읽습니다. 끝나지 않는 AsyncStream을 돌려주면 지적합니다.
3. `xTask = Task {` 대입 앞에서 옛 Task를 cancel하거나 끝나기를 기다리는지 봅니다. 옛 Task가 같은 상태를 처리할 수 있으면 지적합니다.
4. 반복문 안의 guard-return 뒤에 반복문 밖의 clear, reset, remove 호출이 있으면 return이 그 정리를 건너뛰는지 확인하고 continue나 defer로 바꾸라고 지적합니다.

나쁜 예:

```swift
func startPingTimer() async {
    await pingTimer?.abort()          // 여기서 다른 startPingTimer가 들어옴
    let timer = AsyncTimer(timeInterval: Constant.pingCheckInterval, identifier: "ping")
    timer.run(repeats: true) { [weak self] in await self?.triggerPingIfDue() }
    pingTimer = timer
}

for requestId in await self.requestIdStack {
    guard let command = command.copy(newId: requestId) else { return }   // clearStack을 건너뜀
    await flushHandler(command)
}
await self.clearStack()
```

고친 예:

```swift
func startPingTimer() async {
    let old = pingTimer
    let timer = AsyncTimer(timeInterval: Constant.pingCheckInterval, identifier: "ping")
    pingTimer = timer                 // await 전에 바꿔 끼움
    await old?.abort()
    timer.run(repeats: true) { [weak self] in await self?.triggerPingIfDue() }
}

defer { Task { await self.clearStack() } }
for requestId in await self.requestIdStack {
    guard let command = command.copy(newId: requestId) else { continue }
    await flushHandler(command)
}
```

## MEM-14 — 모델 객체에 UIView를 붙여 화면 밖 메시지의 뷰와 이미지가 남음

메시지 객체는 뷰모델의 목록과 Chat collection이 대화 내내 들고 있습니다. 여기에 캐러셀 UIView를 저장하면 셀이 재사용되거나 화면 밖으로 나가도 뷰 계층과 디코드된 이미지가 메시지 수만큼 쌓입니다.

정적 규칙: MEM-14

확인 절차:

1. diff에서 setInMemoryUserInfo, objc_setAssociatedObject, 메시지 키로 된 사전에 값을 넣는 곳을 찾고 값의 타입이 UIView나 UIImage인지 확인합니다.
2. 그렇다면 그 저장소가 언제 비워지는지 찾습니다. v2 MessageViewStateStore.remove(keys:)처럼 메시지가 사라질 때 지우는 경로가 없으면 지적합니다.
3. 뷰를 저장하는 목적이 스크롤 위치 같은 값 복원이면 값만 저장하라고 제안합니다.

나쁜 예:

```swift
var messageTemplateCarouselView: UIView? {
    get { self.getInMemoryUserInfo(key: Self.messageTemplateCarouselView, defaultValue: nil) }
    set { self.setInMemoryUserInfo(key: Self.messageTemplateCarouselView, data: newValue) }
}
```

고친 예:

```swift
var messageTemplateCarouselOffset: CGFloat? {
    get { self.getInMemoryUserInfo(key: Self.carouselOffsetKey, defaultValue: nil) }
    set { self.setInMemoryUserInfo(key: Self.carouselOffsetKey, data: newValue) }
}
// 뷰는 셀이 들고, 스크롤 위치 같은 값만 메시지에 둠
```

## MEM-17 — 통계, 중복 방지 키, 저장 사전이 상한 없이 쌓이고 저장할 때마다 전체를 다시 encode함

프로세스 단위로 들고 있는 dedup 키가 오래 켜 두면 끝없이 쌓였습니다. SDK 로그 수집도 통계 저장 중 JSON 인코딩으로 힙을 많이 써 메모리 초과가 났습니다. 지금 StatStorageHelper는 통계 하나마다 UserDefaults 전체를 decode하고 encode하며, get과 set을 따로 잠가 그 사이에 낀 저장이 사라집니다.

정적 규칙: MEM-17, MEM-18

확인 절차:

1. diff에서 static이나 shared 객체에 있는 Set, 배열, 사전에 insert, append, 키 대입을 하는 곳을 찾습니다.
2. 같은 저장소에 remove, removeFirst, prefix, count 비교 같은 상한 처리가 있는지 파일 전체에서 확인합니다. 없으면 지적합니다.
3. get과 set이 각자 queue.sync를 쓰는 computed property에 `x = x?.merging(`, `x = x?.filter(` 같은 읽고 합쳐 쓰기가 있으면 한 sync 안으로 옮기라고 지적합니다.
4. UserDefaults나 파일에 JSON으로 저장하는 경우 항목 하나마다 전체를 다시 encode하는지 보고, 그렇다면 모아서 저장하도록 요청합니다. collectOnly처럼 업로드가 막힌 상태에서 계속 쌓이는지도 확인합니다.

나쁜 예:

```swift
statWrappers = statWrappers?.merging(dict) { _, new in new }

private var statWrappers: [Key: StatCodableWrapper<RecordStatType>]? {
    get { queue.sync { internalStatWrappers } }
    set { queue.sync { self.internalStatWrappers = newValue } }
}

static var reportedKeys: Set<String> = []   // insert만 있음
```

고친 예:

```swift
func saveStats(_ stats: [RecordStatType]) {
    queue.sync {
        var merged = internalStatWrappers.merging(dict) { _, new in new }
        if merged.count > Self.maxCount { merged = Self.dropOldest(merged, keep: Self.maxCount) }
        internalStatWrappers = merged
    }
}

if reportedKeys.count > 500 { reportedKeys.removeFirst() }
```

## MEM-20 — layout 콜백이 다시 layout을 일으켜 렌더링이 끝나지 않음

layout 중에 크기를 다시 계산해 constraint를 바꾸면 다시 layout이 일어납니다. 고정 크기 이미지 템플릿이 끝없이 다시 렌더링됐고, 그 상태에서 refreshNotificationCollections()를 부르면 크래시가 났습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 layoutSubviews, viewDidLayoutSubviews, updateLayoutHandler 같은 layout 경로 안의 NSLayoutConstraint.activate, sbu_constraint, invalidateIntrinsicContentSize, setNeedsLayout 호출을 찾습니다.
2. 그 호출 앞에 이전 값과 비교해 같으면 돌아가는 조건이 있는지 봅니다. 없으면 layout 반복으로 지적합니다.
3. 이미지 크기처럼 한 번 정해지면 바뀌지 않는 값을 layout마다 다시 계산하면, 캐시(TemplateCache.ImageSize)를 쓰도록 요청합니다.

나쁜 예:

```swift
override func layoutSubviews() {
    super.layoutSubviews()
    let constraints = makeSizeConstraints(for: image)   // 매번 새로 만듦
    updateLayoutHandler?(constraints, self.constraints)  // 받은 쪽이 activate -> 다시 layout
}
```

고친 예:

```swift
override func layoutSubviews() {
    super.layoutSubviews()
    let size = TemplateCache.ImageSize.size(for: key) ?? measure()
    guard size != lastAppliedSize else { return }        // 같으면 constraint를 다시 만들지 않음
    lastAppliedSize = size
    updateLayoutHandler?(makeSizeConstraints(size), previousConstraints)
}
```

## VIEW-03 — 메시지 하나가 정하는 개수만큼 뷰나 사본을 한꺼번에 만들고 상한이 없음

MarkdownUI 표는 칸 수만큼 셀 뷰를 만들고(cmark 상한은 0x80000칸), 템플릿 캐러셀은 항목마다 renderer와 뷰를 한 번에 만들며, cmark는 attribute 참조마다 정의 값 전체를 복사합니다. 개수가 서버 메시지 하나로 정해지는데 상한이 없으면, main이 멈추거나 메모리가 모자라 iOS가 앱을 종료합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 ForEach, compactMap, map, for 반복으로 뷰나 renderer를 만드는 곳과, C 파서에서 문자열이나 노드를 복사하는 곳을 찾습니다.
2. 반복 개수가 서버 메시지나 템플릿 값(rows, columns, items, 참조 정의)에서 오는지 거슬러 올라가 확인합니다.
3. 상한(prefix, min), 지연 생성(Lazy 스택, collection view), 복사 대신 공유 참조 중 아무것도 없으면 지적하고, 상한값과 넘을 때 보일 모양을 함께 정하라고 적습니다.

나쁜 예:

```swift
let renderers = item.items?.compactMap { child in
    SendbirdMessageTemplate.Renderer.CarouselRenderer(
        templateView: child,
        params: params
    )
} ?? []
// 항목 수만큼 renderer와 뷰를 main에서 한 번에 만듦
```

고친 예:

```swift
let children = (item.items ?? []).prefix(Self.maxCarouselItems)
let renderers = children.compactMap { child in
    SendbirdMessageTemplate.Renderer.CarouselRenderer(
        templateView: child,
        params: params
    )
}
// 상한을 넘는 항목은 잘렸다고 표시하거나 보이는 항목만 만듭니다
```
