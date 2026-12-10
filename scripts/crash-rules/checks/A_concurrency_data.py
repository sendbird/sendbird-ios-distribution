# -*- coding: utf-8 -*-
# 묶음 A: 모델 필드 동시 접근(field), 공유 상태 동시 접근(shared), Safe 컬렉션 잠금 누락(new:unsafe-collection).
import re
from sdk_paths import read_source  # BOM을 보고 소스를 읽는다

# ---------------------------------------------------------------------------
# 공통 도우미
# ---------------------------------------------------------------------------

# 이 코드베이스에서 프로퍼티를 지키는 래퍼 이름
WRAP = r"@(Atomic|InternalAtomic|SBUAtomic|SBAAtomic|MainActor|UserDefault|CodableUserDefault)\b"
# 블록 앞에 오면 그 블록 안은 잠금이나 직렬 큐 안이라고 보는 호출
# 직렬 큐와 main 큐의 `asyncAfter`도 `async`처럼 같은 큐에서 돈다 (chat-ios #1891, ai-agent-ios #1077 Damon 리뷰).
SYNC_OPEN = re.compile(
    r"(\.sync\b|\bsync\s*\(|\.blockingAsync\b|\.withLock\b|\bwithLock\b|\bwithFieldLock\b|\.atomicMutate\b|\batomicMutate\b"
    r"|\.mutate\s*\(|\.performAndWait\b|flags:\s*\.barrier|\bMainActor\.run\b|\bMainActor\.assumeIsolated\b"
    r"|\bDispatchQueue\.main\.(a?sync|asyncAfter)\b|\bOperationQueue\.main\.addOperation\b"
    r"|[qQ]ueue\w*\s*\??\.(async|asyncAfter|addOperation)\b)[^{]*$")
TYPE_OPEN = re.compile(r"\b(class|struct|enum|extension|actor|protocol)\b[^{]*$")
FUNC_OPEN = re.compile(r"(\bfunc\b|\binit\s*[?!]?\s*(<[^>]*>)?\s*\(|\bdeinit\b|\bsubscript\b|\bget\b|\bset\b|\bdidSet\b|\bwillSet\b|\bvar\b[^=]*:)[^{]*$")
CTRL_OPEN = re.compile(r"^\s*(\}\s*)?(if|guard|for|while|switch|else|do|catch|repeat|defer|case|default)\b")
# Task { … }와 Task.detached { … }. 안의 코드는 바깥 큐나 잠금이 끝난 뒤 다른 스레드에서 돈다.
# `Task.init { … }`과 `Task<Void, Never>.init { … }`도 같다 (chat-ios #1891 Kai 리뷰).
TASK_OPEN = re.compile(r"\bTask\s*(<[^>{]*>)?\s*(\.(detached|init))?\s*(<[^>{]*>)?\s*(\([^{]*\))?\s*$")
LOCK_CALL = re.compile(r"\b\w*([lL]ock|[mM]utex)\w*\.lock\(\)")
UNLOCK_CALL = re.compile(r"\.unlock\(\)")
VALUE_TYPES = {"Int", "Int8", "Int16", "Int32", "Int64", "UInt", "UInt8", "UInt16", "UInt32", "UInt64",
               "Bool", "Double", "Float", "CGFloat", "TimeInterval", "NSInteger", "CFTimeInterval",
               "NSRange", "CGRect", "CGSize", "CGPoint", "Date"}


# 타입 본문 블록의 종류. type_actor_ext(같은 파일 actor의 extension)와 type_global(직접 만든 global actor 타입)은 자기 저장소에만
# 격리로 친다.
TYPE_KINDS = ("type", "type_main", "type_actor", "type_actor_ext", "type_global")

