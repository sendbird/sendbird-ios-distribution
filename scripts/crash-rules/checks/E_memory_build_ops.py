# -*- coding: utf-8 -*-
"""묶음 E: memory(메모리 과다와 누수), abi(배포 구성과 도구 체인) 정적 규칙.

unknown(원인을 못 찾고 닫은 크래시)은 코드 규칙이 아니라 운영 규칙(OPS)이라 catalog에만 있다.
abi 중 구성 파일(Package.swift, podspec, xcconfig, workflow) 검사는 scan.py가 Swift만 읽으므로 catalog의 ci_config에 적었다.
"""
import os
import re
from sdk_paths import read_source  # BOM을 보고 소스를 읽는다

# 데모, 샘플, 테스트 도우미는 배포 코드가 아니다.
SKIP = (r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*"
        r"|fastlane|vendor|ThirdParty|Demos?|DemoSupport|QuickStart\w*|CustomSampleManager|\w*TestHelper|SBISSUE\w*"
        r"|SwiftUITestApp|SBUBackwardTest|SBUSnippetTest|SBUIKitTest[^/]*)/")

DECL_RX = re.compile(r"\b(class|struct|enum|protocol|extension|actor)\s+([A-Za-z_][\w.]*)")
FUNC_RX = re.compile(r"\bfunc\s+[\w`]+|\binit[?!]?\s*[(<]|\bdeinit\b|\b(get|set|willSet|didSet)\s*\{")


def _scopes(code):
    """줄마다 그 줄 시작 시점의 (종류, 이름, 시작 줄) 스택을 돌려준다. 문자열과 주석은 이미 지워져 있다."""
    stack, pending, out = [], None, []
    for i, l in enumerate(code):
        out.append(list(stack))
        m = DECL_RX.search(l)
        if m and not re.search(r"\bclass\s+(func|var|let)\b", l):
            pending = (m.group(1), m.group(2).split(".")[-1], i)
        elif FUNC_RX.search(l):
            pending = ("func", FUNC_RX.search(l).group(0), i)
        for c in l:
            if c == "{":
                stack.append(pending or ("block", "", i))
                pending = None
            elif c == "}":
                if stack:
                    stack.pop()
    return out


def _block_end(code, i, col=None):
    """i번 줄의 col 위치(없으면 첫 `{`)에서 연 중괄호가 닫히는 줄 번호(0부터)."""
    depth, started = 0, False
    if col is None:
        while i < len(code) and "{" not in code[i]:
            i += 1
        if i >= len(code):
            return len(code) - 1
        col = code[i].find("{")
    for j in range(i, len(code)):
        s = code[j]
        k0 = col if j == i else 0
        for c in s[k0:]:
            if c == "{":
                depth += 1; started = True
            elif c == "}":
                depth -= 1
                if started and depth == 0:
                    return j
    return len(code) - 1


CAPTURE_RX = re.compile(r"\{\s*(?:@\w+\s*)*(?:\[([^\]]*)\])?\s*([^{}]*?)\bin\b")


def _closure_head(l, col, nxt=None):
    """`{ @Sendable [weak self] a, b in`에서 (캡처 목록, 매개변수 이름 목록)."""
    m = CAPTURE_RX.match(l[col:col + 300])
    if not m and nxt:
        m = CAPTURE_RX.match((l[col:] + " " + " ".join(nxt))[:400])
    if not m:
        return "", []
    params = re.findall(r"[A-Za-z_]\w*", re.sub(r":[^,]*", "", m.group(2).strip("() ")))
    return m.group(1) or "", params


def _kind(scope):
    """가장 가까운 타입 선언의 종류."""
    for k, _, _ in reversed(scope):
        if k in ("class", "struct", "enum", "protocol", "extension", "actor"):
            return k
    return None


def _in_type_body(scope):
    """함수 안이 아니라 타입 본문 바로 아래인지."""
    return bool(scope) and scope[-1][0] in ("class", "struct", "enum", "extension", "actor")


# MEM-01: 클래스가 화면이나 상위 객체(parent, delegate, Main, ViewController)를 weak 없이 저장
OWNER_NAME = re.compile(r"^(delegate|dataSource|parent|parentViewController|presentingViewController|baseViewController"
                        r"|hostViewController|viewController|owner|presenter|coordinator|main|\w+Delegate|\w+DataSource)$")
OWNER_TYPE = re.compile(r"^(UIViewController|\w*ViewController|\w*Delegate|\w*DataSource|\w*Main|any \w+Delegate)\??!?$")
PROP_RX = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|open|internal|private|fileprivate|package|final|lazy|static|nonisolated)"
                     r"(?:\(set\))?\s+)*var\s+(\w+)\s*:\s*([\w. ]+?[?!]?)\s*(?:=.*)?$")


