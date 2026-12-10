# -*- coding: utf-8 -*-
# 묶음 D: 입력값 검사 누락(input), 깊은 재귀(new:recursion), 복사 실패 fatalError(new:fatal-copy),
# 크래시는 아니지만 고칠 것(new:not-crash).
import re

# 배포되는 SDK 소스만 본다. 폴더 목록은 sdk_paths.py 한 곳에 있다.
from sdk_paths import SDK
# 기본 제외 경로에 생성 코드와 가져온 외부 코드(SwiftProtobuf)를 더한다.
SKIP = (r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*"
        r"|fastlane|vendor|ThirdParty|SwiftProtobuf|ProtobufSupport|ProtoBuf/Source)/|\.pb\.swift$|TestHelper")


def _block_end(code, start_line, start_col):
    """start_line의 start_col 위치에 있는 `{`의 짝 `}`가 있는 줄 번호(0부터)를 돌려준다."""
    depth = 0
    for i in range(start_line, len(code)):
        line = code[i]
        j0 = start_col if i == start_line else 0
        for ch in line[j0:]:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i
    return len(code) - 1


# ---------------------------------------------------------------------------
# INPUT-05: 0..<N으로 도는 반복 안에서, N을 만든 배열이 아닌 다른 배열을 반복 변수로 첨자 접근
_LOOP_FOR = re.compile(r"\bfor\s+(\w+)\s+in\s+0\s*\.\.<\s*([^{]+?)\s*\{")
_LOOP_EACH = re.compile(r"\(\s*0\s*\.\.<\s*([^)]+?)\s*\)\s*\.forEach\s*\{\s*(?:(\w+)\s+in)?")
_LOOP_SWIFTUI = re.compile(r"\bForEach\(\s*0\s*\.\.<\s*([^,)]+?)\s*[,)][^{]*\{\s*(\w+)\s+in")


def _base_of(bound):
    m = re.match(r"^(?:self\.)?([\w\.]+?)\.count$", bound.strip())
    return m.group(1).split(".")[-1] if m else None


SQLITE_BIND = re.compile(r"\bsqlite3_bind_(text|text16|blob|blob64)\s*\(")


def _check_sqlite_bind(path, text, lines, code):
    """INPUT-09. bind 호출의 여는 괄호부터 짝이 맞는 닫는 괄호까지 세어, 맨 바깥 쉼표로 나눈 마지막 인자가
    nil이나 SQLITE_STATIC이면 걸린다. 인자 안에 괄호가 몇 겹 있어도(Int32(min(n, Int(Int32.max)))) 같다.
    마지막 인자 뒤의 쉼표(Swift 6.1부터 허용)가 남기는 빈 항목은 인자로 치지 않는다."""
    joined = "\n".join(code)
    out = []
    for m in SQLITE_BIND.finditer(joined):
        depth, start, i, args = 1, m.end(), m.end(), []
        while i < len(joined) and depth:
            c = joined[i]
            if c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif c == "," and depth == 1:
                args.append(joined[start:i].strip())
                start = i + 1
            i += 1
        if depth:
            continue
        args.append(joined[start:i - 1].strip())
        if args and not args[-1]:
            args.pop()
        # sqlite3.h: text, text16, blob의 세 번째 인자(값)가 NULL이면 sqlite3_bind_null()과 같아 읽을 버퍼가 없다
        # (ai-agent-ios #1077 Codex 리뷰). blob64는 헤더가 같은 말을 적지 않아 지금처럼 본다.
        if m.group(1) != "blob64" and len(args) > 2 and args[2] == "nil":
            continue
        if args and args[-1] in ("nil", "SQLITE_STATIC"):
            out.append((joined.count("\n", 0, m.start()) + 1, "sqlite3_bind_text/blob에 SQLITE_STATIC(nil)을 넘김"))
    return out


def _nested_args(depth, one=False):
    """괄호를 depth겹까지 짝지어 인자 목록을 읽는 정규식(SwiftLint용). one이면 맨 바깥 쉼표 앞까지 인자 하나만 읽는다."""
    inner = r"\([^()]*\)"
    for _ in range(depth - 1):
        inner = r"\((?:[^()]|" + inner + r")*\)"
    return r"(?:[^()" + ("," if one else "") + r"]|" + inner + r")*"


