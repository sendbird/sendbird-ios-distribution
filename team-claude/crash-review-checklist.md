# iOS 크래시 리뷰 체크리스트

PR diff를 볼 때 아래 질문에 답합니다. 질문마다 규칙 id가 있고, 걸리면 그 id로 지적합니다.

## 여러 스레드가 모델 필드를 동시에 읽고 씀

- **AGENT-11** 백그라운드 완료 블록과 @MainActor 없는 async 메서드가 main에서만 바뀌는 화면 값(attachmentRules, channelURL, channelData)을 읽지 않습니까?
- **CORE-04** 목록 쿼리의 응답 처리에서 token, hasNext를 다 바꾼 뒤에 isLoading을 풀고, token은 잠금(@Atomic이나 직렬 큐) 안에서 읽고 씁니까?
- **CORE-08** 이 hash나 isEqual이 객체가 살아 있는 동안 바뀔 수 있는 필드를 쓰고 있지 않습니까?
- **FIELD-01** 로그 문자열에 채널 객체나 채널을 담은 값(결과, 배열, custom data)을 \(값)나 String(describing:), .description으로 넣고 있지 않습니까?
- **FIELD-02** 이 갱신 함수가 바꾸는 참조형 필드를 다른 스레드에서 읽거나 인코딩하는 곳이 있는데, 필드가 @Atomic이나 fieldLock 없이 그냥 var입니까?
- **FIELD-03** 딕셔너리나 SafeDictionary에서 꺼낸 객체의 String이나 class 필드를 그 자리에서 바꾸고 있지 않습니까?
- **FIELD-04** 직렬 큐나 actor로 순서를 지킨다고 적어 놓고, 실제로는 그 안에서 Task를 새로 만들어 본문을 큐 밖에서 돌리고 있지 않습니까?
- **FIELD-05** 다른 모듈(chat)이 소유한 모델의 String 필드를 다시 읽어 복사하거나 키로 쓰는데, 이미 가진 값을 쓸 수 있지 않습니까?
- **FIELD-06** 캐시 객체에 update(with:)를 부르거나 두 채널을 비교할 때, 같은 인스턴스인지 ===로 먼저 확인합니까?
- **FIELD-07** 이 모델은 다른 필드를 잠금으로 지키는데, 새로 더하거나 고치는 필드는 왜 그냥 var입니까?
- **FIELD-08** init 밖에서 매니저의 참조형 필드에 새 객체를 넣는데, 같은 필드를 다른 큐(요청 큐, 통계 Task, 상태 머신 큐)가 읽고 있지 않습니까?

## 공유 컬렉션과 전역 변수를 동시에 읽고 씀

- **CORE-07** 이 오류 처리가 지우거나 바꾸는 세션, 토큰, 저장소를 다른 SDK도 함께 쓰고 있다면, 그 SDK가 갱신 중 상태로 기다리게 되는지 확인했습니까?
- **DB-01** 이 DB 변경은 읽기와 쓰기가 한 database.sync 안에 있고, 트랜잭션이 defer로 COMMIT이나 ROLLBACK되며, 지우는 키가 0이나 빈 값이 될 수 없습니까?
- **SHARED-01** 같은 파일에서 고치는 static var가 있는데, 모든 읽기와 쓰기가 하나의 잠금 안에 있습니까?
- **SHARED-02** NSMapTable이나 NSMutable 컨테이너를 고치거나 순회하는 줄이 잠금 안에 있습니까?
- **SHARED-03** 이 매니저나 캐시의 컬렉션을 고치는 곳이 둘 이상의 스레드(응답 콜백, 이벤트, 메인)에서 불리는데 잠금이 없지 않습니까?
- **SHARED-04** lazy var로 만든 큐, 잠금, 세션, 중복 제거기를 처음 건드리는 곳이 서로 다른 스레드일 수 있지 않습니까?
- **SHARED-05** DispatchGroup이나 반복 로드의 콜백이 캡처한 지역 var를 고치는데, 콜백이 모두 같은 스레드에서 온다는 보장이 있습니까?
- **SHARED-06** @Atomic 컬렉션을 고칠 때 $name.atomicMutate 안에서 한 번에 고칩니까?
- **SHARED-07** Dictionary(uniqueKeysWithValues:)에 넘기는 키가 정말로 겹치지 않는다는 근거가 코드에 있습니까?
- **SHARED-08** @CodableUserDefault나 @UserDefault 프로퍼티를 여러 스레드에서 읽고 쓰거나, 반복문 안에서 여러 번 저장하고 있지 않습니까?
- **SHARED-09** 공개 API로 받은 Data, NSMutable 객체, 클로저를 복사하지 않고 SDK 상태에 그대로 저장하고 있지 않습니까?
- **SHARED-10** 이 콜백(타이머, 응답, delegate)이 바꾸는 상태를 평소에는 어느 큐가 바꾸고, 콜백도 그 큐로 넘긴 뒤 바꿉니까?
- **SHARED-11** description, ==, hash(into:)가 다른 큐나 잠금이 지키는 저장값을 읽고 있지 않습니까?