class Blocks:
    """줄마다 열린 블록 종류를 추적한다. code는 주석과 문자열을 지운 줄 목록."""

    def __init__(self, code):
        self.code = code
        self.start = []    # 줄 시작 시점의 스택 사본
        self.events = []   # 줄 안의 (열, "push", kind) / (열, "pop")
        self.locked = []   # 줄이 lock()과 unlock() 사이인지
        self.lock_depth = []  # 가장 안쪽 lock()을 부른 곳의 블록 깊이. 잠금 밖이면 None
        self.hstart = []   # 줄 시작 시점에 열린 블록의 머리 사본
        self.hevents = []  # 줄 안의 (열, "push", 머리) / (열, "pop", None)
        stack, heads, lock_depths = [], [], []
        prev = ""
        # `attributes: .concurrent`로 만든 큐의 일반 async, sync 블록은 동시에 돌 수 있어 보호가 아니다
        # (ai-agent-ios #1078 Codex 리뷰). 같은 파일에 같은 이름의 큐가 여럿이면 쓰는 자리를 감싼 가장 안쪽 블록의 선언을
        # 따른다 (chat-ios #1891, uikit-ios #1535 Damon 리뷰).
        joined = "\n".join(code)
        self.joined = joined
        # 같은 파일에 선언한 actor의 extension도 그 actor의 본문이다. extension의 메서드도 actor에 격리된다
        # (ai-agent-ios #1078 Codex 리뷰, v2 StatsService.swift).
        # actor와 다른 타입은 바깥 타입까지 붙인 전체 경로로 구분한다. `A.Store`가 actor여도 `extension B.Store`는 격리가 아니고,
        # `Other.Stats` struct가 있어도 `extension Stats`는 actor Stats의 본문이다 (uikit-ios #1535, ai-agent-ios #1078 Damon 리뷰).
        decls = {"actor": set(), "other": set()}
        for k, line in enumerate(code):
            for m in re.finditer(r"\b(class|struct|enum|actor)\s+(?!func\b|var\b|let\b|subscript\b)(\w+)", line):
                outer = _owner_type(code, k)
                decls["actor" if m.group(1) == "actor" else "other"].add(f"{outer}.{m.group(2)}" if outer else m.group(2))
        self.actor_names = decls["actor"] - decls["other"]
        self.offsets = [0]
        for line in code:
            self.offsets.append(self.offsets[-1] + len(line) + 1)
        pairs, opened = [], []
        for k, ch in enumerate(joined):
            if ch == "{":
                opened.append(k)
            elif ch == "}" and opened:
                pairs.append((opened.pop(), k))
        # 타입과 extension 본문 범위 (이름의 마지막 부분, 여는 자리, 닫는 자리). extension 안에서 쓰는 큐는 extension이 늘리는
        # 타입에 선언한 큐다 (auth-ios #234, ai-agent-ios #1077, #1078 Damon 리뷰).
        close = dict(pairs)
        self.pairs = pairs
        self.close = close
        self.type_spans = []
        # 같은 파일의 `class C: A`에서 C의 부모 A. C 안에서 부르는 큐가 C에 없으면 A에 선언한 큐다
        # (sendbird-ios-distribution #151 Damon 리뷰).
        self.supers = {}
        # 이름은 바깥 타입까지 붙인 전체 경로다. A.State와 B.State를 한 타입으로 보지 않는다 (desk-ios #107 Damon 리뷰).
        for m in re.finditer(r"\b(class|struct|enum|actor|extension)\s+(?!func\b|var\b|let\b)([\w.]+)"
                             r"(?:\s*<[^>{]*>)?(?:\s*:\s*([\w.]+))?[^{;]*\{", joined):
            o = m.end() - 1
            parent = self._type_at(o)
            name = (parent + "." if parent else "") + m.group(2)
            self.type_spans.append((name, o, close.get(o, len(joined))))
            if m.group(1) == "class" and m.group(3):
                self.supers[name] = m.group(3)
        self.queues = []  # (이름, 감싼 블록의 여는 자리, 닫는 자리, concurrent인지, 선언한 타입, 선언 첫 줄, 선언 끝 줄)
        for m in re.finditer(r"\b(?:let|var)\s+(\w+)\s*(?::[^=\n]*)?=\s*DispatchQueue\s*\(((?:[^()]|\([^()]*\))*)\)", joined):
            enc = [p for p in pairs if p[0] < m.start() < p[1]]
            o, c = max(enc) if enc else (-1, len(joined))
            self.queues.append((m.group(1), o, c, bool(re.search(r"\battributes:\s*(?:\[[^\]]*)?\.concurrent\b", m.group(2))),
                                self._type_at(m.start()), joined.count("\n", 0, m.start()) + 1,
                                joined.count("\n", 0, m.end()) + 1))
        # 같은 파일에서 `DispatchQueue(label:)`로 만든 큐 이름. `lockQ`처럼 이름에 queue가 없어도 그 큐의 async는
        # 같은 큐에서 돈다 (desk-ios #107 Damon 리뷰).
        self.queue_names = {q[0] for q in self.queues}
        # 직렬로 설정한 OperationQueue 이름. 기본 OperationQueue()는 여러 작업을 동시에 돌려 `addOperation` 블록이 보호가 아니다
        # (ios-toolbox #26 Kai 리뷰). 큐에 바로 `maxConcurrentOperationCount = 1`을 대입하거나, 초기화 클로저 안에서 설정한 큐만 직렬이다.
        self.serial_ops = {m.group(1) for m in re.finditer(r"\b(\w+)\s*\.\s*maxConcurrentOperationCount\s*=\s*1\b", joined)}
        for m in re.finditer(r"\b(?:let|var)\s+(\w+)[^=\n{]*=\s*\{", joined):
            body = joined[m.end() - 1:close.get(m.end() - 1, m.end())]
            if re.search(r"\bmaxConcurrentOperationCount\s*=\s*1\b", body):
                self.serial_ops.add(m.group(1))
        # `OperationQueue.main`은 메인 스레드에서 하나씩 돌리는 직렬 큐라, 그 큐를 받아 둔 이름도 직렬이다 (uikit-ios #1535 Damon 리뷰).
        # 이름으로만 찾으므로 파일 안에서 그 이름이 이 선언 하나뿐일 때만 직렬로 본다. 다른 타입의 같은 이름 선언, 다시 대입,
        # 같은 이름의 매개변수가 있으면 어느 큐인지 모르므로 직렬로 보지 않는다 (ios-toolbox #28 Kai 리뷰, chat-ios #1891 Damon 리뷰).
        for m in re.finditer(r"\b(?:let|var)\s+(\w+)\s*(?::\s*OperationQueue\s*)?=\s*OperationQueue\s*\.\s*main\b(?!\s*\.)", joined):
            n = re.escape(m.group(1))
            if (len(re.findall(rf"\b(?:let|var)\s+{n}\b", joined)) == 1
                    and len(re.findall(rf"(?<![\w.])(?:self\s*\.\s*)?{n}\s*=(?!=)", joined)) == 1
                    and not re.search(rf"[(,]\s*(?:\w+\s+)?{n}\s*:", joined)
                    and not re.search(rf"\b{n}\s*(?:,\s*\w+\s*)*\bin\b", joined)):
                self.serial_ops.add(m.group(1))
        for i, line in enumerate(code):
            self.start.append(list(stack))
            self.hstart.append(list(heads))
            ev, hev = [], []
            if LOCK_CALL.search(line):
                lock_depths.append(len(stack))
            self.locked.append(bool(lock_depths))
            self.lock_depth.append(lock_depths[-1] if lock_depths else None)
            for c, ch in enumerate(line):
                if ch == "{":
                    head = line[:c]
                    if not head.strip():
                        head = prev
                    elif re.search(r"[:,&]\s*$", prev) and not re.search(r"[{}]", prev):
                        # `extension A:` 다음 줄의 `B {`는 윗줄 선언의 본문이다. 채택 목록을 `P1,` `P2 {`처럼 여러 줄로
                        # 나누면 `:`, `,`, `&`로 끝나는 윗줄을 선언 첫 줄까지 거슬러 읽는다 (uikit-ios #1535 Damon 리뷰).
                        parts, k = [], i - 1
                        while k >= 0 and i - k <= 10 and re.search(r"[:,&]\s*$", code[k]) and not re.search(r"[{}]", code[k]):
                            parts.insert(0, code[k])
                            if TYPE_OPEN.search(code[k]):
                                break
                            k -= 1
                        if parts and TYPE_OPEN.search(parts[0]):
                            head = " ".join(parts) + " " + head
                    # 여러 줄에 걸친 func, init 선언은 닫는 괄호 줄에서 { 가 열린다. 선언 첫 줄을 찾아 본다.
                    if re.match(r"^\s*\)\s*((async|throws|rethrows)\s*)*(->[^{]*|where[^{]*)?$", head):
                        for k in range(i - 1, max(-1, i - 40), -1):
                            if re.search(r"\bfunc\b|\binit\s*[?!]?\s*(<[^>]*>)?\s*\(|\bsubscript\b", code[k]):
                                head = code[k].split("{")[0]
                                break
                    # `A.queue.async`나 `a.queue.async`처럼 큐 이름 앞에 붙은 이름 (sendbird-ios-distribution #151 Damon 리뷰)
                    qual = re.search(r"(?<![\w.])((?:\w+\.)*\w+)\s*\??\.\w+\s*\??\.(?:a?sync|asyncAfter|addOperation)\b[^{]*$", head)
                    # 한정하지 않은 큐 이름을 매개변수나 지역 변수가 가리면 그 이름은 프로퍼티의 큐가 아니다
                    # (uikit-ios #1535, ai-agent-ios #1077, #1078 Damon 리뷰).
                    hidden = set() if qual else self._hidden(stack, heads, i, c)
                    kind = self._kind(head, stack, prev if head is not prev else "",
                                      self._concurrent_at(i, c, qual.group(1) if qual else None), self.queue_names - hidden,
                                      hidden, self.serial_ops)
                    ext = re.search(r"\bextension\s+([\w.]+)", head) if kind == "type" else None
                    # actor의 extension은 그 actor의 자기 저장소에만 격리로 친다. extension 안의 전역 컨테이너, 콜백의 지역 변수, 다른
                    # 객체는 앞 검사기처럼 본다 (desk-ios #107 Damon 리뷰).
                    if ext and ext.group(1) in self.actor_names:
                        kind = "type_actor_ext"
                    stack.append(kind)
                    ev.append((c, "push", kind))
                    heads.append((head, i, c))
                    hev.append((c, "push", (head, i, c)))
                elif ch == "}":
                    if stack:
                        stack.pop()
                    ev.append((c, "pop", None))
                    if heads:
                        heads.pop()
                    hev.append((c, "pop", None))
                    while lock_depths and lock_depths[-1] > len(stack):
                        lock_depths.pop()
            # 분기 안의 unlock()은 그 분기만 끝낸다. lock()과 같은 깊이의 unlock()만 잠금 구간을 닫는다.
            if UNLOCK_CALL.search(line) and "defer" not in line and lock_depths and len(stack) <= lock_depths[-1]:
                lock_depths.pop()
            self.events.append(ev)
            self.hevents.append(hev)
            if line.strip():
                prev = line

    def _hidden(self, stack, heads, i, c):
        """i줄 c열을 감싼 가장 안쪽 함수의 매개변수나, 그 함수 안에서 앞서 선언한 지역 변수가 가리는 큐 프로퍼티 이름."""
        fn = [h for k, h in zip(stack, heads) if k in ("func", "func_actor", "init")]
        if not fn or not self.queue_names:
            return set()
        _, fl, fc = fn[-1]
        fo, at = self.offsets[fl] + fc, self.offsets[i] + c
        # 선언이 몇 줄이든 func, init 머리까지 올라간다 (auth-ios #234, ai-agent-ios #1077 Kai 리뷰와 같은 모양: 매개변수를
        # 한 줄에 하나씩 쓰면 15줄 창 밖의 첫 매개변수를 놓쳤다). 괄호 짝을 세며 올라가므로 매개변수의 기본값 클로저
        # (`completion: () -> Void = {}`)의 중괄호에서 멈추지 않는다. 짝이 맞지 않는 `{`나 `}`에 닿으면 앞 블록이다
        # (ai-agent-ios #1077 Damon 리뷰). 괄호 밖에서 `}`를 만나면 앞 멤버의 본문이 끝난 자리다. `deinit`, `subscript`, 계산
        # 프로퍼티처럼 func, init 머리가 없는 멤버에서 앞 함수의 매개변수까지 올라가지 않는다 (chat-ios #1891 Damon 리뷰).
        # subscript는 그 머리까지 올라가 매개변수를 읽는다. `subscript(\n queue: DispatchQueue\n)`처럼 줄을 나눠도 매개변수 queue가
        # 프로퍼티 queue를 가린다 (sendbird-ios-distribution #151 Damon 리뷰).
        depth, p, sp = 0, fo, self.offsets[fl]
        while p > 0:
            p -= 1
            ch = self.joined[p]
            if ch == "}" and not depth:
                break
            if ch in ")]}":
                depth += 1
            elif ch in "([{":
                if not depth:
                    break
                depth -= 1
            elif not depth and re.match(r"(?:func|init|subscript)\b", self.joined[p:p + 10]) and \
                    not re.match(r"[\w.]", self.joined[p - 1]):
                sp = p
                break
        sig = self.joined[sp:fo]
        out = set()
        for n in self.queue_names:
            if re.search(r"[(,]\s*(?:\w+\s+)?" + re.escape(n) + r"\s*:", sig):
                out.add(n)
                continue
            # 지역 선언은 그 선언의 범위가 쓰는 자리를 감쌀 때만 가린다. if나 do 블록이 끝나면 다시 프로퍼티의 큐다
            # (chat-ios #1891, auth-ios #234, uikit-ios #1535, sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰).
            for m in re.finditer(r"\b(?:let|var)\s+" + re.escape(n) + r"\b(?!\s*(?::[^=\n]*)?=\s*DispatchQueue\s*\()",
                                 self.joined[fo:at]):
                o, cl = self._decl_scope(fo + m.start(), fo + m.end())
                if o < at < cl:
                    out.add(n)
                    break
        return out

    def _in_signature(self, start):
        """joined의 start가 func, init, subscript 선언의 매개변수 목록 안인지. start를 감싼 `(`를 괄호 짝으로 찾고 그 앞이
        선언 머리인지 본다. 매개변수가 많아 선언이 길어도 뒤쪽 매개변수를 놓치지 않는다 (auth-ios #234, ai-agent-ios #1077 Kai 리뷰)."""
        depth, p = 0, start + 1
        while p > 0:
            p -= 1
            ch = self.joined[p]
            if ch in ")]}":
                depth += 1
            elif ch in "([{":
                if depth:
                    depth -= 1
                elif ch == "(":
                    break
                else:
                    return False          # 블록이나 배열 안이다
        else:
            return False
        # `(` 앞의 generic 절 `<T: P0 & … & P54>`은 꺾쇠 짝을 세며 건너뛴다. 절이 길어도 선언 머리를 찾는다
        # (ai-agent-ios #1077 Kai 리뷰).
        k = p
        while k > 0 and self.joined[k - 1] in " \t\n":
            k -= 1
        if k > 0 and self.joined[k - 1] == ">":
            angle = 0
            while k > 0:
                k -= 1
                ch = self.joined[k]
                angle += ch == ">"
                angle -= ch == "<"
                if angle == 0:
                    break
            else:
                return False
        head = self.joined[max(0, k - 300):k]
        return bool(re.search(r"\b(?:func\s+[^\s(<]+|init\s*[?!]?|subscript)\s*$", head))

    def _decl_scope(self, start, end):
        """joined의 start에 있는 let, var 선언이 유효한 블록 (여는 자리, 닫는 자리). `if let a = …`, `while let`처럼 조건의
        바인딩은 이어지는 블록 안에서만 유효하고, 그 밖의 선언은 감싼 가장 안쪽 블록이 끝날 때까지 유효하다
        (chat-ios #1891 Damon 리뷰)."""
        ls = self.joined.rfind("\n", 0, start) + 1
        stmt = self.joined[ls:start]
        # 조건을 여러 줄로 쓰면 쉼표로 끝나는 앞줄을 거슬러 올라가 문의 머리(if, while, guard)를 찾는다. guard에서 꺼낸 이름은
        # else 블록이 아니라 감싼 블록이 끝날 때까지 유효하다 (auth-ios #234, ai-agent-ios #1077, sendbird-ios-distribution #151
        # Damon 리뷰).
        for _ in range(10):
            if re.search(r"\b(?:if|while|guard)\b", stmt) or not self.joined[:ls].rstrip().endswith(","):
                break
            ls = self.joined.rfind("\n", 0, ls - 1) + 1
            stmt = self.joined[ls:start]
        if re.search(r"\b(?:if|while)\b[^{}]*$", stmt):
            k = self._body_brace(end)
            if k in self.close:
                return k, self.close[k]
        enc = [p for p in self.pairs if p[0] < start < p[1]]
        return max(enc) if enc else (-1, len(self.joined))

    def _body_brace(self, end):
        """joined의 end 뒤에서 괄호 밖의 첫 `{` 자리. `if let a = qs.first(where: { … }) {`처럼 조건 안 클로저의 중괄호는
        건너뛰고 if 본문을 찾는다 (auth-ios #234 Damon 리뷰)."""
        depth = 0
        for p in range(end, len(self.joined)):
            ch = self.joined[p]
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            elif ch == "{" and depth <= 0:
                return p
        return -1

    def _type_at(self, at):
        """at 자리를 감싼 가장 안쪽 타입이나 extension의 이름(마지막 부분). 없으면 None."""
        enc = [t for t in self.type_spans if t[1] < at < t[2]]
        return max(enc, key=lambda t: t[1])[0] if enc else None

    def _concurrent_at(self, i, c, qual=None):
        """i줄 c열에서 concurrent 큐인 이름들. 그 자리를 감싼 가장 안쪽 선언을 따른다. 감싼 선언이 없으면
        (`extension`에서 쓰는 경우 등) 그 자리의 타입에 선언한 큐를 따른다. 그것도 없으면 그 이름의 선언이 모두 concurrent일 때만
        concurrent로 본다. `A.queue`나 `a.queue`처럼 다른 이름을 붙여 부르면(qual) 쓰는 자리가 아니라 A나 a의 타입에 선언한 큐를
        따르고, 타입을 모르면 그 이름의 선언 중 하나라도 concurrent일 때 concurrent로 본다."""
        at = self.offsets[i] + c
        # `self.a`의 a는 프로퍼티다. 같은 이름의 매개변수나 지역 변수를 보지 않는다 (ai-agent-ios #1077 Damon 리뷰).
        member = bool(qual and qual.startswith("self."))
        if member:
            qual = qual[5:]
        owner, other = self._type_at(at), qual not in (None, "self", "Self")

        def full(t):
            hit = {n for n, _, _ in self.type_spans if n == t or n.endswith("." + t)}
            return hit.pop() if len(hit) == 1 else None
        if other:
            owner = full(qual)
            if owner is None:
                # 변수 이름이면 쓰는 자리를 감싼 가장 안쪽 블록의 선언을 따른다. 앞 함수의 `let a = A()`가 다른 타입의
                # 프로퍼티 `let a: C`를 바꾸지 않는다 (ai-agent-ios #1078 Damon 리뷰).
                best = None
                decl = r"\b(?:let|var)\s+" + re.escape(qual) + r"\s*(?::\s*([\w.]+)|=\s*([\w.]+)\s*\()"
                for m in ([] if member else re.finditer(decl, self.joined)):
                    # `if let a = Serial(true)`의 a는 그 if 블록 안에서만 유효하다 (chat-ios #1891 Damon 리뷰)
                    o, c = self._decl_scope(m.start(), m.end())
                    if o < at < c and (best is None or o > best[0]):
                        best = (o, m)
                # 매개변수(`func add(to a: A)`)는 바로 뒤에 여는 함수 본문 안에서 그 타입이다. 다른 함수의 지역 변수가 매개변수의
                # 타입을 바꾸지 않는다 (ai-agent-ios #1077 Damon 리뷰).
                for m in ([] if member else re.finditer(
                        r"[(,]\s*(?:\w+\s+)?" + re.escape(qual) + r"\s*:\s*(?:inout\s+)?(?:any\s+)?([\w.]+)", self.joined)):
                    # `register(manager: manager)` 같은 호출 인자는 매개변수가 아니다 (chat-ios #1891, uikit-ios #1535 Damon 리뷰)
                    if not self._in_signature(m.start()):
                        continue
                    k = self.joined.find("{", m.end())
                    body = [p for p in self.pairs if p[0] == k]
                    if body and body[0][0] < at < body[0][1] and (best is None or k > best[0]):
                        best = (k, m)
                if member or best is None:
                    # 쓰는 자리의 타입 본문에 바로 선언한 프로퍼티. extension 안이면 extension이 늘리는 타입의 프로퍼티다
                    # (uikit-ios #1535, desk-ios #107 Damon 리뷰).
                    here = {o for n, o, _ in self.type_spans if n == self._type_at(at)}
                    for m in re.finditer(decl, self.joined):
                        enc = [p for p in self.pairs if p[0] < m.start() < p[1]]
                        if enc and max(enc)[0] in here:
                            best = (max(enc)[0], m)
                            break
                owner = full(best[1].group(1) or best[1].group(2)) if best else None
        # 그 타입에 큐 선언이 없으면 같은 파일의 부모 클래스를 거슬러 올라간다 (sendbird-ios-distribution #151 Damon 리뷰)
        seen = set()
        while owner is not None and owner not in seen and not any(q[4] == owner for q in self.queues) \
                and owner in self.supers:
            seen.add(owner)
            owner = full(self.supers[owner])
        out = set()
        for name in {q[0] for q in self.queues}:
            decls = [q for q in self.queues if q[0] == name]
            inner = [] if other else [q for q in decls if q[1] < at < q[2]]
            owned = [q for q in decls if owner is not None and q[4] == owner]
            if inner:
                if max(inner, key=lambda q: q[1])[3]:
                    out.add(name)
            elif owned:
                if all(q[3] for q in owned):
                    out.add(name)
            elif other:
                if any(q[3] for q in decls):
                    out.add(name)
            elif all(q[3] for q in decls):
                out.add(name)
        return out

    @staticmethod
    def _kind(head, stack, prev="", concurrent=(), queues=(), hidden=(), serial_ops=None):
        t = TASK_OPEN.search(head)
        if t:
            return "task_detached" if t.group(3) == "detached" else "task"
        named = re.search(r"(?<![\w.])(?:\w+\.)?(\w+)\s*\??\.(?:async|asyncAfter)\b[^{]*$", head)
        if (SYNC_OPEN.search(head) or (named and named.group(1) in queues)) and not re.search(r"\.global\s*\([^{]*$", head):
            q = re.search(r"\b(\w+)\s*\??\.(?:a?sync|asyncAfter|addOperation)\b[^{]*$", head)
            # 매개변수나 지역 변수가 가린 큐 이름은 이름에 queue가 들어 있어도 어떤 큐인지 모른다
            # (sendbird-ios-distribution #151 Damon 리뷰).
            # barrier는 `flags: .barrier`나 `flags: [.barrier, …]`로 쓴다 (chat-ios #1891 Damon 리뷰).
            if q and q.group(1) in hidden:
                pass
            elif (serial_ops is not None and re.search(r"\.addOperation\b[^{]*$", head)
                  and not re.search(r"\.(?:a?sync|asyncAfter)\b|withLock|performAndWait", head)
                  and not (q and q.group(1) in serial_ops)
                  and not re.search(r"\bOperationQueue\.main\.addOperation\b[^{]*$", head)):
                pass
            elif not (q and q.group(1) in concurrent and not re.search(r"flags:\s*(?:\.barrier|\[[^\]]*\.barrier)", head)):
                return "sync"
        # 보호가 아닌 큐(global 큐, concurrent 큐의 일반 블록)로 넘긴 async 블록은 바깥 큐와 잠금 밖에서 돈다.
        # Task.detached처럼 바깥 보호와 actor를 잇지 않는다 (ai-agent-ios #1078 Codex 리뷰).
        # `queue.sync { DispatchQueue.global().async {`처럼 한 줄에 있으면 마지막 `{` 앞 문장만 본다 (ai-agent-ios #1078 Damon 리뷰).
        if re.search(r"\.(?:async|asyncAfter)\b[^{]*$", head) and not re.search(r"\.sync\b", re.split(r"[{}]", head)[-1]):
            return "async"
        if TYPE_OPEN.search(head) and not re.search(r"\bin\s*$", head):
            # `@MessengerSettingsStorageActor`처럼 직접 만든 global actor를 붙인 타입도 `@MainActor` 타입처럼 한 actor에서만 돈다.
            # `@globalActor`는 global actor를 선언하는 표시라 격리가 아니다 (ai-agent-ios #1078 Codex 리뷰).
            ga = r"@(?:MainActor|(?!globalActor\b)\w+Actor)\b"
            if re.search(ga, head) or re.match(r"\s*" + ga + r"\s*$", prev):
                # 직접 만든 global actor는 그 타입의 자기 저장소에만 격리로 친다. 전역 컨테이너나 다른 타입의 static var는 그
                # actor가 지키지 않는다 (desk-ios #107 Damon 리뷰).
                main = re.search(r"@MainActor\b", head) or re.match(r"\s*@MainActor\s*$", prev)
                return "type_main" if main else "type_global"
            if re.search(r"\bactor\b", head):
                return "type_actor"
            return "type"
        if CTRL_OPEN.search(head):
            return "ctrl"
        if FUNC_OPEN.search(head) and not re.search(r"\bin\s*$", head):
            if re.search(r"@MainActor|@\w+Actor\b", head) or re.match(r"\s*@(MainActor|\w+Actor)\s*$", prev):
                return "func_actor"
            if re.search(r"\binit\s*[?!]?\s*(<[^>]*>)?\s*\(", head):
                return "init"
            return "func"
        return "closure"

    def stack_at(self, i, col):
        st = list(self.start[i])
        for c, op, kind in self.events[i]:
            if c >= col:
                break
            if op == "push":
                st.append(kind)
            elif st:
                st.pop()
        return st

    def protected(self, i, col=None, static=False, own=False):
        """i줄 col열이 잠금, 직렬 큐, actor 안이라 보호되는지. static이면 static 저장소라 actor 타입은 보호가 아니다.
        actor의 격리는 인스턴스 저장소만 지킨다 (ai-agent-ios #1078 Codex 리뷰). `@MainActor` 타입은 global actor라 보호다.
        own이면 쓰는 대상이 감싼 타입의 자기 저장 프로퍼티다. 같은 파일 actor의 extension과 직접 만든 global actor 타입은 이때만
        보호로 친다 (desk-ios #107 Damon 리뷰)."""
        if col is None:
            col = len(self.code[i])
        st = self.stack_at(i, col)
        # Task 안은 바깥 큐와 잠금이 지켜 주지 않는다. 가장 안쪽 Task 앞의 sync와 lock()은 보호로 치지 않는다.
        # Task {}는 둘러싼 actor를 물려받고 Task.detached {}와 다른 큐로 넘긴 async 블록은 물려받지 않는다.
        t = max((n for n, k in enumerate(st) if k in ("task", "task_detached", "async")), default=-1)
        if self.locked[i] and self.lock_depth[i] > t:
            return True
        actor_from = t + 1 if t >= 0 and st[t] in ("task_detached", "async") else 0
        # 함수에만 붙은 actor 표시는 보호로 치지 않는다. 그 함수가 고치는 필드를 actor 밖에서 읽을 수 있다(DeskTicket.update).
        return (any(k == "sync" for k in st[t + 1:])
                or any(k in (("type_main",) if static else ("type_main", "type_actor"))
                       + ((("type_global",) if static else ("type_global", "type_actor_ext")) if own else ())
                       for k in st[actor_from:]))

    def queue_lines(self, i, col):
        """i줄 col열을 감싼 블록의 머리가 부르는 큐(`queue.async {`, `lockQ.sync {`)의 선언 줄(1부터). 쓰는 줄은 그대로 두고 큐
        선언에 `attributes: .concurrent`만 더한 PR도 그 쓰기 경고를 diff 범위에 넣으려고 의존 줄로 넘긴다 (ai-agent-ios #1078
        Codex 리뷰)."""
        hs = list(self.hstart[i])
        for c, op, h in self.hevents[i]:
            if c >= col:
                break
            if op == "push":
                hs.append(h)
            elif hs:
                hs.pop()
        names = {m.group(1) for h in hs for m in re.finditer(r"\b(\w+)\s*\??\.(?:a?sync|asyncAfter|addOperation)\b", h[0])}
        # 선언을 여러 줄로 썼으면 모든 줄을 넘긴다. `attributes:` 줄만 바꾼 PR도 잡는다 (chat-ios #1891, auth-ios #234 Damon 리뷰).
        return {n for q in self.queues if q[0] in names for n in range(q[5], q[6] + 1)}

    def in_init(self, i, col=0):
        return "init" in self.stack_at(i, col)

    def in_closure(self, i, col=0):
        return any(k in ("closure", "task", "task_detached", "async") for k in self.stack_at(i, col))

    def depth(self, i):
        return len(self.start[i])

    def member_level(self, i):
        st = self.start[i]
        return bool(st) and st[-1] in TYPE_KINDS