def _check_strong_owner(path, text, lines, code):
    sc = _scopes(code)
    for i, l in enumerate(code):
        if re.search(r"\b(weak|unowned)\b", l) or not _in_type_body(sc[i]):
            continue
        if _kind(sc[i]) not in ("class", "actor", "extension"):
            continue
        m = PROP_RX.match(l)
        if not m:
            continue
        name, typ = m.group(1), m.group(2).strip()
        base = re.sub(r"[?!]|^any ", "", typ)
        if re.search(r"\bstruct\s+" + re.escape(base) + r"\b", text):
            continue
        if OWNER_NAME.match(name) and OWNER_TYPE.match(typ):
            yield i + 1, f"`{name}: {typ}` 프로퍼티가 strong입니다. 이 객체를 들고 있는 쪽을 다시 잡으면 순환 참조가 됩니다."


# MEM-02: 객체 X에 저장하는 클로저가 X 자신을 strong으로 캡처 (cell.handler = { cell... })
SELF_STORE_RX = re.compile(r"\b([a-z]\w*)\.(\w+)\s*=\s*\{")


def _check_self_capture(path, text, lines, code):
    for i, l in enumerate(code):
        for m in SELF_STORE_RX.finditer(l):
            owner = m.group(1)
            if owner == "self":
                continue
            col = l.find("{", m.start())
            end = _block_end(code, i, col)
            cap, params = _closure_head(l, col, code[i + 1:i + 4])
            if re.search(r"\b(weak|unowned)\s+(var\s+)?" + re.escape(owner) + r"\b", cap) or owner in params:
                continue
            body = "\n".join([l[col + 1:]] + code[i + 1:end + 1])
            if re.search(r"(?<![.\w])" + re.escape(owner) + r"\b", body):
                yield i + 1, f"`{owner}.{m.group(2)}`에 넣는 클로저가 자기를 저장한 객체(`{owner}`)를 strong으로 캡처합니다."


# MEM-03: 클래스 안에서 handler, callback 프로퍼티에 넣는 클로저가 self를 strong으로 캡처
HANDLER_RX = re.compile(r"\b(?:self\.)?([a-z]\w*(?:\.\w+)*)\.(\w*(?:Handler|Callback|Block|Closure)|on[A-Z]\w*)\s*=\s*\{")


def _check_handler_self(path, text, lines, code):
    sc = _scopes(code)
    for i, l in enumerate(code):
        m = HANDLER_RX.search(l)
        if not m or _kind(sc[i]) not in ("class", "extension", "actor"):
            continue
        col = l.find("{", m.start())
        cap, _ = _closure_head(l, col, code[i + 1:i + 4])
        if re.search(r"\b(weak|unowned)\s+self\b", cap):
            continue
        end = _block_end(code, i, col)
        body = "\n".join([l[col + 1:]] + code[i + 1:end + 1])
        if re.search(r"(?<![.\w])self\b", body):
            yield i + 1, f"`{m.group(1)}.{m.group(2)}`에 저장하는 클로저가 self를 strong으로 캡처합니다."


# MEM-04: 요청마다 URLSession(configuration:)을 새로 만들어 invalidate 없이 씀
def _check_url_session(path, text, lines, code):
    if re.search(r"finishTasksAndInvalidate|invalidateAndCancel", text):
        return
    for i, l in enumerate(code):
        d = re.search(r"\w+\s*:\s*URLSession\s*=\s*URLSession\(configuration:", l)
        # init의 기본 인자는 객체를 만들 때 한 번 만들어 그 객체의 요청이 함께 쓴다. 함수의 기본 인자처럼 부를 때마다 만들지 않는다
        # (ai-agent-ios #1078 Codex 리뷰, 한 번 만들어 쓰는 이미지 downloader).
        if d and _in_init_signature(code, i, d.start()):
            d = None
        if re.search(r"URLSession\(configuration:[^)]*\)\s*\.\s*(dataTask|downloadTask|uploadTask|data\(|download\(|upload\()", l) or d:
            yield i + 1, "부를 때마다 URLSession을 새로 만들고 invalidate하지 않습니다."


def _in_init_signature(code, i, col):
    """i줄 col열이 아직 닫히지 않은 `init(` 매개변수 목록 안인지. 서명 길이로 자르지 않고 괄호 짝을 따라 거슬러 올라간다
    (uikit-ios #1535, ai-agent-ios #1078 Kai 리뷰). 짝이 없는 `{`를 먼저 만나면 함수 본문 안이라 매개변수 목록이 아니다.
    앞 매개변수의 기본값 클로저 `{ … }`는 짝이 맞아 지나간다."""
    depth = brace = 0
    for k in range(i, max(-1, i - 400), -1):
        line = code[k][:col] if k == i else code[k]
        for j in range(len(line) - 1, -1, -1):
            ch = line[j]
            if ch == ")":
                depth += 1
            elif ch == "(":
                if depth == 0:
                    return bool(re.search(r"\binit\s*[?!]?\s*(?:<[^>]*>)?\s*$", line[:j]))
                depth -= 1
            elif ch == "}":
                brace += 1
            elif ch == "{":
                if brace == 0:
                    return False
                brace -= 1
    return False


