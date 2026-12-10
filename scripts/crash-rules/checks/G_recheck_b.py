# -*- coding: utf-8 -*-
# 묶음 G-B: 11/16~17 재검수에서 UIKit과 MarkdownUI에 나온 새 모양(VIEW-).
import re

from sdk_paths import SDK  # 배포되는 SDK 소스 폴더 목록
SKIP = (r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*"
        r"|fastlane|vendor|ThirdParty|SwiftProtobuf|ProtobufSupport|ProtoBuf/Source)/|\.pb\.swift$|TestHelper")

FUNC_RE = re.compile(r"\bfunc\s+(\w+)\s*[(<]")


def _body_end(code, i):
    # i번 줄에서 시작하는 선언의 본문이 끝나는 줄 번호(0부터). 여는 중괄호가 없으면 i.
    depth, opened = 0, False
    for j in range(i, len(code)):
        depth += code[j].count("{") - code[j].count("}")
        opened = opened or "{" in code[j]
        if opened and depth <= 0:
            return j
    return len(code) - 1


def _func_start(code, i):
    # i번 줄을 감싸는 가장 가까운 func 선언 줄. 없으면 0.
    for j in range(i, -1, -1):
        if FUNC_RE.search(code[j]) and _body_end(code, j) >= i:
            return j
    return 0


def _nsstring_range_unchecked(path, text, lines, code):
    # (x as NSString).range(of:)는 못 찾으면 location이 NSNotFound인 범위를 돌려준다.
    # 그 값을 확인 없이 replaceCharacters나 attribute에 넣으면 NSRangeException으로 종료한다. 확인은 unless(앞뒤 8줄)가 본다.
    for i, l in enumerate(code):
        if re.search(r"\bas\s+NSString\s*\)\s*\.range\(\s*(of:)?", l):
            yield i + 1, "NSString.range(of:) 결과를 NSNotFound 확인 없이 씀"
        elif re.search(r"\bas\s+NSString\s*\)\s*$", l) and i + 1 < len(code) \
                and re.match(r"\s*\.range\(\s*(of:)?", code[i + 1]):
            yield i + 1, "NSString.range(of:) 결과를 NSNotFound 확인 없이 씀"


def _image_context_from_input_size(path, text, lines, code):
    # 받은 이미지의 크기로 UIGraphicsBeginImageContext를 열면, 크기가 0인 이미지 하나로 iOS 17 이상에서 assert가 난다.
    for i, l in enumerate(code):
        if re.search(r"\bUIGraphicsBeginImageContext(WithOptions)?\(\s*(self|image|img|source\w*)\.size\b", l):
            yield i + 1, "받은 이미지 크기로 UIGraphicsBeginImageContext를 염. 크기 0이면 iOS 17 이상에서 종료"


def _collection_replaced_without_dispose(path, text, lines, code):
    # 메시지, 알림, 채널 컬렉션을 새로 만들어 같은 프로퍼티에 넣으면서 이전 것을 dispose하지 않으면,
    # 이전 컬렉션의 늦은 결과와 이벤트가 delegate(self)로 와 새 목록을 덮는다.
    for i, l in enumerate(code):
        m = re.search(r"\bself\.(\w*[cC]ollection)\s*=\s*(SendbirdChat\.)?create\w*Collection\(", l)
        if not m:
            continue
        prop = re.escape(m.group(1))
        start = _func_start(code, i)
        before = "\n".join(code[start:i])
        if re.search(prop + r"\s*(\?|!)?\.dispose\(\)|" + prop + r"\s*==\s*nil|" + prop + r"\s*=\s*nil\b", before):
            continue
        yield i + 1, "이전 컬렉션을 dispose하지 않고 새 컬렉션으로 바꿈. 늦은 결과가 새 목록을 덮음"


def _private_kvc_on_view(path, text, lines, code):
    # UIKit 뷰의 비공개 키(searchField, cancelButton, _로 시작하는 키)를 KVC로 읽으면, OS가 키를 없애는 날 NSUnknownKeyException으로 종료한다.
    for i, l in enumerate(code):
        if not re.search(r"\.(value|setValue)\(\s*(\w+\s*,\s*)?forKey:", l):
            continue
        raw = lines[i] if i < len(lines) else ""
        if re.search(r"\b\w*([sS]earchBar|[tT]extField|[nN]avigationBar|[tT]abBar|[tT]oolbar|[aA]lert\w*|[pP]icker\w*|View|Button)"
                     r"\s*\.(value|setValue)\(\s*(\w+\s*,\s*)?forKey:\s*\"(searchField|cancelButton|_\w+|placeholderLabel|backgroundView"
                     r"|attributedTitle|attributedMessage|contentViewController|textColor|titleTextColor)\"", raw):
            yield i + 1, "UIKit 비공개 키를 KVC로 읽음. 키가 사라지면 NSUnknownKeyException"


