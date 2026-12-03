# 서버나 사용자 값을 검사하지 않고 씀

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## AGENT-01 — 첨부 선택 화면에 넘기는 종류 목록이 비었는지, 권한 사용 설명 키가 있는지 확인하지 않음

카메라 메뉴는 camera 설정으로 보이는데 허용 종류는 gallery 설정과 서버 MIME 목록으로 만들어, 둘이 어긋나면 빈 mediaTypes나 빈 PHPickerFilter.any(of:)가 선택 화면에 들어갑니다. UIImagePickerController와 PHPickerFilter는 빈 목록에서 예외나 assertion으로 앱을 끝냅니다. 앱 Info.plist에 카메라나 사진 사용 설명 키가 없으면 권한을 묻는 순간 iOS가 앱을 종료합니다.

정적 규칙: AGENT-01, AGENT-01B

확인 절차:

1. diff에서 `mediaTypes =`, `PHPickerFilter.any(of:)`, `.any(of:)`, `forOpeningContentTypes:`, `AVCaptureDevice.requestAccess`, `PHPhotoLibrary.requestAuthorization`이 바뀐 곳을 찾습니다.
2. 넘기는 목록을 만드는 조건(gallery 설정, 서버 MIME 목록, handoff 여부, channelType의 .unknown)과 그 메뉴를 보이게 하는 조건(camera 설정, `isImageEnabled`, `supportedImageMimeTypes.count`)을 나란히 적어 봅니다. 메뉴는 보이는데 목록이 빌 수 있는 조합이 하나라도 있으면 지적합니다.
3. 권한 요청 앞에 `Bundle.main.object(forInfoDictionaryKey:)`로 `NSCameraUsageDescription`, `NSPhotoLibraryUsageDescription` 확인이 없으면 지적합니다.

나쁜 예:

```swift
let mediaType: [String] = utTypes.compactMap { $0.identifier }
if UIImagePickerController.isSourceTypeAvailable(sourceType) {
    let imagePickerController = UIImagePickerController()
    imagePickerController.sourceType = sourceType
    imagePickerController.mediaTypes = mediaType   // gallery 사진을 끄면 빈 배열
    parent.present(imagePickerController, animated: true)
}
```

고친 예:

```swift
let mediaType: [String] = utTypes.compactMap { $0.identifier }
guard mediaType.isEmpty == false else {
    Log.error("No media type is allowed for the camera")
    showUnsupportedTypeAlert()
    return
}
guard Bundle.main.object(forInfoDictionaryKey: "NSCameraUsageDescription") != nil else {
    Log.error("NSCameraUsageDescription is missing in Info.plist")
    return
}
imagePickerController.mediaTypes = mediaType
```

## AGENT-02 — 고객이 바꿀 수 있는 문구를 String(format:)의 형식 문자열로 씀

공개 Localization 문구는 고객 앱이 덮어쓸 수 있는데, SDK는 그 문구를 String(format:)의 형식 문자열로 쓰고 정수나 문자열 인자를 넘깁니다. 고객이 %d 자리에 %@를 넣는 것처럼 지정자 종류나 개수를 바꾸면 정수를 객체 포인터로 읽어 앱이 죽습니다.

정적 규칙: AGENT-02

확인 절차:

1. diff에서 `String(format:`의 첫 인자가 문자열 리터럴이 아닌 곳과 `.format(arguments:` 호출을 찾습니다.
2. 형식 문자열이 `Localization`, `SBALocalization`, `StringSet`처럼 public var로 열린 문구에서 오는지 정의를 열어 확인합니다.
3. 열린 문구라면 지정자 검사 도우미를 거치는지 보고, 거치지 않으면 지적합니다. 인자가 Int이고 기본 문구가 %d인 자리는 반드시 지적합니다.

나쁜 예:

```swift
extension String {
    func format(arguments: CVarArg...) -> String {
        String(format: self, arguments: arguments)
    }
}
// 고객이 exceededSizeLimit을 "최대 %@MB"로 바꾸면 Int 인자를 객체로 읽어 종료
let message = Localization.shared.common.alert.exceededSizeLimit.format(arguments: limitMB)
```

고친 예:

```swift
func format(arguments: CVarArg..., fallback: String) -> String {
    // 문구의 지정자 종류와 개수가 기본 문구와 같을 때만 형식을 적용한다
    guard FormatSpecifier.list(in: self) == FormatSpecifier.list(in: fallback) else {
        Log.error("Localized format specifiers do not match the default")
        return String(format: fallback, arguments: arguments)
    }
    return String(format: self, arguments: arguments)
}
```

## AGENT-04 — UIButton 이벤트를 UIBarButtonItem 인자로 받아 공개 이벤트로 넘김

UIButton의 addTarget selector가 `(_ sender: UIBarButtonItem)`을 받으면 Objective-C는 실제 UIButton을 그대로 넘기고 Swift는 그 값을 UIBarButtonItem으로 믿습니다. SDK가 이 값을 공개 이벤트(didTapMenuItem 등)에 실어 보내 고객이 override한 코드에서 UIBarButtonItem으로 쓰면 앱이 죽습니다.

정적 규칙: AGENT-04

확인 절차:

1. diff에서 `func ...(_ sender: UIBarButtonItem)`과 `addTarget(..., action: #selector(...))`을 찾아 같은 함수 이름이 묶이는지 봅니다.
2. addTarget의 대상이 UIButton이면 sender 타입이 다르다고 지적합니다.
3. 그 sender가 공개 enum이나 delegate 인자로 나가면 고객 코드가 그 타입으로 쓸 수 있다고 적고, 실제 타입이나 Any로 바꾸라고 제안합니다.

나쁜 예:

```swift
button.addTarget(self, action: #selector(onTapMenuBarButton(_:)), for: .touchUpInside)

@objc func onTapMenuBarButton(_ sender: UIBarButtonItem) {
    self.delegate(with: .didTapMenuItem(item: sender))   // 실제로는 UIButton
}
```

고친 예:

```swift
button.addTarget(self, action: #selector(onTapMenuButton(_:)), for: .touchUpInside)

@objc func onTapMenuButton(_ sender: UIButton) {
    self.delegate(with: .didTapMenu(sender: sender))
}
// 기존 case는 @available(*, deprecated)로 남기고 UIBarButtonItem을 넘기지 않는다
```

## AGENT-12 — 서버나 공개 API에서 온 정수로 덧셈과 뺄셈을 넘침 확인 없이 함

Swift 정수 연산은 넘치면 trap합니다. 앱이 공개 쿼리의 limit을 Int.max로 넣으면 limit + 1에서, 서버가 음수 event_id 뒤에 아주 큰 event_id를 보내면 Int64 뺄셈에서 앱이 죽습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 `limit`, `count`, `id`, `size`처럼 공개 params나 디코딩 모델에서 온 정수에 `+`, `-`, `*`를 하는 줄을 찾습니다.
2. 그 값이 들어오는 곳(공개 init, Decodable 필드, protobuf 필드)을 열어 상한이나 하한 검사가 있는지 확인합니다.
3. 검사가 없으면 `min/max`로 범위를 맞추거나 `addingReportingOverflow`, `subtractingReportingOverflow`를 쓰라고 지적합니다.