## Safe 컬렉션에 남은 잠금 밖 접근

- **SAFE-01** 큐나 잠금을 가진 스레드 안전 래퍼에서, 새로 더한 메서드나 프로토콜 구현이 내부 저장소를 queue.sync 밖에서 만지지 않습니까?
- **SAFE-02** SortedArray처럼 안에 큐가 있는 struct를 저장 프로퍼티로 들 때, 프로퍼티 자체를 @Atomic으로 감싸고 atomicMutate로 고칩니까?

## 콜백이나 continuation이 두 번 불림

- **CORE-03** 이 resume, retry, restart가 이전 실행이 아직 끝나지 않은 상태에서 불려도, 진행 중인 작업을 확인해 새 흐름을 만들지 않습니까?
- **TWICE-01** 감싼 callback이 성공, 실패, 타임아웃, 취소, 재시도 중 둘 이상의 길에서 불릴 수 있는데 withChecked*Continuation을 직접 쓰고 있지 않습니까?
- **TWICE-02** 이 함수에서 leave()를 부르는 모든 길이 그보다 먼저 enter()를 한 번씩 지났고, 한 작업이 leave()를 두 번 부를 수 없습니까?
- **TWICE-03** handler를 목록에 넣은 뒤 직접 부르는 분기가 있다면, 그 분기에서 목록에서도 빼고 있습니까?
- **TWICE-04** catch에서 부르는 completion이 do 안이나 다른 객체에서 이미 불렸을 수 있지 않습니까?
- **TWICE-05** 재시도 분기가 받은 completion을 같은 함수에 다시 넘기면서 guard나 타이머를 새로 만들고 있지 않습니까?
- **TWICE-06** 이 요청이 끝나는 길(응답, 타이머, 취소, clear, 재인증)을 모두 적었을 때, completion을 부르는 길이 둘 이상인데 한 번만 통과시키는 장치가 있습니까?

## 큐끼리 서로 기다리거나 메인 스레드가 오래 막힘