def _prev_attr(code, i):
    """선언 줄과 바로 윗줄의 attribute 문자열. 주석과 문자열을 지운 code로 본다. `// @SBAAtomic`처럼 주석으로 막은
    래퍼는 보호가 아니다 (ai-agent-ios #1078 Codex 리뷰)."""
    s = code[i]
    # 윗줄은 attribute만 있을 때만 이 선언의 것이다. `@SBAAtomic private var count = 0`처럼 윗줄이 다른 선언이면
    # 그 attribute는 윗줄 선언의 보호다 (ai-agent-ios #1078 Codex 리뷰).
    if i > 0 and re.fullmatch(r"\s*(?:@[\w.]+(?:\([^)]*\))?\s*)+", code[i - 1]):
        s = code[i - 1] + " " + s
    return s


DECL_RE = re.compile(r"^\s*(?:@[\w()., ]+\s+)*(?:(?:public|private|fileprivate|internal|open|package|final|override|weak|unowned|static|class|lazy|nonisolated(?:\(unsafe\))?|private\(set\)|fileprivate\(set\)|internal\(set\)|public\(set\)|@_spi\(\w+\))\s+)*var\s+(\w+)\s*(?::\s*([^={]+?))?\s*(=\s*(.+))?$")


def local_value_enums(code):
    """같은 파일에서 raw 값을 가진 enum 이름 (연관 값이 없어 단어 크기 값으로 다룸)."""
    return {m.group(1) for l in code for m in [re.search(r"\benum\s+(\w+)\s*:\s*(Int|UInt|String|Int64|Int32)\b", l)] if m}


TYPE_DECL = re.compile(r"\b(class|struct|enum|extension|actor)\s+([\w.]+)\s*(?:<[^>{]*>)?\s*(?::\s*([^{]*))?")


def _type_heads(types, k):
    """k줄(0부터)을 감싼 타입 선언 줄과 그 윗줄(1부터). 타입에 붙은 `@MainActor`를 지우거나 주석으로 막은 PR도 그 타입 안의
    쓰기 경고를 diff 범위에 넣으려고 의존 줄로 넘긴다 (ai-agent-ios #1078 Codex 리뷰)."""
    out = set()
    for s0, e0, _ in types.spans:
        if s0 <= k <= e0:
            out |= {s0 + 1, s0} if s0 > 0 else {s0 + 1}
    return out


class Types:
    """한 파일의 타입 본문 범위, 같은 파일 안의 상속 관계와 typealias. 타입은 바깥 타입을 포함한 전체 경로
    (`Left.State`)로 구분한다. 마지막 이름만 쓰면 `Left.State`와 `Right.State`가 한 타입이 된다
    (ai-agent-ios #1078 Kai 리뷰). extension은 늘리는 타입의 본문으로 친다."""

    def __init__(self, code, blocks):
        decls = []
        for k, l in enumerate(code):
            m = TYPE_DECL.search(l)
            if m and m.group(2) not in ("var", "func", "let", "subscript", "init"):
                # 상속, 채택 목록이 다음 줄로 넘어가면 `{` 줄까지 이어 읽는다
                head = " ".join(code[k:_brace_line(code, k) + 1])
                m = TYPE_DECL.search(head, m.start())
                decls.append((k, body_end(code, blocks, k), m.group(1), m.group(2), m.group(3)))
        # extension이 아닌 타입은 감싼 타입의 경로 뒤에 이름을 붙인다 (선언 순서라 바깥 타입이 먼저 나온다)
        self.spans = []
        self.kinds = {}
        inherit = []
        for k, e, kind, name, inh in decls:
            if kind == "extension":
                continue
            outer = max(((s0, q) for s0, e0, q in self.spans if s0 < k < e0), default=None)
            qual = f"{outer[1]}.{name}" if outer else name
            self.spans.append((k, e, qual))
            self.kinds[qual] = kind
            if kind == "class" and inh:
                inherit.append((qual, inh))
        self.names = {q for _, _, q in self.spans}
        # extension은 파일 맨 바깥에만 온다. 적힌 경로가 이 파일의 타입이면 그 타입, 아니면 앞의 모듈 이름을 떼어 본다.
        for k, e, kind, name, inh in decls:
            if kind != "extension":
                continue
            parts = name.split(".")
            qual = next((".".join(parts[n:]) for n in range(len(parts)) if ".".join(parts[n:]) in self.names), name)
            self.spans.append((k, e, qual))
        self.spans.sort()
        self.names = {q for _, _, q in self.spans}
        self.supers = {}
        for qual, inh in inherit:
            for p in inh.split(","):
                p = re.sub(r"<.*", "", p).strip()
                r = self.lookup(p, qual.rsplit(".", 1)[0] if "." in qual else "")
                if r:
                    self.supers.setdefault(qual, []).append(r)
        self.alias = {}
        for k, l in enumerate(code):
            a = re.search(r"\btypealias\s+(\w+)\s*(?:<[^>=]*>)?\s*=\s*([\w.]+)\s*$", l)
            if a:
                ctx = self.at(k) or ""
                r = self.lookup(a.group(2), ctx)
                if r:
                    self.alias[f"{ctx}.{a.group(1)}" if ctx else a.group(1)] = r

    def lookup(self, written, ctx):
        """ctx 타입 안에서 적은 타입 이름 written이 가리키는 이 파일의 타입 경로. 안쪽 범위부터 찾는다. 없으면 None."""
        parts = ctx.split(".") if ctx else []
        for n in range(len(parts), -1, -1):
            cand = ".".join(parts[:n] + [written])
            if cand in self.names:
                return cand
        return None

    def at(self, j):
        """j번째 줄을 품은 가장 안쪽 타입의 경로. 타입 밖이면 None."""
        best = None
        for s0, e0, n in self.spans:
            if s0 < j < e0 and (best is None or s0 > best[0]):
                best = (s0, n)
        return best[1] if best else None

    def inside(self, qual, j):
        return any(s0 < j < e0 for s0, e0, n in self.spans if n == qual)

    def refs(self, qual, j):
        """j번째 줄에서 qual 타입을 가리킬 수 있는 이름들. 전체 경로와, j를 품은 바깥 타입 안에서 쓰는 짧은 경로다."""
        parts = qual.split(".")
        return {qual} | {".".join(parts[n:]) for n in range(1, len(parts)) if self.inside(".".join(parts[:n]), j)}

    def lineage(self, name):
        """name과 같은 파일에 있는 그 조상 타입들 (가까운 순)."""
        out = []
        while name and name not in out:
            out.append(name)
            name = next(iter(self.supers.get(name, ())), None)
        return out

    def resolve(self, owner, name, table):
        """owner 타입(과 같은 파일의 조상)에서 선언한 name의 table 키. 없으면 None."""
        for o in self.lineage(owner):
            if (o, name) in table:
                return (o, name)
        return None


def stored_vars(lines, code, blocks, types=None):
    """타입 본문에 바로 선언된 저장 var 목록: {(타입 이름, 이름): (줄, 타입 문자열, 보호 여부, 원문)}.
    같은 파일의 여러 타입에 같은 이름이 있으면 타입별로 따로 둔다 (ai-agent-ios #1078 Codex 리뷰).
    weak 참조와 같은 파일의 raw 값 enum은 보호된 것으로 친다."""
    out = {}
    types = types or Types(code, blocks)
    enums = local_value_enums(code)
    for i, l in enumerate(code):
        if "var " not in l or not blocks.member_level(i):
            continue
        if "{" in l and not re.search(r"=\s*.*\{", l):
            continue  # 계산 프로퍼티
        m = DECL_RE.match(l)
        if not m:
            continue
        name, typ, init = m.group(1), (m.group(2) or "").strip(), (m.group(4) or "")
        if "static " in l or "class var" in l:
            continue
        attr = _prev_attr(code, i)
        prot = bool(re.search(WRAP, attr)) or "nonisolated(unsafe)" in l or re.search(r"\bweak\b", l) is not None \
            or (typ or "").strip().rstrip("?!") in enums
        out.setdefault((types.at(i), name), (i, typ or init, prot, lines[i]))
    return out