나쁜 예:

```swift
let target = request.limit + 1   // 공개 ConversationListQueryParams.limit

if let lastAppliedID {
    guard event.eventID - lastAppliedID == 1 else { throw MessageStreamError.eventGap }
}
```

고친 예:

```swift
let limit = min(max(request.limit, 1), ChannelPagingWorkflow.maxLimit)
let target = limit + 1

if let lastAppliedID {
    let (gap, overflow) = event.eventID.subtractingReportingOverflow(lastAppliedID)
    guard overflow == false, gap == 1 else { throw MessageStreamError.eventGap }
}
```

## CORE-05 — 중복될 수 있는 이름으로 두 목록의 항목을 짝지음

copyThumbnailSizesAndFiles는 원본과 사본 파일 목록을 index가 아니라 fileName으로 짝짓습니다. 같은 이름의 파일이 둘 이상이면 사전이 뒤 파일로 덮여, 보내는 중과 실패 메시지의 사본에서 앞 파일 내용이 뒤 파일로 바뀌어 미리보기와 재전송에 다른 사진이 들어갑니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 한 목록으로 사전을 만들고 다른 목록을 그 사전으로 채우는 코드를 찾습니다.
2. 사전 키가 사용자 입력(파일 이름, 표시 이름, metaArray key)에서 오는지 확인합니다. 그렇다면 같은 값이 두 번 들어오는 경우의 결과를 적고 지적합니다.
3. 두 목록의 길이가 늘 같다면 index로 짝짓고, 다르면 고유 id를 쓰라고 적습니다.

나쁜 예:

```swift
var fileDict: [String: Data?] = [:]
originalParams.uploadableFileInfoList.forEach {
    guard let fileName = $0.fileName else { return }
    fileDict.updateValue($0.file, forKey: fileName)   // 같은 이름이면 덮어씀
}
self.uploadableFileInfoList.forEach {
    if let file = fileDict[$0.fileName ?? ""] { $0.file = file }
}
```

고친 예:

```swift
let originals = originalParams.uploadableFileInfoList
guard originals.count == uploadableFileInfoList.count else { return copyByName(originalParams) }
for (index, info) in uploadableFileInfoList.enumerated() {
    info.file = originals[index].file
    info.thumbnailSizes = originals[index].thumbnailSizes
}
```

## CORE-06 — URLSession이 나눠 주는 응답 조각을 이어 붙이지 않고 마지막 조각만 남김

urlSession(_:dataTask:didReceive:)는 응답 본문을 여러 번 나눠 줄 수 있습니다. 받은 data를 대입하면 앞 조각이 버려져, 서버에는 파일이 올라갔는데 응답 decode가 실패해 전송 실패로 표시됩니다.

정적 규칙: CORE-06

확인 절차:

1. diff에서 urlSession(_:dataTask:didReceive:) 구현을 찾습니다.
2. 받은 data를 저장하는 줄이 대입(=)이면 지적하고, append로 바꾸라고 적습니다. 저장 객체를 여러 delegate 스레드가 건드리면 잠금도 확인합니다.

나쁜 예:

```swift
public func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
    let bgTask = uploadTaskStorage.backgroundTask(for: dataTask.taskIdentifier)
    bgTask?.data = data   // 앞 조각을 버림
}
```

고친 예:

```swift
public func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
    let bgTask = uploadTaskStorage.backgroundTask(for: dataTask.taskIdentifier)
    bgTask?.appendData(data)   // 잠금 안에서 이어 붙임
}
```

## INPUT-01 — 같은 키가 두 번 오면 종료하는 Dictionary(uniqueKeysWithValues:)

Dictionary(uniqueKeysWithValues:)는 키가 겹치면 precondition으로 앱을 종료합니다. 서버 목록이나 사용자 ID 목록처럼 중복을 막을 수 없는 입력으로 만들면 같은 ID 하나로 화면이 종료됩니다.

정적 규칙: INPUT-01

확인 절차:

1. diff에서 Dictionary(uniqueKeysWithValues:) 호출을 찾고, 키를 만드는 배열이 어디서 오는지 거슬러 올라갑니다.
2. 배열이 서버 응답, 이벤트 payload, 공개 API 인자에서 오면 그 경로에 중복 제거(Set, unique 함수, DB UNIQUE 제약)가 있는지 확인합니다.
3. 중복 제거가 없으면 Dictionary(_:uniquingKeysWith:)로 바꾸라고 지적하고, 어느 값을 남길지(첫 값 또는 마지막 값)를 함께 적습니다.

나쁜 예:

```swift
let orderedDict = Dictionary(uniqueKeysWithValues: userIds.enumerated().map { ($1, $0) })
return reactedUserInfoList.sorted {
    orderedDict[$0.userId, default: .max] < orderedDict[$1.userId, default: .max]
}
```

고친 예:

```swift
let orderedDict = Dictionary(
    userIds.enumerated().map { ($1, $0) },
    uniquingKeysWith: { first, _ in first }
)
return reactedUserInfoList.sorted {
    orderedDict[$0.userId, default: .max] < orderedDict[$1.userId, default: .max]
}
```

## INPUT-02 — 부호 있는 오류 코드를 UInt(...)로 바로 바꿈

UInt(_:)는 음수를 받으면 런타임 trap으로 종료합니다. NSError와 URLError의 code는 음수일 수 있어, 실패 메시지에 오류 코드를 옮기는 순간 앱이 종료됩니다.

정적 규칙: INPUT-02

확인 절차:

