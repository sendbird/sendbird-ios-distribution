# -*- coding: utf-8 -*-
# 묶음 H: 원인을 못 찾고 닫았던 지난 크래시를 그 버전 코드와 다시 맞춰 보고 찾은 모양 (opsmap/*.json).
import re

SKIP = (r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*"
        r"|fastlane|vendor|ThirdParty)/")

FUNC_RE = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:private|fileprivate|internal|public|package|open|override|static|class|final|mutating|nonisolated|@objc)\s+)*(?:func\s+\w+|init\s*[?!]?\s*[(<]|deinit\b)")


def _func_span(code, line):
    """line(0부터)을 감싸는 함수의 (시작, 끝) 줄 번호(0부터). 선언 줄을 위로 찾고 중괄호로 끝을 찾는다."""
    for s in range(line, -1, -1):
        if FUNC_RE.match(code[s]):
            depth, seen = 0, False
            for j in range(s, len(code)):
                for c in code[j]:
                    if c == "{":
                        depth += 1; seen = True
                    elif c == "}":
                        depth -= 1
                if seen and depth <= 0:
                    return (s, j) if j >= line else None
            return None
    return None


def _block_end(text, o):
    """text[o]의 `{`와 짝인 `}`의 위치. 짝이 없으면 text 끝."""
    depth = 0
    for q in range(o, len(text)):
        depth += {"{": 1, "}": -1}.get(text[q], 0)
        if depth == 0:
            return q
    return len(text)


def _cond_bindings(text, name):
    """text 안 guard, if, while 조건의 `let name = (self.)?x` binding마다 (위치, `self.`를 붙였는지, x, 그 이름이 유효한 범위의 끝).
    조건은 괄호 밖의 첫 `{`까지 읽는다. 조건 안 클로저(`contains(where: { $0 })`)는 괄호 안이라 본문으로 보지 않는다
    (auth-ios #234, ai-agent-ios #1077 Damon 리뷰). if와 while의 binding은 본문 블록 안에서만, guard의 binding은 guard를 감싼
    블록의 끝까지만 유효하다. 안쪽 블록에서 끝난 guard는 그 뒤의 같은 이름을 가리지 않는다 (auth-ios #234, ai-agent-ios #1077 Damon 리뷰)."""
    out = []
    for k in re.finditer(r"\b(guard|if|while)\b", text):
        p, depth = k.end(), 0
        while p < len(text) and not (text[p] == "{" and depth == 0):
            depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(text[p], 0)
            p += 1
        if p >= len(text):
            continue
        # 조건 안 괄호와 클로저(`contains(where: { if ok, let db = temporary … })`)의 안쪽 글자는 지운다. 그 안의 binding은 클로저
        # 안의 if가 따로 수집하고, 바깥 조건의 binding이 아니다 (auth-ios #234, ai-agent-ios #1077 Damon 리뷰). 괄호 자체는 남겨서
        # `let db = openTemporary()`를 호출로 읽는다.
        cond, d = [], 0
        for ch in text[k.end():p]:
            d -= ch in ")]}"
            cond.append(ch if d == 0 else " ")
            d += ch in "([{"
        cond = "".join(cond)
        if k.group(1) == "guard":
            cond = re.sub(r"\belse\s*$", "", cond)
            o, d = None, 0
            for q in range(k.start() - 1, -1, -1):
                d += {"}": 1, "{": -1}.get(text[q], 0)
                if d < 0:
                    o = q
                    break
            live = _block_end(text, o) if o is not None else len(text)
        else:
            live = _block_end(text, p)
        for b in re.finditer(r"(?:^|,)\s*(?:let|var)\s+" + re.escape(name) + r"\s*=\s*(self\.)?(\w+)\b(?!\s*[(.\[])", cond):
            out.append((k.end() + b.start(), bool(b.group(1)), b.group(2), live))
    return sorted(out)


def _depth(text):
    """text를 읽은 뒤 열려 있는 중괄호의 수. 조건 안 클로저인지만 본다. `if case (let db, _) = (handle, true)`의 괄호 안 패턴은
    클로저가 아니라 조건의 binding이다 (desk-ios #107 Damon 리뷰)."""
    return text.count("{") - text.count("}")


def _after_repeat(text, at):
    """at 바로 앞이 `repeat { … }` 블록의 닫는 `}`인지."""
    q = len(text[:at].rstrip()) - 1
    if q < 0 or text[q] != "}":
        return False
    depth = 0
    for o in range(q, -1, -1):
        depth += {"}": 1, "{": -1}.get(text[o], 0)
        if depth == 0:
            return bool(re.search(r"\brepeat\s*$", text[:o]))
    return False


def _local_live(text, name, at):
    """text 안의 지역 선언 `let name`, `var name` 가운데 at 자리에서 아직 유효한 것이 있는지. 선언을 감싼 블록이 at 전에 끝났으면
    그 이름은 블록 밖에서 다시 바깥의 이름이다. 안쪽 if나 do에서 끝난 `guard let db = handle` 뒤의 `sqlite3_close(db)`는 저장
    프로퍼티 db를 닫는다 (uikit-ios #1535, sendbird-ios-distribution #151 Damon 리뷰)."""
    # if, while 조건의 binding(`if let db = handle`, `while let db = handle`, `if case let db? = handle`)은 본문 블록 안에서만
    # 유효하다. 본문이 끝난 뒤의 `sqlite3_close(db)`는 저장 프로퍼티 db를 닫는다 (chat-ios #1891, uikit-ios #1535,
    # ai-agent-ios #1077, #1078, desk-ios #107 Damon 리뷰).
    conds = []
    for k in re.finditer(r"(?<!#)\b(?:if|while)\b", text):
        # `#if DEBUG`는 컴파일 조건이고, `repeat { … } while x`의 while은 본문이 없다. 둘 다 다음 `{`까지를 조건으로 읽으면
        # 그 사이의 `var db`를 조건의 binding으로 보게 된다 (chat-ios #1891, auth-ios #234 Damon 리뷰).
        if k.group(0) == "while" and _after_repeat(text, k.start()):
            continue
        p, depth = k.end(), 0
        while p < len(text) and not (text[p] == "{" and depth == 0):
            depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(text[p], 0)
            p += 1
        if p < len(text):
            conds.append((k.end(), p, _block_end(text, p)))
    for d in re.finditer(r"\b(?:let|var)\s+" + re.escape(name) + r"\b", text):
        # 조건 안 클로저의 if처럼 겹치면 가장 안쪽 조건의 binding이다. 조건의 괄호나 클로저 안(`contains(where: { let db = item … })`)의
        # 선언은 조건의 binding이 아니라 그 클로저의 지역 이름이다. 클로저 안에서만 유효하다 (uikit-ios #1535, ai-agent-ios #1078
        # Damon 리뷰).
        body = max(((b, p, e) for b, p, e in conds if b <= d.start() < p and _depth(text[b:d.start()]) == 0), default=None)
        body = body[1:] if body else None
        if body:
            if body[0] < at <= body[1]:
                return True
            continue
        o, depth = None, 0
        for q in range(d.start() - 1, -1, -1):
            depth += {"}": 1, "{": -1}.get(text[q], 0)
            if depth < 0:
                o = q
                break
        if o is None or d.start() < at <= _block_end(text, o):
            return True
    return False


CLOSE_RE = re.compile(r"\bsqlite3_close(?:_v2)?\s*\(\s*(?:self\.)?(\w+)\s*\)")


def _db_close_keeps_pointer(path, text, lines, code):
    # sqlite3_close에 저장 프로퍼티(또는 그것을 꺼낸 지역 이름)를 넘기고, 같은 함수에서 그 프로퍼티를 nil로 비우지 않음.
    # 쿠팡이츠 Sqlite3 크래시(Chat 4.29.2): close()가 포인터를 남겨 다음 clear()가 닫힌 핸들로 prepare를 부름.
    for i, l in enumerate(code):
        m = CLOSE_RE.search(l)
        if not m:
            continue
        arg = m.group(1)
        f = _func_span(code, i)
        if not f:
            continue
        body = code[f[0]:f[1] + 1]
        # deinit에서 닫으면 객체가 사라져 같은 객체가 닫힌 핸들을 다시 쓸 일이 없다 (ai-agent-ios #1077 Codex 리뷰)
        if re.search(r"\bdeinit\b", code[f[0]]):
            continue
        prop = None
        # 조건의 binding은 첫 조건이 아니어도 된다(`guard isOpen, let db = self.database`, 여러 줄 조건 포함). 오른쪽이
        # `openTemporary()`처럼 호출이거나 멤버 접근이면 저장 프로퍼티를 꺼낸 것이 아니다 (ai-agent-ios #1077 Codex 리뷰).
        # cond는 아래에서 축약 binding을 찾을 때 `[^{]*?`로 조건의 앞부분을 건너뛴다 (ai-agent-ios #1078 Damon 리뷰).
        cond = r"\b(?:guard|if|while)\b(?:[^{]*?[\s,])?"
        # 닫는 자리에서 유효한 binding만 따른다(_cond_bindings). 닫기 전에 끝난 블록의 binding은 그 블록 안에서만 쓰이고,
        # 그 뒤의 `guard let database = self.database`처럼 나중 binding이 이름을 다시 묶는다 (auth-ios #234 Damon 리뷰).
        text_body = "\n".join(body)
        at = sum(len(x) + 1 for x in body[:i - f[0]]) + m.start()
        bind = None
        for start, has_self, src, live in _cond_bindings(text_body, arg):
            if start < at <= live:
                bind = (has_self, src)
        # `func closeTemporary(_ database: OpaquePointer)`처럼 인자가 같은 이름이면 `self.` 없이 쓴 이름은 인자다.
        # 저장 프로퍼티는 닫히지 않는다 (ai-agent-ios #1078 Codex 리뷰). 다만 `let database = self.database`로 꺼냈으면 그 이름은
        # 저장 핸들이다 (chat-ios #1891 Damon 리뷰).
        sig = "\n".join(code[f[0]:f[1] + 1]).split("{", 1)[0]
        # `guard let database = database`, `if let db = handle`처럼 `self.` 없이 매개변수를 꺼냈으면 닫는 것은 넘겨받은 핸들이다
        # (desk-ios #107 Damon 리뷰). 다만 `sqlite3_close(self.database)`로 닫으면 닫는 것은 저장 프로퍼티다
        # (chat-ios #1891, ai-agent-ios #1078, uikit-ios #1535 Codex 리뷰).
        if bind and not bind[0] and "self." not in m.group(0) and re.search(r"[(,]\s*(?:\w+\s+)?" + re.escape(bind[1]) + r"\s*:", sig):
            continue
        if not bind and "self." not in m.group(0) and re.search(r"[(,]\s*(?:\w+\s+)?" + re.escape(arg) + r"\s*:", sig):
            continue
        # 축약 binding(guard let database else, if let database {)은 바깥의 같은 이름을 꺼낸 것이라 지역 선언이 아니다
        own = re.sub("(" + cond + r")(?:let|var)\s+" + re.escape(arg) + r"\s*(?=else\b|\{|,)", r"\1", "\n".join(body))
        # `sqlite3_close(self.db)`는 앞에서 `if let db = handle`처럼 같은 이름을 꺼냈어도 저장 프로퍼티 db를 닫는다. 그 프로퍼티를
        # 비우는지 본다 (uikit-ios #1535, sendbird-ios-distribution #151 Damon 리뷰).
        stored = re.search(r"^\s*(?:(?:private|fileprivate|internal|public|package)(?:\(set\))?\s+)*var\s+" + re.escape(arg) + r"\b",
                           "\n".join(code), re.M)
        if "self." in m.group(0) and stored:
            prop = arg
        elif bind:
            prop = bind[1]
        elif _local_live(own, arg, sum(len(x) + 1 for x in own.split("\n")[:i - f[0]]) + m.start()):
            continue                     # 함수 안에서 만든 지역 포인터 (열기 실패 경로)
        elif stored:
            prop = arg
        if not prop:
            continue
        joined = "\n".join(body)
        if re.search(r"(?:self\.)?\b" + re.escape(prop) + r"\s*=\s*nil\b", joined):
            continue
        if re.search(r"\bis(?:Closed|Open)\s*=\s*(?:true|false)\b", joined):
            continue                     # 닫힘 표시를 따로 두고 사용 전에 확인하는 구조
        yield i + 1, f"sqlite3_close 뒤에 {prop}를 nil로 비우지 않습니다. 다음 사용이 닫힌 핸들로 prepare나 step을 부릅니다"


def _logger_formatter_per_call(path, text, lines, code):
    # 로거 파일에서 함수나 계산 프로퍼티 안에서 DateFormatter()를 만듦. static let 초기화 블록은 통과.
    # Prasthana 앱 멈춤(Chat 4.19.0): 로그 한 줄마다 DateFormatter를 만들어 초기화 중 메인이 묶임.
    for i, l in enumerate(code):
        if "DateFormatter()" not in l:
            continue
        head = "\n".join(code[max(0, i - 3):i + 1])
        if re.search(r"\bstatic\s+(let|var)\b|\blazy\s+var\b", head):
            continue
        f = _func_span(code, i)
        prop = any(re.search(r"\bvar\s+\w+\s*:\s*[\w?]+\s*\{", code[j]) for j in range(max(0, i - 6), i))
        if f or prop:
            yield i + 1, "로그 경로에서 DateFormatter를 호출마다 새로 만듭니다. static으로 한 번 만들어 쓰세요"


RULES = [
    {"id": "DB-02", "type": "data", "level": "error", "title": "DB 핸들을 닫은 뒤 저장한 포인터를 nil로 비우지 않음",
     "check": _db_close_keeps_pointer, "skip_files": SKIP},
    {"id": "LOCK-09", "type": "lock", "level": "warning", "title": "로그 한 줄마다 DateFormatter를 새로 만듦",
     "check": _logger_formatter_per_call, "files": r"(^|/)(Logger|Log)[^/]*\.swift$", "skip_files": SKIP},
]