def is_value_type(typ):
    t = typ.strip().rstrip("?!").strip()
    m = re.match(r"^([A-Z]\w*)\s*\(", t)
    if m:
        t = m.group(1)  # 타입 없이 초기값으로 선언한 경우 (var x = NSRange(...))
    # 연관 값 없는 enum으로 쓰는 이름 (상태, 옵션, 역할 등). 단어 크기 값이라 동시에 써도 해제된 메모리를 읽지 않는다.
    if re.fullmatch(r"\w*(State|Option|Role|Type|Preference|Status|Level|Kind|Mode|Policy|Order)", t):
        return True
    return t in VALUE_TYPES or re.fullmatch(r"(\d+|true|false|\d+\.\d+|-?\d+)", t) is not None


def _brace_line(code, i, limit=10):
    """i줄에서 시작한 선언이 본문 `{`를 여는 줄. `{`를 다음 줄에 두거나 채택 목록을 넘겨도 그 줄을 찾는다
    (auth-ios #234, ai-agent-ios #1078 Damon 리뷰). 그 전에 `}`나 다른 선언이 나오면 i를 돌려준다."""
    for j in range(i, min(len(code), i + limit)):
        if "{" in code[j]:
            return j
        if "}" in code[j] or (j > i and re.match(r"\s*(?:@\w+\s+)*(?:(?:public|private|fileprivate|internal|open|final|static)\s+)*"
                                                  r"(?:func|var|let|class|struct|enum|extension|actor|protocol|init)\b", code[j])):
            return i
    return i


def body_end(code, blocks, i):
    d0 = blocks.depth(i)
    j = _brace_line(code, i) + 1
    while j < len(code) and blocks.depth(j) > d0:
        j += 1
    return j


# ---------------------------------------------------------------------------
# FIELD: 모델 필드 동시 접근
# ---------------------------------------------------------------------------

# FIELD-01: chat 채널 객체(나 그것을 담은 값)를 로그에 통째로 보간함 (BaseChannel.description이 채널 전체를 인코딩)
LOG_CALL = re.compile(r"\b(Log|Logger|SBULog|SBALog|logger)\s*\.\s*(verbose|debug|info|warning|warn|error)\s*\(")
# description이 toDictionary()로 인코딩되는 것은 BaseChannel 계열뿐이다. 메시지와 리액션은 NSObject 기본값이나 짧은 요약이라 뺀다.
MODEL_INTERP = re.compile(
    r"\\\(\s*(?:String\(describing:\s*)?(?:self\.)?"
    r"(\w*(?:[cC]hannel|[cC]hannels|[qQ]ueueResult|[cC]onversation|[cC]onversations|[eE]vent|[cC]ommand)|pendings|faileds|data)"
    r"\s*\??\s*(?:\.(?:description|debugDescription)\s*)?(?:\?\?\s*\"[^\"]*\"\s*)?\)?\s*\)")


def _check_log_model(path, text, lines, code):
    # chat 모델을 쓰는 코드와 auth를 본다. auth는 BaseChannel이 없지만 chat의 command가 채널을 담아 auth의 EventDispatcher를 지난다
    # (쿠팡 2026-11-02: EventDispatcher의 `\(command)` 로그가 GroupChannel.encode에서 종료). v2는 chat 모델을 쓰지 않는다.
    is_auth = path.startswith("Sources/SendbirdAuth/")
    if not (path.startswith("SendbirdChat/") or is_auth or "import SendbirdChatSDK" in text):
        return
    for i, l in enumerate(lines):
        if not code[i].strip() or not LOG_CALL.search(code[i]):
            continue
        seg = l
        k = i
        # 여러 줄에 걸친 로그 호출은 닫는 괄호까지 붙여 본다
        while seg.count("(") > seg.count(")") and k + 1 < len(lines) and k - i < 6:
            k += 1
            seg += lines[k]
        for m in MODEL_INTERP.finditer(seg):
            name = m.group(1)
            if name == "data" and "describing" not in m.group(0):
                continue
            # chat 안의 이벤트 값(ReadStatusEvent, ReactionEvent)은 채널을 담지 않는다. v1과 UIKit의 화면 이벤트만 본다.
            if re.search(r"[eE]vent$", name) and (path.startswith("SendbirdChat/") or name != "event"):
                continue
            # chat 안의 command는 WS에서 새로 decode한 값이라 채널을 담지 않는다 (2026-11-04 판정, GroupChannelManager+EventReceiver)
            if re.search(r"[cC]ommand$", name) and path.startswith("SendbirdChat/"):
                continue
            # auth에는 채널이 없으므로 command 계열 보간만 본다
            if is_auth and not re.search(r"[cC]ommand$", name):
                continue
            yield i + 1, f"로그 보간 {name}의 description이 채널 전체를 인코딩할 수 있습니다"
            break


# FIELD-06: 캐시에서 꺼낸 인스턴스를 같은 인스턴스 검사 없이 update(with:)로 갱신함
# GroupChannelManager.upsert(2025-04)와 SimpleCacheStorage(4.39.9)에는 `===`/`!==` 검사가 있고 FeedChannelManager.upsert에는 없다 (2026-11-04 확인).
# 넘어온 값이 캐시 인스턴스 자신이면 update(with:)가 자기 참조 필드를 다시 넣는 사이 다른 스레드가 읽는다 (쿠팡 2026-07, 18건).
SELF_UPDATE = re.compile(r"\b(cached\w*|existing\w*)\??\.(updatedChannel|update)\s*\(\s*with:\s*(\w+)")


def _check_self_update(path, text, lines, code):
    if not path.startswith("SendbirdChat/"):
        return
    for i, c in enumerate(code):
        m = SELF_UPDATE.search(c)
        if not m:
            continue
        a, b = m.group(1), m.group(3)
        near = " ".join(code[max(0, i - 4):i + 1])
        if re.search(rf"\b{a}\s*[!=]==\s*{b}\b|\b{b}\s*[!=]==\s*{a}\b", near):
            continue
        yield i + 1, f"{a}와 {b}가 같은 인스턴스인지 확인하지 않고 갱신합니다. 같으면 자기 필드를 다시 넣는 사이 다른 스레드가 읽습니다."


# FIELD-02: update(with:)나 apply 계열 함수가 잠금 없는 참조형 저장 필드를 바꿔 끼움
UPDATE_FUNC = r"\bfunc\s+(update\w*|merge\w*|apply\w*)\s*(<[^>]*>)?\s*\("


def _check_update_unprotected(path, text, lines, code):
    b = Blocks(code)
    types = Types(code, b)
    sv = stored_vars(lines, code, b, types)
    if not sv:
        return
    for i, l in enumerate(code):
        if not re.search(UPDATE_FUNC, l) or re.search(r"\bmutating\b", l):
            continue  # struct의 mutating 함수는 값 사본을 고친다. 보호는 그 struct를 든 프로퍼티 몫이다.
        end = body_end(code, b, i)
        for j in range(i + 1, min(end, len(code))):
            for m in re.finditer(r"(?:^|[^\w.$])(?:self\.)?(\w+)\s*(=|\+=|-=)(?!=)", code[j]):
                name = m.group(1)
                key = types.resolve(types.at(j), name, sv)
                if key is None:
                    continue
                _, typ, prot, _ = sv[key]
                if prot or is_value_type(typ):
                    continue
                if b.protected(j, m.start(1), own=True):
                    continue
                if re.search(r"\b(let|var|case)\s+$", code[j][:m.start(1)]):
                    continue
                # chat#1811처럼 값이 다를 때만 바꾸는 대입은 뺀다
                if any(re.search(r"\b" + name + r"\s*!=", code[k]) for k in range(max(i, j - 2), j)):
                    continue
                yield j + 1, f"update 계열 함수가 잠금 없는 필드 {name}을 바꿔 끼웁니다"


# FIELD-03: 컬렉션에서 꺼낸 캐시 객체의 필드를 그 자리에서 바꿈 (dict[key]?.field = value)
FIELD_THROUGH_SUBSCRIPT = re.compile(r"\b(\w+)((?:\.\w+)*)\[[^\]]+\]\?\.\w+\s*(=|\+=|-=)(?!=)\s*(.*)$")


def _check_field_through_subscript(path, text, lines, code, root=None):
    b = None
    for i, l in enumerate(code):
        m = FIELD_THROUGH_SUBSCRIPT.search(l)
        if not m:
            continue
        rhs = m.group(4).strip()
        # Bool, 숫자 대입은 단어 크기라 해제된 메모리를 읽지 않는다
        if re.fullmatch(r"(true|false|-?\d+(\.\d+)?)", rhs):
            continue
        # actor의 격리된 메서드가 바꾸는 인스턴스 저장소는 actor가 한 번에 하나씩 바꾼다. Task.detached나 다른 큐로 넘긴 블록과
        # static 저장소는 지켜 주지 않는다 (ai-agent-ios #1078 Codex 리뷰, v2 MessageCollectionService.swift 734행과 787행).
        b = b or Blocks(code)
        st = b.stack_at(i, m.start(1))
        t = max((n for n, k in enumerate(st) if k in ("task", "task_detached", "async")), default=-1)
        static = m.group(1) == "Self" or m.group(1)[:1].isupper()
        sl = st[t + 1 if t >= 0 and st[t] in ("task_detached", "async") else 0:]
        # actor가 지키는 것은 그 actor의 인스턴스 저장소뿐이다. 바꾸는 줄을 감싼 가장 안쪽 타입이 actor이고, static이 아닌 메서드에서
        # actor 본문의 저장 프로퍼티를 바꿀 때만 뺀다. static 메서드가 맨이름으로 쓴 `shared[key]`, 전역 컬렉션, 안쪽 class의
        # 저장소는 지켜 주지 않는다 (auth-ios #234, ai-agent-ios #1077, #1078 Damon 리뷰).
        # `@MainActor`나 직접 만든 global actor를 붙인 타입도 같다. 인자로 받은 외부 `cache.items`는 그 actor가 지키지 않는다
        # (chat-ios #1891 Damon 리뷰).
        types = [k for k in sl if k in TYPE_KINDS]
        if not static and types and types[-1] != "type" and _actor_instance_storage(text, code, i, m, root):
            continue
        # `@MainActor`나 직접 만든 global actor를 붙인 타입은 static 저장소도 그 actor에 격리된다([SE-0316]). 자기 타입의 static
        # 저장소를 `Self.items`, `Registry.items`, static 함수의 `items`로 바꾸는 줄은 뺀다. nonisolated 함수와
        # `nonisolated(unsafe)` 선언은 격리 밖이다 (chat-ios #1891, auth-ios #234, ai-agent-ios #1078 Damon 리뷰).
        if types and types[-1] in ("type_main", "type_global") and _global_actor_static(text, code, i, m):
            continue
        base = m.group(1)
        # 함수 안 지역 var 사본(reducer의 next 같은 값 타입)은 다른 스레드와 나누지 않는다. 다만 이미 끝난 블록 안의 `var items`는
        # 바꾸는 줄의 items가 아니다 (ai-agent-ios #1078 Codex 리뷰).
        # 30줄 창도 바꾸는 줄을 감싼 함수 안의 선언만 본다. 함수 밖의 저장 프로퍼티 `var items`는 가까워도 지역 사본이 아니다
        # (chat-ios #1891, auth-ios #234, ai-agent-ios #1077 Damon 리뷰). 지역 함수에서 바꾸는 바깥 함수의 사본은 창으로 빼지 않고
        # 아래에서 원소 타입으로 판단한다 (ai-agent-ios #1077 Codex 리뷰).
        fs = _func_start(code, i)
        if any(re.search(r"\bvar\s+" + re.escape(base) + r"\b", code[k]) and _var_alive(code, k, base, i)
               for k in range(max(0 if fs is None else fs, i - 30), i)):
            continue
        # 30줄보다 멀리 떨어진 사본도, 선언이 바꾸는 줄을 감싼 함수 안에 있고 그 범위가 이어지며 컬렉션의 원소가 값 타입이면 같은
        # 사본이다. 긴 case 분기의 `var next`가 이 모양이다 (ai-agent-ios #1078 Codex 리뷰). 원소가 class이거나 타입을 모르면 사본도
        # 원본과 같은 객체를 가리키므로 지금처럼 경고한다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078,
        # desk-ios #107 Damon 리뷰).
        decl = _local_var_in_scope(code, base, i)
        if decl is not None and _element_is_value(text, code, decl, base, m.group(2), root):
            continue
        yield i + 1, "컬렉션에서 꺼낸 캐시 객체의 필드를 잠금 없이 바꿉니다"