- **AGENT-09** 하나뿐인 사건 루프, 같은 key를 쓰는 큐 항목, 인증 결과 반환 경로가 네트워크 응답을 기다리는 동안 다른 대화의 사건이나 같은 대화의 전송을 막지 않습니까?
- **CORE-02** 이 재시도 경로는 다른 재시도 경로와 같은 backoff와 최대 횟수를 거칩니까? 같은 오류가 계속 와도 끝나는 조건이 있습니까?
- **DONE-01** 이 함수에서 completion을 부르지 않고 끝나는 길(취소, guard return, delegate nil, 시간 제한)이 있다면, 그 길에서도 completion과 isRefreshing, isLoading, 잠금 같은 진행 중 표시가 한 번 풀립니까?
- **LOCK-01** 이 wait나 sync가 도는 스레드가 메인이거나, 기다리는 작업의 completion이 같은 큐를 거치지 않습니까?
- **LOCK-02** 이 sync 블록 안에서 부르는 함수나 클로저가 같은 큐를 다시 sync로 기다리지 않습니까?
- **LOCK-03** 이 sync 블록 안에서 다른 큐나 잠금을 잡는 코드를 부르고, 반대 순서로 잡는 경로가 다른 곳에 없습니까?
- **LOCK-04** 이 조회나 썸네일 생성이 셀 구성, 전송, connect처럼 메인에서 도는 경로에서 불리지 않습니까?
- **LOCK-05** 이 호출이 SDK 초기화, connect, 포그라운드 복귀처럼 메인에서 도는 경로에 있고, 그 시간이 다른 작업(캐시 초기화, DNS, 심볼 해석)에 좌우되지 않습니까?
- **LOCK-06** 새 UITextView가 iOS 16에서 TextKit1을 쓰도록 만들어지고, typingAttributes를 레이아웃 콜백에서 매번 설정하지 않습니까?
- **LOCK-07** 이 갱신이 메시지 수, 글자 수, 토큰 수만큼 반복될 때 메인에서 표 전체 reload나 전체 복사를 하지 않고, 셀이 자기 자신을 조건 없이 다시 reload하지 않습니까?
- **LOCK-08** 이 동기화가 실패, 취소, stop 경로에서도 다음 단계나 완료 통지로 이어집니까?
- **LOCK-09** 로그 경로에서 DateFormatter, NumberFormatter, JSONEncoder를 로그 한 줄마다 새로 만들거나, 레벨 확인 전에 메시지 문자열을 만들고 있지 않습니까?
- **PAGE-01** 이 페이지 반복은 지나온 token 집합이나 페이지 수 상한이 있고, 새 결과가 없거나 기준 값(token, 시각)이 바뀌지 않으면 멈춥니까?
- **VIEW-08** try()로 잡은 잠금을 쥔 채, 그 함수 자신이나 응답 처리 함수를 거쳐 같은 함수를 다시 부르는 길이 없습니까?

## 이미 해제됐거나 교체 중인 객체를 씀

- **AGENT-06** 런처를 열고 닫거나 뗄 때, 애니메이션 guard가 요청을 버리는 경우에도 소켓 연결, 버튼 상태, superview 제거, 사용자별 상태가 같은 결론으로 맞춰집니까?
- **AGENT-08** 싱글턴이나 static으로 둔 tracker, HUD, 타이머를 화면이 시작하고 정리할 때, 그 자원을 시작한 화면만 정리하고 시작한 화면이 사라져도 반드시 정리됩니까?
- **AGENT-10** 세션이나 사용자를 바꾸는 처리에서 취소할 작업의 범위를 await 전에 옛 세션 기준으로 정하고, 취소된 작업이 진행 중 상태를 닫는 입력을 돌려줍니까?
- **CORE-01** 이 Operation이 isFinished를 true로 바꾸는 모든 길이 큐가 start한 뒤에만 지나가고, 상태와 실행 시도 표시를 바꾸는 코드가 한 잠금 안에 있습니까?
- **CORE-10** 이 쓰기의 대상 파일이 쓰려는 Data를 읽어 온 파일과 같을 수 있습니까? 같다면 건너뛰거나 .atomic으로 새 파일에 씁니까?
- **DB-02** DB 핸들을 닫는 코드가 같은 잠금 안에서 저장한 포인터를 nil로 비웁니까? 닫은 뒤 같은 객체를 쓰는 경로가 다시 열고 쓰도록 되어 있습니까?
- **LIFE-01** 이 응답 처리나 미룬 정리 작업이 로그아웃이나 다른 사용자 connect 뒤에 실행돼도, 요청 때의 사용자(또는 그때 잡은 매니저)와 지금 것을 비교해 다르면 아무것도 쓰지 않습니까?
- **TEAR-01** unowned 대상이 이 객체보다 먼저 해제될 수 있는 경로(다시 초기화, 로그아웃, 교체)가 정말 없습니까?
- **TEAR-02** deinit에서 예약한 비동기 작업이 self나 self의 필드를 쓰지 않습니까?
- **TEAR-03** 세션을 무효화하기 전에 작업을 취소하고 새 세션으로 바꾸며, 요청을 만드는 쪽이 잠금 안에서 세션을 한 번만 읽습니까?
- **TEAR-04** cancel한 monitor, timer, stream을 같은 객체로 다시 start하지 않습니까?
- **TEAR-05** 이 대입으로 버려지는 옛 객체를 다른 스레드가 쓰고 있을 수 있는데, 잠금 없이 바꾸거나 멈추지 않고 놓고 있지 않습니까?
- **TEAR-06** 공유 UserDefaults에 KVO를 붙이지 않고, 붙였다면 해제 전에 반드시 뗍니까?
- **TEAR-07** dispose나 종료 상태를 바꾸는 큐와 그 상태를 확인하고 작업을 이어 가는 큐가 같습니까?
- **TEAR-08** 이 변경으로 initialize나 setupLocalCache가 다시 불릴 때 옛 의존 객체와 DB를 쓰는 작업이 남아 있지 않고, 설정이 같으면 다시 만들지 않습니까?
- **TEAR-09** 엔진의 start, stop, listen 처리, 타이머 콜백이 모두 같은 actor나 직렬 큐에서 돌고, 재연결 때 이전 작업을 정리한 뒤 새 작업을 시작합니까?
- **TEAR-10** 타이머 핸들러가 self를 weak로 잡고, 만료된 timer 파라미터를 다시 쓰지 않습니까?
- **VIEW-06** 컬렉션을 새로 만들어 넣기 전에 이전 컬렉션을 dispose하고, 결과 핸들러와 delegate 콜백이 지금 컬렉션인지(===) 확인합니까?