1. diff에서 UInt(, UInt32(, UInt64( 변환 중 인자가 Int, error.code, errorCode인 곳을 찾습니다.
2. 값의 출처를 따라가 SBError.error(withNSError:)나 AuthError.error(withNSError:)처럼 NSError의 code를 그대로 옮기는 경로가 있는지 확인합니다.
3. 출처가 상수(ChatError.xxx.rawValue)가 아니면 UInt(clamping:)으로 바꾸라고 지적합니다.

나쁜 예:

```swift
open func copyWithFailedState(errorCode: Int?) -> Self {
    let message = makeCodableCopy(decoder: ChatDependencies.decoder(for: instanceKey))
    message.sendingStatus = .failed
    if let errorCode = errorCode { message.errorCode = UInt(errorCode) }
    return message
}
```

고친 예:

```swift
open func copyWithFailedState(errorCode: Int?) -> Self {
    let message = makeCodableCopy(decoder: ChatDependencies.decoder(for: instanceKey))
    message.sendingStatus = .failed
    if let errorCode { message.errorCode = UInt(clamping: errorCode) }
    return message
}
```

## INPUT-03 — 외부에서 온 부동소수 값을 범위 확인 없이 Int로 바꿈

Int(Double)과 Int64(Double)은 NaN, 무한대, 범위 밖 값에서 trap합니다. 고객이 넘긴 CGSize나 서버 밀리초를 Date로 바꿨다가 다시 정수로 돌리는 곳은 값 하나로 종료됩니다.

정적 규칙: INPUT-03

확인 절차:

1. diff에서 Int(, Int64(, UInt( 안에 .width, .height, timeIntervalSince1970, 지연 시간 같은 부동소수 식이 있는 곳을 찾습니다.
2. 값의 출처가 공개 API 인자(params), 서버 응답(RemoteMapping.date), 파일 메타데이터인지 확인합니다. Date()처럼 지금 시각이면 지적하지 않습니다.
3. 외부 값이면 v2의 Date.millisecondsSince1970처럼 isFinite와 Int64 범위를 확인하는 함수를 쓰라고 지적합니다.

나쁜 예:

```swift
} else if let cgSize = value as? CGSize, cgSize != CGSize.zero {
    var dataString = ""
    ...
    dataString.append("\(Int(cgSize.width)),\(Int(cgSize.height))")
```

고친 예:

```swift
} else if let cgSize = value as? CGSize, cgSize != CGSize.zero,
          cgSize.width.isFinite, cgSize.height.isFinite,
          abs(cgSize.width) < CGFloat(Int.max), abs(cgSize.height) < CGFloat(Int.max) {
    var dataString = ""
    ...
    dataString.append("\(Int(cgSize.width)),\(Int(cgSize.height))")
```

## INPUT-04 — 서버가 준 대기 시간을 상한 없이 UInt64 나노초로 바꿈

Task.sleep(nanoseconds: UInt64(seconds * 1e9))는 seconds가 약 1.8e10을 넘거나 NaN이면 trap합니다. Retry-After 같은 서버 값이 상한 없이 이 변환까지 오면 재접속 대기에서 종료됩니다.

정적 규칙: INPUT-04, INPUT-15

확인 절차:

1. diff에서 UInt64(... * 1_000_000_000)나 Retry-After 해석 함수를 찾습니다.
2. 초 값이 어디서 오는지 거슬러 올라가 서버 헤더, proto 필드, 앱 설정인지 확인합니다. v2라면 EventStreamStateMachine의 attemptDelay처럼 값을 그대로 넘기는 단계도 확인합니다.
3. 값 경로에 min(...)이나 isFinite 확인이 하나도 없으면 상한을 두라고 지적합니다. ResumingMessageStream.retryAfter처럼 Double(UInt64.max) / 1e9 확인이 있으면 지적하지 않습니다.

나쁜 예:

```swift
private static func retryAfterSeconds(_ headerValue: String?) -> TimeInterval? {
    guard let headerValue,
          let seconds = Int(headerValue.trimmingCharacters(in: .whitespaces)),
          seconds > 0
    else { return nil }
    return TimeInterval(seconds)
}
// StreamClock.swift:28
try await Task.sleep(nanoseconds: UInt64(interval * 1_000_000_000))
```

고친 예:

```swift
private static let maxRetryAfter: TimeInterval = 600
private static func retryAfterSeconds(_ headerValue: String?) -> TimeInterval? {
    guard let headerValue,
          let seconds = Int(headerValue.trimmingCharacters(in: .whitespaces)),
          seconds > 0
    else { return nil }
    return min(TimeInterval(seconds), maxRetryAfter)
}
```

## INPUT-05 — 한 배열의 개수로 돌면서 다른 배열을 첨자로 읽음

0..<N 반복에서 N과 다른 배열을 같은 인덱스로 읽으면, 두 배열 길이가 어긋날 때 Index out of range로 종료됩니다. GIF 프레임 중 하나가 디코드에 실패하거나 표의 한 행이 셀이 적으면 바로 어긋납니다.

정적 규칙: INPUT-05

확인 절차:

1. diff에서 for i in 0..<N, (0..<N).forEach, ForEach(0..<N) 반복을 찾고, 본문에서 반복 변수로 첨자 접근하는 배열을 모두 적습니다.
2. N을 만든 값(count, columnCount, rowCount)과 각 배열의 길이가 같은 곳에서 같은 조건으로 정해지는지 확인합니다. Array(repeating:count: N)으로 만든 배열은 같다고 봅니다.
3. 한 배열이 if let이나 filter로 줄어들 수 있으면 지적하고, 두 값을 한 쌍으로 묶거나 indices.contains로 확인하라고 적습니다.

나쁜 예:

```swift
(0..<count).forEach {
    if let image = CGImageSourceCreateImageAtIndex(source, $0, nil) {
        images.append(image)
    }
    delays.append(Int(delaySeconds * 1000.0))
}
(0..<count).forEach {
    let frame = UIImage(cgImage: images[$0])
```

고친 예:

```swift
var frames: [(image: CGImage, delay: Int)] = []
(0..<count).forEach {
    guard let image = CGImageSourceCreateImageAtIndex(source, $0, nil) else { return }
    frames.append((image, Int(delaySeconds * 1000.0)))
}
guard !frames.isEmpty else { return nil }
for frame in frames {
    let uiImage = UIImage(cgImage: frame.image)
```

## INPUT-06 — 모델이 가진 배열의 [0]을 개수 확인 없이 읽음

메시지 파일 목록, metaArray 값, 이벤트 userIds처럼 서버가 비워 보낼 수 있는 배열의 [0]을 바로 읽으면, 빈 배열 하나로 그 메시지를 그리는 모든 화면이 종료됩니다.

정적 규칙: INPUT-06

확인 절차:

1. diff에서 a.b[0]이나 a[0].b[0]처럼 모델 속성 배열의 0번을 읽는 곳을 찾습니다.
2. 앞 몇 줄에서 정확히 그 배열(체인의 마지막 배열)의 isEmpty, count, first, hasElements 확인이 있는지 봅니다. 바깥 배열만 확인한 경우도 지적 대상입니다.
3. 확인이 없으면 .first로 바꾸라고 지적합니다.

나쁜 예:

```swift
let metaArrays = message.metaArrays(keys: [SBUConstant.voiceMessageDurationKey])
if metaArrays.count > 0 {
    let value = metaArrays[0].value[0]
    playtime = Double(value) ?? 0
}
```

고친 예:

```swift
let metaArrays = message.metaArrays(keys: [SBUConstant.voiceMessageDurationKey])
if let value = metaArrays.first?.value.first,
   let duration = Double(value), duration.isFinite, duration >= 0 {
    playtime = duration
}
```

## INPUT-07 — 비어 있을 수 있는 배열을 개수로 계산한 인덱스로 읽음

arr?[arr.count / 2]는 배열이 []이면 [0]을 읽어 종료됩니다. 옵셔널 체이닝은 nil만 막고 빈 배열은 막지 않습니다.

정적 규칙: INPUT-07

확인 절차:

1. diff에서 arr?[x / 2], arr[arr.count - 2] 같은 계산 인덱스를 찾습니다.
2. 배열을 돌려주는 쪽(data source)이 빈 배열을 돌려줄 수 있는지 구현을 엽니다. indexPathsForVisibleRows ?? []는 빈 배열을 돌려줍니다.
3. 앞에서 count > N 확인이 없으면 [safe:]나 first로 바꾸라고 지적합니다.

나쁜 예:

```swift
let visibleRowCount = indexPathsForStartingPoint?.count ?? 0
let visibleCenterIdx = indexPathsForStartingPoint?[visibleRowCount / 2].row ?? 0
```

고친 예:

```swift
let visibleRowCount = indexPathsForStartingPoint?.count ?? 0
let visibleCenterIdx = indexPathsForStartingPoint?[safe: visibleRowCount / 2]?.row ?? 0
```

## INPUT-08 — Any 값을 형 검사 없이 JSONSerialization에 넣음

JSONSerialization.data(withJSONObject:)는 최상위 값이 배열이나 사전이 아니거나 JSON이 아닌 값을 담으면 ObjC 예외를 냅니다. try?와 do/catch는 이 예외를 잡지 못해 메시지 하나로 앱이 종료됩니다.

정적 규칙: INPUT-08

확인 절차:

1. diff에서 JSONSerialization.data(withJSONObject:) 호출을 찾고, 인자를 만든 줄을 봅니다.
2. 인자가 as? [String: Any]나 as? [Any]로 형 확인을 거쳤으면 지적하지 않습니다. 사전 첨자로 꺼낸 Any 그대로이거나 null(NSNull, Optional.none)이 섞일 수 있으면 지적합니다.
3. isValidJSONObject 확인을 넣거나, 공용 도우미 하나로 모으라고 적습니다.

나쁜 예:

```swift
fileprivate static func getCSATData(from value: [String: Any]) -> SBAMessageCSATData? {
    guard let json = value[CodingKeys.csat.rawValue] else { return nil }
    guard let data = try? JSONSerialization.data(withJSONObject: json) else { return nil }
    return try? JSONDecoder().decode(SBAMessageCSATData.self, from: data)
}
```

고친 예:

```swift
fileprivate static func getCSATData(from value: [String: Any]) -> SBAMessageCSATData? {
    guard let json = value[CodingKeys.csat.rawValue],
          JSONSerialization.isValidJSONObject(json),
          let data = try? JSONSerialization.data(withJSONObject: json) else { return nil }
    return try? JSONDecoder().decode(SBAMessageCSATData.self, from: data)
}
```

## INPUT-09 — SQLite bind에 SQLITE_STATIC(nil)을 넘김

sqlite3_bind_text와 sqlite3_bind_blob에 destructor로 nil을 넘기면 SQLite는 포인터를 복사하지 않고 step 때 읽습니다. 임시 NSString의 utf8String이나 withUnsafeBytes 포인터는 그때 이미 사라져 잘못된 메모리를 읽거나 종료됩니다.

정적 규칙: INPUT-09

확인 절차:

1. diff에서 sqlite3_bind_text, sqlite3_bind_blob 호출의 마지막 인자를 봅니다.
2. nil이나 SQLITE_STATIC이면, 넘긴 포인터가 sqlite3_step 호출까지 살아 있는지 확인합니다. 임시 문자열이나 withUnsafeBytes 안 포인터면 지적합니다.
3. 빈 Data에서 baseAddress!가 nil이 되는 경우도 함께 봅니다.

나쁜 예:

```swift
if let val = value as? String {
    sqlite3_bind_text(statement, valueIndex, (val as NSString).utf8String, -1, nil)
} else if let val = value as? Data {
    val.withUnsafeBytes { rawBufferPointer in
        let rawBytePtr = rawBufferPointer.baseAddress!
        sqlite3_bind_blob(statement, valueIndex, rawBytePtr, byteLength, nil)
    }
}
```

고친 예:

```swift
let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
if let val = value as? String {
    sqlite3_bind_text(statement, valueIndex, val, -1, SQLITE_TRANSIENT)
} else if let val = value as? Data {
    val.withUnsafeBytes { raw in
        sqlite3_bind_blob(statement, valueIndex, raw.baseAddress, Int32(val.count), SQLITE_TRANSIENT)
    }
}
```

## INPUT-10 — 0...count로 순회해 마지막 한 칸을 넘음

for i in 0...length는 length번째 칸까지 읽어 길이를 한 칸 넘습니다. CF 버퍼나 배열이면 범위 밖 읽기로 종료됩니다.

정적 규칙: INPUT-10

확인 절차:

1. diff에서 for ... in 0...count나 0...length를 찾습니다.
2. 본문에서 반복 변수로 배열, 버퍼, 문자열을 읽으면 지적하고 0..<으로 바꾸라고 적습니다.
3. 점 개수처럼 count+1번이 맞는 경우는 주석으로 이유를 남기게 합니다.

나쁜 예:

```swift
let length = CFStringGetLength(cfString)
CFStringInitInlineBuffer(cfString, &inlineBuffer, CFRange(location: 0, length: length))
for index in 0 ... length {
    let char = CFStringGetCharacterFromInlineBuffer(&inlineBuffer, index)
    if char == character { counter += 1 }
}
```

고친 예:

```swift
let length = CFStringGetLength(cfString)
CFStringInitInlineBuffer(cfString, &inlineBuffer, CFRange(location: 0, length: length))
for index in 0 ..< length {
    let char = CFStringGetCharacterFromInlineBuffer(&inlineBuffer, index)
    if char == character { counter += 1 }
}
```

## INPUT-11 — 외부 값을 강제 언래핑함

알림 userInfo, as? 결과, 한 번 확인한 옵셔널을 다시 읽어 !로 꺼내면, 시스템이나 다른 스레드가 값을 비운 순간 종료됩니다.

정적 규칙: INPUT-11, INPUT-12

확인 절차:

1. diff에서 userInfo!, (x as? T)!, a!.b! 모양을 찾습니다.
2. 값이 시스템 알림, 서버 응답, 다른 스레드가 바꿀 수 있는 속성에서 오는지 봅니다. context.dataSourceForWebSocket처럼 앞에서 nil 확인을 하고 다시 읽는 경우도 포함합니다.
3. guard let으로 한 번 꺼내 지역 변수로 쓰라고 지적합니다.

나쁜 예:

```swift
guard let keyboardFrame = notification.userInfo?[UIResponder.keyboardFrameEndUserInfoKey] as? NSValue else { return }
let userInfo = notification.userInfo!
let beginFrameValue = (userInfo[UIResponder.keyboardFrameBeginUserInfoKey] as? NSValue)!
```

고친 예:

```swift
guard let userInfo = notification.userInfo,
      let endFrame = (userInfo[UIResponder.keyboardFrameEndUserInfoKey] as? NSValue)?.cgRectValue else { return }
let beginFrame = (userInfo[UIResponder.keyboardFrameBeginUserInfoKey] as? NSValue)?.cgRectValue ?? endFrame
```

## INPUT-13 — UInt 카운트를 확인과 떨어진 -=로 줄임

UInt 카운트를 if count > 0 { count -= 1 }로 줄이면, 확인과 감소 사이에 다른 스레드가 값을 0으로 만들 때 0에서 1을 빼 종료됩니다. 계산 자체가 틀린 unsigned 뺄셈도 같은 종료입니다.

정적 규칙: INPUT-13

확인 절차:

1. diff에서 UInt 속성(memberCount, unreadMessageCount, unreadMentionCount 등)의 -=와 a - b를 찾습니다. 형은 선언 파일(GroupChannel.swift)에서 확인합니다.
2. 확인과 감소가 같은 잠금이나 같은 atomic 변경 안에 있는지 봅니다. @Atomic 속성의 -=는 읽기와 쓰기가 따로라 같은 잠금으로 보지 않습니다.
3. 함께 바뀌는 값(memberMap과 memberCount)이 한 잠금에 있는지도 확인하고, 아니면 지적합니다.

나쁜 예:

```swift
guard memberMap[userId] != nil else { return nil }

if memberCount > 0 {
    memberCount -= 1
}

return memberMap.remove(forKey: userId)
```

고친 예:

```swift
return lock.withLock {
    guard memberMap[userId] != nil else { return nil }
    memberCount = memberCount > 0 ? memberCount - 1 : 0
    return memberMap.remove(forKey: userId)
}
```

## INPUT-14 — UIStackView에 고정 위치로 끼워 넣음

insertArrangedSubview(_:at:)는 위치가 arrangedSubviews.count보다 크면 예외로 종료합니다. 앞쪽 버튼이 nil이거나 이미 빠졌으면 고정 위치 4, 5는 개수를 넘습니다.

정적 규칙: INPUT-14

확인 절차:

1. diff에서 insertArrangedSubview(_, at: 숫자)를 찾습니다.
2. 그 스택을 만드는 setHStack이나 addArrangedSubview를 열어 앞 칸에 오는 뷰를 적고, 그중 public Optional이거나 앞에서 removeFromSuperview로 빼는 뷰가 있는지 봅니다.
3. 있으면 기준 뷰 인덱스로 위치를 구하고 arrangedSubviews.count로 자르라고 지적합니다. 바로 위에 arrangedSubviews.count 확인이 있으면 지적하지 않습니다.

나쁜 예:

```swift
self.sendButton?.removeFromSuperview()
let oldHostingView = self.inputHStackView.viewWithTag(tag)
oldHostingView?.removeFromSuperview()
hostingView.tag = tag
self.inputHStackView.insertArrangedSubview(hostingView, at: 4)
```

고친 예:

```swift
self.sendButton?.removeFromSuperview()
self.inputHStackView.viewWithTag(tag)?.removeFromSuperview()
hostingView.tag = tag
let anchor = self.inputHStackView.arrangedSubviews.firstIndex(of: self.textViewTrailingPaddingView)
let index = min((anchor ?? self.inputHStackView.arrangedSubviews.count - 1) + 1,
                self.inputHStackView.arrangedSubviews.count)
self.inputHStackView.insertArrangedSubview(hostingView, at: index)
```

## INPUT-16 — append로 모은 인덱스 목록으로 remove(at:)를 반복함

이중 반복이나 firstIndex로 모은 인덱스 목록에 같은 값이 두 번 들어가면, 뒤에서부터 지워도 두 번째 remove(at:)가 범위를 벗어나 종료됩니다. 삭제할 id 목록에 중복이 하나만 있어도 생깁니다.

정적 규칙: INPUT-16

확인 절차:

1. diff에서 for index in X { list.remove(at: index) } 모양을 찾고, X를 만드는 코드로 올라갑니다.
2. X가 Set이나 IndexSet이 아니고, append 전에 contains 확인도 없으면 입력 id 목록의 중복 가능성을 봅니다. 공개 API 인자면 중복이 들어온다고 봅니다.
3. IndexSet이나 Set으로 모으라고 지적합니다.

나쁜 예:

```swift
for (index, message) in self.messageList.enumerated() {
    for messageId in messageIds {
        guard message.messageId == messageId, message.isMessageIdValid else { continue }
        toBeDeleteIndexes.append(index)
    }
}
let sortedIndexes = toBeDeleteIndexes.sorted().reversed()
for index in sortedIndexes {
    self.messageList.remove(at: index)
}
```

고친 예:

```swift
let idSet = Set(messageIds)
let toBeDeleteIndexes = IndexSet(
    self.messageList.indices.filter {
        idSet.contains(self.messageList[$0].messageId) && self.messageList[$0].isMessageIdValid
    }
)
for index in toBeDeleteIndexes.reversed() {
    self.messageList.remove(at: index)
}
```

## INPUT-17 — cellForItemAt에서 dequeue하지 않은 셀을 돌려줌

UICollectionView는 cellForItemAt이 dequeueReusableCell로 받지 않은 셀을 돌려주면 assertion으로 종료합니다. guard 실패 때 UICollectionViewCell()을 돌려주는 대비 코드는 닿는 순간 종료입니다.

정적 규칙: INPUT-17

확인 절차:

1. diff에서 cellForItemAt 안의 return UICollectionViewCell()을 찾습니다.
2. guard 조건 중 dequeue 형 변환 말고 데이터 조건(모델, 설정, 인덱스 범위)이 있는지 봅니다. 데이터 조건이 numberOfItemsInSection과 다른 값을 읽으면 닿을 수 있습니다.
3. 닿을 수 있으면 dequeue를 guard 앞으로 빼고 그 셀을 돌려주라고 지적합니다.

나쁜 예:

```swift
func collectionView(_ collectionView: UICollectionView, cellForItemAt indexPath: IndexPath) -> UICollectionViewCell {
    guard let reaction = self.reactions[safe: indexPath.row],
          let cell = collectionView.dequeueReusableCell(
            withReuseIdentifier: SBUReactionCollectionViewCell.sbu_className, for: indexPath
          ) as? SBUReactionCollectionViewCell else {
        return UICollectionViewCell()
    }
```

고친 예:

```swift
func collectionView(_ collectionView: UICollectionView, cellForItemAt indexPath: IndexPath) -> UICollectionViewCell {
    let cell = collectionView.dequeueReusableCell(
        withReuseIdentifier: SBUReactionCollectionViewCell.sbu_className, for: indexPath
    )
    guard let reactionCell = cell as? SBUReactionCollectionViewCell,
          let reaction = self.reactions[safe: indexPath.row] else { return cell }
```

## INPUT-18 — URLSession task delegate에 선택 메서드가 빠짐

URLSession delegate를 swizzle하는 디버깅 도구(FLEX 등)는 선택 메서드 urlSession(_:task:didCompleteWithError:)를 부릅니다. 구현이 없으면 NSInvalidArgumentException으로 종료됩니다.

정적 규칙: INPUT-18

확인 절차:

1. diff에서 URLSessionTaskDelegate, URLSessionDataDelegate, URLSessionWebSocketDelegate 채택이 바뀐 타입을 찾습니다.
2. 그 타입 전체(다른 extension 파일 포함)에 urlSession(_:task:didCompleteWithError:)가 있는지 grep합니다.
3. 없으면 빈 구현을 더하라고 지적합니다.

나쁜 예:

```swift
extension SessionWebSocketEngine: URLSessionWebSocketDelegate {
    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didOpenWithProtocol protocol: String?) { ... }
    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) { ... }
}
```

고친 예:

```swift
extension SessionWebSocketEngine: URLSessionWebSocketDelegate {
    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didOpenWithProtocol protocol: String?) { ... }
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    didCompleteWithError error: Error?) {
        // swizzle 도구가 부를 수 있어 비워 둔다
    }
}
```

## INPUT-19 — 두 값으로 닫힌 범위를 검증 없이 만듦

a...b는 a > b면 생성하는 순간 종료합니다. 서버 시각이나 캐시에서 읽은 시작과 끝으로 범위를 만들면 값 하나가 어긋나도 종료됩니다.

정적 규칙: INPUT-19

확인 절차:

1. diff에서 변수 두 개로 만드는 a...b를 찾습니다(if case a...b = x 포함).
2. a와 b가 min과 max로 계산되거나 location과 NSMaxRange처럼 순서가 보장되면 지적하지 않습니다.
3. 서버 값, DB에서 디코드한 값, 따로 바뀌는 두 속성이면 createRange 같은 검증 함수를 쓰라고 지적합니다.

나쁜 예:

```swift
func contains(ts: Int64) -> Bool {
    return (self.oldestTs...self.latestTs).contains(ts)
}
```

고친 예:

```swift
func contains(ts: Int64) -> Bool {
    guard let range = ClosedRange.createRange(startTs: self.oldestTs, endTs: self.latestTs) else { return false }
    return range.contains(ts)
}
```

## INPUT-20 — 외부 크기 값으로 나눗셈

서버 메타데이터나 이미지 크기로 비율을 계산할 때 분모가 0이면 정수 나눗셈은 종료하고, 부동소수 나눗셈은 NaN을 만들어 뒤의 Int 변환에서 종료합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 / 연산의 분모가 width, height, count, duration 같은 외부 값인 곳을 찾습니다.
2. 분모가 0일 때를 앞에서 막는지(guard > 0, max(1, x)) 확인합니다.
3. 막지 않으면 0이면 기본값을 돌려주라고 지적하고, 결과를 Int로 바꾸는 줄이 있으면 INPUT-03 기준도 함께 봅니다.

나쁜 예:

```swift
let ratio = thumbnailSize.width / thumbnailSize.height
let height = Int(maxWidth / ratio)
```

고친 예:

```swift
guard thumbnailSize.width > 0, thumbnailSize.height > 0 else { return .zero }
let ratio = thumbnailSize.width / thumbnailSize.height
let height = Int(maxWidth / ratio)
```

## INPUT-21 — 마크다운과 링크 변환이 실패할 때 원문으로 돌아가지 않음

마크다운 링크 URL에 공백이 있거나 굵은 글씨 범위가 어긋나면 변환 코드가 강제 언래핑이나 범위 밖 접근으로 종료합니다. 파서가 실패하면 원문을 그대로 보여 줘야 합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 마크다운 변환 함수(SBUMarkdownTransfer, MarkdownTransfer, MarkdownParser)를 찾습니다.
2. URL(string:)!, NSRange를 문자열 길이와 비교하지 않고 쓰는 곳, 정규식 결과의 range(at:)를 확인 없이 쓰는 곳을 봅니다.
3. 실패 시 원문 문자열을 그대로 돌려주는 경로가 없으면 지적합니다.

나쁜 예:

```swift
let url = URL(string: linkText)!
attributed.addAttribute(.link, value: url, range: range)
```

고친 예:

```swift
guard let url = URL(string: linkText)
        ?? linkText.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed).flatMap(URL.init(string:)) else {
    return attributed  // 원문 그대로
}
attributed.addAttribute(.link, value: url, range: range)
```

## INPUT-22 — 디코딩 모델의 새 필드를 필수로 둠

캐시에 저장하는 Codable 모델에 새 필드를 필수로 더하면, 옛 버전이 저장한 캐시를 읽을 때 디코딩이 실패하거나 실패를 처리하지 않는 경로에서 종료합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 Codable 모델의 let/var 추가를 찾고, 그 모델이 캐시(UserDefaults, 파일, SQLite)에 저장되는지 grep합니다.
2. 저장되는 모델이면 새 필드가 Optional이거나 decodeIfPresent 기본값을 쓰는지 확인합니다.
3. 아니면 Optional로 두라고 지적합니다.

나쁜 예:

```swift
struct SBAMessengerSettings: Codable {
    let aiAgentId: String
    let attachmentMode: AttachmentMode
}
```

고친 예:

```swift
struct SBAMessengerSettings: Codable {
    let aiAgentId: String
    let attachmentMode: AttachmentMode?  // 옛 캐시에는 없음
}
```

## INPUT-23 — 이미지 형식을 확장자나 MIME 값만 믿고 처리함

원본 gif가 webp로 바뀌어 오는 것처럼 MIME 값과 실제 데이터가 다르면, gif 전용 처리(프레임 수, 지연)를 다른 형식에 돌리다 종료합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 image/gif 같은 MIME 비교로 디코드 방식을 고르는 곳을 찾습니다.
2. CGImageSourceGetType이나 데이터 앞부분 검사로 실제 형식을 확인하는지 봅니다.
3. MIME만 믿으면 지적하고, 형식이 맞지 않으면 일반 UIImage(data:)로 돌아가라고 적습니다.

나쁜 예:

```swift
if fileMessage.type == "image/gif" {
    imageView.image = UIImage.animatedImage(withGIFData: data)
}
```

고친 예:

```swift
let source = CGImageSourceCreateWithData(data as CFData, nil)
if let source, CGImageSourceGetType(source) == UTType.gif.identifier as CFString {
    imageView.image = UIImage.animatedImage(withGIFData: data)
} else {
    imageView.image = UIImage(data: data)
}
```

## INPUT-24 — DateFormatter를 기기 설정에 맡김

DateFormatter의 locale과 시간대를 정하지 않으면 사용자가 12시간제나 시간대를 바꾸는 순간 같은 문자열이 다르게 해석되고, 해석 결과를 강제 언래핑하는 곳에서 종료합니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 DateFormatter 생성과 date(from:) 호출을 찾습니다.
2. 해석용이면 locale이 en_US_POSIX인지, 결과를 !로 꺼내지 않는지 확인합니다.
3. 공유 formatter를 여러 스레드에서 쓰는지도 봅니다.

나쁜 예:

```swift
let formatter = DateFormatter()
formatter.dateFormat = "yyyy-MM-dd HH:mm"
let date = formatter.date(from: text)!
```

고친 예:

```swift
let formatter = DateFormatter()
formatter.locale = Locale(identifier: "en_US_POSIX")
formatter.timeZone = TimeZone(secondsFromGMT: 0)
formatter.dateFormat = "yyyy-MM-dd HH:mm"
guard let date = formatter.date(from: text) else { return nil }
```

## NUM-01 — rawValue가 UInt인 OptionSet의 hash를 Int(rawValue)로 만들어 UInt.max에서 종료

공개 initializer는 모든 UInt를 받는데 hash가 Int(rawValue)를 하면, 64비트에서 Int.max보다 큰 rawValue가 Set이나 Dictionary 키로 쓰이는 순간 종료됩니다. rawValue가 Int인 타입은 해당하지 않습니다.

정적 규칙: NUM-01

확인 절차:

1. diff에서 `Int(` 안에 UInt 타입 값이 들어가는 곳을 찾습니다. 특히 `hash`, `hashValue`, index 계산을 봅니다.
2. 그 값이 공개 initializer나 서버 디코딩에서 그대로 들어오면 `Int(truncatingIfNeeded:)`나 `Int(clamping:)`를 쓰라고 적습니다.

나쁜 예:

```swift
@objc public class GroupChannelListQuerySearchField: NSObject, OptionSet {
    public let rawValue: UInt
    public override var hash: Int { Int(rawValue) }
}
```

고친 예:

```swift
public override var hash: Int { Int(truncatingIfNeeded: rawValue) }
// 또는
public override var hash: Int { rawValue.hashValue }
```

## NUM-02 — Double(UInt64.max)를 상한으로 써도 2^64로 반올림돼 UInt64 변환에서 종료

Double은 가수부가 53비트라 Double(UInt64.max)는 정확히 2^64, Double(Int64.max)는 2^63이 됩니다. min(x, Double(UInt64.max))로 막아도 결과가 2^64면 UInt64(...)가 범위를 넘어 종료됩니다.

정적 규칙: NUM-02

확인 절차:

1. diff에서 `Double(UInt64.max)`, `Double(Int64.max)`, `Double(UInt.max)`, `Double(Int.max)`를 찾습니다. `Int32` 이하의 최댓값은 Double로 정확히 나타나서 지적하지 않습니다. `Double(Int.max).nextDown`처럼 한 칸 내린 상한은 2^63, 2^64보다 작아 정수 범위 안이므로 지적하지 않습니다.
2. 그 값과 비교하거나 min으로 자른 뒤 정수로 바꾸면, 엄격한 미만 비교와 정수 상한 반환으로 바꾸라고 적습니다.

나쁜 예:

```swift
let capped = min(roundedNanoseconds, Double(UInt64.max))
return UInt64(capped)
```

고친 예:

```swift
guard seconds.isFinite, seconds > 0 else { return 0 }
let ns = seconds * Double(NSEC_PER_SEC)
return ns < 18_446_744_073_709_549_568 ? UInt64(ns) : UInt64.max  // 2^64보다 작은 가장 큰 Double
```

## NUM-03 — 초, 타임아웃, 남은 시간 값을 확인 없이 정수로 바꿔 NaN이나 큰 값에서 종료

공개 타임아웃 setter와 서버의 retry_after는 NaN, 무한대, 아주 큰 값을 그대로 받습니다. 이 값을 Int64(x * 1000)이나 UInt(x.rounded())로 바꾸면 범위를 넘는 순간 종료됩니다. max(0, ...)는 아래쪽만 막습니다.

정적 규칙: NUM-03

확인 절차:

1. diff에서 `Int(`, `Int64(`, `UInt(`, `UInt64(` 안에 timeout, countdown, remaining, retryAfter, seconds 값이 들어가는 곳을 찾습니다.
2. 값이 Double이면 isFinite와 상한 확인이 앞에 있는지, UInt이면 Int.max 초과를 막는지 봅니다.
3. 값의 출처(공개 setter, 서버 명령)를 선언까지 따라가 적습니다.

나쁜 예:

```swift
return Int64(timeoutInSeconds * 1000)
let remaining = Int(countDownSeconds)
let remainingRetryAfter = UInt(remainingTimeSeconds.rounded(.up))
```

고친 예:

```swift
guard timeoutInSeconds.isFinite else { return Self.defaultTimeoutMs }
return Int64(clamping: min(timeoutInSeconds, 86_400) * 1000)  // 하루를 상한으로
let remaining = Int(clamping: countDownSeconds)
```

## NUM-04 — 공개 설정의 Int 값을 확인 없이 UInt로 바꿔 음수에서 종료

suggestionLimit처럼 고객이 바꿀 수 있는 Int 설정을 UInt(...)로 바꾸면 음수에서 종료됩니다. 뒤의 + 1은 Int.max에서 overflow합니다.

정적 규칙: NUM-04

확인 절차:

1. diff에서 `UInt(` 안에 limit, size, offset 같은 설정 값이 들어가는 곳을 찾습니다.
2. 그 설정이 public var인지 보고, 음수와 큰 값을 막는 확인이 없으면 지적합니다.

나쁜 예:

```swift
params.limit = UInt(config.suggestionLimit) + 1
```

고친 예:

```swift
let limit = max(0, min(config.suggestionLimit, 100))
params.limit = UInt(limit) + 1
```

## NUM-05 — 저장된 버전 문자열의 숫자를 곱해 합쳐 SDK 초기화 때 overflow

UserDefaults에 저장된 버전의 첫 요소를 Int로 읽고 1,000,000을 곱합니다. 값이 손상되거나 고객 앱이 같은 키를 쓰면 overflow로 종료되고, 저장값이 남아 있어 앱을 켤 때마다 종료됩니다.

정적 규칙: NUM-05

확인 절차:

1. diff에서 Version 관련 파일의 곱셈을 찾습니다.
2. 숫자가 UserDefaults나 서버에서 오면 범위 확인이나 배열 비교로 바꾸라고 적습니다.

나쁜 예:

```swift
number += componentNumber * Int(power)
```

고친 예:

```swift
let parts = version.split(separator: ".").prefix(3).map { Int($0) ?? 0 }
guard parts.allSatisfy({ (0..<1000).contains($0) }) else { removeCachedVersion(); return }
return parts.lexicographicallyPrecedes(otherParts)
```

## NUM-06 — 문자열에서 읽은 Double을 isFinite 확인 없이 크기나 레이아웃 값으로 씀

Double("nan"), Double("inf")는 성공합니다. 템플릿이나 메시지 메타데이터의 숫자 문자열을 그대로 CGFloat으로 바꾸거나 나누면 NaN이나 무한대가 Auto Layout까지 갑니다.

정적 규칙: NUM-06

확인 절차:

1. diff에서 `Double(` 또는 `Double.init`으로 문자열을 읽는 곳을 찾습니다.
2. 그 값이 CGFloat, CGSize, constraint constant, 나눗셈으로 가면 isFinite와 범위 확인이 있는지 봅니다.

나쁜 예:

```swift
return CGFloat(Double(stringValue) ?? 0.0)
let width = imageAspectRatio.value.first.flatMap(Double.init)
```

고친 예:

```swift
guard let v = Double(stringValue), v.isFinite else { return 0 }
return CGFloat(v)
```

## QUERY-01 — GET 쿼리 값을 퍼센트 인코딩 없이 percentEncodedQuery에 넣음

URLComponents.percentEncodedQuery에 인코딩하지 않은 문자열을 넣으면, 값에 따옴표, 대괄호, 공백 같은 문자가 들어가는 순간 iOS 17 이상에서 Foundation이 예외를 던져 앱이 끝납니다. Encodable 값을 JSON 문자열로 바꾸는 분기는 urlEncoded를 거치지 않아 숫자 배열이나 객체가 쿼리에 들어오면 바로 닿습니다.

정적 규칙: QUERY-01

확인 절차:

1. diff에서 percentEncodedQuery, percentEncodedQueryItems에 대입하는 줄을 찾습니다.
2. 대입하는 값이 만들어지는 함수(stringify 같은)를 열어 값의 종류(String, Int, Bool, [String], Encodable, enum)마다 urlEncoded나 addingPercentEncoding을 거치는지 확인합니다.
3. 인코딩을 거치지 않는 분기가 하나라도 있으면 지적하고, queryItems로 넣어 Foundation이 인코딩하게 하라고 적습니다.

나쁜 예:

```swift
var queryMaps = queryParameters.stringify()   // Encodable은 JSON 문자열 그대로
components.percentEncodedQuery = queryMaps
    .reduce("") { result, entry in result + "&" + "\(entry.key)=\(entry.value)" }
```

고친 예:

```swift
components.queryItems = queryParameters.stringifyRaw().map {
    URLQueryItem(name: $0.key, value: $0.value)   // Foundation이 인코딩
}
// 또는 percentEncodedQuery에 넣는 모든 값에 addingPercentEncoding(withAllowedCharacters:)를 적용
```

## RANGE-01 — count - 1로 NSRange location을 만들어 빈 문자열에서 -1을 넘김

text가 비어 있으면 location이 -1이 됩니다. UITextView가 음수 location을 어떻게 처리하는지는 확인하지 못했습니다. 확인 전까지 빈 문자열을 먼저 거릅니다.

정적 규칙: RANGE-01

확인 절차:

1. diff에서 `NSRange(location:`, `NSMakeRange(`의 location에 `count - 1`이 들어가는 곳을 찾습니다.
2. 앞에 isEmpty나 count > 0 확인이 없으면 지적합니다. NSRange에 String.count(문자 수)를 쓰면 UTF-16 길이와 다르다는 점도 적습니다.

나쁜 예:

```swift
let bottom = NSRange(location: (self.textView?.text.count ?? 0) - 1, length: 1)
self.textView?.scrollRangeToVisible(bottom)
```

고친 예:

```swift
guard let text = self.textView?.text, text.isEmpty == false else { return }
let bottom = NSRange(location: (text as NSString).length - 1, length: 1)
```

## RANGE-02 — 문자열을 치환한 뒤 치환 전 범위로 속성을 붙여 NSRangeException

`[^a]`를 `[a]`로 바꾸면 한 글자가 줄어듭니다. 그 뒤 치환 전 match.range로 addAttribute하면, footnote가 문자열 끝에 있을 때 범위를 넘어 종료됩니다.

정적 규칙: RANGE-02

확인 절차:

1. diff에서 `replaceCharacters(in:`와 그 뒤의 `addAttribute`, `setAttributes`를 찾습니다.
2. 두 호출이 같은 range 변수를 쓰고 치환 문자열 길이가 원래와 다를 수 있으면 지적합니다.

나쁜 예:

```swift
result.replaceCharacters(in: match.range, with: "[\(footnoteText)]")
result.addAttribute(.foregroundColor, value: UIColor.blue, range: match.range)
```

고친 예:

```swift
let replacement = "[\(footnoteText)]"
result.replaceCharacters(in: match.range, with: replacement)
let newRange = NSRange(location: match.range.location, length: (replacement as NSString).length)
result.addAttribute(.foregroundColor, value: UIColor.blue, range: newRange)
```

## VIEW-02 — 검색하거나 저장한 NSRange를 지금 본문과 맞춰 보지 않고 씀

NSString.range(of:)는 못 찾으면 location이 NSNotFound인 범위를 돌려주고, 저장해 둔 멘션 범위는 입력이 지워지거나 바뀐 뒤에도 남습니다. 이 범위를 replaceCharacters, attribute(_:at:), selectedRange에 바로 넣으면 NSRangeException으로 앱이 종료됩니다. 멘션 템플릿 뒤의 결합 문자, 입력을 지운 뒤 늦게 온 멤버 조회 응답, 음수로 계산한 선택 길이가 모두 이 모양입니다.

정적 규칙: VIEW-02, AGENT-03A, AGENT-03B

확인 절차:

1. diff에서 range(of:), NSRange를 저장하는 프로퍼티(currentMentionRange 같은 것), replaceCharacters(in:), attribute(_:at:), selectedRange 대입을 찾습니다.
2. 범위를 만든 줄과 쓰는 줄 사이에 location != NSNotFound와 NSMaxRange(range) <= 본문 length 확인이 있는지 봅니다. 빼기로 만든 length와 offset은 0 이상인지도 봅니다.
3. 범위를 저장해 두고 나중에 쓰면, 입력을 지우는 경로와 비동기 응답이 늦게 오는 경로에서 그 범위와 filterText를 초기화하는지 같은 파일에서 확인합니다(SBUMentionManager의 reset 같은 곳).
4. 확인이 없으면 범위를 만든 줄과 쓰는 줄 번호를 함께 적어 지적하고, guard로 건너뛰라고 적습니다.
5. diff에서 `replacingCharacters(in:`, `attribute(_:at:`, `attributes(at:`, `substring(with:` 호출을 찾습니다.
6. 넘기는 범위나 위치가 UITextView delegate 인자나 `offset(from:to:)` 결과에서 오면, 바로 앞에 `Range(range, in:)`나 `< length` 확인이 있는지 봅니다.
7. 확인이 없으면 같은 SDK의 MessageFeedbackSubmitAlertView처럼 `Range(range, in:)`로 바꾸라고 지적합니다.

나쁜 예:

```swift
let range = (replacedMessage as NSString).range(
    of: mentionedId,
    options: .caseInsensitive
)
// range.location이 NSNotFound일 수 있음
let replacedAttributes = replace(
    with: textToReplace,
    on: attributedText,
    at: range
)
```

고친 예:

```swift
let range = (replacedMessage as NSString).range(
    of: mentionedId,
    options: .caseInsensitive
)
guard range.location != NSNotFound,
      NSMaxRange(range) <= attributedText.length else { continue }
let replacedAttributes = replace(
    with: textToReplace,
    on: attributedText,
    at: range
)
```

## VIEW-05 — 받은 이미지 크기로 UIGraphicsBeginImageContext를 염

UIGraphicsBeginImageContextWithOptions는 iOS 17부터 크기가 0인 문맥을 만들면 assert로 앱을 종료합니다. 틴트나 크기 조절 도우미가 받은 이미지의 size를 확인 없이 넘기면, 크기가 0인 이미지 하나로 앱이 종료됩니다.

정적 규칙: VIEW-05

확인 절차:

1. diff에서 UIGraphicsBeginImageContext와 UIGraphicsBeginImageContextWithOptions 호출을 찾습니다.
2. 크기 인자가 받은 이미지의 size, 서버 값, 계산한 값 중 무엇인지 봅니다. iOS 13 미만 분기 안에만 있으면 통과입니다.
3. 바로 앞에서 width와 height가 0보다 큰지 확인하지 않으면 지적하고, UIGraphicsImageRenderer로 바꾸라고 적습니다.

나쁜 예:

```swift
func sbu_with(tintColor: UIColor?, forTemplate: Bool) -> UIImage {
    if !forTemplate {
        return self.sbu_with(tintColor: tintColor)
    }
    guard let tintColor = tintColor else { return self }
    defer { UIGraphicsEndImageContext() }
    UIGraphicsBeginImageContextWithOptions(self.size, false, self.scale)
```

고친 예:

```swift
func sbu_with(tintColor: UIColor?, forTemplate: Bool) -> UIImage {
    if !forTemplate {
        return self.sbu_with(tintColor: tintColor)
    }
    guard let tintColor = tintColor,
          self.size.width > 0, self.size.height > 0 else { return self }
    let format = UIGraphicsImageRendererFormat()
    format.scale = self.scale
    return UIGraphicsImageRenderer(size: self.size, format: format).image { context in
        // 같은 그리기
    }
}
```