# MEM-05: 원본 해상도로 이미지를 디코드 (다운샘플 없음)
def _check_full_decode(path, text, lines, code):
    net = re.search(r"URLSession|dataTask|\.data\(from:", text)
    thumb = re.search(r"CGImageSourceCreateThumbnailAtIndex|kCGImageSourceThumbnailMaxPixelSize", text)
    for i, l in enumerate(code):
        # CGImageSourceCreateImageAtIndex는 옵션과 상관없이 원본 크기로 만든다.
        if re.search(r"CGImageSourceCreateImageAtIndex\(", l):
            yield i + 1, "프레임을 원본 크기로 디코드합니다. 표시 크기로 줄이지 않습니다."
        elif net and not thumb and re.search(r"UIImage\(data:[^)]*\)\??\.preparingForDisplay\(\)", l):
            yield i + 1, "받은 이미지를 원본 크기로 디코드합니다. 표시 크기로 줄이지 않습니다."


# MEM-06: totalCostLimit을 둔 NSCache에 cost 없이 넣음
def _check_cache_cost(path, text, lines, code):
    if "totalCostLimit" not in text:
        return
    for i, l in enumerate(code):
        if re.search(r"\.setObject\([^)]*forKey:[^)]*\)", l) and "cost:" not in l:
            yield i + 1, "totalCostLimit을 두었지만 cost 없이 넣어 크기 상한이 동작하지 않습니다."


# MEM-08: 영상 전체를 Data로 받아 AVAsset을 만듦
def _check_whole_video(path, text, lines, code):
    for i, l in enumerate(code):
        # 보내는 쪽(이미 메모리에 있는 Data)은 빼고, 받아 온 Data로 만드는 경우만 본다.
        if re.search(r"\.getAVAsset\(\)", l) and re.search(r"download\w*\(\s*from:|dataTask\(|\.data\(from:", " ".join(code[max(0, i - 3):i + 1])):
            yield i + 1, "영상 전체를 메모리로 받은 뒤 임시 파일로 써서 AVAsset을 만듭니다."


# MEM-09: decode나 사본 생성 경로에서 첨부 파일 전체를 디스크에서 읽음
def _check_decode_file_read(path, text, lines, code):
    sc = _scopes(code)
    for i, l in enumerate(code):
        if not re.search(r"FileCacheManager\.read\(|Data\(contentsOf:|FileManager\.default\.contents\(", l):
            continue
        if any(k == "func" and "init" in n for k, n, s in sc[i]) and \
                any(re.search(r"init\s*\(\s*from\s+decoder", code[s]) for k, n, s in sc[i] if k == "func"):
            yield i + 1, "init(from:)에서 첨부 파일 전체를 읽습니다. decode할 때마다 파일 크기만큼 메모리가 듭니다."


# MEM-10: 튜플의 일부만 쓰려고 큰 body를 통째로 만들고 버림
def _check_discarded_body(path, text, lines, code):
    for i, l in enumerate(code):
        if re.search(r"let\s*\(\s*_\s*,\s*\w+\s*\)\s*=\s*[\w.]*\.\w*[Bb]ody\(", l):
            yield i + 1, "body를 만들고 버립니다. 파일 업로드면 파일 크기만큼 메모리를 한 번 더 씁니다."


# MEM-11: 로그 함수가 메시지를 autoclosure로 받지 않아 레벨과 무관하게 문자열을 먼저 만듦 (파일당 한 번)
def _check_eager_log(path, text, lines, code):
    for i, l in enumerate(code):
        if re.search(r"\bstatic\s+func\s+(error|warning|info|debug|verbose)\s*\([^)]*\b_\s+\w+\s*:\s*Any\?", l) \
                and "@autoclosure" not in l:
            yield i + 1, "로그 메시지를 `Any?`로 받아 로그 레벨이 꺼져 있어도 보간과 직렬화가 먼저 실행됩니다."
            return