def _check_loop_index(path, text, lines, code):
    seen = set()
    for i, l in enumerate(code):
        found = []
        for m in _LOOP_FOR.finditer(l):
            found.append((m.group(1), m.group(2), m.end() - 1))
        for m in _LOOP_EACH.finditer(l):
            found.append((m.group(2) or "$0", m.group(1), l.index("{", m.start())))
        for m in _LOOP_SWIFTUI.finditer(l):
            found.append((m.group(2), m.group(1), l.index("{", m.start())))
        for var, bound, col in found:
            base = _base_of(bound)
            end = _block_end(code, i, col)
            vrx = re.compile(r"([\w\.\]\)]+)\[\s*" + re.escape(var) + r"\s*\]")
            before = "\n".join(code[max(0, i - 40):i])
            for k in range(i, min(end + 1, i + 40)):
                for mm in vrx.finditer(code[k] if k != i else code[k][col:]):
                    name = mm.group(1).rstrip("]").split(".")[-1]
                    if base and name == base:
                        continue
                    # 같은 개수로 만든 배열: Array(repeating: ..., count: N)
                    if re.search(r"\b" + re.escape(name) + r"\s*=\s*Array\(\s*repeating:.{0,200}?count:\s*" + re.escape(bound.strip()) + r"\b", before.replace("\n", " ")):
                        continue
                    if (k + 1) not in seen:
                        seen.add(k + 1)
                        yield k + 1, f"0..<{bound.strip()} 반복 안에서 다른 배열을 {var}로 첨자 접근"


# ---------------------------------------------------------------------------
# INPUT-06: 모델 멤버 배열의 [0]을 개수 확인 없이 읽음 (예: message.files[0], metaArrays[0].value[0])
_MEMBER_ZERO = re.compile(r"((?:[\w\]\)]+\.)+\w+|\w+\[0\]\.\w+)\[0\]")


def _check_member_zero(path, text, lines, code):
    for i, l in enumerate(code):
        for m in _MEMBER_ZERO.finditer(l):
            base = m.group(1)
            esc = re.escape(base)
            ctx = "\n".join(code[max(0, i - 4):i + 1])
            if re.search(esc + r"\s*(\.isEmpty|\.count\b|\.first\b|\.indices|\.hasElements)", ctx):
                continue
            yield i + 1, f"{base}[0]을 개수 확인 없이 읽음"
            break


# ---------------------------------------------------------------------------
# INPUT-08: [String: Any]에서 꺼낸 값을 형 검사 없이 JSONSerialization.data(withJSONObject:)에 넣음
_JSER = re.compile(r"JSONSerialization\.data\(\s*withJSONObject:\s*(\w+)\s*[,)]")


def _check_json_any(path, text, lines, code):
    for i, l in enumerate(code):
        m = _JSER.search(l)
        if not m or m.group(1) == "self":
            continue
        var = m.group(1)
        ctx = code[max(0, i - 8):i]
        if any("isValidJSONObject" in c for c in code[max(0, i - 3):i + 1]):
            continue
        bind = None
        for c in reversed(ctx + [l[:m.start()]]):
            b = re.search(r"\b(?:let|var)\s+" + var + r"\b(.*)", c)
            if b:
                bind = b.group(1)
                break
        if bind is None:
            continue
        # 사전이나 배열로 형을 확인했으면 통과
        if re.search(r"as[?!]\s*\[|:\s*\[", bind):
            continue
        # [String: Any]에서 꺼낸 Any 값
        if re.search(r"=\s*[\w\.\?]+\[[^\]]+\]\s*(else|,|$|\?\?)", bind) or re.search(r"=\s*[\w\.\?]+\[[^\]]+\]\s*$", bind.strip()):
            yield i + 1, f"{var}가 Any 값 그대로 JSONSerialization에 들어감"


