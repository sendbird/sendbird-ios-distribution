# 데이터 개수와 화면이 아는 개수가 어긋남

크래시 리뷰 agent 지시문(`team-claude/crash-review-agent.md`)의 「진행 방법」을 따릅니다. 이 파일은 그 일부입니다.

## AGENT-07 — 스트리밍 중인 답과 채널 갱신, 삭제 이벤트를 따로 처리해 이벤트를 버리거나 지운 메시지를 다시 넣음

v1 대화 뷰모델은 스트리밍이 있으면 채널 갱신과 채널 삭제 이벤트를 그냥 버리고 다시 보내지 않습니다. 메시지를 지울 때는 스트림을 끝내지 않아, 다음 애니메이션 tick이 목록에 없는 메시지를 다시 넣습니다. 앱은 죽지 않지만 헤더가 옛 상태로 남고 지운 답이 화면에 남습니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 `hasActiveStreaming`으로 이벤트를 return하는 곳을 찾고, 그 이벤트를 저장해 두었다가 `didCompleteStreamingMessage`나 timeout에서 다시 보내는지 확인합니다.
2. 메시지 삭제 경로(`deleteMessagesInList`, deletedMessageIds 처리)가 `streamingMessageManager`의 activeStreams와 타이머를 끝내는지 봅니다.
3. 스트리밍 tick이 목록에 없으면 다시 넣는 분기를 가진다면, 지운 id를 거르는지 확인하고 없으면 지적합니다.

나쁜 예:

```swift
if self.streamingMessageManager.hasActiveStreaming { return }   // 버린 갱신을 다시 보내지 않음
self.delegate(with: .didChangeChannel(channel: channel, withContext: context))

// 스트리밍 tick
if self.fullMessageList.firstIndex(where: { $0.messageId == message.messageId }) == nil {
    self.upsertMessagesInList(messages: [message], source: .streaming)   // 지운 메시지를 다시 넣음
}
```

고친 예:

```swift
if self.streamingMessageManager.hasActiveStreaming {
    self.pendingChannelUpdate = (channel, context)   // 스트림이 끝나면 한 번 보낸다
    return
}

// 삭제 경로
for id in deletedIds { self.streamingMessageManager.endStreaming(messageId: id, notify: false) }

// tick: 지운 메시지는 다시 넣지 않는다
guard self.deletedMessageIds.contains(message.messageId) == false else { return }
```

## CORE-09 — 늦게 온 응답을 시각 비교 없이 넣어 더 새로운 삭제나 수정을 되돌림

재연결 changelog나 gap 채우기 응답이 오기 직전에 메시지가 삭제되면, 늦게 온 응답이 그 메시지를 DB와 컬렉션에 다시 넣습니다. 삭제를 기억하는 표시가 없고 evaluateUpdateAction은 목록에 없는 메시지를 added로 바꾸며, DB upsert는 지운 행을 다시 insert하기 때문입니다.

정적 규칙: 없음 (CI가 잡지 않으므로 리뷰와 테스트만 막습니다)

확인 절차:

1. diff에서 changelog, gap, API 응답의 메시지나 채널을 DB upsert나 컬렉션 added로 넣는 줄을 찾습니다.
2. 같은 대상의 삭제 이벤트 처리(didDeleteMessage 등)가 삭제를 어디에 기억하는지, 응답 처리가 그것을 확인하는지 봅니다. 확인이 없으면 지적합니다.
3. upsert가 updated_at을 비교하지 않고 덮어쓰면 더 오래된 사본이 이긴다고 함께 적습니다.

나쁜 예:

```swift
let contains = self.cachedMessages.contains(message)
let shouldAddToView = self.shouldAddToView(message: message)
switch (shouldAddToView, contains) {
case (true, false):
    added.append(message)   // 방금 삭제된 메시지도 다시 추가
...
}
```

고친 예:

```swift
guard !recentlyDeletedMessageIds.contains(message.messageId) else { continue }
let contains = self.cachedMessages.contains(message)
switch (self.shouldAddToView(message: message), contains) {
case (true, false):
    added.append(message)
...
}
```

## COUNT-01 — 목록 화면이 실시간 데이터의 개수를 읽고, 개수를 바꾸는 갱신을 미루거나 건너뜀

numberOfItems나 numberOfRows가 ViewModel의 목록을 그때그때 읽으면, 데이터는 이미 바뀌었는데 화면은 아직 reload하지 않은 구간이 생깁니다. 그 구간에 layout pass, reloadRows, scrollToRow, 셀 요청이 오면 UIKit이 이전 개수와 새 개수를 비교하다 NSInternalInconsistencyException으로 종료하거나 없는 행을 읽습니다. needReload: false, 완료 콜백 안의 reload, debounce처럼 갱신을 미루는 분기가 이 구간을 만듭니다.