## 데이터 개수와 화면이 아는 개수가 어긋남

- **AGENT-07** 스트리밍 중에 도착한 채널 갱신, 채널 삭제, 메시지 삭제 이벤트가 버려지지 않고 스트림이 끝난 뒤 반영되며, 지운 메시지의 스트림도 함께 끝납니까?
- **CORE-09** 이 응답 결과를 DB와 목록에 넣기 전에, 요청을 보낸 뒤 들어온 삭제나 더 새로운 수정(updated_at)을 걸러 냅니까?
- **COUNT-01** numberOfItems와 셀이 읽는 목록이 reloadData 직전에만 바뀌는 저장 snapshot인지, 아니면 데이터 계층이 언제든 바꿀 수 있는 값인지, 그리고 이 diff에 개수를 바꾸면서 reload를 미루거나 건너뛰는 분기가 있는지 확인했나요?
- **COUNT-02** 목록 데이터를 바꾸는 줄과 reloadData가 같은 main 실행 안에 있나요, 아니면 reload만 main.async나 갱신 도우미로 미뤄지나요?
- **COUNT-03** indexPath나 index로 배열을 읽는 곳마다 [safe:]나 count 비교가 있고, numberOfItems가 센 기준(+ 버튼 칸, typing 행 포함 여부)과 같은 기준으로 읽나요?
- **COUNT-06** 반복하는 목록과 index로 읽거나 쓰는 목록이 다르다면, 두 개수가 늘 같다는 근거(같은 count로 만든 배열, map 결과)가 코드에 있나요?
- **COUNT-07** 범위 `a...b`의 두 끝이 같은 사본에서 나왔고, 하한이 상한보다 클 수 없다는 근거가 있나요?
- **COUNT-08** cellForItemAt의 모든 return이 dequeueReusableCell로 얻은 셀을 돌려주나요?
- **COUNT-09** 부분 갱신(reloadRows, insertRows, deleteRows, performBatchUpdates)을 부르기 전에 데이터 개수와 numberOfRows(inSection:)가 같은지 확인하고, 서버 응답의 중복 항목을 걸렀나요?
- **COUNT-10** 채널 delegate 메서드가 이벤트의 channelURL이 이 화면의 채널과 같은지 먼저 확인하나요?

## 메인 스레드 밖에서 UI를 고치거나 준비 안 된 뷰를 씀

