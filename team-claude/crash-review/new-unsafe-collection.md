# Safe 컬렉션에 남은 잠금 밖 접근

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## SAFE-01 — Safe 컬렉션이 내부 저장소를 자기 큐 밖에서 읽거나 씀

SafeDictionary, SafeOrderedDictionary는 이름과 달리 일부 접근(encode, description, ==, Collection 접근)이 내부 큐를 거치지 않았습니다. 다른 스레드의 쓰기와 겹치면 딕셔너리를 읽는 중에 재배치되어 인코딩 중 종료하거나, 범위를 벗어난 접근으로 끝납니다.

정적 규칙: SAFE-01

확인 절차:

1. diff가 Safe*, *Atomic*, SBUPropertyWrapper 파일을 고치면, 큐나 잠금을 가진 타입의 저장 var 목록을 적습니다.
2. 그 타입과 extension의 모든 메서드, 계산 프로퍼티, static 연산자(==, encode, description, Collection, Sequence)에서 저장 var를 읽고 쓰는 줄이 queue.sync나 잠금 안인지 하나씩 확인합니다.
3. 밖이면 지적하고, Collection 접근은 큐 안에서 스냅숏을 만들어 쓰라고 적습니다. 두 저장소(orderedSet과 dictionary)를 함께 바꾸는 연산이 한 sync 블록 안에 있는지도 봅니다.

나쁜 예:

```swift
// auth SafeOrderedDictionary
public var startIndex: Index { Index(position: orderedSet.startIndex) }
public subscript (position: Index) -> Iterator.Element {
    precondition(position.position < orderedSet.count, "out of bounds")
    let key = orderedSet[position.position]
    guard let value = dictionary[key] else { fatalError("Inconsistent state") }
    return (key, value)
}
public func encode(to encoder: Encoder) throws {
    let wrapper = OrderedDictionaryCodingWrapper(orderedSet: orderedSet, dictionary: dictionary)
}
```

고친 예:

```swift
// SafeDictionary (chat#718)
public func encode(to encoder: Encoder) throws {
    var container = encoder.singleValueContainer()
    try container.encode(toDictionary())     // queue.sync로 사본을 뜸
}
public subscript (position: Index) -> Iterator.Element {
    queue.sync {
        let key = orderedSet[position.position]
        return (key, dictionary[key]!)
    }
}
```

## SAFE-02 — 안에 큐가 있는 SortedArray를 보호 없는 저장 var로 들고 있음

SortedArray는 struct이고 안의 큐는 메서드 실행만 직렬화합니다. 그 struct를 담은 저장 프로퍼티의 값 복사와 _modify 접근은 보호하지 못해, 두 스레드가 같은 프로퍼티를 고치면 SortedArray destroy 중 SIGSEGV로 끝납니다.

정적 규칙: SAFE-02

확인 절차:

1. diff에서 SortedArray 타입의 저장 프로퍼티를 찾고 @Atomic이 붙었는지 확인합니다.
2. 프로퍼티를 고치는 줄이 모두 $name.atomicMutate 안인지 봅니다.
3. 안에 큐가 있는 다른 struct가 새로 생기면 같은 기준으로 봅니다.

나쁜 예:

```swift
// chat BaseMessageCollection (고치기 전)
var cachedMessages: SortedArray<BaseMessage>

cachedMessages.insert(contentsOf: messages)   // 프로퍼티 단위 보호 없음
```

고친 예:

```swift
// chat#1782
@Atomic var cachedMessages: SortedArray<BaseMessage>

$cachedMessages.atomicMutate { $0.insert(contentsOf: messages) }
```
