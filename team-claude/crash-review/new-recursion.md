# 긴 입력에서 깊은 재귀와 지연

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## RECUR-01 — 입력 길이만큼 깊어지는 재귀

마크다운 파서와 코드 하이라이터가 중첩 단계나 글자마다 자기 자신을 다시 부르면, 수천 단계 중첩이나 긴 연속 문자가 든 메시지 하나로 메인 스레드 스택이 넘쳐 종료합니다.

정적 규칙: RECUR-01

확인 절차:

1. diff에서 마크다운 파서, 렌더러, 토크나이저의 함수가 자기 자신(또는 같은 라벨의 init)을 다시 부르는 곳을 찾습니다.
2. 재귀 한 번이 소비하는 입력 양을 봅니다. 글자 하나, 중첩 기호 하나(> 또는 *)라면 깊이가 입력 길이와 같다고 봅니다.
3. 깊이 상한 인자가 없으면 반복문으로 바꾸거나 일정 깊이에서 평문으로 바꾸라고 지적합니다.

나쁜 예:

```swift
mutating func next() -> Segment? {
    ...
    segment.tokens.current.append(component.character)
    segments.current = segment
    return next()            // 글자마다 재귀
}
```

고친 예:

```swift
mutating func next() -> Segment? {
    while true {
        ...
        segment.tokens.current.append(component.character)
        segments.current = segment
        continue             // 같은 세그먼트는 반복으로 이어 붙임
    }
}
```
