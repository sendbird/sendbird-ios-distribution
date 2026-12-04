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
        # 조건의 binding은 첫 조건이 아니어도 된다(`guard isOpen, let db = self.database`, 여러 줄 조건 포함).
        # `[^{]*?`로 조건의 앞부분을 건너뛴다 (ai-agent-ios #1078 Damon 리뷰). 오른쪽이 `openTemporary()`처럼 호출이거나
        # 멤버 접근이면 저장 프로퍼티를 꺼낸 것이 아니다 (ai-agent-ios #1077 Codex 리뷰).
        cond = r"\b(?:guard|if|while)\b(?:[^{]*?[\s,])?"
        # 닫는 자리에서 유효한 binding만 따른다. 닫기 전에 끝난 `if let`, `while let` 블록의 binding은 그 블록 안에서만 쓰이고,
        # 그 뒤의 `guard let database = self.database`처럼 나중 binding이 이름을 다시 묶는다 (auth-ios #234 Damon 리뷰).
        text_body = "\n".join(body)
        at = sum(len(x) + 1 for x in body[:i - f[0]]) + m.start()
        bind = None
        for b in re.finditer(cond + r"(?:let|var)\s+" + re.escape(arg) + r"\s*=\s*(self\.)?(\w+)\b(?!\s*[(.\[])", text_body):
            if b.start() >= at:
                break
            if not b.group(0).startswith("guard"):
                o, depth, end = text_body.find("{", b.end()), 0, len(text_body)
                for q in range(o, len(text_body)) if o >= 0 else ():
                    depth += {"{": 1, "}": -1}.get(text_body[q], 0)
                    if depth == 0:
                        end = q
                        break
                if at > end:
                    continue
            bind = b
        # `func closeTemporary(_ database: OpaquePointer)`처럼 인자가 같은 이름이면 `self.` 없이 쓴 이름은 인자다.
        # 저장 프로퍼티는 닫히지 않는다 (ai-agent-ios #1078 Codex 리뷰). 다만 `let database = self.database`로 꺼냈으면 그 이름은
        # 저장 핸들이다 (chat-ios #1891 Damon 리뷰).
        sig = "\n".join(code[f[0]:f[1] + 1]).split("{", 1)[0]
        # `guard let database = database`, `if let db = handle`처럼 `self.` 없이 매개변수를 꺼냈으면 닫는 것은 넘겨받은 핸들이다
        # (desk-ios #107 Damon 리뷰). 다만 `sqlite3_close(self.database)`로 닫으면 닫는 것은 저장 프로퍼티다
        # (chat-ios #1891, ai-agent-ios #1078, uikit-ios #1535 Codex 리뷰).
        if bind and not bind.group(1) and "self." not in m.group(0) and re.search(r"[(,]\s*(?:\w+\s+)?" + re.escape(bind.group(2)) + r"\s*:", sig):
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
            prop = bind.group(2)
        elif re.search(r"\b(?:let|var)\s+" + re.escape(arg) + r"\b", own):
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