- **UI-01** Mirror 순회에서 property wrapper(LayoutSlot, InjectableLayoutSlot) 확인이 NSObject 캐스팅보다 먼저 오고, 초기화 도중 nil일 수 있는 값을 건너뛰나요?
- **UI-02** Task 안에서 부르는 completion이 메인(또는 공개 API가 약속한 serviceQueue)으로 넘어간 뒤 불리나요?
- **UI-03** SDK 화면이 고객 앱 소유의 navigation controller 상태(pop 제스처 delegate, isModalInPresentation)를 바꾼다면 화면을 떠날 때 원래 값으로 되돌리나요?
- **UI-04** @Published 값을 바꾸는 공개 함수가 메인에서만 바꾸도록 스레드를 맞추나요?
- **UI-05** 다른 뷰를 기준으로 constraint를 거는 줄이 그 뷰를 addSubview한 뒤에 오나요?
- **UI-06** Operation 블록 안에서 delegate 호출, reloadData, 뷰 속성 변경이 모두 메인으로 넘어간 뒤 일어나나요?
- **UI-07** 이 diff가 추가하거나 바꾼 공개 함수와 SDK 콜백 처리부가 UI나 화면용 목록을 바꾼다면, 메인이 아닐 때 메인으로 넘기는 코드가 첫 부분에 있나요?
- **UI-08** 키보드, 입력 모드, navigation bar 처리처럼 나중에 불리는 코드가 쓰는 프로퍼티와 뷰가 그 시점에 반드시 만들어져 있고, 모드가 바뀌는 도중에 다른 곳에서 같은 상태를 쓰지 않나요?

## 서버나 사용자 값을 검사하지 않고 씀