# ---------------------------------------------------------------------------
# INPUT-13: UInt 카운트를 0 검사와 따로 떨어진 `-= 1`로 줄임
_UINT_COUNT = re.compile(r"\b(memberCount|joinedMemberCount|unreadMessageCount|unreadMentionCount|participantCount|"
                         r"\w*[uU]nread\w*Count|\w*MemberCount)\s*-=\s*")


def _check_uint_count(path, text, lines, code):
    for i, l in enumerate(code):
        if _UINT_COUNT.search(l):
            yield i + 1, "UInt 카운트를 확인과 떨어진 `-=`로 줄임"


# ---------------------------------------------------------------------------
# RECUR-01: 함수가 자기 자신을 다시 부르거나, init이 같은 라벨의 init을 자식마다 부름(입력 길이만큼 깊어지는 재귀)
_FUNC = re.compile(r"\bfunc\s+(\w+)\s*(<[^>]*>)?\s*\(")
_INIT = re.compile(r"(?<![\.\w])init[?!]?\s*\(\s*(\w+)\s*:")


def _check_recursion(path, text, lines, code):
    seen = set()
    for n, msg in _recursion_hits(code):
        if n not in seen:
            seen.add(n)
            yield n, msg


def _recursion_hits(code):
    for i, l in enumerate(code):
        fm = _FUNC.search(l)
        im = _INIT.search(l) if not fm else None
        if not fm and not im:
            continue
        # 본문 시작 `{`
        k, col = i, -1
        while k < min(len(code), i + 8):
            j = code[k].find("{", fm.end() if (k == i and fm) else (im.end() if k == i else 0))
            if j >= 0:
                col = j
                break
            k += 1
        if col < 0:
            continue
        end = _block_end(code, k, col)
        if fm:
            name = fm.group(1)
            rx = re.compile(r"(?<![\w\.])(?:self\.)?" + re.escape(name) + r"\s*\(")
            for b in range(k, end + 1):
                seg = code[b][col + 1:] if b == k else code[b]
                if rx.search(seg) and not re.search(r"\bfunc\s+" + re.escape(name), seg):
                    yield b + 1, f"{name}()가 자기 자신을 다시 부름"
        else:
            label = im.group(1)
            # 자식 목록을 같은 라벨의 init으로 다시 변환하는 자리: children.map(X.init(label:))
            rx = re.compile(r"\.(compactMap|map|flatMap)\(\s*(\w+)\.init\(" + re.escape(label) + r":\)\s*\)")
            for b in range(k, end + 1):
                seg = code[b][col + 1:] if b == k else code[b]
                mm = rx.search(seg)
                # 같은 파일에서 정의한 타입의 init일 때만 본다. String.init(cString:) 같은 표준 타입은 뺀다.
                if mm and re.search(r"\b(struct|enum|class|extension)\s+" + mm.group(2) + r"\b", "\n".join(code)):
                    yield b + 1, f"init({label}:)이 자식마다 같은 라벨의 init을 다시 부름"


