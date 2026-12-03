# 복사에 실패하면 fatalError로 종료

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## COPY-01 — 복사나 디코딩 실패를 fatalError로 끝냄

makeCodableCopy는 encode 뒤 decode로 사본을 만들고, 둘 중 하나라도 실패하면 배포 빌드에서도 fatalError로 종료합니다. 모델에 비대칭 필드나 NaN이 하나만 있어도 사본을 만드는 모든 경로가 종료합니다.

정적 규칙: COPY-01, COPY-02

확인 절차:

1. diff에서 fatalError를 찾고, 그 줄이 catch, guard else, ?? 뒤에 있는지 봅니다. init(coder:)처럼 닿지 않는 자리는 지적하지 않습니다.
2. diff에서 makeCodableCopy(decoder:) 새 호출을 찾고, makeCodableCopy(as:decoder:)로 바꿀 수 있는지 봅니다.
3. 복사 대상 타입에 Double, 사용자 정의 encode/decode, AnyCodable 필드가 있으면 왕복 실패 가능성이 크다고 함께 적습니다.

나쁜 예:

```swift
func makeCodableCopy(options: [CodingUserInfoKey: Any] = [:], decoder: JSONDecoder) -> Self {
    do {
        let encodedData = try encoder.encode(self)
        let obj = try decoder.decode(Self.self, from: encodedData)
        return obj
    } catch { fatalError("Failed to make a copy of \(self).") }
}
// 호출: let message = makeCodableCopy(decoder: ChatDependencies.decoder(for: instanceKey))
```

고친 예:

```swift
func makeCodableCopy(options: [CodingUserInfoKey: Any] = [:], decoder: JSONDecoder) -> Self? {
    do {
        let encodedData = try encoder.encode(self)
        return try decoder.decode(Self.self, from: encodedData)
    } catch {
        Log.error("Failed to make a copy of \(Self.self): \(error)")
        return nil
    }
}
// 호출: guard let message = makeCodableCopy(decoder: ...) else { return self }
```