정적 규칙: COUNT-01, COUNT-05

확인 절차:

1. diff에서 numberOfItemsInSection과 numberOfRowsInSection 구현을 찾아, 돌려주는 값이 저장 프로퍼티인지 계산 프로퍼티(get 본문에서 viewModel이나 dataSource를 부름)인지 선언까지 따라가 확인합니다.
2. 계산 프로퍼티라면 그 목록을 바꾸는 ViewModel 함수를 모두 찾고, 각 함수가 같은 main 실행 안에서 reloadData를 부르는지 봅니다. needReload: false, needReload: self.상태값, markAsRead 같은 다른 비동기 작업의 완료 콜백 안 reload, debounce나 break로 끝나는 분기가 있으면 그 분기를 적어 지적합니다.
3. 미루는 분기가 있다면 그 구간에 reloadRows(sbu_reloadCell 포함), scrollToRow, performBatchUpdates, cellForRow의 범위 확인 없는 읽기가 올 수 있는지 호출처를 찾아 봅니다. 하나라도 있으면 종료 경로로 보고 snapshot 도입이나 즉시 reload를 제안합니다.
4. v1 SBAConversationModule.List.swift의 updateMessageSnapshot처럼 snapshot을 reloadData 직전에만 바꾸는지, 내용 갱신만 하는 경로가 개수를 바꾸지 않는지 비교합니다.
5. tableView나 collectionView를 갱신하는 코드가 화면에 붙지 않은 상태(window == nil, 화면을 닫는 중)에서도 도는지 확인합니다. ai#39처럼 window가 없을 때는 갱신을 건너뛰고 다시 붙을 때 reload해야 합니다.

나쁜 예:

```swift
// v2 ConversationModule.List.swift:341, 911
var fullMessageList: [ConversationRow] {
    guard let collectionView = collectionView else { return [] }
    return self.dataSource(with: .fullMessagesInCollectionView(collectionView: collectionView)) ?? []
}

open func collectionView(_ collectionView: UICollectionView, numberOfItemsInSection section: Int) -> Int {
    return self.fullMessageList.count   // 읽을 때마다 ViewModel의 rows
}
```

고친 예:

```swift
// v1 SBAConversationModule.List.swift:348-367, 925 (ai#751)
private(set) var fullMessageList: [BaseMessage] = []   // 화면용 snapshot

func reloadCollectionViewData(_ collectionView: UICollectionView) {
    self.updateMessageSnapshot()      // reloadData 직전에만 교체
    collectionView.reloadData()
}

open func collectionView(_ collectionView: UICollectionView, numberOfItemsInSection section: Int) -> Int {
    return self.fullMessageList.count
}
```

## COUNT-02 — 목록 데이터는 바로 바꾸고 reloadData만 main.async로 미룸

데이터를 바꾼 줄과 reloadData가 다른 runloop에서 실행되면, 그 사이에 오는 터치, 스크롤, layout pass가 새 개수의 데이터를 이전 개수의 화면 기준 indexPath로 읽습니다. 목록이 줄어든 경우 Index out of range나 NSRangeException으로 종료됩니다. PHPhotoLibraryChangeObserver처럼 백그라운드에서 오는 콜백이면 데이터 경합까지 겹칩니다.

정적 규칙: COUNT-02

확인 절차:

1. diff에서 목록 프로퍼티(numberOfItems나 cellForItem이 읽는 값) 대입을 찾고, 바로 뒤의 reload가 DispatchQueue.main.async 블록이나 그런 블록을 가진 도우미 함수(invalidateLayoutAndReload 같은 이름)를 거치는지 봅니다.
2. 그렇다면 대입이 일어나는 스레드를 호출처까지 따라가 확인합니다. PHPhotoLibraryChangeObserver, 네트워크 completion, OperationQueue 블록이면 백그라운드로 봅니다.
3. 같은 화면의 cellForItem, didSelect, sizeForItem이 범위 확인 없이 그 목록을 읽는지 확인합니다. 범위 밖이면 dequeue하지 않은 UICollectionViewCell()을 돌려주는 곳도 함께 지적합니다(COUNT-08).
4. 대입과 reload를 같은 main 블록 안으로 옮기는 수정을 제안하고, 셀 접근은 [safe:]로 바꾸라고 적습니다.