def _actor_instance_storage(text, code, i, m, root=None):
    """i줄의 `base<members>[key]?.field`가 감싼 actor의 인스턴스 저장 프로퍼티를 static이 아닌 메서드에서 바꾸는지.
    `items[key]`와 `self.items[key]`처럼 저장 프로퍼티의 컬렉션을 바로 바꿀 때만 본다. `cache.items[key]`처럼 저장한 객체를 거친
    컬렉션은 그 객체(주입받은 공유 Cache 같은)의 것이라 actor가 지키지 않는다 (auth-ios #234, uikit-ios #1535 Damon 리뷰).
    다만 저장 프로퍼티가 struct면(`state.items`, `self.state.items`) 그 값도 actor의 저장소라 뺀다
    (sendbird-ios-distribution #151 Damon 리뷰)."""
    members = m.group(2).split(".")[1:] if m.group(2) else []
    if m.group(1) == "self" and members:
        name, rest = members[0], members[1:]
    elif m.group(1) != "self":
        name, rest = m.group(1), members
    else:
        return False
    if len(rest) > 1:
        return False
    fs = _func_start(code, i)
    if fs is not None and re.search(r"\b(?:static|class)\s+func\b", code[fs]):
        return False
    owner = _owner_type(code, i)
    if not owner:
        return False
    decl = re.compile(r"(?m)^(?![^\n]*\b(?:static|class)\s)[^\n]*\b(?:var|let)\s+" + re.escape(name) + r"\b")
    if not any(decl.search(body) for body in _path_bodies(text, owner)):
        return False
    if not rest:
        return True
    typ = _member_type(text, root, owner, name)
    return bool(typ) and _is_value_name(text, root, typ, owner)


def _global_actor_static(text, code, i, m):
    """i줄의 `base<members>[key]?.field`가 감싼 global actor 타입의 자기 static 저장소를 격리된 함수에서 바꾸는지."""
    members = m.group(2).split(".")[1:] if m.group(2) else []
    fs = _func_start(code, i)
    if fs is not None and re.search(r"\bnonisolated\b", code[fs]):
        return False
    owner = _owner_type(code, i)
    if not owner:
        return False
    if m.group(1) in ("Self", owner.split(".")[-1]) and len(members) == 1:
        name = members[0]
    elif not members and fs is not None and re.search(r"\b(?:static|class)\s+func\b", code[fs]):
        name = m.group(1)
    else:
        return False
    decl = re.compile(r"(?m)^(?![^\n]*\bnonisolated\b)[^\n]*\bstatic\s+(?:\w+\s+)*(?:var|let)\s+" + re.escape(name) + r"\b")
    return any(decl.search(_direct(body)) for body in _path_bodies(text, owner))


def _local_var_in_scope(code, name, i):
    """i줄을 감싼 함수 안, i줄 앞에서 `var name`을 선언했고 그 이름이 i줄에서도 유효하면 선언한 줄 번호, 아니면 None.
    함수 머리는 여러 줄이어도 본문의 `{`까지 읽는다. `if var name = …`, `while var`, `for var`의 이름은 그 본문 안에서만 유효하다."""
    start = _outer_func_start(code, i)
    if start is None:
        return None
    # 이미 끝난 안쪽 선언(`do { var next = 1 }`)은 건너뛰고 바깥 선언을 찾는다 (uikit-ios #1535, auth-ios #234 Damon 리뷰).
    # 그 사이에서 같은 이름을 다시 묶은 안쪽 함수의 매개변수(`func apply(next: [String: Ref])`), `let next`, `for next in`이 i줄에서
    # 살아 있으면 바깥 사본이 아니다 (chat-ios #1891, desk-ios #107 Damon 리뷰).
    n = re.escape(name)
    for k in range(i - 1, start - 1, -1):
        if re.search(r"\bvar\s+" + n + r"\b", code[k]) and _var_alive(code, k, name, i):
            return k
        if re.search(r"\blet\s+" + n + r"\b", code[k]) and _var_alive(code, k, name, i, "let"):
            return None
        f = re.search(r"\bfor\s+(?:case\s+)?(?:let\s+|var\s+)?\(?[\w\s,]*?\b" + n + r"\b[\w\s,]*\)?\s+in\b", code[k])
        if f and _block_open(code, k, f.end(), i):
            return None
        h = re.search(r"(?<![.\w])func\b", code[k])
        if h and k > start:
            b = _body_brace(code, k, h.start(), i + 1)
            head = " ".join(code[k:b[0] + 1]) if b else ""
            if b and re.search(r"[(,]\s*(?:\w+\s+)?" + n + r"\s*:", head) and _stays_open(code, b[0], i, b[1]):
                return None
    return None


def _block_open(code, k, col, i):
    """k줄 col열 뒤의 첫 `{`가 i줄 앞까지 닫히지 않는지."""
    c = code[k].find("{", col)
    return c >= 0 and _stays_open(code, k, i, c)


def _outer_func_start(code, i):
    """i줄을 감싼 함수 중 가장 바깥 함수의 머리 줄 번호, 없으면 None. 지역 함수(`func apply()`) 안에서 바깥 함수의 지역 사본을
    바꾸는 줄도 그 사본의 범위 안이다 (uikit-ios #1535, sendbird-ios-distribution #151 Damon 리뷰)."""
    s = _func_start(code, i)
    while s is not None:
        t = _func_start(code, s)
        # 함수 안에서 선언한 타입(`func make() { class Store { … } }`)의 메서드는 바깥 함수의 지역 변수를 쓰지 않는다. 그 타입의
        # 저장 프로퍼티를 바깥 함수의 지역 사본으로 읽지 않도록 타입 경계에서 멈춘다 (uikit-ios #1535, ai-agent-ios #1078 Damon 리뷰).
        if t is None or _type_between(code, t, s):
            break
        s = t
    return s


def _type_between(code, t, s):
    """t줄 함수 본문 안에서 선언한 타입이 s줄을 감싸는지."""
    for x in range(t + 1, s):
        m = re.search(r"\b(?:class|struct|enum|actor)\s+(?!func\b|var\b|let\b)\w+[^{;]*\{", code[x])
        if m and _stays_open(code, x, s, m.end() - 1):
            return True
    return False


def _func_start(code, i):
    """i줄을 감싼 함수(func, init, deinit)의 머리 줄 번호, 없으면 None. 머리가 여러 줄이어도 본문의 `{`까지 읽는다.
    `DateFormatter.init()` 같은 생성자 호출은 함수 머리가 아니다 (ai-agent-ios #1077 Damon 리뷰)."""
    for k in range(i - 1, max(-1, i - 400), -1):
        m = re.search(r"(?<![.\w])(?:func|init|deinit)\b", code[k])
        if m:
            b = _body_brace(code, k, m.start(), i)
            if b is not None and _stays_open(code, b[0], i, b[1]):
                return k
    return None


def _body_brace(code, k, col, i):
    """k줄 col열에서 시작한 함수 머리의 본문 `{` 자리 (줄, 열). 매개변수 괄호 안의 `{}`(기본값 클로저 `completion: () -> Void = {}`)는
    본문이 아니다 (chat-ios #1891, auth-ios #234, ai-agent-ios #1077 Damon 리뷰). 서명 길이로 자르지 않고 괄호 짝을 따라간다
    (uikit-ios #1535, ai-agent-ios #1078 Kai 리뷰). 괄호 밖에서 다음 선언이나 `}`를 만나면 본문 없는 선언(protocol 요구 사항)이라 None."""
    depth = 0
    for x in range(k, i):
        if x > k and depth == 0 and _DECL_START.match(code[x]):
            return None
        for c in range(col if x == k else 0, len(code[x])):
            ch = code[x][c]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0 and ch == "}":
                return None
            elif ch == "{" and depth == 0:
                return x, c
    return None


# 함수 머리가 끝난 뒤 괄호 밖에서 새 줄이 이렇게 시작하면 앞 함수에는 본문이 없다
_DECL_START = re.compile(r"\s*(?:@\w|#\w|(?:public|private|fileprivate|internal|open|final|override|static|class|mutating|nonisolated|"
                         r"convenience|required|func|init|deinit|var|let|case|subscript|typealias|associatedtype|struct|enum|protocol|"
                         r"extension|actor)\b)")


def _stays_open(code, b, i, col=None):
    """b줄 col열(없으면 첫 `{`)의 `{`가 i줄 앞까지 닫히지 않는지. 합계만 세면 닫힌 함수 뒤에 열린 `class Inner {`를 그 함수의 본문으로 읽는다."""
    depth = 0
    for x in range(b, i):
        for ch in code[x][(code[x].index("{") if col is None else col) if x == b else 0:]:
            depth += {"{": 1, "}": -1}.get(ch, 0)
            if depth == 0:
                return False
    return depth > 0


def _var_alive(code, k, name, i, kw="var"):
    """k줄에서 선언한 `var name`(kw가 let이면 `let name`)이 i줄에서도 유효한지. 선언 뒤 블록이 먼저 닫히면 끝난 것이고, `if var`,
    `while var`, `for var`의 이름은 그 본문이 닫히면 끝난다."""
    d = re.search(r"\b" + kw + r"\s+" + re.escape(name) + r"\b", code[k])
    cond = re.search(r"\b(?:if|while|for)\b", code[k][:d.start()])
    depth, opened = 0, False
    for x in range(k, i):
        for ch in code[x][d.end() if x == k else 0:]:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
            if depth < 0 or (cond and opened and depth == 0):
                return False
    return not cond or opened and depth > 0


def _element_is_value(text, code, decl, base, members, root):
    """`base<members>[key]?.field`가 바꾸는 컬렉션의 원소가 값 타입인지. 원소 타입은 컬렉션 선언(`var items: [K: V]`)에서 읽고,
    이 파일에 없으면 repo에서 찾는다. `var next = items`처럼 다른 이름을 복사했으면 그 이름의 선언을 본다."""
    names = members.split(".")[1:]
    recv, explicit = None, False
    if names:
        coll = names[-1]
        recv = base
        via = names[:-1]
    else:
        via = []
        src = re.search(r"\bvar\s+" + re.escape(base) + r"\s*(?::\s*(\[[^\]=]+\]))?\s*(?:=\s*(self\.)?([\w.]+)\s*$)?",
                        code[decl])
        if src and src.group(1):
            return _is_value_name(text, root, _element_of(src.group(1)), _owner_type(code, decl))
        if not (src and src.group(3)):
            return False
        explicit = bool(src.group(2))
        parts = src.group(3).split(".")
        coll = parts[-1]
        recv = parts[-2] if len(parts) > 1 else None
    pat = re.compile(r"\b(?:var|let)\s+" + re.escape(coll) + r"\s*:\s*(\[[^\]=\n]+\])")
    # 같은 이름의 컬렉션이 다른 타입에도 있으면, 바꾸는 줄을 가진 타입(같은 이름의 extension 포함)의 선언을 먼저 쓴다
    # (ai-agent-ios #1078, chat-ios #1891 Damon 리뷰). `other.items`처럼 다른 객체의 컬렉션이면 그 객체의 타입에서 찾고, 타입을
    # 모르면 바꾸는 줄을 가진 타입의 같은 이름 컬렉션으로 판단하지 않는다 (ai-agent-ios #1077 Codex 리뷰).
    owner = _owner_type(code, decl)
    if recv:
        owner = _receiver_type(text, code, decl, owner, recv, explicit)
        # `state.other.items`처럼 중간 이름이 있으면 그 이름의 타입을 차례로 따라가 마지막 객체의 타입에서 컬렉션을 찾는다.
        for name in via:
            owner = _member_type(text, root, owner, name) if owner else None
        # 복사해 온 객체(`var next = source.items`의 source)의 타입을 모르면 다른 타입의 같은 이름 컬렉션으로 짐작하지 않고 지금처럼
        # 경고한다 (chat-ios #1891, auth-ios #234, ai-agent-ios #1077 Damon, Codex 리뷰). 사본 자체를 바꾸는 `next.queues[key]`는
        # 사본의 타입을 모르면 이전처럼 파일의 같은 이름 선언을 본다 (v2 StatsServiceReducer.swift의 reducer 사본).
        if not owner and not names:
            return False
    if owner:
        for t in [text] + _repo_texts(root):
            for body in _path_bodies(t, owner):
                # 안쪽 타입(`Store.Inner.items`)의 같은 이름 컬렉션이 아니라 그 타입이 직접 가진 컬렉션을 본다 (ai-agent-ios #1078 Damon 리뷰).
                x = pat.search(_direct(body))
                if x:
                    return _is_value_name(text, root, _element_of(x.group(1)), owner)
    for t in [text] + _repo_texts(root):
        x = pat.search(t)
        if x:
            return _is_value_name(text, root, _element_of(x.group(1)))
    return False


def _receiver_type(text, code, i, owner, recv, explicit=False):
    """i줄에서 쓴 `recv`의 타입 이름. i줄을 감싼 함수의 매개변수와 i줄 앞의 지역 선언(`recv: T`, `let recv = T(`)을 먼저 보고,
    없으면 바꾸는 줄을 가진 타입의 프로퍼티 선언에서 읽는다. 모르면 None.
    같은 이름의 매개변수나 지역 선언은 프로퍼티를 가리므로 프로퍼티보다 먼저 본다. 함수 밖의 다른 함수 매개변수는 보지 않는다
    (chat-ios #1891, auth-ios #234, ai-agent-ios #1077 Damon, Codex 리뷰)."""
    decl = re.compile(r"\b(let|var)\s+" + re.escape(recv) + r"\s*(?::\s*([A-Z][\w.]*)|=\s*([A-Z][\w.]*)\s*\()")
    param = re.compile(r"[(,]\s*(?:\w+\s+)?" + re.escape(recv) + r"\s*:\s*(?:inout\s+)?([A-Z][\w.]*)")
    # `self.other`는 프로퍼티라 매개변수와 지역 선언을 보지 않는다. 지역 선언은 i줄에서 유효한 것만 보고(끝난 `do { let other }`는
    # 아님), 매개변수는 i줄을 감싼 함수들의 서명(여러 줄이어도 본문 `{` 앞까지)에서만 읽는다. 호출 인자 `record(other: ValueStore())`는
    # 선언이 아니다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078, sendbird-ios-distribution #151,
    # desk-ios #107 Damon 리뷰).
    heads, s = [], (None if explicit else _func_start(code, i))
    while s is not None:
        heads.append(s)
        t = _func_start(code, s)
        if t is None or _type_between(code, t, s):
            break
        s = t
    for k in range(i, heads[-1] - 1 if heads else i, -1):
        if k in heads:
            h = re.search(r"(?<![.\w])(?:func|init)\b", code[k])
            b = _body_brace(code, k, h.start(), i + 1) if h else None
            x = param.search(" ".join(code[k:b[0]] + [code[b[0]][:b[1]]])) if b else None
            if x:
                return x.group(1)
            continue
        x = decl.search(code[k])
        if x and _var_alive(code, k, recv, i, x.group(1)):
            return x.group(2) or x.group(3)
    for body in (_path_bodies(text, owner) if owner else []):
        x = decl.search(body)
        if x:
            return x.group(2) or x.group(3)
    return None