def _calls(code, a, b, name):
    rx = re.compile(r"(\bself\??\.|(^|[^\.\w]))" + re.escape(name) + r"\(")
    return [j for j in range(a, b + 1) if rx.search(code[j]) and not FUNC_RE.search(code[j])]


TYPE_RE = re.compile(r"\b(class|struct|enum|extension|actor|protocol)\s+([\w.]+)")


def _types(code):
    """타입 본문 범위 [(시작 줄, 끝 줄, 타입 경로)]. 중첩 타입은 바깥 타입을 포함한 전체 경로(`Outer.Worker`)로 쓰고,
    `extension Outer.Worker`는 그 경로의 타입으로 본다 (ai-agent-ios #1078 Damon 리뷰)."""
    raw = [(i, _body_end(code, i), m.group(1), m.group(2)) for i, l in enumerate(code)
           for m in [TYPE_RE.search(l)] if m and m.group(2) not in ("var", "func", "let")]
    spans = []
    for i, e, kind, name in raw:
        if kind == "extension":
            continue
        outer = max(((s0, q) for s0, e0, q in spans if s0 < i <= e0), default=None)
        spans.append((i, e, f"{outer[1]}.{name}" if outer else name))
    names = {q for _, _, q in spans}
    for i, e, kind, name in raw:
        if kind == "extension":
            parts = name.split(".")
            spans.append((i, e, next((".".join(parts[n:]) for n in range(len(parts)) if ".".join(parts[n:]) in names), name)))
    return spans


_GENERIC = re.compile(r"<[\w\s.,:?!\[\]<>]*>")


def _split_top(text):
    """괄호, 대괄호, 중괄호(클로저)와 제네릭 꺾쇠 바깥의 쉼표로 나눈다. `<`는 이름 바로 뒤에 붙고 짝 `>`까지 타입 글자만
    있을 때만 꺾쇠로 센다. `count < 3` 같은 비교식과 `() -> Void`의 `>`는 세지 않는다
    (chat-ios #1891, sendbird-ios-distribution #151 Damon 리뷰)."""
    parts, depth, angle, cur = [], 0, 0, ""
    for k, c in enumerate(text):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "<" and k and (text[k - 1].isalnum() or text[k - 1] == "_") and _GENERIC.match(text, k):
            angle += 1
        elif c == ">" and angle and text[k - 1] != "-":
            angle -= 1
        if c == "," and depth == 0 and angle == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += c
    if cur.strip():
        parts.append(cur)
    return parts


def _paren_text(code, i, col, limit=10):
    """i번째 줄 col열의 '('부터 짝이 맞는 ')'까지 안쪽 글자와 ')' 뒤의 같은 줄 글자. 못 찾으면 (None, "")."""
    depth, out = 0, ""
    for j in range(i, min(len(code), i + limit)):
        line = code[j]
        for k in range(col if j == i else 0, len(line)):
            c = line[k]
            if c == "(":
                depth += 1
                if depth == 1:
                    continue
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return out, line[k + 1:]
            out += c
        out += "\n"
    return None, ""


def _decls(code):
    """같은 파일의 func 선언: {"owner", "name", "s", "e", "params": [(이름표, 기본값 있음)], "locals": 매개변수 이름}."""
    types = _types(code)
    out = []
    for i, l in enumerate(code):
        m = FUNC_RE.search(l)
        if not m:
            continue
        inside = [(s0, n) for s0, e0, n in types if s0 < i <= e0]
        owner = max(inside)[1] if inside else None
        text, _ = _paren_text(code, i, l.find("(", m.start(1)))
        params, names = [], set()
        for seg in _split_top(text or ""):
            pm = re.match(r"\s*(?:@\w+\s+)*(\w+)(?:\s+(\w+))?\s*:", seg)
            if not pm:
                continue
            params.append((pm.group(1), "=" in seg.split(":", 1)[1]))
            names.add(pm.group(2) or pm.group(1))
        out.append({"owner": owner, "name": m.group(1), "s": i, "e": _body_end(code, i), "params": params, "locals": names})
    return out