나쁜 예:

```swift
// v1 SBASelectablePhotoViewController.swift:316-322
func photoLibraryDidChange(_ changeInstance: PHChange) {
    guard let details = changeInstance.changeDetails(for: self.fetchResult) else { return }
    self.fetchResult = details.fetchResultAfterChanges   // 백그라운드에서 즉시 교체
    DispatchQueue.main.async { [weak self] in
        self?.collectionView.reloadData()               // 화면은 나중에
    }
}
```

고친 예:

```swift
func photoLibraryDidChange(_ changeInstance: PHChange) {
    DispatchQueue.main.async { [weak self] in
        guard let self,
              let details = changeInstance.changeDetails(for: self.fetchResult) else { return }
        self.fetchResult = details.fetchResultAfterChanges   // 교체와 reload를 같은 main 실행에서
        self.collectionView.reloadData()
    }
}
```

## COUNT-03 — indexPath나 index로 배열을 범위 확인 없이 읽음

화면이 넘겨준 indexPath.row, indexPath.item, previewItemAt index는 화면이 마지막으로 reload한 시점의 개수를 기준으로 합니다. 데이터가 먼저 줄었거나, numberOfItems가 count + 1처럼 다른 기준으로 개수를 셌거나, optional chaining(?[ ])이 nil만 막는데 범위까지 막는다고 오해하면 Index out of range로 종료됩니다. 빈 배열의 [0]이나 [count / 2]도 같은 종료입니다.

정적 규칙: COUNT-03, COUNT-04

확인 절차:

1. diff에서 `[indexPath.row]`, `[indexPath.item]`, previewItemAt의 `[index]`, `?[`, `[0]`, `[count / 2]`를 찾습니다.
2. 읽는 배열이 같은 함수 안에서 indexPath와 count를 비교한 뒤 읽히는지 봅니다. `guard let x = arr?[i]`는 범위를 확인하지 않는다는 점을 기준으로 삼습니다.
3. 같은 파일의 numberOfItems가 그 배열의 count를 그대로 돌려주는지 비교합니다. count + 1(+ 버튼 칸), isEmpty일 때 1, typing 행 추가처럼 기준이 다르면 마지막 칸에서 그 배열을 읽는 모든 delegate(sizeForItem, shouldSelect, didSelect)를 지적합니다.
4. 배열이 계산 프로퍼티이거나 ViewModel에서 직접 읽는 값이면, 데이터가 화면보다 먼저 줄어드는 이벤트(삭제, 나가기, reset, 다운로드 실패로 항목 제거)를 ViewModel에서 찾아 시나리오로 적습니다.
5. 빈 배열이 나올 수 있는 값(indexPathsForVisibleRows, visibleCells, 필터 결과)의 첫 칸이나 가운데 칸을 읽으면 isEmpty 확인을 요구합니다.

나쁜 예:

```swift
// UIKit SBUOpenChannelListViewController.swift:280
guard let channel = self.viewModel?.channelList[indexPath.row] else { return }

// UIKit SBUGroupChannelViewModel.swift:1126-1128
let indexPathsForStartingPoint = self.dataSource?.groupChannelViewModel(self, startingPointIndexPathsForChannel: channel)
let visibleRowCount = indexPathsForStartingPoint?.count ?? 0
let visibleCenterIdx = indexPathsForStartingPoint?[visibleRowCount / 2].row ?? 0   // [] 이면 종료
```

고친 예:

```swift
guard let channel = self.viewModel?.channelList[safe: indexPath.row] else { return }

if let indexPaths = indexPathsForStartingPoint, !indexPaths.isEmpty {
    let visibleCenterIdx = indexPaths[indexPaths.count / 2].row
    startingPoint = self.fullMessageList[safe: visibleCenterIdx]?.createdAt
}
```

## COUNT-06 — 한 목록의 index로 다른 목록을 읽거나 씀

A.enumerated()나 0..<A.count의 index로 B[index]를 읽거나 쓰면, 두 목록의 개수가 다를 때 Index out of range로 종료됩니다. 업로드 결과처럼 일부가 빠질 수 있는 목록이나, 중복을 합쳐 개수가 줄어드는 결과 배열에서 자주 생깁니다.

정적 규칙: COUNT-06

확인 절차:

1. diff에서 `for (i, x) in A.enumerated()`, `for i in A.indices`, `for i in 0..<A.count`를 찾고 본문에서 A가 아닌 배열의 `[i]`를 찾습니다.
2. 그 배열이 같은 함수 안에서 `Array(repeating:count: A.count)`나 `A.map`으로 만들어졌는지 봅니다. 그렇다면 통과입니다.
3. 아니라면 두 목록을 만드는 곳을 따라가 개수가 달라지는 경우(업로드 일부 실패, 중복 key 합치기, 필터)를 찾고, zip이나 indices.contains를 쓰도록 지적합니다.

나쁜 예:

```swift
// Chat MultipleFilesMessage.swift:166-169
for (index, uploadableFileInfo) in latestUploadableFileInfos.enumerated() {
    let copied = uploadableFileInfo.uploadedBinaryData.makeCodableCopy(decoder: decoder)
    messageParams.uploadableFileInfoList[index].uploadedBinaryData = copied
}
```

고친 예:

```swift
for (index, uploadableFileInfo) in zip(messageParams.uploadableFileInfoList.indices, latestUploadableFileInfos) {
    let copied = uploadableFileInfo.uploadedBinaryData.makeCodableCopy(decoder: decoder)
    messageParams.uploadableFileInfoList[index].uploadedBinaryData = copied
}
```

## COUNT-07 — 같은 값을 두 번 읽어 얻은 하한과 상한으로 닫힌 범위를 만듦

@Atomic이나 다른 스레드가 바꾸는 컬렉션에서 oldest와 latest를 따로 읽으면 두 값이 다른 시점의 사본에서 나옵니다. 그 사이 내용이 바뀌어 하한이 상한보다 커지면 Swift의 `a...b`가 precondition 실패로 종료됩니다.

정적 규칙: COUNT-07

확인 절차:

1. diff에서 `(x...y)`나 `x...y`로 범위를 만드는 줄을 찾고, x와 y를 대입한 줄을 거슬러 올라가 같은 프로퍼티를 따로 두 번 읽었는지 봅니다.
2. 그 프로퍼티가 @Atomic이거나 다른 큐에서 바뀌는지 선언과 쓰는 곳을 확인합니다.
3. 그렇다면 한 번만 읽은 지역 사본에서 두 값을 꺼내거나, 범위 대신 <= 비교를 쓰라고 지적합니다.

나쁜 예:

```swift
// Chat BaseMessageCollection.swift:1245-1250
guard let oldestMessageCreatedAt = self.cachedMessages.oldest?.createdAt,
      let latestMessageCreatedAt = self.cachedMessages.latest?.createdAt else {
    return true
}
if (oldestMessageCreatedAt...latestMessageCreatedAt).contains(message.createdAt) {
    return true
}
```

고친 예:

```swift
let snapshot = self.cachedMessages          // 한 번만 읽음
guard let oldest = snapshot.oldest?.createdAt,
      let latest = snapshot.latest?.createdAt else { return true }
if oldest <= message.createdAt && message.createdAt <= latest {
    return true
}
```

## COUNT-08 — cellForItemAt에서 dequeue하지 않은 UICollectionViewCell을 돌려줌

UICollectionView는 cellForItemAt이 돌려준 셀이 dequeue로 얻은 셀이 아니면 NSInternalInconsistencyException으로 종료합니다. 그래서 `return UICollectionViewCell()`은 그 분기에 닿는 순간 종료이고, 범위 확인 분기에 이 줄이 있으면 범위 확인이 오히려 종료 지점이 됩니다.

정적 규칙: COUNT-08

확인 절차:

1. diff의 UICollectionViewDataSource 구현에서 `return UICollectionViewCell()`과 `return UICollectionReusableView()`를 찾습니다.
2. 그 분기에 닿는 조건을 적습니다. dequeue 캐스팅 실패뿐이고 같은 identifier로 같은 클래스를 register했다면 닿지 않는 분기로 봅니다. 범위 확인이나 데이터 nil이면 numberOfItems가 같은 조건에서 0을 돌려주는지 확인합니다.
3. 닿을 수 있는 분기라면 등록한 fallback 셀을 dequeue해서 돌려주도록 지적합니다. 새로 추가하는 코드에는 닿지 않는 분기라도 같은 방식을 요구합니다.

나쁜 예:

```swift
// v1 SBAAttachmentFileCollectionView.swift:161-163
guard indexPath.row < attachmentFileInfos.count else {
    return UICollectionViewCell()
}
```

고친 예:

```swift
// v2 ConversationModule.List.swift:916-922
guard indexPath.item < self.fullMessageList.count else {
    let fallbackIdentifier = self.unknownMessageCellType?.sba_className ?? DefaultUnknownMessageCell.sba_className
    return collectionView.dequeueReusableCell(withReuseIdentifier: fallbackIdentifier, for: indexPath)
}
```