def _member_type(text, root, owner, name):
    """`owner` 타입 본문에서 선언한 프로퍼티 `name`의 타입 이름(`let name: T`, `let name = T(`), 모르면 None."""
    decl = re.compile(r"\b(?:let|var)\s+" + re.escape(name) + r"\s*(?::\s*([A-Z][\w.]*)|=\s*([A-Z][\w.]*)\s*\()")
    for t in [text] + _repo_texts(root):
        for body in _path_bodies(t, owner):
            x = decl.search(body)
            if x:
                return x.group(1) or x.group(2)
    return None


def _owner_type(code, i):
    """i줄을 감싼 가장 안쪽 타입 선언(class, struct, actor, enum, extension)의 전체 경로(`B.Store`), 없으면 None.
    `A.Store`와 `B.Store`처럼 바깥 타입만 다른 같은 이름의 타입을 섞지 않으려고 바깥 타입 이름까지 붙인다
    (chat-ios #1891, ai-agent-ios #1078 Damon 리뷰). extension은 적은 이름이 전체 경로다."""
    depth, names = 0, []
    for k in range(i, -1, -1):
        line = code[k] if k < i else ""
        depth += line.count("}") - line.count("{")
        m = re.search(r"\b(class|struct|actor|enum|extension)\s+(?!func\b|var\b|let\b|subscript\b)([\w.]+)[^{;]*\{", code[k]) \
            if k < i else None
        if m and depth < 0:
            names.insert(0, m.group(2))
            if m.group(1) == "extension":
                break
        if depth < 0:
            depth = 0
    return ".".join(names) or None


def _path_bodies(src, path):
    """src에서 전체 경로 `path`(`A.Box`) 타입의 본문들. 바깥 타입 본문 안에서 차례로 찾고, `extension A.Box`도 포함한다.
    이름이 하나면 `_type_bodies`와 같다."""
    parts = path.split(".")
    if len(parts) == 1:
        return _type_bodies(src, path)
    # `extension A.B { final class C {…} }`의 C처럼 앞 경로의 extension 안에서 선언한 타입도 찾는다 (chat-ios #1891, uikit-ios
    # #1535 Damon 리뷰).
    out = _type_bodies(src, path)
    for j in range(1, len(parts)):
        bodies = _type_bodies(src, ".".join(parts[:j]))
        for p in parts[j:]:
            bodies = [b for body in bodies for b in _type_bodies(body, p, direct=True)]
        out += bodies
    return out


def _type_bodies(src, name, direct=False):
    """src에서 `name` 타입(같은 이름의 extension 포함)의 본문들. direct면 src 바로 안에서 선언한 타입만 본다. 더 깊이 중첩된
    `A.Other.Box`는 A 바로 안의 Box가 아니다 (ai-agent-ios #1077 Damon 리뷰)."""
    out = []
    # 이름 뒤의 `.`은 다른 타입이다. `extension A.B`는 A의 본문이 아니고, `extension A.B.C.Nested`는 A.B.C의 본문이 아니다.
    for m in re.finditer(r"\b(?:class|struct|actor|enum|extension)\s+" + re.escape(name) + r"\b(?!\.)[^{;]*\{", src):
        if direct and src[:m.start()].count("{") != src[:m.start()].count("}"):
            continue
        depth, j = 0, m.end() - 1
        for j in range(m.end() - 1, len(src)):
            depth += {"{": 1, "}": -1}.get(src[j], 0)
            if depth == 0:
                break
        out.append(src[m.end():j])
    return out


def _direct(body):
    """타입 본문에서 안쪽 중괄호 안을 지운 것. 그 타입이 바로 가진 선언만 남는다."""
    out, depth = [], 0
    for ch in body:
        if ch == "}":
            depth -= 1
        if depth == 0:
            out.append(ch)
        if ch == "{":
            depth += 1
    return "".join(out)


def _element_of(typ):
    """`[K: V]`, `[V]`의 V."""
    inner = typ.strip()[1:-1]
    return inner.split(":", 1)[1].strip() if ":" in inner else inner.strip()


def _is_value_name(text, root, typ, ctx=None):
    t = re.sub(r"[?!]$", "", typ.strip())
    if not re.fullmatch(r"[\w.]+", t):
        return False
    short = t.split(".")[-1]
    # 선언한 타입(ctx) 안에서 쓴 `Box.Entry`나 `Entry`는 ctx와 그 바깥 경로에서 먼저 찾는다. B 안의 `Box.Entry`는 B.Box.Entry이고,
    # 다른 타입의 같은 이름 Box가 아니다 (uikit-ios #1535, ai-agent-ios #1077 Damon 리뷰).
    parts = ctx.split(".") if ctx else []
    for n in range(len(parts), 0, -1):
        outer = ".".join(parts[:n] + t.split(".")[:-1])
        for src in [text] + _repo_texts(root):
            for body in _path_bodies(src, outer):
                d = _direct(body)
                if re.search(r"\b(?:class|actor)\s+" + re.escape(short) + r"\b", d):
                    return False
                if re.search(r"\b(?:struct|enum)\s+" + re.escape(short) + r"\b", d):
                    return True
    # `A.Entry`처럼 경로가 있으면 A의 본문 안에서 선언한 Entry를 먼저 본다. 같은 파일에 class `B.Entry`가 있어도 A.Entry가
    # struct이면 값 타입이다 (uikit-ios #1535, ai-agent-ios #1077 Damon 리뷰).
    # 세 단계 이상(`A.Box.Entry`)이면 바깥 경로 전체(`A.Box`)로 찾는다. 마지막 바깥 이름(`Box`)만 쓰면 `B.Box`의 본문을 먼저
    # 볼 수 있다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078, desk-ios #107 Damon 리뷰).
    if "." in t:
        outer = t.rsplit(".", 1)[0]
        for src in [text] + _repo_texts(root):
            for body in _path_bodies(src, outer):
                d = _direct(body)
                if re.search(r"\b(?:class|actor)\s+" + re.escape(short) + r"\b", d):
                    return False
                if re.search(r"\b(?:struct|enum)\s+" + re.escape(short) + r"\b", d):
                    return True
    for src in [text] + _repo_texts(root):
        if re.search(r"\b(?:class|actor)\s+" + re.escape(short) + r"\b", src):
            return False
        if re.search(r"\b(?:struct|enum)\s+" + re.escape(short) + r"\b", src):
            return True
    return is_value_type(short)


_REPO_TEXTS = {}


def _repo_texts(root):
    """root 아래 Swift 파일 내용들. 숨은 폴더와 테스트, 예제 폴더는 읽지 않는다. 루트마다 한 번만 읽는다."""
    if not root:
        return []
    if root not in _REPO_TEXTS:
        import os
        out = []
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if not x.startswith(".") and not re.search(r"Tests?$|Sample|Example", x))
            for f in sorted(files):
                if f.endswith(".swift"):
                    try:
                        out.append(read_source(os.path.join(d, f)))
                    except OSError:
                        pass
        _REPO_TEXTS[root] = out
    return _REPO_TEXTS[root]