def _fits_at(decl, code, j, col):
    """j번째 줄 col열의 `(`로 시작하는 호출이 decl의 인자 이름표와 맞는지. 호출을 다 읽지 못하면 맞는 것으로 본다."""
    text, after = _paren_text(code, j, col, limit=1)
    if text is None:
        return True  # 여러 줄 호출
    # 뒤따르는 `{`가 있어도 괄호 안 이름표부터 맞춘다 (chat-ios #1891 Kai 리뷰).
    trailing = after.lstrip().startswith("{")
    labels = []
    for seg in _split_top(text):
        lm = re.match(r"\s*(\w+)\s*:(?!:)", seg)
        labels.append(lm.group(1) if lm else "_")
    k = 0
    for c in labels:
        while k < len(decl["params"]) and decl["params"][k][0] != c and decl["params"][k][1]:
            k += 1
        if k >= len(decl["params"]) or decl["params"][k][0] != c:
            return False
        k += 1
    # 같은 줄에서 if, while, guard, switch, for 조건 안의 호출이면 뒤따르는 `{`는 그 문장의 본문이라 매개변수를 채우지 않는다
    # (ios-toolbox #28 Codex 리뷰). 그 밖에는 `helper(value: 1) { } onFailure: { }`처럼 클로저 여럿이 남은 매개변수를 채울 수 있고,
    # 여러 줄 조건의 본문일 수도 있어 그대로 잇는다 (uikit-ios #1535, chat-ios #1891 Damon 리뷰).
    if trailing and not _in_condition(code[j][:col]):
        # 첫 클로저는 다음 매개변수를 채우고, 같은 줄에 보이는 `이름표: {`는 남은 매개변수 이름표와 맞아야 한다
        # (auth-ios #234 Damon 리뷰: `onDone:`을 `onFailure:` overload로 잇지 않는다). 이름표가 안 보이면 그대로 잇는다.
        for c in _trailing_labels(after):
            k += 1
            while k < len(decl["params"]) and decl["params"][k][0] != c and decl["params"][k][1]:
                k += 1
            if k >= len(decl["params"]) or decl["params"][k][0] != c:
                return False
        return True
    return all(d for _, d in decl["params"][k:])


def _in_condition(prefix):
    """줄 앞부분 prefix 끝의 호출이 같은 문장의 if, while, guard, switch, for 조건에 바로 놓였는지.
    `consume(if: …)`의 `if:`는 인자 이름표이고 (chat-ios #1891 Kai 리뷰), `if consume(helper() { })`처럼 조건 안에서도
    괄호 안에 있으면 뒤따르는 `{`는 그 호출의 클로저다."""
    seg = re.split(r"[{};]", prefix)[-1]
    last = None
    for last in re.finditer(r"(?<![\w.#])(?:if|while|guard|switch|for)\b(?!\s*:)", seg):
        pass
    if last is None:
        return False
    rest = seg[last.end():]
    return rest.count("(") + rest.count("[") <= rest.count(")") + rest.count("]")


def _trailing_labels(after):
    """`)` 뒤 같은 줄의 trailing closure 중 이름표가 붙은 것들의 이름표. 첫 `{ }` 뒤 중괄호 밖의 `이름표: {`만 센다."""
    out, depth = [], 0
    for m in re.finditer(r"[{}]|(\w+)\s*:\s*(?=\{)", after):
        if m.group(0) == "{":
            depth += 1
        elif m.group(0) == "}":
            depth -= 1
            if depth < 0:
                break
        elif depth == 0:
            out.append(m.group(1))
    return out


def _calls_to(code, caller, callee, decls, a=None):
    """caller 본문에서 callee로 이어지는 호출 줄. 같은 타입(타입 밖 함수는 그 타입에 같은 이름이 없을 때)의
    같은 시그니처 함수로만 잇고, caller의 매개변수(콜백) 이름과 같은 호출은 잇지 않는다 (ai-agent-ios #1077 Codex 리뷰)."""
    name = callee["name"]
    if callee["owner"] != caller["owner"]:
        if callee["owner"] is not None or any(d["owner"] == caller["owner"] and d["name"] == name for d in decls):
            return []
    out = []
    rx = re.compile(r"(\bself\??\.|(^|[^\.\w]))" + re.escape(name) + r"\(")
    for j in _calls(code, caller["s"] + 1 if a is None else a, caller["e"], name):
        # 한 줄에 호출이 여럿이면 호출마다 따로 본다 (desk-ios #107, uikit-ios #1535 Damon 리뷰).
        for m in rx.finditer(code[j]):
            # 매개변수 이름과 같은 맨이름 호출은 콜백이다. `self.start()`처럼 self를 붙이면 메서드다
            # (auth-ios #234, ai-agent-ios #1077 Damon 리뷰).
            if name in caller["locals"] and not m.group(1).startswith("self"):
                continue
            if _fits_at(callee, code, j, m.end() - 1):
                out.append(j)
                break
    return out


def _unlock_covers(code, lock, k, j):
    """k줄의 unlock이 j줄 호출까지 이어지는지. unlock 뒤에서 그 블록이 닫히면(`if let error { unlock(); return }`)
    다른 분기의 unlock이라 j줄은 잠금을 쥔 채 부른다 (2026-12-10 Codex 리뷰, lock.md VIEW-08 나쁜 예)."""
    m = re.search(r"\b" + re.escape(lock) + r"\.unlock\(\)", code[k])
    if not m:
        return False
    depth = 0
    for t in [code[k][m.end():]] + code[k + 1:j]:
        for ch in t:
            depth += (ch == "{") - (ch == "}")
            if depth < 0:
                return False
    return True