## COUNT-09 — reloadRows나 batch update 전에 화면 개수와 데이터 개수를 맞추지 않음

reloadRows, reloadItems, insertRows, deleteRows는 갱신 전후 개수가 UIKit이 계산한 값과 맞지 않으면 NSInternalInconsistencyException으로 종료합니다. 데이터가 reload 없이 바뀐 상태에서 셀 하나만 다시 그리거나, 서버 응답에 같은 항목이 두 번 들어와 삭제 개수가 맞지 않을 때 생깁니다.

정적 규칙: COUNT-09

확인 절차:

1. diff에서 reloadRows, reloadItems, insertRows, deleteRows, insertItems, deleteItems, performBatchUpdates 호출을 찾습니다.
2. 호출 직전에 tableView.numberOfRows(inSection:)나 numberOfItems(inSection:)와 데이터 개수를 비교하는지 봅니다. 없으면 그 데이터가 reload 없이 바뀌는 경로(COUNT-01 참고)가 있는지 찾아 함께 지적합니다.
3. insert나 delete할 indexPath를 서버 응답(changelog, 삭제 이벤트)에서 만든다면 같은 id가 두 번 들어와도 한 번만 반영하는지 확인합니다(uikit#903).
4. reloadData와 performBatchUpdates를 섞어 쓰는 화면이면, batch update 중간에 reloadData가 끼어들 수 있는 비동기 경로를 찾아 적습니다.

나쁜 예:

```swift
// UIKit UITableView+SBUIKit.swift:12-22
func sbu_reloadCell(_ cell: UITableViewCell?) {
    guard let cell = cell, let indexPath = self.indexPath(for: cell) else { return }
    guard let visibleIndexPaths = self.indexPathsForVisibleRows else { return }
    guard visibleIndexPaths.contains(indexPath) else { return }
    Thread.executeOnMain { [weak self] in
        self?.reloadRows(at: [indexPath], with: .none)
    }
}
```

고친 예:

```swift
func sbu_reloadCell(_ cell: UITableViewCell?) {
    Thread.executeOnMain { [weak self] in
        guard let self, let cell, let indexPath = self.indexPath(for: cell),
              self.indexPathsForVisibleRows?.contains(indexPath) == true else { return }
        // 데이터 개수가 화면과 다르면 부분 갱신 대신 전체 reload
        guard self.numberOfRows(inSection: indexPath.section) == self.dataSource?.tableView(self, numberOfRowsInSection: indexPath.section) else {
            self.reloadData(); return
        }
        self.reloadRows(at: [indexPath], with: .none)
    }
}
```

## COUNT-10 — 모든 채널 이벤트를 받는 delegate가 보고 있는 채널인지 거르지 않고 목록을 바꿈

SendbirdChat.addChannelDelegate는 사용자가 속한 모든 채널의 이벤트를 보냅니다. 한 채널의 멤버 목록 같은 화면이 channelURL을 비교하지 않고 이벤트마다 목록을 비우고 다시 받으면, 다른 채널의 입장과 퇴장만으로 목록이 계속 비었다 채워지고 그 사이 셀 요청이 범위를 넘어 종료됩니다.

정적 규칙: COUNT-10

확인 절차:

1. diff에서 addChannelDelegate를 부르는 클래스의 `func channel(_ channel: GroupChannel, userDidJoin user: User)` 같은 채널 이벤트 구현을 모두 찾습니다. 채널 목록 화면은 모든 채널을 다루므로 빼고 봅니다.
2. 각 메서드 첫 부분에 channelURL 비교가 있는지 봅니다. SBUBaseChannelSettingsViewModel.swift:118처럼 `guard self.channelURL == channel.channelURL`이 기준입니다.
3. 비교가 없고 본문이 목록을 비우거나 다시 받는다면, 목록을 비운 뒤 reload까지의 구간에 cellForRow가 범위 확인 없이 읽는지 함께 확인해 지적합니다.

나쁜 예:

```swift
// UIKit SBUUserListViewModel.swift:703-706
extension SBUUserListViewModel: GroupChannelDelegate {
    open func channel(_ channel: GroupChannel, userDidJoin user: User) {
        self.resetUserList(channel: channel)   // 다른 채널 이벤트에도 목록을 비움
    }
}
```

고친 예:

```swift
open func channel(_ channel: GroupChannel, userDidJoin user: User) {
    guard channel.channelURL == self.channel?.channelURL else { return }
    self.resetUserList(channel: channel)
}
```