# MEM-12: actor 안에서 await로 옛 타이머나 Task를 멈춘 뒤 새 것으로 바꿈 (재진입하면 옛 것이 남음)
def _check_await_replace(path, text, lines, code):
    if not re.search(r"\bactor\s+\w+", text):
        return
    for i, l in enumerate(code):
        m = re.search(r"\bawait\s+(?:self\.)?(\w+)\?\.(abort|stop|cancel|invalidate)\(\)", l)
        if not m:
            continue
        name = m.group(1)
        for j in range(i + 1, min(len(code), i + 20)):
            if re.match(r"^\s*(?:self\.)?" + re.escape(name) + r"\s*=\s*(?!\s|nil\b)", code[j]):
                yield i + 1, f"`await {name}?.{m.group(2)}()`에서 기다리는 사이에 같은 함수가 다시 들어오면, 먼저 만든 타이머가 덮어써져 멈추지 않고 남습니다."
                break
            if re.search(r"\bfunc\s+\w+", code[j]):
                break


# MEM-13: 반복문 안의 guard-return이 반복문 뒤의 정리 호출을 건너뜀
def _check_loop_return_skips_cleanup(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"^\s*for\s+.+\s+in\s+.+\{\s*$", l):
            continue
        end = _block_end(code, i)
        after = " ".join(code[end + 1:end + 4])
        if not re.search(r"\b(clear|reset|remove|finish|cleanup|flush)\w*\(", after):
            continue
        for j in range(i + 1, end):
            if re.search(r"^\s*return\s*$", code[j]) and any(re.search(r"\bguard\b", code[k]) for k in range(max(i, j - 3), j)):
                yield j + 1, "반복문 안의 return이 반복문 뒤의 정리 호출을 건너뜁니다. 쌓인 상태가 남습니다."
                break