# FIELD-04: 직렬 큐 블록 안에서 Task를 만들어, 큐가 지키는 순서가 Task 생성 순서뿐임
def _check_queue_task(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\.async\s*(\([^)]*\))?\s*\{\s*$|\.async\s*(\([^)]*\))?\s*\{\s*(\[[^\]]*\]\s*in\s*)?Task\s*(\{|\()", l):
            continue
        if re.search(r"DispatchQueue\.main\.async|\.main\.async", l):
            continue
        if re.search(r"Task\s*(\{|\()", l.split(".async", 1)[1]):
            yield i + 1, "큐 블록 안에서 Task를 만들어 직렬화가 깨집니다"
            continue
        j = i + 1
        while j < len(code) and not code[j].strip():
            j += 1
        if j < len(code) and re.match(r"\s*Task\s*(\{|\(|\.detached)", code[j]):
            yield j + 1, "큐 블록 안에서 Task를 만들어 직렬화가 깨집니다"


# FIELD-05: 다른 모듈이 소유한 chat 모델의 문자열 필드를 읽어 자기 프로퍼티나 키로 씀 (ai-agent, uikit)
FOREIGN_FIELD = r"\bself\.channel\s*\??\s*\.\s*channelURL\b|\bself\.\w+\s*=\s*(self\.)?\w*[cC]hannel\s*\??\s*\.\s*channelURL\b"


# FIELD-07: 일부 필드를 이미 잠금으로 지키는 모델 클래스에 잠금 없는 참조형 필드가 남음
MODEL_FILES = r"^(SendbirdChat/(Message|User|Channel/Model)/|Sources/SendbirdAuth/Common/Model/|AIAgent/Desk/DeskTicket)(?!.*Params)"


def _check_mixed_model(path, text, lines, code):
    if not re.search(r"@Atomic|@InternalAtomic|SafeDictionary|withFieldLock|fieldLock|NSLock\(\)", text):
        return
    if not re.search(r"\bclass\s+\w+", text):
        return
    b = Blocks(code)
    sv = stored_vars(lines, code, b)
    for (_, n), (i, typ, prot, raw) in sorted(sv.items(), key=lambda kv: kv[1][0]):
        if prot or is_value_type(typ) or not typ:
            continue
        if re.search(r"\b(weak|unowned)\b|\blazy\b", code[i]):
            continue
        if re.match(r"\s*(Safe\w+|NSLock|DispatchQueue|SafeSerialQueue)\b", typ):
            continue
        if re.match(r"^\s*_", n):
            continue  # withFieldLock 저장소
        # 고객이 직접 넣는 public 설정값은 빼고, SDK가 고치는 필드(internal(set), private(set), internal)만 본다
        if re.search(r"\b(public|open)\s+var\b", raw) and not re.search(r"\((set)\)", raw):
            continue
        # init과 디코딩에서만 넣는 필드는 뺀다. 컬렉션이거나 같은 파일의 다른 함수가 고치는 필드만 본다.
        coll = re.match(r"\s*(\[|Set<|Dictionary<|Array<)", typ)
        wrx = re.compile(r"(?<![\w.])(?:self\.)?" + n + r"\s*(=(?!=)|\+=|\.(append|insert|remove\w*)\s*\()")
        later = [k + 1 for k, l2 in enumerate(code) if k != i and wrx.search(l2) and not b.in_init(k)
                 and not any(re.search(r"\b" + n + r"\s*!=", code[j]) for j in range(max(0, k - 2), k))]
        if not coll and not later:
            continue
        where = f" (줄 {', '.join(map(str, later[:4]))})" if later else ""
        yield i + 1, f"잠금으로 지키는 필드와 같은 모델에 잠금 없는 참조형 필드 {n}이 있습니다{where}"


# FIELD-08: 오래 사는 매니저가 참조형 저장 필드에 새 객체를 잠금 없이 바꿔 끼움 (읽던 쪽이 해제된 옛 객체를 쥠)
SWAP_FILES = r"(Manager|Main|Collector|Client|Configuration|Router|Dispatcher|Repository|Service|Context)[^/]*\.swift$"


def _check_swap_new_object(path, text, lines, code):
    b = Blocks(code)
    types = Types(code, b)
    sv = stored_vars(lines, code, b, types)
    for i, l in enumerate(code):
        m = re.match(r"^\s*(?:self\.)?(\w+)\s*=\s*(?:self\.)?([A-Z]\w*(?:\.\w+)*\s*\(|create\w*\(|make\w*\()", l)
        key = types.resolve(types.at(i), m.group(1), sv) if m else None
        if key is None:
            continue
        _, typ, prot, raw = sv[key]
        if prot or is_value_type(typ) or re.search(r"\b(weak|unowned|lazy)\b", raw):
            continue
        if re.match(r"\s*(Int|Bool|Double|String|Date|UUID|Set|Array|Dictionary|\[)", typ):
            continue
        if b.in_init(i, m.start(1)) or b.protected(i, m.start(1), own=True):
            continue
        yield i + 1, f"참조형 필드 {m.group(1)}에 새 객체를 잠금 없이 바꿔 끼웁니다"


# ---------------------------------------------------------------------------
# SHARED: 공유 컬렉션과 전역 상태 동시 접근
# ---------------------------------------------------------------------------

# SHARED-01: 잠금 없는 static var (컬렉션이나 참조형)
def _check_static_var(path, text, lines, code):
    b = Blocks(code)
    types = None
    for i, l in enumerate(code):
        m = re.search(r"\bstatic\s+(?:(?:private|fileprivate|internal|public)(?:\(set\))?\s+)*var\s+(\w+)\s*(:\s*([^={]+))?(=\s*(.*))?$", l)
        if not m:
            continue
        rest = l[m.end(1):]
        if re.search(r"\{\s*$", l) and not re.search(r"=", rest):
            continue  # 계산 프로퍼티
        if re.search(r"\{\s*(get|set|return|$)", rest) and "=" not in rest:
            continue
        typ = (m.group(3) or m.group(5) or "").strip()
        if is_value_type(typ):
            continue
        coll = re.match(r"(\[|Set<|Dictionary<|Array<|NSMapTable|NSHashTable|NSMutable)", typ)
        inst = re.search(r"(?i)(instance|shared|cache|registry|observers|delegates|handlers|listeners)$", m.group(1)) \
            and not re.match(r"[\w.]+\.Type\b", typ)
        if not (coll or inst):
            continue
        attr = _prev_attr(code, i)
        if re.search(WRAP, attr):
            continue
        if b.protected(i, static=True, own=True):
            continue
        # 선언에 nonisolated(unsafe)를 붙였으면 작성자가 동시 접근을 직접 맡는다는 표시라 넘어간다.
        # 타입이나 초기값의 잠금 이름(`[String: NSLock]`)은 보호가 아니다.
        if re.search(r"nonisolated\(unsafe\)", lines[i]):
            continue
        name = m.group(1)
        # 같은 파일에서 실제로 고치는 static var만 본다 (선언만 var인 설정값은 뺌)
        wrx = re.compile(r"(?<![\w.])(?:Self\.|\w+\.)?" + name + r"\s*\??\s*(\[[^\]]*\]\s*(=|\+=|-=)(?!=)|\.(append|insert|remove\w*|updateValue|formUnion)\s*\(|(=|\+=|-=)(?!=))")
        # 쓰는 위치(열)의 보호 구간을 본다. 한 줄에 쓴 `lock.withLock { x = 1 }`은 보호로 치고,
        # `cache[key] = NSLock()`처럼 우변에 잠금 이름만 있는 쓰기는 보호로 치지 않는다.
        # 한 줄에 쓰기가 여럿이면 모두 본다. `lock.withLock { cache[a] = 1 }; cache[b] = 2`의 두 번째 쓰기는 보호 밖이다.
        # 쓰기는 선언한 타입 안(이름만, self., Self., 타입 이름.)과 밖의 `타입 이름.변수`만 센다. 같은 파일의 다른 타입에
        # 같은 이름의 static var가 있으면 그 타입의 쓰기는 이 선언의 것이 아니다 (chat-ios #1891, uikit-ios #1535 Kai 리뷰).
        types = types or Types(code, b)
        oq = types.at(i)
        owner = None
        rx_cache = {}
        if oq:
            # 같은 파일에서 이 타입을 상속한 자식, 손자 타입(과 그 extension)과 typealias도 같은 저장소를 쓴다.
            # 자기 static var name을 따로 선언한 타입은 그 선언의 몫이라 뺀다 (auth-ios #234, uikit-ios #1535,
            # ai-agent-ios #1078 Damon 리뷰).
            own = re.compile(r"\bstatic\s+(?:[\w()]+\s+)*var\s+" + re.escape(name) + r"\b")
            family = {oq}
            for t in types.names:
                if t != oq and oq in types.lineage(t) and not any(
                        own.search(code[k]) and types.at(k) == t for s0, e0, n in types.spans if n == t for k in range(s0, e0)):
                    family.add(t)
            family |= {a for a, t in types.alias.items() if t in family}
            owner = (oq, [(s0, e0) for s0, e0, n in types.spans if n in family])
            tail = wrx.pattern.split(r"(?:Self\.|\w+\.)?", 1)[1]

        def rx_at(k):
            if not owner:
                return wrx
            inner = any(s0 < k < e0 for s0, e0 in owner[1])
            # 그 줄에서 이 타입을 가리킬 수 있는 이름. 중첩 타입은 전체 경로와, 바깥 타입 안에서 쓰는 짧은 경로다.
            names = frozenset(r for q in family for r in types.refs(q, k))
            if (names, inner) not in rx_cache:
                alt = "|".join(sorted(map(re.escape, names), key=len, reverse=True))
                # 타입 안에서는 이름만 쓴 것과 `self.`도 센다. static 메서드에서 `self`는 타입 자신이다.
                rx_cache[(names, inner)] = re.compile(r"(?<![\w.])" + (r"(?:[Ss]elf\.|(?:" + alt + r")\.)?" if inner
                                                                     else r"(?:" + alt + r")\.") + tail)
            return rx_cache[(names, inner)]
        writes = [k for k, l2 in enumerate(code)
                  if k != i and name in l2 and any(not b.protected(k, mw.start(), static=True, own=types.at(k) == oq)
                                                   for mw in rx_at(k).finditer(l2))]
        # 쓰는 줄마다 알린다. 선언 한 줄로 알리면 같은 변수에 쓰는 줄을 새로 더해도 기준 목록과 diff 범위에 가려진다.
        # 선언 줄(과 attribute가 있는 윗줄)도 함께 넘긴다. PR이 선언의 보호(@Atomic, nonisolated(unsafe))만 지워도
        # diff 범위가 쓰는 줄의 경고를 버리지 않는다.
        # 윗줄은 지금 무엇이든 넘긴다. `@InternalAtomic`을 빈 줄이나 주석으로 바꾼 PR도 잡아야 하기 때문이다.
        # 윗줄의 일반 주석만 고친 PR은 scan.py가 base에도 같은 경고가 있는지 보고 걸러 낸다.
        decl = {i + 1, i} if i > 0 else {i + 1}
        # 경고와 기준 목록 지문을 선언한 타입과 이름으로 구분한다. 두 타입의 이름과 쓰기 줄이 같으면 줄 글자만으로는
        # 보호를 A에서 B로 옮긴 PR의 새 A 경고가 기존 B 경고로 가려진다 (chat-ios #1891, uikit-ios #1535 외 Damon 리뷰).
        full = f"{owner[0]}.{name}" if owner else name
        # 선언과 쓰는 줄을 감싼 타입의 선언 줄(과 윗줄)도 넘긴다. 타입의 `@MainActor`만 지운 PR도 잡는다
        # (ai-agent-ios #1078 Codex 리뷰).
        # 쓰는 자리를 감싼 블록이 부르는 큐의 선언 줄도 넘긴다. 큐를 concurrent로 바꾼 PR도 잡는다 (ai-agent-ios #1078 Codex 리뷰).
        for k in writes:
            qd = {q for mw in rx_at(k).finditer(code[k]) if not b.protected(k, mw.start(), static=True, own=types.at(k) == oq)
                  for q in b.queue_lines(k, mw.start())}
            yield k + 1, f"잠금 없는 static var {full}(선언 {i + 1}행)을 잠금 없이 고칩니다", \
                decl | _type_heads(types, i) | _type_heads(types, k) | qd, full


# SHARED-02: NSMapTable, NSHashTable, NSMutable* 컨테이너를 잠금 밖에서 고치거나 순회함
NS_TYPES = r"NSMapTable|NSHashTable|NSMutableDictionary|NSMutableArray|NSMutableSet|NSMutableOrderedSet|NSPointerArray|NSCountedSet"
NS_MUT = r"\.(setObject|removeObject|removeAllObjects|addObject|addObjects|removeObjects|insert|add|remove|addPointer|removePointer|compact|objectEnumerator|keyEnumerator|allObjects)\b"


def _check_ns_container(path, text, lines, code):
    names = set()
    for l in code:
        for m in re.finditer(r"\b(?:var|let)\s+(\w+)\s*(?::\s*(?:" + NS_TYPES + r")\b|=\s*(?:" + NS_TYPES + r")\b)", l):
            names.add(m.group(1))
        m = re.search(r"\b(?:var|let)\s+(\w+)\s*:\s*Safe\w+<[^>]*(" + NS_TYPES + r")", l)
        if m:
            src = m.group(1)
            for l2 in code:
                m2 = re.search(r"\b(?:let|var)\s+(\w+)\s*=\s*(?:self\.)?" + src + r"\[", l2)
                if m2:
                    names.add(m2.group(1))
    if not names:
        return
    b = Blocks(code)
    rx = re.compile(r"(?<![\w.])(?:self\.)?(" + "|".join(map(re.escape, names)) + r")\s*\??" + NS_MUT)
    for i, l in enumerate(code):
        for m in rx.finditer(l):
            if b.in_init(i, m.start()):
                continue
            if b.protected(i, m.start()):
                continue
            yield i + 1, f"스레드 안전하지 않은 {m.group(1)}을 잠금 밖에서 고치거나 순회합니다"
            break


# SHARED-03: 오래 사는 공유 객체(매니저, 캐시, 저장소)의 컬렉션 var를 잠금 밖에서 고침
SHARED_FILES = r"(Manager|Cache|Storage|Store|Collector|Broadcaster|Dispatcher|Registry|Repository|Synchronizer|Tracker|Deduplicator|Pool|Main)[^/]*\.swift$"
COLL_TYPE = re.compile(r"^\s*(\[.*\]|Set<.*>|Dictionary<.*>|Array<.*>)\s*[?!]?\s*$")
COLL_INIT = re.compile(r"^\s*(\[\s*:?\s*\]|Set<.*>\(\)|\[.*\]\(\)|Dictionary<.*>\(\)|Array<.*>\(\))")


def _check_shared_collection(path, text, lines, code):
    b = Blocks(code)
    types = Types(code, b)
    sv = stored_vars(lines, code, b, types)
    names = {}
    for key, (i, typ, prot, raw) in sv.items():
        if prot:
            continue
        # struct의 저장 컬렉션은 값의 일부다. mutating 함수가 값 사본을 고치고, 보호는 그 struct를 든 프로퍼티 몫이다
        # (`_check_update_unprotected`와 같은 기준, ai-agent-ios #1078 Codex 리뷰: DelightCore `StatQueueStorage.protected`).
        if types.kinds.get(key[0]) == "struct":
            continue
        if COLL_TYPE.match(typ) or COLL_INIT.match(typ):
            names[key] = i
    if not names:
        return
    rx = re.compile(r"(?<![\w.$])(?:self\.)?(" + "|".join(sorted({re.escape(n) for _, n in names})) + r")\s*\??\s*"
                    r"(\[[^\]]*\]\s*(=|\+=|-=)(?!=)|\.(append|insert|remove\w*|update\w*|formUnion|subtract|merge|sort|reverse|popLast|popFirst|swapAt)\s*\(|(\+=|-=)|=(?!=)\s*\S)")
    writes, cols = {}, {}
    for i, l in enumerate(code):
        for m in rx.finditer(l):
            n = m.group(1)
            # 쓰는 줄을 품은 타입(과 같은 파일의 조상)이 선언한 프로퍼티에만 잇는다
            key = types.resolve(types.at(i), n, sv)
            if key not in names:
                continue
            if b.in_init(i, m.start()) or b.protected(i, m.start(), own=True):
                continue
            if re.search(r"\b(let|var)\s+" + n + r"\b", l):
                continue
            # 부르는 자리가 모두 잠금 안인 private 함수(`setLocked`)의 쓰기는 그 잠금이 지킨다. 함수 안에서 다른 큐나 Task로 넘긴
            # 쓰기는 부르는 자리의 잠금이 지키지 않는다 (ai-agent-ios #1078 Codex 리뷰, v2 CacheManager.Template.swift 384행과 385행).
            if _helper_guarded(b, code, i, m.start()):
                continue
            if i + 1 not in writes.setdefault(key, []):
                writes[key].append(i + 1)
                cols[(key, i + 1)] = m.start()
    # 잠금 밖에서 쓰는 줄마다 알린다. 선언 줄에 한 번만 알리면 메서드에 쓰기를 새로 더한 PR에서
    # 선언 줄이 바뀌지 않아 diff 범위에 가려진다 (ai-agent-ios #1078 Codex 리뷰).
    # SHARED-01처럼 선언 줄과 그 윗줄도 함께 넘겨, 선언의 보호만 지운 PR도 쓰는 줄의 경고를 낸다.
    for key, ws in sorted(writes.items(), key=lambda kv: names[kv[0]]):
        i = names[key]
        decl = {i + 1, i} if i > 0 else {i + 1}
        full = f"{key[0]}.{key[1]}" if key[0] else key[1]
        for w in ws:
            # private 함수 안의 쓰기면 그 함수를 부르는 줄과 윗줄도 넘긴다. 부르는 자리의 잠금만 지운 PR도 쓰는 줄의 경고를 낸다.
            via = {n for k, _ in (_private_helper_calls(code, w - 1) or []) for n in (k, k + 1)}
            yield w, f"공유 객체의 컬렉션 {full}(선언 {i + 1}행)을 잠금 없이 고칩니다", \
                decl | via | _type_heads(types, i) | _type_heads(types, w - 1) | b.queue_lines(w - 1, cols[(key, w)]), full


def _helper_guarded(b, code, i, col):
    """i줄 col열의 쓰기가 private 함수 안에 있고, 그 함수를 부르는 자리가 모두 같은 잠금이나 직렬 큐 안에서 바로 부르는 호출인지.
    함수 참조(`async(execute: setLocked)`, `callback = setLocked`, `return self.setLocked`, `#selector(setLocked)`)는 나중에 잠금 밖에서
    돌 수 있고, 서로 다른 잠금(lockA, lockB)으로 부르면 두 호출이 겹칠 수 있다. 함수 안의 클로저(완료 콜백, 다른 큐, Task)에서 쓰는
    줄도 부르는 자리의 잠금이 끝난 뒤에 돈다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078,
    sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰)."""
    if b.in_closure(i, col):
        return False
    fs = _func_start(code, i)
    calls = _private_helper_calls(code, i)
    if not calls:
        return False
    name = re.search(r"\bfunc\s+(\w+)", code[fs]).group(1)
    guards = set()
    for k, c in calls:
        if not re.match(re.escape(name) + r"\s*\(", code[k][c:]) or re.search(r"#selector\s*\(\s*(?:self\.)?$", code[k][:c]):
            return False
        if not b.protected(k, c, own=True):
            return False
        guards.add(_guard_at(b, code, k, c))
    return len(guards) == 1 and None not in guards


def _guard_at(b, code, k, c):
    """k줄 c열을 지키는 잠금이나 큐의 이름(`self.`는 뗌). 가장 안쪽 sync 블록의 머리(`lock.withLock {`, `queue.sync {`)에서 읽고,
    없으면 앞의 `lock.lock()`에서 읽는다. 모르면 None."""
    hs = list(b.hstart[k])
    for c0, op, h in b.hevents[k]:
        if c0 >= c:
            break
        if op == "push":
            hs.append(h)
        elif hs:
            hs.pop()
    for kind, h in reversed(list(zip(b.stack_at(k, c), hs))):
        if kind in ("task", "task_detached", "async", "closure"):
            return None
        if kind == "sync":
            g = re.search(r"((?:\w+\.)*\w+)\s*\??\.\w+\s*(?:\(|\{|$)", h[0].strip())
            return re.sub(r"^self\.", "", g.group(1)) if g else None
    if b.locked[k]:
        for j in range(k, -1, -1):
            g = re.search(r"((?:\w+\.)*\w+)\.lock\(\)", code[j])
            if g and LOCK_CALL.search(code[j]):
                return re.sub(r"^self\.", "", g.group(1))
    return None


def _private_helper_calls(code, i):
    """i줄을 감싼 함수가 private이나 fileprivate 함수면 그 이름을 쓴 다른 자리들 [(줄, 열)], 아니면 None. 같은 파일에서만 부를 수
    있으므로 이 파일의 자리가 전부다."""
    fs = _func_start(code, i)
    if fs is None:
        return None
    m = re.search(r"\b(?:private|fileprivate)\s+(?:(?:static|final|override|mutating)\s+)*func\s+(\w+)", code[fs])
    if not m:
        return None
    rx = re.compile(r"(?<![\w$])" + re.escape(m.group(1)) + r"\b")
    return [(k, x.start()) for k, l in enumerate(code) for x in rx.finditer(l) if not (k == fs and x.start() == m.start(1))]


# SHARED-04: 여러 스레드가 쓰는 큐, 세션, 잠금, 중복 제거기를 lazy var로 만듦 (처음 접근이 겹치면 둘이 생김)
def _check_lazy_sync(path, text, lines, code):
    for i, l in enumerate(code):
        m = re.search(r"\blazy\s+var\s+(\w+)\s*(?::\s*([\w.<>?!\[\]: ]+?))?\s*=\s*(.*)$", l)
        if not m:
            continue
        typ, init = (m.group(2) or ""), m.group(3)
        hit = re.search(r"(Queue|URLSession|Lock|Deduplicator|Semaphore|DispatchGroup)\b", typ) or \
            re.match(r"(DispatchQueue|OperationQueue|SafeSerialQueue|URLSession|NSLock|NSRecursiveLock|DispatchSemaphore|DispatchGroup|\w*Deduplicator)\s*[(.]", init)
        if not hit and init.strip().startswith("{"):
            body = "\n".join(code[i:i + 8])
            hit = re.search(r"\b(DispatchQueue|OperationQueue|SafeSerialQueue|URLSession)\s*\(|create\w*URLSession\(", body)
        if hit:
            yield i + 1, f"lazy var {m.group(1)}는 스레드 안전하지 않게 초기화됩니다"


# SHARED-05: 함수 안 지역 var 컬렉션이나 카운터를 비동기 콜백(DispatchGroup, 반복 로드)에서 잠금 없이 고침
def _check_captured_local(path, text, lines, code):
    b = Blocks(code)
    seen = set()
    for i, l in enumerate(code):
        if not re.search(r"\.enter\(\)|\bDispatchGroup\(\)", l):
            continue
        # enter() 앞쪽 20줄에서 지역 var를 찾는다
        names = set()
        for k in range(max(0, i - 20), i + 1):
            for m in re.finditer(r"^\s*var\s+(\w+)\s*(?::\s*[^=]+)?=\s*(.*)$", code[k]):
                if not b.member_level(k):
                    names.add(m.group(1))
        if not names:
            continue
        rx = re.compile(r"(?<![\w.])(" + "|".join(map(re.escape, names)) + r")\s*(\[[^\]]*\]\s*=(?!=)|\.(append|insert|remove\w*)\s*\(|\+=|-=)")
        for j in range(i + 1, min(len(code), i + 40)):
            if j in seen:
                continue
            for m in rx.finditer(code[j]):
                if b.in_closure(j, m.start()) and not b.protected(j, m.start()):
                    seen.add(j)
                    yield j + 1, f"비동기 콜백이 지역 변수 {m.group(1)}를 잠금 없이 고칩니다"
                    break


# SHARED-07: Dictionary(uniqueKeysWithValues:)는 키가 겹치면 종료함 (여러 줄에 나눠 쓴 호출도 봄)
def _check_unique_keys(path, text, lines, code):
    for i, l in enumerate(code):
        if re.search(r"Dictionary\s*\(\s*uniqueKeysWithValues\s*:", l):
            yield i + 1, "키가 겹치면 종료합니다"
        elif re.search(r"Dictionary\s*\(\s*$", l) and i + 1 < len(code) and re.match(r"\s*uniqueKeysWithValues\s*:", code[i + 1]):
            yield i + 1, "키가 겹치면 종료합니다"


# ---------------------------------------------------------------------------
# SAFE: Safe 컬렉션과 스레드 안전 래퍼 안의 잠금 누락
# ---------------------------------------------------------------------------

SAFE_FILES = r"(^|/)(Safe\w*|\w*Atomic\w*|\w*ThreadSafe\w*|SBUPropertyWrapper)\.swift$"


# SAFE-01: 스레드 안전 래퍼 안에서 내부 저장소를 큐나 잠금 밖에서 읽거나 씀
def _check_safe_storage(path, text, lines, code):
    b = Blocks(code)
    # 큐나 잠금을 가진 타입과 그 저장 var를 모은다
    guarded = {}
    for i, l in enumerate(code):
        m = re.search(r"\b(class|struct|actor)\s+(\w+)", l)
        # `{`를 다음 줄에 두거나 채택 목록을 여러 줄로 넘겨도 본문을 찾는다 (sendbird-ios-distribution #151 Damon 리뷰).
        if not m or "{" not in code[_brace_line(code, i)]:
            continue
        end = body_end(code, b, i)
        body = range(i + 1, end)
        d = b.depth(i) + 1
        has_guard = any(re.search(r"\b(let|var)\s+(queue|lock|atomicQueue|\w*Lock)\b", code[k]) and b.depth(k) == d for k in body)
        if not has_guard:
            continue
        store = set()
        for k in body:
            if b.depth(k) != d:
                continue
            mm = re.match(r"^\s*(?:(?:private|fileprivate|internal|public|@_spi\(\w+\))\s+)*var\s+(\w+)\s*[:=]([^{]*)$", code[k])
            if mm and not re.search(r"(?i)(queue|lock)", mm.group(1)):
                store.add(mm.group(1))
        if store:
            guarded[m.group(2)] = (store, i, end)
    if not guarded:
        return
    for tname, (store, start, end) in guarded.items():
        spans = [(start, end)]
        for i, l in enumerate(code):
            if re.search(r"\bextension\s+" + tname + r"\b", l):
                spans.append((i, body_end(code, b, i)))
        rx = re.compile(r"(?<![\w$.])(?:self\.|lhs\.|rhs\.)?(" + "|".join(map(re.escape, store)) + r")\b(?!\s*:)")
        for s0, e0 in spans:
            for i in range(s0 + 1, min(e0, len(code))):
                for m in rx.finditer(code[i]):
                    st = b.stack_at(i, m.start())
                    if not st or st[-1] in TYPE_KINDS:
                        continue  # 선언 줄
                    if b.in_init(i, m.start()) or b.protected(i, m.start(), own=True):
                        continue
                    yield i + 1, f"{tname}의 내부 저장소 {m.group(1)}를 큐나 잠금 밖에서 씁니다"
                    break


# SAFE-02: 안에 큐가 있는 struct(SortedArray)를 보호 없는 저장 var로 들고 있음
def _check_inner_queue_struct(path, text, lines, code):
    b = Blocks(code)
    for (_, n), (i, typ, prot, raw) in stored_vars(lines, code, b).items():
        if prot or not re.match(r"\s*SortedArray<", typ):
            continue
        if re.search(r"\{\s*$", code[i]):
            continue  # 계산 프로퍼티
        yield i + 1, f"SortedArray 저장 프로퍼티 {n}에 @Atomic이 없습니다"


# 메인 스레드에서만 도는 화면, 테마, 리소스 코드 (SHARED-01은 여기를 보지 않음)
SKIP_A_UI = r"(^|/)(Tests?|.*Tests|\w*Test[\w-]*|QuickStart|Demos?|Utils/AppInfoSetting|\w*TestHelper|Sample[^/]*|Example[^/]*|Views?|Theme|Resources|Enums|SendbirdSwiftUI)/|Window\.swift$"

SKIP_A_UI_MODULE = SKIP_A_UI.replace("|Views?|", "|Views?|ViewData|Module|")


RULES = [
    {"id": "FIELD-01", "type": "field", "level": "warning",
     "title": "로그 보간에 chat 채널 객체를 통째로 넣음 (description이 채널 전체를 인코딩)",
     "check": _check_log_model, "unless": r"safeDescription|crash-rule-ok", "unless_raw": True},
    {"id": "FIELD-02", "type": "field", "level": "warning",
     "title": "update(with:) 계열 함수가 잠금 없는 참조형 저장 필드를 바꿔 끼움",
     "skip_files": SKIP_A_UI_MODULE.replace("|ViewData|", "|ViewData|ViewModel|PropertyWrapper|Localization|Cells|Components|Util|")[:-len("|Window\\.swift$")] + r"|Window\.swift$|Params\.swift$|MarkdownUI/|Deprecated/|PropertyWrappers/",
     "check": _check_update_unprotected},
    {"id": "FIELD-03", "type": "field", "level": "warning",
     "title": "컬렉션에서 꺼낸 캐시 객체의 참조형 필드를 그 자리에서 바꿈",
     "check": _check_field_through_subscript, "repo": True},
    {"id": "FIELD-04", "type": "field", "level": "warning",
     "title": "직렬 큐 블록 안에서 Task를 만들어 이벤트 처리 순서와 배타성이 깨짐",
     "check": _check_queue_task},
    {"id": "FIELD-05", "type": "field", "level": "warning",
     "title": "chat 캐시 채널의 channelURL을 다시 읽어 자기 값이나 키로 씀",
     "files": r"^AIAgent/", "regex": FOREIGN_FIELD},
    {"id": "FIELD-06", "type": "field", "level": "warning",
     "title": "캐시 인스턴스를 같은 인스턴스 검사 없이 update(with:)로 갱신함",
     "check": _check_self_update},
    {"id": "FIELD-07", "type": "field", "level": "warning",
     "title": "잠금으로 지키는 필드와 같은 모델에 잠금 없는 참조형 필드가 남음",
     "files": MODEL_FILES, "check": _check_mixed_model},
    {"id": "FIELD-08", "type": "field", "level": "warning",
     "title": "오래 사는 매니저가 참조형 필드에 새 객체를 잠금 없이 바꿔 끼움",
     "files": SWAP_FILES, "skip_files": SKIP_A_UI_MODULE, "check": _check_swap_new_object},
    {"id": "SHARED-01", "type": "shared", "level": "warning",
     "title": "잠금 없는 static var",
     "skip_files": SKIP_A_UI, "check": _check_static_var},
    {"id": "SHARED-02", "type": "shared", "level": "warning",
     "title": "NSMapTable이나 NSMutable 컨테이너를 잠금 밖에서 고치거나 순회함",
     "check": _check_ns_container},
    {"id": "SHARED-03", "type": "shared", "level": "warning",
     "title": "공유 매니저나 캐시의 컬렉션 var를 잠금 없이 고침",
     "files": SHARED_FILES, "skip_files": SKIP_A_UI_MODULE, "check": _check_shared_collection},
    {"id": "SHARED-04", "type": "shared", "level": "warning",
     "title": "큐, 세션, 잠금을 lazy var로 만들어 처음 접근이 겹치면 둘이 생김",
     "skip_files": SKIP_A_UI_MODULE, "check": _check_lazy_sync},
    {"id": "SHARED-05", "type": "shared", "level": "warning",
     "title": "비동기 콜백이 지역 var 컬렉션이나 카운터를 잠금 없이 고침",
     "check": _check_captured_local},
    {"id": "SHARED-07", "type": "shared", "level": "warning",
     "title": "Dictionary(uniqueKeysWithValues:)는 키가 겹치면 종료함",
     "check": _check_unique_keys},
    {"id": "SAFE-01", "type": "new:unsafe-collection", "level": "warning",
     "title": "스레드 안전 래퍼가 내부 저장소를 큐나 잠금 밖에서 씀",
     "files": SAFE_FILES, "check": _check_safe_storage},
    {"id": "SAFE-02", "type": "new:unsafe-collection", "level": "error",
     "title": "안에 큐가 있는 SortedArray를 보호 없는 저장 var로 들고 있음",
     "check": _check_inner_queue_struct},
]

# 테스트, 샘플, 데모 앱은 보지 않는다 (스캐너 기본값에 QuickStart, Demos, 테스트 도우미, 앱 설정 화면을 더함)
SKIP_A = (r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*"
          r"|fastlane|vendor|ThirdParty|QuickStart|Demos?|Utils/AppInfoSetting|\w*TestHelper|\w*Test[\w-]*)/")
for _r in RULES:
    _r.setdefault("skip_files", SKIP_A)