- **AGENT-01** 선택 화면에 넘기는 종류 목록이 메뉴를 보이게 한 조건과 같은 설정으로 만들어지고, 목록이 비거나 Info.plist 사용 설명 키가 없을 때 선택 화면을 열지 않습니까?
- **AGENT-02** String(format:)에 넘기는 형식 문자열이 고객이 바꿀 수 있는 공개 문구라면, 지정자 종류와 개수를 기본 문구와 비교한 뒤에 씁니까?
- **AGENT-04** addTarget이나 #selector로 연결한 함수의 sender 타입이 실제로 이벤트를 보내는 객체 타입과 같습니까?
- **AGENT-12** 공개 설정이나 서버 응답에서 온 정수에 더하거나 빼거나 곱하기 전에 범위를 맞추거나 ReportingOverflow를 씁니까?
- **CORE-05** 두 목록의 항목을 짝짓는 키(파일 이름, 표시 이름, key)가 목록 안에서 겹칠 수 없다는 근거가 있습니까? 없다면 index나 고유 id로 짝짓습니까?
- **CORE-06** didReceive data에서 받은 조각을 이어 붙이고, 완료 delegate에서 전체를 한 번에 decode합니까?
- **INPUT-01** 이 Dictionary(uniqueKeysWithValues:)의 키 목록이 중복 없음을 코드로 보장하나요(DB UNIQUE 열, Set에서 온 값, 앞에서 중복 제거)?
- **INPUT-02** UInt(...)로 바꾸는 값이 음수가 될 수 없음을 보장하나요? 아니면 UInt(clamping:)이나 UInt(exactly:)를 써야 하지 않나요?
- **INPUT-03** Int(...)나 Int64(...)로 바꾸는 부동소수 값이 고객 입력이나 서버 값에서 오나요? 그렇다면 isFinite와 범위를 먼저 확인하나요?
- **INPUT-04** Task.sleep에 넘기는 초 값이 서버나 설정에서 오나요? 오는 경로에 상한이 있나요?
- **INPUT-05** 반복 범위를 정한 배열과 첨자로 읽는 배열이 늘 같은 길이인가요? 한쪽만 조건부로 채우지 않나요?
- **INPUT-06** [0]으로 읽는 배열이 서버나 다른 클라이언트가 만든 값인가요? 바로 위에서 그 배열 자체의 비어 있음을 확인하나요?
- **INPUT-07** 개수로 계산한 인덱스로 읽기 전에 배열이 비어 있지 않음을 확인하나요?
- **INPUT-08** JSONSerialization.data(withJSONObject:)에 넣는 값이 [String: Any]에서 꺼낸 Any인가요? 그렇다면 isValidJSONObject를 먼저 확인하나요?
- **INPUT-09** sqlite3_bind_*의 마지막 인자가 SQLITE_TRANSIENT인가요?
- **INPUT-10** 0...count 순회가 정말 count+1번 돌아야 하나요?
- **INPUT-11** 이 !는 값이 절대 비지 않는다는 것을 같은 줄 안에서 보장하나요? 앞에서 확인한 값을 다시 읽고 있지 않나요?
- **INPUT-13** UInt 값을 빼는 식이 0 아래로 내려가지 않음을 같은 잠금 안에서 보장하나요?
- **INPUT-14** 고정 위치로 끼워 넣는 스택에 그 위치 앞의 뷰가 모두 있다고 보장하나요? 고객이 nil로 둘 수 있는 Optional 버튼이 앞에 있지 않나요?
- **INPUT-16** remove(at:)로 지울 인덱스 목록에 같은 값이 두 번 들어갈 수 없나요?
- **INPUT-17** guard가 실패할 때도 dequeue한 셀을 돌려주나요?
- **INPUT-18** URLSession delegate를 새로 채택하거나 나눌 때 didCompleteWithError 구현이 남아 있나요?
- **INPUT-19** 닫힌 범위의 시작이 끝보다 크지 않음을 코드가 보장하나요? 아니면 ClosedRange.createRange를 거치나요?
- **INPUT-20** 이 나눗셈의 분모가 서버나 이미지에서 온 값인가요? 0과 NaN을 먼저 걸러 내나요?
- **INPUT-21** 마크다운 변환에서 URL 생성, NSRange 계산, 정규식 매치 결과를 실패 없이 쓴다고 가정하지 않나요?
- **INPUT-22** 캐시나 UserDefaults에 저장되는 Codable 모델에 필수 필드를 새로 더했나요?
- **INPUT-23** 이미지 처리 분기를 MIME 문자열이 아니라 실제 데이터 형식으로 정하나요?
- **INPUT-24** 해석용 DateFormatter에 en_US_POSIX locale과 고정 시간대를 넣었나요? 해석 실패를 처리하나요?
- **NUM-01** UInt 값을 Int(...)로 바꾸는 곳에서 값이 Int.max를 넘을 수 없다는 근거가 있습니까?
- **NUM-02** Double(64비트 정수.max)를 상한으로 쓴 뒤 다시 정수로 바꾸고 있지 않습니까?
- **NUM-03** 시간 값을 정수로 바꾸기 전에 isFinite와 상한을 확인합니까? 값이 공개 API나 서버에서 옵니까?
- **NUM-04** 고객이 바꿀 수 있는 Int 값을 UInt로 바꾸거나 더하기 전에 범위를 확인합니까?
- **NUM-05** 저장된 문자열에서 읽은 숫자를 곱하거나 더하기 전에 범위를 확인합니까?
- **NUM-06** 문자열에서 읽은 숫자를 크기, 비율, constraint 값으로 쓰기 전에 isFinite와 범위를 확인합니까?
- **QUERY-01** percentEncodedQuery나 percentEncodedQueryItems에 넣는 모든 값이 이 자리에서 인코딩됐다는 것이 코드로 보입니까?
- **RANGE-01** count - 1로 범위를 만들 때 빈 값을 먼저 거릅니까? String.count 대신 UTF-16 길이를 씁니까?
- **RANGE-02** 문자열을 치환한 뒤 속성을 붙이는 범위가 치환 뒤 길이로 다시 계산됐습니까?
- **VIEW-02** range(of:) 결과나 저장해 둔 NSRange를 치환, 속성 조회, 선택 범위에 넣기 전에 NSNotFound가 아니고 지금 본문 길이 안에 있는지 확인합니까?
- **VIEW-05** UIGraphicsBeginImageContext에 넘기는 크기가 0일 수 없음을 바로 앞에서 확인하거나, UIGraphicsImageRenderer를 씁니까?