# MEM-14: 모델 객체(inMemoryUserInfo, associated object)에 UIView를 저장
def _check_view_on_model(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\bvar\s+\w+\s*:\s*UI\w*View\?", l):
            continue
        near = " ".join(code[i:i + 4])
        if re.search(r"setInMemoryUserInfo|objc_setAssociatedObject|userInfo\[", near):
            yield i + 1, "UIView를 모델 객체에 붙입니다. 모델이 살아 있는 동안 뷰 계층과 이미지가 해제되지 않습니다."


# MEM-15: nonisolated 함수가 actor를 시작시키는 Task를 띄우고 바로 돌아옴 (stop이 먼저 들어오면 Task가 남음)
def _check_nonisolated_task(path, text, lines, code):
    if not re.search(r"\bactor\s+\w+", text):
        return
    for i, l in enumerate(code):
        if not re.search(r"\bnonisolated\s+func\b", l):
            continue
        end = _block_end(code, i)
        body = code[i + 1:end]
        for k, b in enumerate(body):
            if re.search(r"\bTask\s*(\(|\{)", b) and any(re.search(r"\bawait\s+self\.\w*(start|run|begin)\w*\(", x) for x in body[k:]):
                yield i + 1 + k + 1, "nonisolated 함수가 시작 Task를 띄우고 돌아옵니다. Task보다 stop이 먼저 들어오면 Task가 끝나지 않고 남습니다."
                break


# MEM-16: CADisplayLink나 Timer가 self를 target으로 잡는데 deinit 밖에서 invalidate하지 않음
def _check_link_target(path, text, lines, code):
    sc = _scopes(code)
    outside = any(re.search(r"\.invalidate\(\)", l) and "deinit" not in l
                  and not any(k == "func" and n == "deinit" for k, n, _ in sc[i])
                  for i, l in enumerate(code))
    if outside:
        return
    for i, l in enumerate(code):
        if re.search(r"CADisplayLink\(\s*target:\s*self|Timer\.scheduledTimer\(\s*timeInterval:.*target:\s*self|Timer\(\s*timeInterval:.*target:\s*self", l):
            yield i + 1, "CADisplayLink와 Timer는 target을 strong으로 잡습니다. deinit에서만 invalidate하면 deinit이 불리지 않습니다."


# MEM-17: get과 set이 따로 잠그는 computed property로 「읽고 합쳐 쓰기」를 함 (사이에 낀 저장이 사라지고 전체를 다시 encode)
def _check_split_sync_rmw(path, text, lines, code):
    names = set()
    for i, l in enumerate(code):
        m = re.match(r"^\s*(?:\w+\s+)*var\s+(\w+)\s*:.*\{\s*$", l)
        if m and re.search(r"\bget\s*\{", " ".join(code[i + 1:i + 3])) and re.search(r"\.sync\b", " ".join(code[i + 1:i + 5])):
            names.add(m.group(1))
    for i, l in enumerate(code):
        for n in names:
            if re.match(r"^\s*(?:self\.)?" + n + r"\s*=\s*(?:self\.)?" + n + r"\s*[?!]?\s*(\.|\+|-)", l):
                yield i + 1, f"`{n}`의 get과 set이 따로 잠급니다. 읽고 합쳐 쓰는 사이에 다른 저장이 끼면 사라집니다."


# MEM-18: 프로세스 내내 쌓이는 Set, 배열, 사전에 상한이나 삭제가 없음 (중복 방지 키, 통계 키)
ACC_RX = re.compile(r"^\s*(?:(?:private|fileprivate|internal|public|static|nonisolated|\(set\))\s*)*var\s+(\w*(?:[Kk]eys?|[Ii]ds?|IDs|[Ss]ent|[Ss]een|[Hh]andled|[Rr]eported|[Dd]edup\w*|[Cc]ache\w*))\s*(?::\s*(?:Set<[^>]+>|\[[^\]:]+\]|\[[^\]]+:[^\]]+\]))?\s*=\s*(?:\[\s*:?\s*\]|Set<[^>]+>\(\)|\[\w+\]\(\))")


def _check_unbounded(path, text, lines, code):
    # 화면이나 채널과 함께 사라지는 저장소는 빼고, 프로세스 내내 사는 것(static, shared 단일 객체)만 본다.
    process_wide = re.search(r"\bstatic\s+(let|var)\s+(shared|default|instance)\b", text)
    sc = _scopes(code)
    for i, l in enumerate(code):
        m = ACC_RX.match(l)
        if not m or not _in_type_body(sc[i]) or _kind(sc[i]) not in ("class", "actor", "extension", "enum", "struct"):
            continue
        if not (process_wide or re.search(r"\bstatic\b", l)):
            continue
        n = re.escape(m.group(1))
        grx = re.compile(r"\b" + n + r"\s*(\.(insert|append|formUnion)\(|\[[^\]]+\]\s*=(?!=))")
        grows = [k for k, x in enumerate(code) if k != i and grx.search(x)]
        # 선언 줄의 초기값(= Set<String>())은 줄이는 곳이 아니다. 선언 줄을 빼고 찾는다.
        # 주석과 문자열을 지운 code에서 찾는다. `// seenKeys.removeAll()`은 줄이는 곳이 아니다.
        rest = "\n".join(x for k, x in enumerate(code) if k != i)
        shrinks = re.search(r"\b" + n + r"\s*(\.(remove\w*|popFirst|popLast|subtract|filter|prefix|suffix|dropFirst)\b|\.count\s*[><]|\[[^\]]+\]\s*=\s*nil\b|=\s*(\[\s*:?\s*\]|Set|\w+\.(prefix|suffix)|\[\]))", rest)
        if shrinks:
            continue
        # 더하는 줄마다 알리고 선언 줄(과 윗줄)을 함께 넘긴다. 선언 줄에 한 번만 알리면 메서드에 더하는 줄만 새로 넣은
        # PR에서 선언 줄이 바뀌지 않아 diff 범위에 가려지고, 기준 목록의 선언 지문이 새 쓰기를 가린다
        # (ai-agent-ios #1078 Codex 리뷰).
        decl = {i + 1, i} if i > 0 else {i + 1}
        for k in grows:
            yield k + 1, f"`{m.group(1)}`(선언 {i + 1}행)에 계속 더하기만 하고 지우거나 상한을 두는 곳이 없습니다.", decl


# MEM-19: 로그 호출이 응답이나 원문 전체를 문자열로 만듦 (보간 안의 코드는 strip 뒤에도 남는다)
def _check_heavy_log(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\b(Log|SBULog|SBALog|Logger\.\w+)\.(debug|verbose|info|warning|error)\s*\(", l):
            continue
        end = _paren_end(code, i, l.find("(", re.search(r"\.(debug|verbose|info|warning|error)\s*\(", l).start()))
        call = " ".join(code[i:end + 1])
        if re.search(r"prettyPrintedJSONString|JSONSerialization\.|String\(\s*data:|String\(\s*decoding:|\.jsonString\b", call):
            yield i + 1, "로그 레벨과 무관하게 응답이나 원문 전체를 문자열로 만듭니다."


def _paren_end(code, i, col):
    depth = 0
    for j in range(i, min(len(code), i + 15)):
        for c in code[j][col if j == i else 0:]:
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return j
    return i


# ABI-01: 한 scope에서 async let을 두 개 넘게 씀
# Swift 6.3 debug 빌드의 task allocator 중단(ai#784, 오류를 던지는 쌍)과 Core 1.24.2 배포본의 swift_task_dealloc 크래시(오류 없는 쌍)
def _check_async_let(path, text, lines, code):
    sc = _scopes(code)
    groups = {}
    for i, l in enumerate(code):
        m = re.match(r"^\s*async\s+let\s+(\w+)", l)
        if m:
            key = tuple(s for _, _, s in sc[i])
            groups.setdefault(key, []).append((i, m.group(1)))
    for key, decls in groups.items():
        if len(decls) < 2:
            continue
        yield decls[1][0] + 1, "async let 두 개가 한 scope에 있습니다. 컴파일러가 정리 순서를 틀려 런타임이 중단된 적이 있습니다(ai#784, Core 1.24.2). task group으로 바꿉니다."


# ABI-02: NSObject 공개 클래스의 extension에 같은 이름으로 overload한 deprecated class func를 둠 (CLN-556, UIKit에서 부르면 크래시)
def _check_deprecated_in_extension(path, text, lines, code):
    sc = _scopes(code)
    for i, l in enumerate(code):
        if not re.search(r"@available\(\s*\*\s*,\s*deprecated", l):
            continue
        if not sc[i] or sc[i][-1][0] != "extension":
            continue
        nxt = " ".join(code[i:i + 3])
        m = re.search(r"\b(?:public|open)\s+(?:class|static)\s+func\s+(\w+)\s*\(", nxt)
        if not m:
            continue
        ext_start = sc[i][-1][2]
        ext_end = _block_end(code, ext_start)
        same = [x for x in code[ext_start:ext_end + 1] if re.search(r"\bfunc\s+" + m.group(1) + r"\s*\(", x)]
        if len(same) >= 2:
            yield i + 1, f"overload한 deprecated `{m.group(1)}`가 extension에 있습니다. CLN-556에서 extension에 둔 같은 모양이 UIKit에서 크래시를 냈습니다."


# ABI-03: ABI 검사 workflow가 release 브랜치나 댓글로만 돌아 develop 대상 PR에서는 돌지 않음
def _workflow_triggers(lines):
    """workflow의 맨 위 키 on:이 있는 줄 번호(0부터)와 이벤트 이름 집합. on:이 없으면 None.

    값 하나(on: pull_request), 목록(on: [push, pull_request]), 중괄호({pull_request: …}),
    블록 목록(- pull_request), 블록 키(pull_request:)를 모두 읽는다. 블록 키는 on: 바로 아래 단계만 본다.
    """
    on = next((i for i, l in enumerate(lines) if re.match(r"""^(on|"on"|'on')\s*:(\s|$)""", l)), None)
    if on is None:
        return None
    rest = re.sub(r"\s#.*$", "", lines[on].split(":", 1)[1]).strip()
    if rest.startswith("["):
        return on, set(re.findall(r"[\w-]+", rest))
    if rest.startswith("{"):
        # 바깥 중괄호 안에서 깊이 1의 키만 이벤트다
        names, depth, word = set(), 0, ""
        for ch in rest:
            if ch in "{[":
                depth += 1
            elif ch in "}]":
                depth -= 1
            elif ch == ":" and depth == 1 and word.strip():
                names.add(word.strip().strip("'\""))
            if ch in "{[,}]:":
                word = ""
            else:
                word += ch
        return on, names
    if rest:
        return on, {rest.strip("'\"")}
    names, indent = set(), None
    for l in lines[on + 1:]:
        if not l.strip() or l.lstrip().startswith("#"):
            continue
        if not l.startswith((" ", "\t")):
            break
        n = len(l) - len(l.lstrip())
        if indent is None:
            indent = n
        if n != indent:
            continue
        m = re.match(r"\s*(?:-\s+)?([\w-]+)", l)
        if m:
            names.add(m.group(1))
    return on, names


def _abi_runs_on_pr(lines):
    """develop 대상 PR에서도 도는 ABI workflow인지. 이벤트 이름뿐 아니라 release/ 브랜치에만 도는 조건까지
    _check_abi_workflow와 같은 기준으로 본다 (ai-agent-ios #1078 Damon 리뷰)."""
    return _workflow_triggers(lines) is not None and not any(True for _ in _check_abi_workflow("", "", lines, lines))


def _abi_workflow_gone(root, path, remaining):
    """ABI workflow를 지우거나 옮긴 PR. PR에서 도는 ABI workflow가 하나도 안 남으면 알린다."""
    for p in remaining:
        try:
            lines = read_source(os.path.join(root, p)).split("\n")
        except OSError:
            continue
        if _abi_runs_on_pr(lines):
            return
    yield 1, "ABI 검사 workflow를 지우거나 검사 범위 밖으로 옮겼고, PR에서 도는 다른 ABI workflow가 없습니다. 공개 API가 바뀐 PR에서 자동으로 돌지 않습니다."


def _check_abi_workflow(path, text, lines, code):
    t = _workflow_triggers(lines)
    if t is None:
        return
    on, names = t
    if not names & {"pull_request", "pull_request_target"}:
        yield on + 1, "ABI 검사가 PR 댓글이나 수동 실행으로만 돕니다. 공개 API가 바뀐 PR에서 자동으로 돌지 않습니다."
        return
    for i, l in enumerate(lines):
        if re.search(r"startsWith\(\s*github\.head_ref\s*,\s*'release/'", l):
            yield i + 1, "pull_request에서 ABI 검사가 release/ 브랜치에만 돕니다. develop 대상 PR의 공개 API 변경은 검사하지 않습니다."
            return


# ABI-04: 앱 CI의 Sendbird SDK 의존을 from:으로 두어 선언한 최소 버전으로는 빌드하지 않음
def _check_min_version_ci(path, text, lines, code):
    for i, l in enumerate(lines):
        if not re.search(r"url:\s*https://github\.com/sendbird/(sendbird-chat-sdk-ios|chat-ios)\b", l):
            continue
        for j in range(i + 1, min(len(lines), i + 4)):
            if re.match(r"^\s*from:\s*\S+", lines[j]):
                yield j + 1, "CI가 Chat을 from:으로 받아 최신 버전으로만 빌드합니다. 선언한 최소 버전으로 빌드하는 job이 없으면 최소 버전 표기 오류를 잡지 못합니다."
                break
            if re.match(r"^\s*(exactVersion|version|exact|revision|branch):", lines[j]):
                break


# ABI-04B: 한 repo가 같은 소스로 여러 제품을 배포하면서 제품마다 Chat 최소 버전을 다르게 적음
# (2026-11: SendbirdSwiftUI는 SendbirdUIKit 폴더 전체를 함께 빌드하는데 최소 Chat이 4.39.6이라,
#  4.39.12의 chat#1811과 4.39.9의 chat#1783, #1784가 SwiftUI 앱에는 보장되지 않음. 쿠팡 크래시 Type 2, 3, 4를 고친 수정)
def _check_min_chat_split(path, text, lines, code):
    found = []
    for i, l in enumerate(lines):
        m = re.match(r"^\s*(\w*CHAT_SDK_VERSION)\s*=\s*(\d+(?:\.\d+)+)\s*$", l)
        if m: found.append((i, m.group(1), tuple(int(x) for x in m.group(2).split("."))))
    if len(found) < 2: return
    top = max(v for _, _, v in found)
    for i, name, v in found:
        if v < top:
            yield i + 1, f"{name}가 같은 파일의 다른 제품보다 낮은 Chat 최소 버전({'.'.join(map(str, v))} < {'.'.join(map(str, top))})을 적습니다. 그 사이에 들어간 Chat 크래시 수정이 이 제품에는 보장되지 않습니다."


# OPS-02: dynamic framework로 xcframework를 만들면서 -debug-symbols를 넘기지 않음 (고객 리포트의 SDK 프레임을 기호화할 수 없음)
def _check_xcframework_dsym(path, text, lines, code):
    if re.search(r"static xcframework|MACH_O_TYPE\s*=\s*staticlib|staticlib", text):
        return
    for i, l in enumerate(lines):
        if "-create-xcframework" not in l:
            continue
        cmd = []
        for j in range(i, min(len(lines), i + 30)):
            cmd.append(lines[j])
            if not lines[j].rstrip().endswith(("\\", ",", "[", "(")) and j > i:
                break
        joined = " ".join(cmd)
        # 인자를 배열로 모아 넘기면("${args[@]}") 명령 줄만으로는 셀 수 없어 넘어간다
        if re.search(r"\[@\]|\$@", joined):
            continue
        frameworks = len(re.findall(r"(?<![\w-])-framework\b", joined))
        dsyms = len(re.findall(r"(?<![\w-])-debug-symbols\b", joined))
        # 슬라이스(-framework)마다 -debug-symbols가 있어야 한다. 하나라도 빠지면 그 슬라이스의 크래시는 기호화되지 않는다.
        if frameworks > dsyms:
            yield i + 1, (f"dynamic framework 슬라이스 {frameworks}개 중 {frameworks - dsyms}개에 -debug-symbols가 없어 "
                          "배포물에 그 슬라이스의 dSYM이 들어가지 않습니다.")


RULES = [
    {"id": "MEM-01", "type": "memory", "level": "warning", "title": "parent, delegate, Main을 weak 없이 저장",
     "check": _check_strong_owner, "skip_files": SKIP},
    {"id": "MEM-02", "type": "memory", "level": "warning", "title": "객체에 저장하는 클로저가 그 객체를 strong으로 캡처",
     "check": _check_self_capture, "skip_files": SKIP},
    {"id": "MEM-03", "type": "memory", "level": "warning", "title": "handler 프로퍼티에 저장하는 클로저가 self를 strong으로 캡처",
     "check": _check_handler_self, "skip_files": SKIP},
    {"id": "MEM-04", "type": "memory", "level": "warning", "title": "요청마다 URLSession을 새로 만들고 invalidate하지 않음",
     "check": _check_url_session, "skip_files": SKIP},
    {"id": "MEM-05", "type": "memory", "level": "warning", "title": "이미지를 원본 해상도로 디코드",
     "check": _check_full_decode, "skip_files": SKIP},
    {"id": "MEM-06", "type": "memory", "level": "warning", "title": "totalCostLimit을 둔 NSCache에 cost 없이 넣음",
     "check": _check_cache_cost, "skip_files": SKIP},
    {"id": "MEM-08", "type": "memory", "level": "warning", "title": "영상 전체를 메모리로 받아 썸네일을 만듦",
     "check": _check_whole_video, "skip_files": SKIP},
    {"id": "MEM-09", "type": "memory", "level": "warning", "title": "decode 경로에서 첨부 파일 전체를 읽음",
     "check": _check_decode_file_read, "skip_files": SKIP},
    {"id": "MEM-10", "type": "memory", "level": "warning", "title": "튜플 일부만 쓰려고 큰 body를 만들고 버림",
     "check": _check_discarded_body, "skip_files": SKIP},
    {"id": "MEM-11", "type": "memory", "level": "warning", "title": "로그 메시지를 autoclosure 없이 받음",
     "check": _check_eager_log, "skip_files": SKIP},
    {"id": "MEM-12", "type": "memory", "level": "warning", "title": "actor에서 await로 옛 타이머를 멈춘 뒤 교체",
     "check": _check_await_replace, "skip_files": SKIP},
    {"id": "MEM-13", "type": "memory", "level": "warning", "title": "반복문 안의 return이 뒤의 정리 호출을 건너뜀",
     "check": _check_loop_return_skips_cleanup, "skip_files": SKIP},
    {"id": "MEM-14", "type": "memory", "level": "warning", "title": "모델 객체에 UIView를 저장",
     "check": _check_view_on_model, "skip_files": SKIP},
    {"id": "MEM-15", "type": "memory", "level": "warning", "title": "nonisolated 함수가 시작 Task를 띄우고 바로 돌아옴",
     "check": _check_nonisolated_task, "skip_files": SKIP},
    {"id": "MEM-16", "type": "memory", "level": "warning", "title": "CADisplayLink와 Timer를 deinit에서만 invalidate",
     "check": _check_link_target, "skip_files": SKIP},
    {"id": "MEM-17", "type": "memory", "level": "warning", "title": "get과 set이 따로 잠그는 프로퍼티로 읽고 합쳐 쓰기",
     "check": _check_split_sync_rmw, "skip_files": SKIP},
    {"id": "MEM-18", "type": "memory", "level": "warning", "title": "계속 쌓이는 키 모음에 상한이 없음",
     "check": _check_unbounded, "skip_files": SKIP},
    {"id": "MEM-19", "type": "memory", "level": "warning", "title": "로그 호출이 응답 전체를 문자열로 만듦",
     "check": _check_heavy_log, "skip_files": SKIP},
    {"id": "ABI-01", "type": "abi", "level": "warning", "title": "async let 두 개를 한 scope에서 씀",
     "check": _check_async_let, "skip_files": SKIP},
    {"id": "ABI-02", "type": "abi", "level": "warning", "title": "deprecated 공개 메서드를 extension에 둠",
     "check": _check_deprecated_in_extension, "skip_files": SKIP},
    {"id": "ABI-03", "type": "abi", "level": "warning", "title": "ABI 검사 workflow가 develop 대상 PR에서 돌지 않음",
     "check": _check_abi_workflow, "gone": _abi_workflow_gone, "ext": [".yml", ".yaml"], "files": r"(^|/)\.github/workflows/[^/]*abi[^/]*\.ya?ml$"},
    {"id": "ABI-04", "type": "abi", "level": "warning", "title": "CI가 Chat을 from:으로 받아 최소 버전으로 빌드하지 않음",
     "check": _check_min_version_ci, "ext": [".yml"], "files": r"(^|/)project\.yml$"},
    {"id": "ABI-04B", "type": "abi", "level": "warning", "title": "같은 소스로 배포하는 제품끼리 Chat 최소 버전이 다름",
     "check": _check_min_chat_split, "ext": [".xcconfig"], "files": r"(^|/)Configurations/[^/]+\.xcconfig$"},
    {"id": "OPS-02", "type": "unknown", "level": "warning", "title": "xcframework에 dSYM을 넣지 않음",
     "check": _check_xcframework_dsym, "ext": [".sh", ".py"], "files": r"(^|/)scripts?/|^[^/]+\.(sh|py)$"},
]