# ---------------------------------------------------------------------------
# COPY-01: 런타임 실패(catch, guard 실패, 디코딩 실패) 경로의 fatalError. init(coder:)처럼 닿지 않는 자리는 뺀다.
def _check_fatal_runtime(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\bfatalError\(", l):
            continue
        ctx = "\n".join(code[max(0, i - 3):i + 1])
        if re.search(r"init\??\(\s*coder|NSCoder|required\s+init|unavailable|@available", ctx):
            continue
        if re.search(r"\bcatch\b|\belse\s*\{|\?\?\s*fatalError|\btry\b|\bdecode", ctx):
            yield i + 1, "실패 경로에서 fatalError로 종료"


# ---------------------------------------------------------------------------
# HYG-04: 셀이 가진 이미지 받기 task 속성에 아무 값도 넣지 않아 재사용 때 cancel이 동작하지 않음
_TASK_PROP = re.compile(r"\bvar\s+(\w+)\s*:\s*URLSession\w*Task\?\s*$")


def _check_unassigned_task(path, text, lines, code):
    joined = "\n".join(code)
    for i, l in enumerate(code):
        m = _TASK_PROP.search(l)
        if not m:
            continue
        name = m.group(1)
        if re.search(r"(?<![\w])(?:self\??\.)?" + name + r"\s*=(?!=)", joined.replace(l, "", 1)):
            continue
        yield i + 1, f"{name}에 값을 넣는 곳이 이 파일에 없음"


# ---------------------------------------------------------------------------
# HYG-05: 완료 표시(markReady, leave, finish, resume)를 맡은 defer보다 앞에서 return하는 경로가 있음
_DEFER_DONE = re.compile(r"\b(markReady|markFinished|finish|leave|resume|signal|completion|completionHandler|done)\s*\(")


def _check_defer_after_return(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\bdefer\s*\{", l):
            continue
        body = " ".join(code[i:i + 4])
        if not _DEFER_DONE.search(body.split("}")[0] if "}" in body else body):
            continue
        # 같은 클로저나 함수 안에서 defer보다 앞에 있는 return을 찾는다. defer를 감싼 `do {` 하나는 지나간다.
        depth, crossed_do = 0, False
        for k in range(i - 1, max(-1, i - 30), -1):
            c = code[k]
            for ch in reversed(c):
                if ch == "}":
                    depth += 1
                elif ch == "{":
                    depth -= 1
            if depth < 0:
                if re.search(r"\bdo\s*\{\s*$", c) and not crossed_do:
                    crossed_do, depth = True, 0
                    continue
                break
            if depth == 0 and re.search(r"\bguard\b.*\belse\s*\{\s*return\b|^\s*return\b", c):
                yield i + 1, "완료 표시를 맡은 defer보다 앞에 return이 있음"
                break


# ---------------------------------------------------------------------------
# INPUT-16: 중첩 반복에서 append로 모은 인덱스 목록을 그대로 remove(at:)에 씀. 같은 인덱스가 두 번 들어가면 범위 밖
def _check_remove_dup_index(path, text, lines, code):
    for i, l in enumerate(code):
        m = re.search(r"\bfor\s+(\w+)\s+in\s+([\w\.]+)", l)
        if not m:
            continue
        var, src = m.group(1), m.group(2)
        body = code[i:i + 4]
        if not any(re.search(r"\.remove\(at:\s*" + var + r"\s*\)", b) for b in body):
            continue
        # 목록 이름을 거슬러 올라가며 풀어 본다: let sorted = list.sorted().reversed()
        name = src.split(".")[0]
        prev = code[max(0, i - 60):i]
        for c in reversed(prev):
            mm = re.search(r"\blet\s+" + name + r"\s*=\s*(\w+)\.sorted", c)
            if mm:
                name = mm.group(1)
                break
        ctx = "\n".join(prev)
        if re.search(r"\b" + name + r"\s*:\s*(Set|IndexSet)|\b" + name + r"\s*=\s*(Set|IndexSet)\(|Set\(" + name + r"\)", ctx):
            continue
        if re.search(r"\b" + name + r"\.contains\(", ctx):
            continue
        if re.search(r"\b" + name + r"\.append\(", ctx):
            yield i + 1, f"append로 모은 {name}에 같은 인덱스가 두 번 들어갈 수 있음"


# ---------------------------------------------------------------------------
# INPUT-18: URLSession task delegate를 채택하고 urlSession(_:task:didCompleteWithError:)를 구현하지 않음.
# 디버깅 도구(FLEX 등)가 delegate를 swizzle하면 없는 선택 메서드를 부르다 NSInvalidArgumentException으로 종료
def _check_session_delegate(path, text, lines, code):
    joined = "\n".join(code)
    if "didCompleteWithError" in joined:
        return
    for i, l in enumerate(code):
        if re.search(r"(class|extension)\s+\w+[^{]*:\s*[^{]*\bURLSession(WebSocket|Task|Data|Download)Delegate\b", l):
            yield i + 1, "URLSession task delegate에 didCompleteWithError가 없음"


RULES = [
    # INPUT-01: 같은 키가 두 번 오면 trap하는 Dictionary(uniqueKeysWithValues:)
    {"id": "INPUT-01", "type": "input", "level": "warning", "title": "Dictionary(uniqueKeysWithValues:)는 키가 겹치면 종료함",
     "files": SDK, "skip_files": SKIP, "regex": r"\bDictionary\(\s*uniqueKeysWithValues:"},
    # INPUT-02: 오류 코드(Int)를 UInt(...)로 바로 바꿈. 음수면 종료
    {"id": "INPUT-02", "type": "input", "level": "warning", "title": "부호 있는 오류 코드를 UInt(...)로 바로 바꿈",
     "files": SDK, "skip_files": SKIP,
     "regex": r"\bUInt(8|16|32|64)?\((?!exactly:|clamping:|truncatingIfNeeded:|bitPattern:)[^)]*\b(errorCode|error\??\.code|code)\b",
     "unless": r"rawValue"},
    # INPUT-03: 외부에서 온 부동소수(크기, gif 지연, 날짜)를 Int(...)로 바로 바꿈. NaN, 무한대, 범위 밖이면 종료
    {"id": "INPUT-03", "type": "input", "level": "warning", "title": "외부 부동소수 값을 범위 확인 없이 Int로 바꿈",
     "files": SDK, "skip_files": SKIP, "raw": True,
     "regex": r"\b(U?Int)(8|16|32|64)?\(\s*\(?\s*(?!proto\.)[\w\.\$\?]*(\.width|\.height|[dD]elaySeconds|timeIntervalSince1970)\b",
     # 억제 주석은 INPUT-03을 적은 것만 받는다. 다른 규칙을 끄는 주석에 함께 꺼지면 안 된다 (2026-12-10 Codex 리뷰).
     "unless": r"isFinite|isNaN|//.*crash-rule:ignore\s+[A-Z0-9,\s-]*\bINPUT-03\b", "unless_raw": True},
    # INPUT-04: 초 단위 대기 시간을 UInt64 나노초로 곱해 바꿈. 값이 크거나 NaN이면 종료
    {"id": "INPUT-04", "type": "input", "level": "warning", "title": "대기 시간을 상한 없이 UInt64 나노초로 바꿈",
     "files": SDK, "skip_files": SKIP,
     "regex": r"\bUInt64\([^;]*\*\s*(1_000_000_000|1_000_000|1000000000|NSEC_PER_SEC|1e9|1e6)\s*\)",
     "unless": r"isFinite|min\("},
    {"id": "INPUT-05", "type": "input", "level": "warning", "title": "다른 개수로 도는 반복 안에서 배열을 첨자 접근",
     "files": SDK, "skip_files": SKIP, "check": _check_loop_index,
     "unless": r"indices\.contains|\[safe:|\.count\s*>\s*\w+\s*\?|guard\s+\w+\s*<"},
    {"id": "INPUT-06", "type": "input", "level": "warning", "title": "모델 멤버 배열의 [0]을 개수 확인 없이 읽음",
     "files": SDK, "skip_files": SKIP, "check": _check_member_zero},
    # INPUT-07: 옵셔널 배열을 개수 기반 계산 인덱스로 첨자 접근. 비었으면 [0]이 범위 밖
    {"id": "INPUT-07", "type": "input", "level": "warning", "title": "비어 있을 수 있는 배열을 개수로 계산한 인덱스로 읽음",
     "files": SDK, "skip_files": SKIP,
     "regex": r"\?\[\s*\w+\s*/\s*2\s*\]|\[\s*[\w\.]*\.count\s*-\s*[2-9]\s*\]",
     "unless": r"\.count\s*>=?\s*\d", "context": 2},
    {"id": "INPUT-08", "type": "input", "level": "warning", "title": "Any 값을 형 검사 없이 JSONSerialization에 넣음",
     "files": SDK, "skip_files": SKIP, "check": _check_json_any},
    # INPUT-09: SQLite bind에 destructor로 nil(SQLITE_STATIC)을 넘김. 포인터가 사라진 뒤 step이 읽음
    {"id": "INPUT-09", "type": "input", "level": "error", "title": "sqlite3_bind_text/blob에 SQLITE_STATIC(nil)을 넘김",
     "files": SDK, "skip_files": SKIP,
     # scan.py는 check로 괄호를 끝까지 세어 bind 호출 자신의 마지막 인자를 읽는다. 여러 줄에 걸친 호출도 본다.
     # regex는 SwiftLint용이다. 정규식은 괄호를 셀 수 없어 인자 안의 괄호를 여섯 겹까지만 짝짓는다.
     "check": _check_sqlite_bind,
     "multiline": True,
     # 세 번째 인자(값)가 nil인 text, text16, blob은 SQL NULL이라 뺀다.
     "regex": r"\bsqlite3_bind_(?:(?:text|text16|blob)\s*\((?!" + _nested_args(6, True) + r"," + _nested_args(6, True)
              + r",\s*nil\s*,)|blob64\s*\()" + _nested_args(6) + r",\s*(?:nil|SQLITE_STATIC)\s*,?\s*\)"},
    # INPUT-10: 길이까지 포함하는 닫힌 범위(0...count)로 순회. 마지막 한 칸이 범위 밖
    {"id": "INPUT-10", "type": "input", "level": "error", "title": "0...count(length)로 순회해 한 칸 넘음",
     "files": SDK, "skip_files": SKIP,
     "regex": r"\bfor\s+\w+\s+in\s+0\s*\.\.\.\s*[\w\.]*(count|length|Count|Length)\s*\{"},
    # INPUT-11: 알림 userInfo나 as? 결과를 강제 언래핑. 시스템이나 서버가 값을 빼면 종료
    {"id": "INPUT-11", "type": "input", "level": "warning", "title": "userInfo나 as? 결과를 강제 언래핑",
     "files": SDK, "skip_files": SKIP,
     "regex": r"\buserInfo!|as\?\s*[\w\.<>\[\]: ]+\)\s*!"},
    # INPUT-12: 옵셔널을 확인한 뒤 다시 읽어 a!.b! 로 이중 강제 언래핑
    {"id": "INPUT-12", "type": "input", "level": "warning", "title": "확인한 옵셔널을 다시 읽어 이중 강제 언래핑",
     "files": SDK, "skip_files": SKIP, "regex": r"\w!\.\w+!"},
    {"id": "INPUT-13", "type": "input", "level": "warning", "title": "UInt 카운트를 확인과 떨어진 -=로 줄임",
     "files": SDK, "skip_files": SKIP, "check": _check_uint_count,
     "unless": r">\s*0\s*\?|max\(|clamping"},
    # INPUT-14: UIStackView에 고정 위치로 끼워 넣음. 앞에서 뷰를 뺐으면 위치가 개수보다 커져 예외
    {"id": "INPUT-14", "type": "input", "level": "warning", "title": "insertArrangedSubview를 고정 위치로 호출",
     "files": SDK, "skip_files": SKIP,
     "regex": r"\binsertArrangedSubview\([^,]+,\s*at:\s*[1-9]\d*\s*\)",
     "unless": r"arrangedSubviews\.count", "context": 2},
    # INPUT-15: Retry-After처럼 서버가 준 초 값을 상한 없이 대기 시간으로 씀
    {"id": "INPUT-15", "type": "input", "level": "warning", "title": "서버가 준 대기 초 값에 상한이 없음",
     "files": SDK, "skip_files": SKIP, "raw": True,
     "regex": r"func\s+\w*[rR]etryAfter\w*\([^)]*String|forHTTPHeaderField:\s*\"Retry-After\"",
     "unless": r"min\(|clamp|maxRetryAfter|upperBound|UInt64\.max", "context": 8},
    # INPUT-17: cellForItemAt에서 dequeue하지 않은 UICollectionViewCell()을 돌려줌. 닿으면 UICollectionView가 assertion으로 종료
    {"id": "INPUT-17", "type": "input", "level": "warning", "title": "dequeue하지 않은 UICollectionViewCell()을 돌려줌",
     "files": SDK, "skip_files": SKIP, "regex": r"\breturn\s+UICollectionViewCell\(\s*\)"},
    {"id": "INPUT-18", "type": "input", "level": "warning", "title": "URLSession task delegate에 didCompleteWithError가 없음",
     "files": SDK, "skip_files": SKIP, "check": _check_session_delegate},
    # INPUT-19: 두 변수로 닫힌 범위(a...b)를 바로 만듦. a > b면 생성에서 종료
    {"id": "INPUT-19", "type": "input", "level": "warning", "title": "두 값으로 닫힌 범위를 검증 없이 만듦",
     "files": SDK, "skip_files": SKIP,
     "regex": r"(?<![\w\.])[a-z]\w*(\.\w+)*\s*\.\.\.\s*[a-z]\w*(\.\w+)*\b(?!\s*[,)\]]\s*$)",
     "unless": r"guard\s+\w+\s*<=\s*\w+|createRange", "context": 4},
    {"id": "INPUT-16", "type": "input", "level": "warning", "title": "append로 모은 인덱스 목록으로 remove(at:)",
     "files": SDK, "skip_files": SKIP, "check": _check_remove_dup_index},
    {"id": "RECUR-01", "type": "new:recursion", "level": "warning", "title": "입력 길이만큼 깊어지는 재귀",
     "files": r"(MarkdownUI|Splash)/.*/(Parser|Tokenizing|Renderer)/", "skip_files": SKIP,
     "check": _check_recursion},
    {"id": "COPY-01", "type": "new:fatal-copy", "level": "warning", "title": "실패 경로의 fatalError",
     "files": SDK, "skip_files": SKIP, "check": _check_fatal_runtime},
    # COPY-02: 실패하면 fatalError로 끝나는 makeCodableCopy(decoder:)를 새로 부름. Optional을 돌려주는 as: 판을 쓴다
    {"id": "COPY-02", "type": "new:fatal-copy", "level": "warning", "title": "fatalError로 끝나는 makeCodableCopy(decoder:) 호출",
     "files": SDK, "skip_files": SKIP,
     "regex": r"\bmakeCodableCopy\((?!\s*as:)", "unless": r"func\s+makeCodableCopy"},
    # HYG-01: 배포 코드의 print. 로그 수준과 상관없이 고객 콘솔에 찍힘
    {"id": "HYG-01", "type": "new:not-crash", "level": "warning", "title": "배포 코드에 print가 남음",
     "files": SDK, "skip_files": SKIP + r"|Log(ger|Sink)|LogSink|Logging/",
     "regex": r"(^|[^\w\.])print\(", "unless": r"warningMessage|#if\s+DEBUG", "context": 2},
    # HYG-02: 토큰이 든 설정 객체를 통째로 로그 문자열에 넣음
    {"id": "HYG-02", "type": "new:not-crash", "level": "warning", "title": "자격 증명이 든 객체를 통째로 로그에 넣음",
     "files": SDK, "skip_files": SKIP, "raw": True,
     "regex": r"Log\.\w+\(.*\\\(\s*(self\.)?(\w*[sS]ettings?|\w*[sS]ession[tT]oken|\w*[aA]ccess[tT]oken|\w*[cC]redential\w*|\w*[sS]essionKey|autoCreatedUser)\s*\)"},
    # HYG-03: 클로저를 만들어 `let _`에 버림. 본문이 한 번도 실행되지 않고 completion도 불리지 않음
    {"id": "HYG-03", "type": "new:not-crash", "level": "error", "title": "클로저를 만들고 let _로 버림",
     "files": SDK, "skip_files": SKIP, "regex": r"\blet\s+_\s*:\s*\(?\s*\([^=]*->[^=]*=\s*\{"},
    {"id": "HYG-04", "type": "new:not-crash", "level": "warning", "title": "취소용 task 속성에 값을 넣지 않음",
     "files": SDK, "skip_files": SKIP, "check": _check_unassigned_task},
    {"id": "HYG-05", "type": "new:not-crash", "level": "warning", "title": "완료 표시 defer보다 앞에 return이 있음",
     "files": SDK, "skip_files": SKIP, "check": _check_defer_after_return},
]