## 긴 입력에서 깊은 재귀와 지연

- **RECUR-01** 이 재귀의 깊이가 입력 길이나 중첩 단계에 비례하나요? 비례한다면 상한이나 반복문 전환이 있나요?

## 복사에 실패하면 fatalError로 종료

- **COPY-01** 실패할 수 있는 작업(디코딩, 복사, 파일 읽기)의 catch나 guard else에서 fatalError로 끝내지 않나요? 새로 부르는 makeCodableCopy가 Optional 판인가요?

## 메모리를 너무 많이 쓰거나 객체가 해제되지 않음

- **AGENT-05** 서버, 중간 장비, 기기 DB에서 오는 데이터를 모으는 버퍼나 조회에 바이트 수나 행 수의 상한이 있고, 넘으면 오류로 끝납니까?
- **LAYOUT-01** layoutSubviews나 viewDidLayoutSubviews 안에서 constraint를 새로 만들고 있지 않습니까?
- **LIFE-02** 이 append나 register가 화면이나 요청마다 불린다면, 그 화면이 닫히거나 요청이 끝날 때, 그리고 로그아웃 때 같은 항목을 빼는 코드가 있습니까?
- **MEM-01** 이 diff에서 새로 저장하는 parent, delegate, Main, ViewController 참조나 CADisplayLink, Timer의 target이 그 객체를 소유한 쪽을 strong으로 잡고 있지 않습니까?
- **MEM-02** handler, callback, on* 프로퍼티에 넣는 클로저가 그 프로퍼티를 가진 객체나, 그 객체를 하위 뷰로 들고 있는 self를 weak 없이 캡처하지 않습니까?
- **MEM-04** 이 diff가 함수 안이나 기본 인자에서 URLSession(configuration:)을 만든다면, 공유 세션을 쓰거나 끝난 뒤 finishTasksAndInvalidate를 부릅니까?
- **MEM-05** 받은 이미지나 GIF를 표시 크기로 줄여 디코드합니까, 그리고 크기 상한을 둔 캐시에 바이트 수를 cost로 넘깁니까?
- **MEM-08** 이 diff가 첨부 파일이나 영상을 Data로 통째로 읽거나 같은 body를 두 번 만들지 않습니까, 그리고 decode나 copy처럼 자주 지나는 경로에서 파일을 읽지 않습니까?
- **MEM-11** 로그 함수가 메시지를 @autoclosure로 받습니까, 그리고 이 diff의 로그 호출이 응답 전체나 명령 전체를 직렬화하지 않습니까?
- **MEM-12** actor에서 저장 프로퍼티(타이머, Task)를 바꾸기 전에 await가 있지 않습니까, 그리고 시작보다 멈춤이 먼저 와도, 중간에 빠져나가도 정리가 실행됩니까?
- **MEM-14** 이 diff가 메시지나 채널 같은 모델 객체(inMemoryUserInfo, associated object, 메시지 키 사전)에 UIView나 UIImage를 저장하지 않습니까?
- **MEM-17** 프로세스 내내 사는 저장소(static, shared, UserDefaults)에 더하는 코드라면 개수 상한이나 삭제 경로가 있고, 읽고 합쳐 쓰는 동작이 한 잠금 안에 있습니까?
- **MEM-20** layoutSubviews나 layout 콜백 안에서 constraint를 새로 만들거나 activate하는데, 값이 같을 때 건너뛰는 조건이 있습니까?
- **VIEW-03** 메시지나 템플릿 안의 개수(표 칸, 캐러셀 항목, 참조 수)만큼 뷰나 복사본을 만드는 곳에 상한이나 보이는 것만 만드는 처리가 있습니까?

## 배포 구성, ABI, 빌드 도구가 맞지 않음