def _try_lock_then_recurse(path, text, lines, code):
    # guard lock.try() else { return }로 잠금을 잡은 함수 A가, 잠금을 쥔 채 A 자신이나 A가 부르는 같은 파일의 함수(응답 처리 함수)를
    # 거쳐 A를 다시 부르면, 두 번째 try가 실패해 그냥 돌아가고 잠금은 영영 풀리지 않는다. 바로 앞 3줄에서 같은 블록으로 unlock하면 통과.
    # 함수는 소유 타입과 시그니처로 구분한다. 이름만으로 이으면 다른 타입의 같은 이름 메서드를 따라가 오탐을 낸다.
    decls = _decls(code)
    for x, A in enumerate(decls):
        lock = None
        for j in range(A["s"] + 1, A["e"] + 1):
            lm = re.search(r"\bguard\s+(self\.)?(\w+)\.try\(\)\s*else", code[j])
            if lm:
                lock, lock_line = lm.group(2), j
                break
        if not lock:
            continue
        # A에서 닿는 같은 파일 함수(세 단계까지)
        reach, frontier = {x}, [x]
        for _ in range(3):
            nxt = []
            for f in frontier:
                for g, G in enumerate(decls):
                    if g not in reach and _calls_to(code, decls[f], G, decls):
                        reach.add(g)
                        nxt.append(g)
            frontier = nxt
        for f in sorted(reach):
            F = decls[f]
            for j in _calls_to(code, F, A, decls, lock_line + 1 if f == x else None):
                if any(_unlock_covers(code, lock, k, j) for k in range(max(0, j - 3), j)):
                    continue
                yield j + 1, f"{lock}.try()로 잡은 잠금을 쥔 채 {A['name']}()를 다시 부름. 두 번째 try가 실패해 잠금이 풀리지 않음"


RULES = [
    # VIEW-02: NSString.range(of:) 결과를 NSNotFound 확인 없이 범위로 씀
    {"id": "VIEW-02", "type": "input", "level": "warning", "title": "NSString.range(of:) 결과를 NSNotFound 확인 없이 씀",
     "files": SDK, "skip_files": SKIP, "check": _nsstring_range_unchecked,
     "unless": r"NSNotFound|\.location\s*(<|>=?)\s*|NSMaxRange\([^)]*\)\s*<=", "context": 8},
    # VIEW-04: cmark 같은 C 의존성을 빌드하는 설정에 NDEBUG가 없어 배포 빌드에 assert가 살아 있음
    {"id": "VIEW-04", "type": "abi", "level": "warning", "title": "C 의존성 빌드 설정에 NDEBUG가 없어 배포 빌드에 assert가 남음",
     "ext": [".yml", ".podspec", ".xcconfig"], "files": r"(^|/)(binary-frameworks|project)\.yml$|\.podspec$|\.xcconfig$",
     "raw": True, "regex": r"GCC_PREPROCESSOR_DEFINITIONS.*\bCMARK", "unless": r"NDEBUG"},
    # VIEW-05: 받은 이미지 크기로 UIGraphicsBeginImageContext를 염. 크기 0이면 iOS 17 이상에서 assert
    {"id": "VIEW-05", "type": "input", "level": "warning", "title": "받은 이미지 크기로 UIGraphicsBeginImageContext를 염",
     "files": SDK, "skip_files": SKIP, "check": _image_context_from_input_size,
     "unless": r"(width|height)\s*>\s*0|\.isEmpty|<=\s*0|== \.zero", "context": 4},
    # VIEW-06: 컬렉션을 새로 만들어 넣으면서 이전 컬렉션을 dispose하지 않음
    {"id": "VIEW-06", "type": "teardown", "level": "warning", "title": "이전 컬렉션을 dispose하지 않고 새 컬렉션으로 바꿈",
     "files": SDK, "skip_files": SKIP, "check": _collection_replaced_without_dispose},
    # VIEW-07: UIKit 뷰의 비공개 키를 KVC로 읽음
    {"id": "VIEW-07", "type": "abi", "level": "warning", "title": "UIKit 비공개 키를 KVC로 읽음",
     "files": SDK, "skip_files": SKIP, "check": _private_kvc_on_view},
    # VIEW-08: lock.try()로 잡은 함수가 잠금을 쥔 채 자기 자신을 다시 부름
    {"id": "VIEW-08", "type": "lock", "level": "error", "title": "try()로 잡은 잠금을 쥔 채 같은 함수를 다시 부름",
     "files": SDK, "skip_files": SKIP, "check": _try_lock_then_recurse},
]