- **ABI-01** 이 diff가 한 scope에 async let을 둘 넘게 두지 않습니까? 오류를 던지지 않는 `async let x: Void`도 포함합니다.
- **ABI-02** 이 diff가 공개 클래스의 메서드를 클래스 본체와 extension 사이에서 옮기거나, deprecated overload를 extension에 새로 둡니까? 그렇다면 다른 SDK 바이너리(UIKit, AIAgent)로 부르는 확인을 했습니까?
- **ABI-03** 이 diff가 공개 타입, 메서드, @objc 이름, Codable 키를 지우거나 다른 모듈로 옮깁니까? 그렇다면 ABI 검사 결과와 이전 버전 UIKit으로 실행한 결과가 PR에 있습니까?
- **ABI-04** 이 diff가 Chat의 새 공개 API나 바뀐 동작에 기대는데 Base.xcconfig의 SENDBIRD_CHAT_SDK_VERSION은 그대로입니까?
- **ABI-05** 이 diff가 Package.swift, podspec, project.yml의 의존이나 product 종류를 바꿉니까? 그렇다면 다른 Sendbird 패키지와 함께 넣은 앱으로 실행한 결과가 있습니까?
- **ABI-06** 이 diff가 URLSession 생성, delegate, 세션 교체를 바꾼다면, URLSession을 swizzle하는 SDK(Firebase Performance)가 있는 앱에서 돌려 봤습니까?
- **ABI-07** linkage(static, dynamic)나 library evolution 설정을 바꾸는 PR에서 하위 Pod와 소비자 앱 실행까지 확인했습니까?
- **VIEW-01** 의존성 revision이나 버전을 고정한 줄이 그 의존성에서 크래시 수정을 머지한 커밋보다 앞에 머물러 있지 않습니까?
- **VIEW-04** C나 C++ 소스를 함께 빌드하는 타깃의 Release 설정에 NDEBUG가 들어 있습니까?
- **VIEW-07** UIKit 뷰에서 문서에 없는 키를 value(forKey:)나 setValue(_:forKey:)로 읽거나 쓰지 않습니까?

## 원인을 찾지 못하고 닫은 크래시

- **OPS-01** 크래시 티켓에 기호화된 원본 크래시 리포트, Exception Type과 Codes, 실제로 resolve된 SDK 버전 파일이 모두 있습니까?
- **OPS-02** 이 diff가 빌드 스크립트나 Release 빌드 설정(DEBUG_INFORMATION_FORMAT, STRIP_STYLE, BUILD_LIBRARY_FOR_DISTRIBUTION)을 바꾼다면, 배포물에 dSYM이 들어가고 UUID가 맞는지 확인했습니까?
- **OPS-03** 「버전을 올려 해결」로 닫으려는 크래시에 어느 PR이 고쳤는지, 그 PR 전후로 재현이 달라지는지가 적혀 있습니까?
- **OPS-04** 크래시 티켓에 첫 비 Apple 프레임이 어느 바이너리인지와 직전 SDK 호출, 앱에 있는 브리지와 swizzle하는 SDK 목록이 적혀 있습니까?
- **OPS-05** 닫는 크래시 티켓에 크래시 서명(함수와 exception), 추정 유형과 근거, 같은 서명의 이전 티켓 링크가 있습니까?
- **OPS-06** QA가 올린 크래시 티켓에 기기의 원본 크래시 리포트와 verbose SDK 로그, 재현 순서가 있고, 재현되는 건이면 자동 재현 테스트가 계획되어 있습니까?

## 크래시 아님

- **HYG-01** SDK 소스에 print를 새로 넣지 않았나요?
- **HYG-02** 로그에 보간한 객체의 description이 토큰이나 세션 키를 가리나요?
- **HYG-03** 만든 클로저를 실제로 부르거나 넘기나요?
- **HYG-04** cancel하는 task 속성에 실제 요청 task를 넣는 곳이 있나요?
- **HYG-05** 완료 표시(markReady, leave, resume, signal)를 맡은 defer가 모든 return보다 앞에 있나요?
- **HYG-06** C API가 돌려준 메모리를 해제할 책임이 호출자에게 있으면 free(또는 해당 해제 함수)를 부릅니까?
