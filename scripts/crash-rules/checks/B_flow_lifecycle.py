# -*- coding: utf-8 -*-
# 묶음 B: 콜백 두 번 호출(twice), 교착과 메인 멈춤(lock), 해제 중인 객체 사용(teardown).
import ast, os, re
from sdk_paths import read_source  # BOM을 보고 소스를 읽는다

# 제외 경로는 scan.py 기본값(테스트, repo 맨 위 샘플과 도구 폴더, 생성 코드)을 그대로 쓴다.

CB = r"(?:completion\w*|\w*[Hh]andler\w*|callback\w*|\w*Callback|reply|done|resultBlock)"


# ---------------------------------------------------------------- 도우미

def _match_brace(code, li, ci):
    """code[li][ci] 의 '{' 와 짝인 '}' 의 줄 번호(0부터)를 돌려준다. 못 찾으면 마지막 줄."""
    depth = 0
    for j in range(li, len(code)):
        line = code[j]
        start = ci if j == li else 0
        for k in range(start, len(line)):
            c = line[k]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return j
    return len(code) - 1


def _first_brace(code, li, ci=0, limit=12):
    """li 줄 ci 열부터 처음 나오는 '{' 의 (줄, 열). 시그니처가 여러 줄일 때를 위해 limit줄까지 본다."""
    for j in range(li, min(len(code), li + limit)):
        k = code[j].find("{", ci if j == li else 0)
        if k >= 0:
            return j, k
    return None


FUNC_RE = re.compile(r"\b(func\s+(\w+)|init\s*[?!]?\s*[(<]|deinit\b)")


def _functions(code):
    """(이름, 시작 줄, 본문 '{' 줄, 끝 줄) 목록. 이름은 init/deinit 이면 그 단어."""
    out = []
    for i, l in enumerate(code):
        m = FUNC_RE.search(l)
        if not m:
            continue
        if m.group(2):
            name = m.group(2)
        else:
            name = "deinit" if m.group(1).startswith("deinit") else "init"
        b = _first_brace(code, i, m.end())
        if not b:
            continue
        # 프로토콜 요구사항처럼 본문이 없는 경우: '{' 보다 먼저 다른 선언이나 '}' 가 나오면 건너뜀
        if b[0] == i:
            between = code[i][m.end():b[1]]
        else:
            between = "\n".join([code[i][m.end():]] + code[i + 1:b[0]] + [code[b[0]][:b[1]]])
        if re.search(r"\b(func|init|deinit|var|let|class|struct|enum|protocol|extension|subscript|typealias|associatedtype|case)\b|\}", between):
            continue
        out.append((name, i, b[0], _match_brace(code, b[0], b[1])))
    return out


def _sync_blocks(code, kinds=("sync",)):
    """`<queue>.sync {` 나 `<queue>.sync(flags: ...) {` 블록. (큐 이름, 시작 줄, 끝 줄, 종류) 목록."""
    rx = re.compile(r"([\w.]*\w)\.(" + "|".join(kinds) + r")\b\s*(\((?:flags|qos|group)[^)]*\))?\s*\{")
    out = []
    for i, l in enumerate(code):
        for m in rx.finditer(l):
            q = m.group(1)
            if q.startswith("self."):
                q = q[5:]
            if q in ("DispatchQueue.main", "DispatchQueue.global", "main") or q.endswith("global"):
                continue
            end = _match_brace(code, i, m.end() - 1)
            out.append((q, i, end, m.group(2)))
    return out


def _qname(expr):
    return expr[5:] if expr.startswith("self.") else expr


# ---------------------------------------------------------------- TWICE

def _stored_closures(code, b, e):
    """b~e 줄에서 만들어 두고 나중에 실행하는 클로저 본문의 (이름, '{' 줄, 열, '}' 줄, 열) 목록.
    `let work = DispatchWorkItem { }`과 `let x = { }`처럼 대입한 클로저와 지역 함수 `func finish() { }`다.
    바로 부르는 `{ }()`, `{ }.perform()`과
    인자로 바로 넘긴 `DispatchWorkItem { }`은 그 자리에서 실행하거나 제출하므로 뺀다. 이름을 못 찾으면 이름은 None이다."""
    out = []
    rx = re.compile(r"\bDispatchWorkItem\b[^{\n]*\{|(?<![=!<>])=\s*\{|\bfunc\s+\w+\b[^{\n]*\{")
    for j in range(b, e + 1):
        # `{`를 선언 다음 줄에 둔 지역 함수 (ai-agent-ios #1078 Damon 리뷰). 사이에 다른 선언이나 `}`가 있으면 본문이 없는 것이다.
        for m in re.finditer(r"\bfunc\s+(\w+)\b[^{\n]*$", code[j]):
            if j == b and _open_before(code, j, m.start(), b) is None:
                continue
            br = _first_brace(code, j + 1, 0, 4)
            if not br or br[0] > e:
                continue
            between = "\n".join([code[j][m.end():]] + code[j + 1:br[0]] + [code[br[0]][:br[1]]])
            if re.search(r"\b(?:func|init|var|let|class|struct|enum|protocol|extension|case)\b|\}", between):
                continue
            body = _close_of(code, br[0], br[1], e)
            if body:
                out.append((m.group(1), br[0], br[1], body[0], body[1]))
        for m in rx.finditer(code[j]):
            if m.group(0).startswith("func"):
                # 지역 함수 본문은 부르는 자리에서 돈다 (ai-agent-ios #1078 Codex 리뷰). b줄에서 아직 열린 `{`가 앞에 없는
                # `func`는 바깥 함수 자신의 선언이다. 같은 줄에 defer나 attribute가 있어도 같다 (chat-ios #1891 Damon 리뷰).
                if j == b and _open_before(code, j, m.start(), b) is None:
                    continue
                ci = m.end() - 1
                body = _close_of(code, j, ci, e)
                if body:
                    out.append((re.match(r"func\s+(\w+)", m.group(0)).group(1), j, ci, body[0], body[1]))
                continue
            ci = m.end() - 1
            # 여는 `{`부터 줄을 넘어 깊이를 세어 짝이 맞는 `}`의 (줄, 열)을 찾는다. 마지막 줄만 0부터 다시 세면
            # 안쪽 블록의 `}`를 클로저의 끝으로 잘못 본다 (uikit-ios #1535 Kai 리뷰).
            depth, ej, ec = 0, None, None
            for jj in range(j, min(len(code), e + 1)):
                for k in range(ci if jj == j else 0, len(code[jj])):
                    c = code[jj][k]
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0:
                            ej, ec = jj, k
                            break
                if ec is not None:
                    break
            if ec is None:
                continue
            after = code[ej][ec + 1:].lstrip()
            if after.startswith("(") or re.match(r"\.perform\s*\(", after):
                continue
            lhs = code[j][:m.start()]
            if m.group(0).startswith("DispatchWorkItem"):
                a = re.search(r"(?<![=!<>])=\s*$", lhs)
                if not a:
                    continue  # 인자로 바로 넘긴 work item: 넘기는 자리에서 제출된다
                lhs = lhs[:a.start()]
            n = re.search(r"(?:\b(?:let|var)\s+)?([\w.]*\w)\s*(?::[^=]*)?$", lhs)
            out.append((_qname(n.group(1)) if n else None, j, ci, ej, ec))
    return out


def _is_local_func(code, x):
    """_stored_closures의 항목 x가 지역 함수 `func name() { }`의 본문인지."""
    name, j, c = x[0], x[1], x[2]
    if name is None:
        return False
    rx = r"\bfunc\s+" + re.escape(name) + r"\b[^{}]*$"
    head = code[j][:c]
    return bool(re.search(rx, head) or (not head.strip() and j > 0 and re.search(rx, code[j - 1])))


def _inside(spans, j, c):
    return any((sj < j or (sj == j and sc < c)) and (j < ej or (j == ej and c < ec)) for _, sj, sc, ej, ec in spans)


def _first_run(code, name, ej, ec, e, stored, seen=frozenset()):
    """저장한 클로저 name이 처음 도는 (줄, 열). (ej, ec) 뒤의 쓰임 가운데 가장 이른 실행 자리다.
    - 부르거나 넘기는 자리는 그 자리에서 돈다.
    - `let saved = name`처럼 다른 이름에 복사만 한 것은 실행이 아니다. 복사본이 처음 도는 자리를 따른다.
    - `prepare(completion: nil)`처럼 `(`나 `,` 바로 뒤의 `name:`은 인자 이름표다.
    - 다른 저장 클로저 안에서 쓴 것은 그 클로저가 처음 도는 자리에서 돈다.
    - `.perform()`이 아닌 멤버 접근(`isCancelled`, `notify`, `cancel`)은 실행이 아니다.
    (auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078 Damon 리뷰)"""
    seen = seen | {name}
    rx = re.compile(r"(?<![\w.])(?:self\.)?" + re.escape(name) + r"\b(?!\s*=[^=])")
    best = None
    for j in range(ej, e + 1):
        for m in rx.finditer(code[j]):
            if j == ej and m.start() <= ec:
                continue
            before, after = code[j][:m.start()], code[j][m.end():]
            if re.match(r"\s*:", after) and re.search(r"[(,]\s*$", before):
                continue
            if re.search(r"\bfunc\s+$", before):
                continue  # 지역 함수 선언의 이름
            # `item.isCancelled`, `item.notify(...)`, `item.cancel()`처럼 `.perform()`이 아닌 멤버 접근은 실행이 아니다
            # (sendbird-ios-distribution #151, chat-ios #1891 Damon 리뷰).
            mem = re.match(r"\s*[?!]?\s*\.\s*(\w+)", after)
            if mem and mem.group(1) != "perform":
                continue
            outer = [x for x in stored if _inside([x], j, m.start())]
            if outer:
                x = outer[-1]
                if x[0] is None or x[0] in seen:
                    continue
                at = _first_run(code, x[0], x[3], x[4], e, [y for y in stored if y is not x], seen)
            else:
                # `let a = { … }; let saved = a`나 `if ok { let b = a }`처럼 `;`, `{` 뒤의 복사도 문장 단위로 읽는다
                # (ai-agent-ios #1078, distribution #151 Damon 리뷰).
                cp = re.match(r"\s*(?:(?:let|var)\s+)?([\w.]*\w)\s*(?::[^=]*)?=\s*$", re.split(r"[;{]", before)[-1])
                if cp and re.match(r"\s*(?:[;}]|$)", after):
                    alias = _qname(cp.group(1))
                    at = None if alias in seen else _first_run(code, alias, j, m.end(), e, stored, seen)
                else:
                    at = (j, m.start())
            if at and (best is None or at < best):
                best = at
    return best


def _close_of(code, j, ci, e):
    """code[j][ci]의 `{`와 짝이 맞는 `}`의 (줄, 열). e줄까지 못 찾으면 None."""
    depth = 0
    for jj in range(j, min(len(code), e + 1)):
        for k in range(ci if jj == j else 0, len(code[jj])):
            c = code[jj][k]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return jj, k
    return None


def _open_before(code, j, c, b):
    """(j, c) 앞에서 아직 닫히지 않은 가장 안쪽 `{`의 (줄, 열). b줄까지 거슬러 올라가 못 찾으면 None."""
    depth = 0
    for jj in range(j, b - 1, -1):
        line = code[jj]
        for k in range((c if jj == j else len(line)) - 1, -1, -1):
            if line[k] == "}":
                depth += 1
            elif line[k] == "{":
                if depth == 0:
                    return jj, k
                depth -= 1
    return None


_CONTROL_BRACE = re.compile(r"(?:^|[\s}(])(?:if|else|guard|for|while|repeat|do|switch|catch|defer)\b(?!\s*:)[^{}]*$")


def _drop_closures(text):
    """짝이 맞는 `{ … }`를 지운다. 조건 안의 클로저(`first(where: { … })`)는 문장의 끝이 아니다."""
    while re.search(r"\{[^{}]*\}", text):
        text = re.sub(r"\{[^{}]*\}", " ", text)
    return text


def _brace_head(code, j, k):
    """code[j][k]의 `{` 앞 문장. 다음 경우에 윗줄을 붙인다 (chat-ios #1891 Damon 리뷰).
    - `{`만 있는 줄
    - 닫히지 않은 `)`가 남은 줄(`}) {`처럼 조건 안 클로저가 여러 줄)
    - 윗줄이 `&&`, `||`, `,`, `(`, `=`로 끝나거나 이 줄이 `&&`, `||`, `.`, `)`로 시작하는 여러 줄 조건
    - 이 줄이 `where`로 시작하거나 윗줄이 `{` 없는 제어문 머리(`for x in xs`, `if`)인 경우 (chat-ios #1891 Damon 리뷰)
      `} while i < n`은 repeat 문의 끝이라 머리가 아니다 (sendbird-ios-distribution #151 Damon 리뷰).
    앞 문장의 `{`나 `}`를 만나면 멈춘다."""
    head, n = code[j][:k], j
    while n > 0 and j - n < 20:
        flat = _drop_closures(head)
        unclosed = flat.count(")") > flat.count("(")
        if re.search(r"[{}]", flat) and not unclosed:
            break
        if not (unclosed or not flat.strip() or re.search(r"(&&|\|\||[,(=])\s*$", code[n - 1])
                or re.match(r"\s*(&&|\|\||[.)]|where\b)", flat)
                or re.match(r"\s*(?:\}\s*(?=else\b))?(?:else\s+)?(?:if|guard|while|for|switch)\b(?!\s*:)[^{}]*$", code[n - 1])):
            break
        n -= 1
        head = code[n] + "\n" + head
    return re.split(r"[{};]", _drop_closures(head))[-1]


def _is_closure_brace(code, j, k):
    """code[j][k]의 `{`가 클로저를 여는지. 제어문(if, guard, for, do 등)의 블록이 아니면 클로저로 본다.
    제어문 머리에서도 닫히지 않은 `(` 안의 `{`는 인자로 넘긴 클로저다(`if xs.contains(where: { … })`).
    `publisher(for:)`의 `for:`처럼 `:`가 붙은 말은 인자 이름표다 (auth-ios #234, distribution #151 Damon 리뷰)."""
    head = _brace_head(code, j, k)
    m = None
    for m in re.finditer(r"(?:^|[\s}(])(?:if|else|guard|for|while|repeat|do|switch|catch|defer)\b(?!\s*:)", head):
        pass
    if m is None:
        return True
    rest = head[m.end():]
    return rest.count("(") > rest.count(")")


def _enum_cases(code, name):
    """같은 파일의 `enum name`에 바로 선언한 case 이름들. enum이 없으면 빈 집합."""
    joined = "\n".join(code)
    out = set()
    for m in re.finditer(r"\benum\s+" + re.escape(name.split(".")[-1]) + r"\b[^{]*\{", joined):
        depth, k, body = 1, m.end(), []
        while k < len(joined) and depth:
            ch = joined[k]
            depth += ch == "{"
            depth -= ch == "}"
            body.append(ch if depth == 1 else (" " if ch != "\n" else "\n"))
            k += 1
        for c in re.finditer(r"\bcase\s+([^\n;]+)", "".join(body)):
            out |= {x.group(1) for x in re.finditer(r"(?:^|,)\s*(\w+)", re.sub(r"\([^()]*\)|=[^,]*", "", c.group(1)))}
    return out


def _visible_aliases(joined, pos):
    """pos에서 보이는 typealias의 {이름: 대상}. pos가 None이면 파일의 typealias를 모두 낸다."""
    out, heads = {}, None
    for al in re.finditer(r"\btypealias\s+(\w+)\s*=\s*([\w.]+)", joined):
        o, d = None, 0
        for q in range(al.start() - 1, -1, -1):
            d += {"}": 1, "{": -1}.get(joined[q], 0)
            if d < 0:
                o = q
                break
        size = len(joined) + 1
        if o is not None and pos is not None:
            # 타입 본문의 typealias는 같은 전체 경로의 선언과 extension 본문에서 보인다. `enum A { struct U { … } }`의 typealias는
            # `extension B.U`에서 보이지 않고, 머리의 `{`를 다음 줄에 둔 `struct U`의 typealias도 `extension U`에서 보인다
            # (auth-ios #234, ai-agent-ios #1077 Damon 리뷰).
            if heads is None:
                heads = _type_heads(joined)
            own = next((h for h in heads if h[1] - 1 == o), None)
            blocks = [o] if own is None else [h[1] - 1 for h in heads if h[4] == own[4]]
            spans = []
            for b in blocks:
                e, d = b, 0
                while e < len(joined):
                    d += {"{": 1, "}": -1}.get(joined[e], 0)
                    if d == 0:
                        break
                    e += 1
                spans.append((b, e))
            inside = [e - b for b, e in spans if b < pos <= e]
            if not inside:
                continue
            size = min(inside)
        if al.group(1) not in out or size < out[al.group(1)][1]:
            out[al.group(1)] = (al.group(2), size)
    return {k: v[0] for k, v in out.items()}


def _type_heads(joined):
    """joined의 타입 선언과 extension마다 (시작, 본문 시작, 끝, 종류, 전체 경로). extension의 경로는 적은 이름 그대로다."""
    heads = []
    for x in _TYPE_HEAD.finditer(joined):
        depth, p = 1, x.end()
        while p < len(joined) and depth:
            depth += joined[p] == "{"
            depth -= joined[p] == "}"
            p += 1
        heads.append([x.start(), x.end(), p, x.group(1), x.group(2)])
    # 전체 경로는 적은 이름들로 만든다. 이미 전체 경로로 바꾼 바깥 타입을 이어 붙이면 세 단계부터 `A.A.B.C`가 된다
    # (ai-agent-ios #1077 Codex 리뷰). `extension A { struct B {…} }`의 B는 바깥 extension의 경로를 붙인 A.B다. extension은 파일
    # 맨 위에만 있으므로 적은 이름이 전체 경로다 (uikit-ios #1535, auth-ios #234 Damon 리뷰).
    short = [h[4] for h in heads]
    for h in heads:
        if h[3] != "extension":
            h[4] = ".".join([short[n] for n, o in enumerate(heads) if o[1] <= h[0] and h[2] <= o[2]] + [h[4]])
    return [tuple(h) for h in heads]


def _is_value_of(code, thrown, name, pos=None, tpos=None):
    """thrown이 name 타입의 값인지. `name(…)`으로 만들었거나 같은 파일의 `enum name`에 선언한 case(`name.a`, `name.a(…)`)일 때만
    그렇다고 본다. `name.Nested()`는 안쪽의 다른 타입이고 `name.wrapped`는 다른 오류를 담은 static 멤버일 수 있다
    (chat-ios #1891, auth-ios #234 Damon 리뷰)."""
    # 같은 파일의 `typealias Alias = Failure`는 가리키는 타입으로 바꿔 본다. `throw Alias.a`와 `throw Failure.a`를
    # `catch is Alias`가 받는다 (sendbird-ios-distribution #151 Damon 리뷰).
    # typealias는 쓴 자리(pos)에서 보이는 것만 쓴다. 다른 타입 안의 `typealias Other = Failure`는 맨 위의 `catch is Other`를 바꾸지
    # 않는다. 타입 본문에 둔 typealias는 그 타입의 extension에서도 보이고, 둘 이상 보이면 가장 안쪽 것을 쓴다
    # (ai-agent-ios #1077, desk-ios #107 Damon 리뷰).
    # 던진 값의 typealias는 throw 자리에서, catch의 타입은 catch 자리에서 푼다. do 안의 `typealias Alias = Failure`로 던진
    # `Alias.a`는 do 밖의 `catch is Failure`가 받는다 (ai-agent-ios #1078 Damon 리뷰).
    for al, target in _visible_aliases("\n".join(code), pos).items():
        if name == al:
            name = target
    for al, target in _visible_aliases("\n".join(code), pos if tpos is None else tpos).items():
        if re.match(re.escape(al) + r"\b", thrown):
            thrown = target + thrown[len(al):]
    if re.fullmatch(re.escape(name) + r"\s*\(.*\)", thrown, re.S):
        return True
    m = re.fullmatch(re.escape(name) + r"\.(\w+)(?:\(.*\))?", thrown, re.S)
    if not m:
        return False
    # 검사는 파일 하나씩 한다. 이 파일에 name 타입의 선언이 없으면 다른 파일의 enum일 수 있어 case를 확인하지 못한다. 그때는
    # `name.a`를 그 타입의 값으로 본다 (auth-ios #234, uikit-ios #1535, ai-agent-ios #1078, sendbird-ios-distribution #151,
    # desk-ios #107 Damon 리뷰).
    joined = "\n".join(code)
    short, member = name.split(".")[-1], m.group(1)
    here = re.search(r"\b(?:enum|struct|class|actor|typealias)\s+" + re.escape(short) + r"\b", joined)
    # 이 파일의 선언도 전체 경로로 고른다. `A.Failure`와 `B.Failure`를 한 파일에 두어도 A의 멤버는 A의 선언과 extension에서만
    # 찾는다 (chat-ios #1891, uikit-ios #1535 Damon 리뷰). 경로가 맞는 선언이 이 파일에 없으면 아래에서 repo를 찾는다.
    fents = _file_entries(joined, short) if here else []
    if fents and "." in name:
        fents = [e for e in fents if e[0] == name] or [e for e in fents if e[0].endswith("." + name)]
    if fents:
        groups = {}
        for e in fents:
            groups.setdefault(e[0], []).append(e)
        # 이 파일에 선언한 타입이라도 다른 파일의 extension이 멤버를 더할 수 있다. 경로가 같은 repo의 블록을 함께 본다. 다른 파일의
        # `extension Failure { static let own = Failure() }`도 그 타입의 값이다 (sendbird-ios-distribution #151 Damon 리뷰).
        for e in _type_entries(short) or []:
            if e[0] in groups:
                groups[e[0]].append(e)
        # 선언 없이 extension만 있는 다른 모듈 타입(`extension Ext.Failure`)에 그 멤버가 없으면 모듈 쪽 선언을 모르므로 그 타입의 값으로
        # 본다. 아래 repo 조회와 같은 판단이다 (ai-agent-ios #1077 Damon 리뷰).
        unknown = True
        for key, es in groups.items():
            if member in set().union(*(e[2] for e in es)) or member in _own_statics("\n".join(e[5] for e in es), short, key):
                return True
            if any(e[1] for e in es) or member in set().union(*(e[3] for e in es)):
                unknown = False
        return unknown
    if not here or "." in name:
        # repo의 다른 파일에서 그 타입을 찾으면 그 선언을 따른다. 거기서 static 멤버로 선언했으면 case가 아니고, case로 선언한
        # 것만 그 타입의 값이다 (sendbird/ios-toolbox #26, ai-agent-ios #1077, #1078 Kai 리뷰). static 멤버라도 그 타입의 값을
        # 담으면(`static let example = name()`) 그 타입의 값이다 (ai-agent-ios #1077 Codex 리뷰). repo에 선언이 없으면(다른
        # 모듈의 타입) 지금처럼 그 타입의 값으로 본다.
        # `A.Failure`처럼 경로를 적었으면 그 경로의 선언과 extension만 본다. 다른 파일의 `B.Failure`에 같은 이름의 static 멤버가
        # 있어도 섞지 않는다. 경로가 없어 같은 이름의 타입이 여럿이면, 어느 한 곳의 case나 그 타입의 값을 담는 멤버이면 받는다고
        # 본다 (ai-agent-ios #1078 Damon 리뷰).
        # 경로가 정확히 같은 선언이 있으면 그것만 보고, 없을 때만 `Outer.A.Failure`처럼 뒤가 같은 경로를 본다. 둘 다 없으면 다른
        # 모듈의 타입이라 짧은 이름만 같은 관계없는 타입(`Local.Failure`)을 쓰지 않는다 (ai-agent-ios #1077, #1078 Damon, Kai 리뷰).
        ents = _type_entries(short)
        if ents and "." in name:
            ents = [e for e in ents if e[0] == name] or [e for e in ents if e[0].endswith("." + name)]
        if not ents:
            # repo를 모르면 이 파일의 `extension name`만 본다. 거기 선언한 static 멤버(`static let wrapped: Error = Other.a`)는
            # case가 아니라 다른 오류를 담을 수 있는 멤버다 (uikit-ios #1535 Codex 리뷰).
            # `throw Ext.Failure.stopped`처럼 경로를 적었으면 그 경로로 쓴 extension(`extension Ext.Failure`)만 본다. 이 파일의
            # `extension Failure`는 다른 타입이다 (ai-agent-ios #1077 Damon 리뷰).
            blocks = [_flat(b) for b in _extension_blocks(joined, name if "." in name else short)]
            if any(re.search(r"\bstatic\s+(?:let|var|func)\s+" + re.escape(member) + r"\b", b) for b in blocks):
                return member in _own_statics("\n".join(blocks), short, name if "." in name else None)
            return True
        # 같은 경로의 선언과 extension은 한 타입이라 함께 본다. 본문의 `foreign: Error = Other.a`를 다른 extension의
        # `forwarded = Failure.foreign`이 가리키면 다른 오류다 (auth-ios #234, ai-agent-ios #1078 Damon 리뷰). 다른 모듈 타입의
        # extension만 있어도 거기 선언한 멤버는 그 선언을 따른다 (ai-agent-ios #1078 Kai 리뷰).
        groups = {}
        for e in ents:
            groups.setdefault(e[0], []).append(e)
        unknown = True
        for key, es in groups.items():
            if member in set().union(*(e[2] for e in es)) or member in _own_statics("\n".join(e[5] for e in es), short, key):
                return True
            if any(e[1] for e in es) or member in set().union(*(e[3] for e in es)):
                unknown = False
        return unknown
    return member in _enum_cases(code, name) or member in _own_statics(
        "\n".join(_flat(b) for b in _extension_blocks(joined, short, "extension|enum|struct|class|actor")), short)


def _own_statics(block, name, path=None):
    """block에 선언한 static 멤버 중 name 타입의 값을 담는 것들의 이름. `static let a = name(…)`, `= name.b`,
    `static let a: name = …`, `static func a(…) -> name`처럼 선언 타입이나 초기값이 name(또는 Self)인 것만 고른다.
    `static let wrapped: Error = Other.a`는 다른 오류를 담을 수 있어 고르지 않고, 그것을 가리키는 `= name.wrapped`도 고르지 않는다. `Self.Nested()`, `name.Nested()`,
    `-> name.Nested`처럼 대문자로 시작하는 안쪽 타입은 다른 오류 타입이라 고르지 않는다 (ai-agent-ios #1077 Codex, Damon 리뷰)."""
    t = r"(?:" + re.escape(name) + r"|Self)"
    # 초기값은 타입의 전체 경로로 적을 수도 있다. `enum A { enum Failure { static let own = A.Failure.a } }`의 own도 A.Failure의
    # 값이다. path(`A.Failure`)의 바깥 이름만 앞에 붙일 수 있어, 다른 타입의 같은 이름(`B.Failure.a`)은 고르지 않는다
    # (ai-agent-ios #1077 Damon 리뷰).
    q = ""
    for part in (path or "").split(".")[:-1]:
        q = r"(?:" + q + re.escape(part) + r"\s*\.\s*)?"
    ti = r"(?:" + q + re.escape(name) + r"|Self)"
    out, refs = set(), {}
    declared = set(re.findall(r"\bstatic\s+(?:let|var|func)\s+(\w+)", block))
    # 선언마다 판정한다. `#if`와 `#else`에 같은 이름을 두 번 선언하면 구성마다 담는 값이 다르므로, 모든 선언이 name 타입의 값일 때만
    # 그 이름을 고른다 (uikit-ios #1535 Damon 리뷰).
    kinds = {}
    for x in re.finditer(r"\bstatic\s+(?:let|var)\s+(\w+)\s*(?::\s*([\w.]+)\s*)?(?:=\s*([^\n]*))?", block):
        typ, init = x.group(2), (x.group(3) or "").strip()
        ks = kinds.setdefault(x.group(1), [])
        if typ:
            # 선언 타입도 초기값처럼 path의 바깥 이름만 앞에 붙일 수 있다. A.Failure 안의 `static let other: B.Failure = .a`는 짧은
            # 이름만 같은 다른 타입의 값이다 (desk-ios #107 Damon 리뷰).
            ks.append(True if re.fullmatch(ti if path else r"(?:\w+\.)*" + t, typ) else None)
        elif re.match(ti + r"\s*\(", init):
            ks.append(True)
        else:
            # `case Stopped`처럼 대문자로 시작하는 case도 괄호 없이 가리키면 값이다. `name.Nested()`처럼 부르거나 `.`으로 더 들어가면
            # 안쪽 타입이다 (sendbird-ios-distribution #151 Damon 리뷰).
            ref = re.match(ti + r"\s*\.\s*(?:([a-z_]\w*)\b(?!\s*\.\s*[A-Z])|([A-Z]\w*)\b(?!\s*[.(]))", init)
            # 연관값이 있는 대문자 case(`case Stopped(Int)`)를 `name.Stopped(1)`로 만들면 그 타입의 값이다. 이 블록에 case로 선언한
            # 이름일 때만 그렇게 보고, 선언이 없는 `name.Nested()`는 지금처럼 안쪽 타입으로 본다 (ai-agent-ios #1077 Codex, Damon 리뷰).
            up = re.match(ti + r"\s*\.\s*([A-Z]\w*)\s*\(", init)
            # `case other(Int, Nested)`의 Nested는 연관값 타입이라 case 이름이 아니다. 괄호를 지운 뒤 쉼표로 나눈 이름만 본다
            # (ai-agent-ios #1077 Codex, Damon 리뷰).
            names = {y.group(1) for c in re.finditer(r"\bcase\s+([^\n;]+)", block)
                     for y in re.finditer(r"(?:^|,)\s*(\w+)", re.sub(r"=[^,]*", "", _unparen(c.group(1))))}
            if up and up.group(1) in names:
                ks.append(True)
            else:
                ks.append(ref.group(1) or ref.group(2) if ref else None)
    for a, ks in kinds.items():
        if all(k is True for k in ks):
            out.add(a)
        elif all(k for k in ks):
            refs[a] = [k for k in ks if k is not True]
    # 반환 타입도 선언 타입처럼 path의 바깥 이름만 앞에 붙일 수 있다. A.Failure 안의 `static func other() -> B.Failure`는 다른
    # 타입의 값을 돌려준다 (ai-agent-ios #1077 Damon 리뷰).
    for x in re.finditer(r"\bstatic\s+func\s+(\w+)\s*(?:<[^>]*>)?\s*\([^)]*\)\s*(?:throws\s*)?->\s*"
                         + (r"(?<![\w.])" + ti if path else r"(?:\w+\.)*" + t) + r"\b(?![.\w])(?!\s*[?!])", block):
        out.add(x.group(1))
    # `static let forwarded = Failure.foreign`처럼 같은 타입의 다른 멤버를 가리키면 그 멤버가 담은 값이다. 가리키는 멤버가 이 블록의
    # static이면 그 static이 name 타입의 값일 때만 고른다. `foreign: Error = Other.a`를 가리키면 다른 오류다. 이 블록에 없는
    # 멤버(enum case나 다른 곳의 선언)는 지금처럼 name의 값으로 본다
    # (chat-ios #1891, auth-ios #234, uikit-ios #1535, sendbird-ios-distribution #151 Damon 리뷰).
    grew = True
    while grew:
        grew = False
        for a, bs in refs.items():
            if a not in out and all(b in out or b not in declared for b in bs):
                out.add(a)
                grew = True
    return out


# 다른 파일의 타입 선언을 찾을 repo 루트. scan.py가 TWICE-02를 부를 때만 넘긴다(_check_leave_before_enter).
_REPO = {"root": None}
_REPO_FILES, _TYPE_MEMBERS = {}, {}


def _lookup_skip():
    """scan.py가 검사하지 않는 경로의 정규식(DEFAULT_SKIP, ROOT_SKIP, GENERATED_SKIP). 타입 선언을 찾을 때도 이 경로는 읽지 않아,
    테스트 타깃에 있는 같은 이름의 fixture가 제품 코드의 `catch is` 판단을 바꾸지 않게 한다 (uikit-ios #1535 Kai 리뷰). 목록을 두 곳에
    두지 않도록 옆의 scan.py에서 읽는다. 읽지 못하면 아무 경로도 빼지 않는다."""
    if "skip" not in _REPO:
        pats = []
        try:
            src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scan.py"), encoding="utf-8").read()
            for n in ("DEFAULT_SKIP", "ROOT_SKIP", "GENERATED_SKIP"):
                m = re.search(r"^" + n + r"\s*=\s*(r\"[^\"\n]*\")\s*$", src, re.M)
                if m:
                    pats.append(ast.literal_eval(m.group(1)))
        except OSError:
            pass
        _REPO["skip"] = re.compile("|".join(pats)) if pats else None
    return _REPO["skip"]


def _repo_swift(root):
    """root 아래 Swift 파일 내용들. scan.py가 검사하지 않는 경로는 빼고, 루트마다 한 번만 읽는다."""
    if root not in _REPO_FILES:
        out, skip = [], _lookup_skip()
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            for f in sorted(files):
                rel = os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/")
                if f.endswith(".swift") and not (skip and skip.search(rel)):
                    try:
                        out.append(read_source(os.path.join(d, f)))
                    except OSError:
                        pass
        _REPO_FILES[root] = out
    return _REPO_FILES[root]


_TYPE_HEAD = re.compile(r"\b(enum|struct|class|actor|extension)\s+((?:\w+\.)*\w+)\b[^{};]*\{")


def _type_entries(name):
    """repo의 Swift 파일에서 짧은 이름이 name인 타입의 선언과 extension 블록마다 (전체 경로, 선언인지, enum case 이름들,
    static 멤버 이름들, 그중 name 타입의 값을 담는 static 멤버 이름들, 안쪽 블록을 지운 본문). 안쪽 타입(`struct Nested`)의
    멤버는 이 타입의 멤버가 아니라 세지 않는다 (ai-agent-ios #1078 Damon 리뷰). 전체 경로는 감싼 타입 이름을 이어 붙인 것이다
    (`enum A { enum Failure … }`는 `A.Failure`, `extension B.Failure`는 `B.Failure`). repo 루트를 모르면 None."""
    root = _REPO["root"]
    if not root:
        return None
    if (root, name) not in _TYPE_MEMBERS:
        out = []
        for text in _repo_swift(root):
            if name in text:
                out += _file_entries(text, name)
        _TYPE_MEMBERS[(root, name)] = out
    return _TYPE_MEMBERS[(root, name)]


def _file_entries(text, name):
    """Swift 파일 하나의 text에서 짧은 이름이 name인 타입의 선언과 extension 블록마다 _type_entries와 같은 모양의 항목."""
    code = re.sub(r"//[^\n]*|/\*.*?\*/", lambda x: re.sub(r"[^\n]", " ", x.group(0)), text, flags=re.S).split("\n")
    joined = "\n".join(code)
    heads, out = [], []
    for x in _TYPE_HEAD.finditer(joined):
        depth, p = 1, x.end()
        while p < len(joined) and depth:
            depth += joined[p] == "{"
            depth -= joined[p] == "}"
            p += 1
        heads.append((x.start(), x.end(), p, x.group(1), x.group(2)))
    for start, body, end, kind, written in heads:
        if written.split(".")[-1] != name:
            continue
        outer = [h[4] for h in heads if h[1] <= start and end <= h[2]]
        flat = _flat(joined[body:end - 1])
        cases = set()
        if kind == "enum":
            for c in re.finditer(r"\bcase\s+([^\n;]+)", flat):
                cases |= {y.group(1) for y in re.finditer(r"(?:^|,)\s*(\w+)", re.sub(r"\([^()]*\)|=[^,]*", "", c.group(1)))}
        out.append((".".join(outer + [written]), kind != "extension", cases,
                    set(re.findall(r"\bstatic\s+(?:let|var|func)\s+(\w+)", flat)), _own_statics(flat, name, ".".join(outer + [written])), flat))
    return out


def _unparen(text):
    """text의 괄호를 안쪽부터 모두 지운다. `other((Int, Int), Nested)`도 `other`만 남는다."""
    prev = None
    while text != prev:
        text, prev = re.sub(r"\([^()]*\)", "", text), text
    return text


def _flat(block):
    """block 안쪽의 `{ … }`를 공백으로 지운다(줄 수는 그대로). 안쪽 타입이나 함수 본문의 static 선언을 바깥 타입의 멤버로 세지 않는다
    (ai-agent-ios #1078 Damon 리뷰)."""
    out, depth = [], 0
    for ch in block:
        depth += ch == "{"
        out.append(ch if depth == 0 or ch == "\n" else " ")
        depth -= ch == "}"
    return "".join(out)


def _extension_blocks(joined, name, kinds="extension"):
    """joined 안의 `extension name` 블록 본문들. kinds에 enum, class 등을 더하면 그 선언의 본문도 낸다."""
    for x in re.finditer(r"\b(?:" + kinds + r")\s+" + re.escape(name) + r"\b[^{]*\{", joined):
        depth, p = 1, x.end()
        while p < len(joined) and depth:
            depth += joined[p] == "{"
            depth -= joined[p] == "}"
            p += 1
        yield joined[x.end():p]


def _catches_all(code, o, thrown=None, tpos=None):
    """o의 `{`로 여는 do 블록 뒤에 모든 오류를 받는 catch(`catch {`, `catch let error {`, `catch _ {`)가 있는지.
    thrown이 `E.a`처럼 던지는 값이면 그 값을 받는 catch(`catch E.a`, `catch E.a, E.b`, `catch is E`)도 받는 것으로 본다
    (desk-ios #107 Damon 리뷰)."""
    c = _close_of(code, o[0], o[1], len(code) - 1)
    while c is not None:
        line, off = c[0], c[1] + 1
        if not code[line][off:].strip() and line + 1 < len(code):
            line, off = line + 1, 0
        m = re.match(r"\s*catch\b", code[line][off:])
        if not m:
            return False
        br = _first_brace(code, line, off + m.end())
        if br is None:
            return False
        pattern = "\n".join([code[line][off + m.end():]] + code[line + 1:br[0]] + [code[br[0]][:br[1]]]) \
            if br[0] > line else code[line][off + m.end():br[1]]
        # `catch _ {}`도 모든 오류를 받는다. `where`가 붙으면 조건이 거짓인 오류는 내보낸다 (auth-ios #234, ai-agent-ios #1078 Damon 리뷰).
        if re.fullmatch(r"\s*(?:_|(?:let|var)\s+\w+)?\s*", pattern):
            return True
        if thrown and "where" not in re.findall(r"\w+", pattern):
            for p in (x.strip() for x in pattern.split(",")):
                t = re.fullmatch(r"is\s+([\w.]+)", p)
                if p == thrown or (t and _is_value_of(code, thrown, t.group(1), sum(len(x) + 1 for x in code[:line]) + off, tpos)):
                    return True
        c = _close_of(code, br[0], br[1], len(code) - 1)
    return False


def _exits_scope(code, j, k, scope, kw="return", label=None):
    """(j, k)의 return, throw, break, continue가 scope 블록을 빠져나가는지. 사이에 클로저가 있으면 클로저만 끝낸다.
    이름표 없는 break와 continue는 사이에 있는 안쪽 반복문까지만 끝내고, break는 사이의 switch까지만 끝낸다
    (desk-ios #107 Damon 리뷰). catch가 붙은 do 안의 throw는 그 catch에서 끝난다 (ai-agent-ios #1077 Damon 리뷰)."""
    at = (j, k)
    while True:
        o = _open_before(code, at[0], at[1], scope[0])
        if o is None or o == scope:
            return True
        if _is_closure_brace(code, *o):
            return False
        # 제어문 머리가 여러 줄이면(`for x in xs` 다음 줄의 `where … {`) 머리 전체를 본다 (chat-ios #1891 Damon 리뷰)
        head = _brace_head(code, *o)
        # 모든 오류를 받는 catch가 붙은 do 블록 안의 throw는 그 catch로 가서 블록을 빠져나가지 않는다
        # (ai-agent-ios #1077 Damon 리뷰). `catch Failure.a`, `catch let e where ok`만 있으면 다른 오류는 do 밖으로 나간다
        # (auth-ios #234, uikit-ios #1535, ai-agent-ios #1078 Damon 리뷰).
        thrown = re.match(r"throw\s+([\w.]+(?:\([^()]*\))?)\s*(?:[;}]|$)", code[j][k:]) if kw == "throw" else None
        if kw in ("throw", "try") and re.search(r"(?:^|[\s}])do\s*$", head) and \
                _catches_all(code, o, thrown.group(1) if thrown else None, sum(len(x) + 1 for x in code[:j]) + k):
            return False
        if kw in ("break", "continue") and label:
            # `break outer`와 `continue outer`는 이름표를 붙인 문장까지만 끝낸다. 이름표는 윗줄에 따로 있어도 된다
            # (chat-ios #1891 Damon 리뷰).
            h = head
            if o[0] > 0 and re.match(r"\s*(?:for|while|repeat|do|if|switch)\b", h):
                h = code[o[0] - 1] + " " + h
            if re.search(r"(?<![\w.])" + re.escape(label) + r"\s*:\s*(?:for|while|repeat|do|if|switch)\b[^{}]*$", h):
                return False
        if kw in ("break", "continue") and not label:
            # `check(item, for: target)`의 `for:`처럼 `:`가 붙은 말은 인자 이름표라 반복문이 아니다 (auth-ios #234 Damon 리뷰)
            if re.search(r"(?:^|[\s}])(?:for|while|repeat)\b(?!\s*:)[^{}]*$", head):
                return False
            if kw == "break" and re.search(r"(?:^|[\s}])switch\b(?!\s*:)[^{}]*$", head):
                return False
        at = o


def _defer_runs(code, b, e):
    """b~e 줄의 `defer { }` 본문과 그 본문이 실제로 도는 자리들의 목록 [((여는 줄, 열), (닫는 줄, 열), [(도는 줄, 열), …])].
    defer 본문은 defer를 둔 블록이 끝날 때 돈다. 그 블록의 `}`가 도는 자리다 (ai-agent-ios #1077 Codex 리뷰).
    그 전에 return, throw, break, continue로 블록을 빠져나가면 그 자리에서 돈다. 클로저 안의 return은 블록을 끝내지
    않는다 (ai-agent-ios #1077, desk-ios #107 Damon 리뷰)."""
    out = []
    for j in range(b, e + 1):
        for m in re.finditer(r"\bdefer\s*\{", code[j]):
            ci = m.end() - 1
            body = _close_of(code, j, ci, e)
            scope = _open_before(code, j, m.start(), b)
            end = _close_of(code, scope[0], scope[1], e) if scope else None
            if not (body and end):
                continue
            # 블록을 빠져나가는 모든 자리와 블록 끝이 도는 자리다. 조건 안에서 enter한 뒤 던지는 경로와 조건이 거짓으로 끝까지
            # 가는 경로를 따로 본다 (ai-agent-ios #1077 Damon 리뷰).
            runs = []
            for jj in range(body[0], end[0] + 1):
                # 밖으로 던지는 `try`도 블록을 끝낼 수 있다. `try?`와 `try!`는 던지지 않는다 (auth-ios #234 Damon 리뷰).
                # `lock.try()`처럼 `.` 뒤의 말은 메서드라 키워드가 아니다 (uikit-ios #1535, desk-ios #107 Damon 리뷰).
                for x in re.finditer(r"(?<![\w.])(return|throw|break|continue|try(?![?!]))\b([ \t]+\w+)?", code[jj]):
                    label = x.group(2).strip() if x.group(1) in ("break", "continue") and x.group(2) else None
                    if body < (jj, x.start()) < end and _exits_scope(code, jj, x.start(), scope, x.group(1), label):
                        runs.append((jj, x.start()))
            out.append(((j, ci), body, runs + [end], scope))
    return out


_EXIT = re.compile(r"(?<![\w.])(return|throw|break|continue|try(?![?!]))\b([ \t]+\w+)?")


def _catch_blocks(code, o):
    """o의 `{`로 여는 do 블록 뒤에 이어지는 catch 블록들의 [(여는 자리, 닫는 자리)]."""
    out, e = [], len(code) - 1
    c = _close_of(code, o[0], o[1], e)
    while c is not None:
        line, off = c[0], c[1] + 1
        if not code[line][off:].strip() and line + 1 < len(code):
            line, off = line + 1, 0
        m = re.match(r"\s*catch\b", code[line][off:])
        if not m:
            break
        br = _first_brace(code, line, off + m.end())
        if br is None:
            break
        c = _close_of(code, br[0], br[1], e)
        if c is None:
            break
        out.append((br, c))
    return out


def _ends_before(code, j, k, kw, label, scope, since, b):
    """(j, k)의 종료가 since(defer를 등록하는 자리)보다 앞에서 scope 블록을 빠져나가 그 defer에 닿지 않는지.
    defer는 등록한 뒤에만 돈다 (sendbird-ios-distribution #151 Damon 리뷰). do 안의 try와 throw가 catch로 가면, 그 do의
    catch가 모두 바로 안에서 scope를 빠져나갈 때만 닿지 않는다. 클로저 안의 return은 클로저만 끝내므로 닿는다."""
    if not (j, k) < since:
        return False
    if _exits_scope(code, j, k, scope, kw, label):
        return True
    if kw not in ("try", "throw"):
        return False
    at = (j, k)
    while True:
        o = _open_before(code, at[0], at[1], scope[0])
        if o is None or o == scope or _is_closure_brace(code, *o):
            return False
        if re.search(r"(?:^|[\s}])do\s*$", _brace_head(code, *o)):
            break
        at = o
    catches = _catch_blocks(code, o)
    return bool(catches) and all(
        any(_open_before(code, jj, x.start(), b) == op and
            _ends_before(code, jj, x.start(), x.group(1),
                         x.group(2).strip() if x.group(1) in ("break", "continue") and x.group(2) else None, scope, since, b)
            for jj in range(op[0], cl[0] + 1) for x in _EXIT.finditer(code[jj]) if op < (jj, x.start()) < cl)
        for op, cl in catches)


def _if_chain(code, o, b, e):
    """o의 `{`가 if/else 사슬의 한 분기면 (사슬의 첫 `{`, [(분기의 여는 자리, 닫는 자리)], 마지막이 else인지). 아니면 None.
    `} else {`나 `}` 다음 줄의 `else {`를 잇는다."""
    cur = o
    while True:
        line = code[cur[0]]
        m = re.search(r"\belse\b[^{}]*$", line[:cur[1]])
        if not m:
            break
        jj, kk = cur[0], line[:m.start()].rstrip()
        if not kk and jj > b:
            jj, kk = jj - 1, code[jj - 1].rstrip()
        if not kk.endswith("}"):
            return None
        cur = _open_before(code, jj, len(kk) - 1, b)
        if cur is None:
            return None
    first = cur
    if not re.search(r"(?:^|[\s}(])if\b(?!\s*:)", _brace_head(code, *first)):
        return None
    branches, cur, last_else = [], first, False
    while True:
        c = _close_of(code, cur[0], cur[1], e)
        if c is None:
            return None
        branches.append((cur, c))
        line, off = c[0], c[1] + 1
        if not code[line][off:].strip() and line + 1 <= e:
            line, off = line + 1, 0
        m = re.match(r"\s*else\b", code[line][off:])
        if not m:
            break
        last_else = bool(re.match(r"\s*\{", code[line][off + m.end():]))
        cur = _first_brace(code, line, off + m.end())
        if cur is None:
            return None
    return first, branches, last_else


def _switch_all_enter(code, o, e, enter):
    """o의 `{`로 여는 switch에서 모든 case가 바로 안에서 enter하는지. switch는 모든 경우를 다루므로 그러면 enter가 switch
    끝까지 이어진다. case는 줄 첫머리나 `;` 뒤에서 시작하므로 `case 0: group.enter(); default: break`도 둘로 나눈다
    (ai-agent-ios #1078 Damon 리뷰). enter 앞에 그 case를 빠져나가는 break, return, throw, continue, 밖으로 던지는 try가 있거나
    fallthrough가 있으면 그 case는 enter를 건너뛸 수 있다. `try?`, catch가 받는 try, 클로저 안의 return, 안쪽 반복문의 break는
    case를 끝내지 않는다 (uikit-ios #1535, desk-ios #107 Damon 리뷰)."""
    c = _close_of(code, o[0], o[1], e)
    if c is None:
        return False
    labels, depth = [], 0
    for j in range(o[0], c[0] + 1):
        line = code[j]
        lo = o[1] + 1 if j == o[0] else 0
        hi = c[1] if j == c[0] else len(line)
        for k in range(lo, hi):
            before = line[lo:k].rstrip()
            if depth == 0 and (not before or before.endswith(";")) and \
                    re.match(r"(?:case\b|default\s*:|@unknown\s+default\s*:)", line[k:]):
                labels.append((j, k))
            if line[k] in "{([":
                depth += 1
            elif line[k] in "})]":
                depth -= 1
    if not labels:
        return False
    for n, start in enumerate(labels):
        end = labels[n + 1] if n + 1 < len(labels) else c
        en = next(((j, x.start()) for j in range(start[0], end[0] + 1) for x in enter.finditer(code[j])
                   if start < (j, x.start()) < end and _open_before(code, j, x.start(), o[0]) == o), None)
        if en is None:
            return False
        between = "\n".join(code[j][start[1] if j == start[0] else 0: en[1] if j == en[0] else len(code[j])]
                            for j in range(start[0], en[0] + 1))
        if re.search(r"(?<![\w.])fallthrough\b", between) or _exits_in(code, start, en, o):
            return False
    return True


def _exits_in(code, frm, to, o, ok=None):
    """frm과 to 자리 사이에 o 블록을 빠져나가는 return, throw, break, continue, 밖으로 던지는 try가 있는지.
    ok가 참으로 판정하는 종료(defer 등록 전에 함수를 끝내는 것)는 뺀다."""
    for j in range(frm[0], to[0] + 1):
        lo = frm[1] if j == frm[0] else 0
        hi = to[1] if j == to[0] else len(code[j])
        for x in _EXIT.finditer(code[j]):
            if not lo <= x.start() < hi:
                continue
            label = x.group(2).strip() if x.group(1) in ("break", "continue") and x.group(2) else None
            if _exits_scope(code, j, x.start(), o, x.group(1), label) and not (ok and ok(j, x.start(), x.group(1), label)):
                return True
    return False


def _exits_between(code, o, en, b, ok=None):
    """o의 `{`와 en 자리 사이에 o 블록을 빠져나가는 return, throw, break, continue, 밖으로 던지는 try가 있는지.
    있으면 그 블록의 en은 건너뛸 수 있다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1078 Damon 리뷰).
    `lock.try()` 같은 메서드, `tryCount` 같은 이름, 사이의 클로저 안에서 끝나는 것, 안쪽 반복문만 끝내는 break는 뺀다
    (uikit-ios #1535, desk-ios #107, auth-ios #234 Damon 리뷰)."""
    return _exits_in(code, (o[0], o[1] + 1), en, o, ok)


def _reaches(code, en, at, b, e, ok=None):
    """en 자리의 enter가 at까지 이어지는지. en을 감싼 가장 안쪽 블록이 at보다 먼저 닫히면 조건이나 반복 안의 enter라
    at에서는 지나지 않았을 수 있다. 다음 블록은 조건 없이 도는 것으로 보고 바깥 블록으로 이어서 본다.
    - do 블록과 `queue.sync { }`: 블록 안에서 enter 앞에 블록을 빠져나가는 return, throw, break, continue, try가 없을 때
      (ai-agent-ios #1077 Codex 리뷰, chat-ios #1891, uikit-ios #1535, ai-agent-ios #1078 Damon 리뷰)
    - 마지막이 else인 if/else 사슬: 모든 분기가 바로 안에서 같은 group을 enter하고, 그 앞에 분기를 빠져나가는 종료가 없을 때
      (auth-ios #234, uikit-ios #1535 Damon 리뷰)
    - switch: 모든 case가 바로 안에서 같은 group을 enter할 때 (desk-ios #107 Damon 리뷰)
    ok는 defer 등록 전에 함수를 끝내는 종료를 참으로 판정한다. 그런 종료는 defer에 닿지 않으므로 빼고, if/else 사슬에서
    바로 안에서 그렇게 끝나는 분기는 enter하지 않아도 된다 (sendbird-ios-distribution #151 Damon 리뷰)."""
    g = re.match(r"([\w.]*\w)\.enter\(\)", code[en[0]][en[1]:]).group(1)
    enter = re.compile(r"(?<![\w.])(?:self\.)?" + re.escape(_qname(g)) + r"\.enter\(\)")
    o = _open_before(code, en[0], en[1], b)
    while o is not None:
        head = code[o[0]][:o[1]]
        # `{`만 있는 줄이면 윗줄이 머리다. 들여쓰기 공백만 있어도 같다 (desk-ios #107 Damon 리뷰).
        if not head.strip():
            head = code[o[0] - 1] if o[0] else ""
        if re.search(r"(?:^|[\s}])do\s*$", head) or re.search(r"\.sync\s*(?:\([^()]*\))?\s*$", head):
            if _exits_between(code, o, en, b, ok):
                break
            o = _open_before(code, o[0], o[1], b)
            continue
        # 모든 case가 enter하는 switch (desk-ios #107 Damon 리뷰)
        if re.search(r"(?:^|[\s}])switch\b[^{}]*$", _brace_head(code, *o)) and _switch_all_enter(code, o, e, enter):
            o = _open_before(code, o[0], o[1], b)
            continue
        chain = _if_chain(code, o, b, e)
        # 분기마다 enter 앞에 그 분기를 빠져나가는 종료가 없어야 한다 (auth-ios #234, uikit-ios #1535 Damon 리뷰)
        if chain and chain[2] and all(
                any(_open_before(code, j, x.start(), b) == op and not _exits_between(code, op, (j, x.start()), b, ok)
                    for j in range(op[0], cl[0] + 1) for x in enter.finditer(code[j])
                    if op < (j, x.start()) < cl)
                or (ok and any(_open_before(code, j, x.start(), b) == op and
                               ok(j, x.start(), x.group(1),
                                  x.group(2).strip() if x.group(1) in ("break", "continue") and x.group(2) else None)
                               for j in range(op[0], cl[0] + 1) for x in _EXIT.finditer(code[j])
                               if op < (j, x.start()) < cl))
                for op, cl in chain[1]):
            o = _open_before(code, chain[0][0], chain[0][1], b)
            continue
        break
    if o is None:
        return True
    c = _close_of(code, o[0], o[1], e)
    return c is None or c >= at


# DispatchGroup 에서 enter 보다 먼저 나오는 leave (조기 종료 분기에서 enter 없이 leave)
def _check_leave_before_enter(path, text, lines, code, root=None):
    # 다른 파일의 타입 선언은 root 아래에서 찾는다(_type_entries). 이 규칙을 도는 동안만 쓴다.
    _REPO["root"] = root
    try:
        return list(_leave_before_enter(code))
    finally:
        _REPO["root"] = None


def _leave_before_enter(code):
    for name, s, b, e in _functions(code):
        body = range(b, e + 1)
        first_enter, enters = {}, {}
        for j in body:
            for m in re.finditer(r"([\w.]*\w)\.enter\(\)", code[j]):
                first_enter.setdefault(_qname(m.group(1)), (j, m.start()))
                enters.setdefault(_qname(m.group(1)), []).append((j, m.start()))
        stored = _stored_closures(code, b, e)
        defers = _defer_runs(code, b, e)
        for j in body:
            for m in re.finditer(r"([\w.]*\w)\.leave\(\)", code[j]):
                g = _qname(m.group(1))
                if g not in first_enter:
                    continue
                owner = [x for x in stored if _inside([x], j, m.start())]
                if not owner:
                    # defer 안의 leave는 defer를 둔 블록을 떠날 때마다 돈다. defer 안에 defer가 있으면 가장 바깥 defer가 도는 자리들을 따른다.
                    outer = [(r, o, sc) for o, c, r, sc in defers if o < (j, m.start()) < c]
                    runs = outer[0][0] if outer else []
                    ok = None
                    if outer:
                        since, scope = outer[0][1], outer[0][2]

                        def ok(jj, kk, kw, lbl, since=since, scope=scope):
                            return _ends_before(code, jj, kk, kw, lbl, scope, since, b)
                    # defer의 leave는 조건 없이 돈다. 도는 자리 가운데 하나라도 그 앞의 enter가 이어지지 않으면 enter 없이 leave한다.
                    # enter가 그 자리보다 먼저 닫히는 if나 반복문 블록 안에만 있으면 이어지지 않는다
                    # (ai-agent-ios #1077, #1078, desk-ios #107 Damon 리뷰).
                    if any(not any(en < at and _reaches(code, en, at, b, e, ok) for en in enters[g]) for at in runs) if runs \
                            else (j < first_enter[g][0]):
                        yield j + 1, f"{g}.leave()가 {g}.enter()보다 먼저 나옴. enter 없이 leave하면 dispatch_group_leave 불균형으로 종료"
                    continue
                # 만들어 두고 나중에 실행하는 클로저 안: 선언 위치가 아니라 처음 부르거나 넘기는 자리가 실행 순서다
                cname, sj, sc, ej, ec = owner[-1]
                if cname is None:
                    continue
                if _is_local_func(code, owner[-1]):
                    # Swift는 지역 함수를 선언보다 먼저 부를 수 있다. 바깥 함수 처음부터 찾고, 자기 본문 안의 호출은 뺀다
                    # (uikit-ios #1535, ai-agent-ios #1078 Damon 리뷰).
                    run = _first_run(code, cname, b, -1, e, stored)
                else:
                    run = _first_run(code, cname, ej, ec, e, [x for x in stored if x is not owner[-1]])
                if run and run < first_enter[g]:
                    yield (run[0] + 1, f"{cname} 실행이 {g}.enter()보다 먼저 나옴. 그 안의 {g}.leave()가 enter 없이 불려 "
                           f"dispatch_group_leave 불균형으로 종료", (j + 1,))


# 목록에 넣은 handler 를 같은 함수에서 직접 부르고 목록에서는 빼지 않음
def _check_append_then_call(path, text, lines, code):
    for name, s, b, e in _functions(code):
        for j in range(b, e + 1):
            m = re.search(r"([\w.]*\w)\.append\(\s*(" + CB + r")\s*\)", code[j])
            if not m:
                continue
            lst, h = m.group(1), m.group(2)
            for k in range(j + 1, e + 1):
                if re.search(re.escape(lst) + r"\.(remove|removeAll|removeLast|removeFirst|popLast)\b", code[k]) \
                        or re.search(re.escape(lst) + r"\s*=\s*\[", code[k]):
                    break
                if re.search(r"(?<![\w.])" + re.escape(h) + r"\??\s*\(", code[k]):
                    yield k + 1, f"{h}를 {lst}에 넣은 뒤 직접 부르고 목록에서 빼지 않음. 다음 완료 처리에서 한 번 더 불림"
                    break


# catch 가 completion 을 부르는데, 그 앞에서 completion 을 이미 부르거나 다른 객체에 넘긴 뒤에 throw 할 수 있는 try 가 남음
def _check_catch_recalls(path, text, lines, code):
    funcs = _functions(code)
    for i, l in enumerate(code):
        m = re.search(r"\}\s*catch\b[^{]*\{", l)
        if not m:
            continue
        end = _match_brace(code, i, l.find("{", m.start() + 1))
        encl = [f for f in funcs if f[2] <= i <= f[3]]
        if not encl:
            continue
        fs = max(encl, key=lambda f: f[2])[2]
        # 짝이 되는 do 블록 시작 찾기
        do_line = None
        for j in range(i, fs - 1, -1):
            if re.search(r"(?<![\w.])do\s*\{", code[j]) and _match_brace(code, j, code[j].find("{", code[j].find("do"))) == i:
                do_line = j
                break
        if do_line is None:
            continue
        tries = [j for j in range(do_line, i + 1) if re.search(r"(?<![\w.])try\b(?![?!])", code[j])]
        if not tries:
            continue
        last_try = tries[-1]
        done = False
        for k in range(i, end + 1):
            for c in re.finditer(r"(?<![\w.])(" + CB + r")\??\s*\(", code[k]):
                h = c.group(1)
                # 앞에서 다른 객체에 넘겼거나(do 앞 포함), do 안에서 마지막 try 보다 먼저 불렀을 때만 본다.
                # do 밖의 guard-return 분기에서 부른 것은 서로 다른 길이라 뺀다.
                used = [j for j in range(fs, last_try)
                        if re.search(r"\w\s*:\s*" + re.escape(h) + r"\s*[,)]", code[j])
                        or (j >= do_line and re.search(r"(?<![\w.])" + re.escape(h) + r"\??\s*\(", code[j]))]
                guarded = re.search(r"finishOnce|CompletionGuard|\.once\b|callOnce", "\n".join(code[max(i, k - 2):k + 1]))
                if used and not guarded:
                    yield k + 1, f"catch에서 {h}를 부르는데, {used[0] + 1}줄에서 {h}를 이미 부르거나 넘긴 뒤에 {last_try + 1}줄의 try가 throw할 수 있음. 두 번 불림"
                    done = True
                    break
            if done:
                break


# 같은 함수를 다시 부르며 받은 completion 을 그대로 넘김 (재시도마다 guard 가 새로 생김)
def _check_recursive_completion(path, text, lines, code):
    for name, s, b, e in _functions(code):
        if name in ("init", "deinit"):
            continue
        sig = " ".join(code[s:b + 1])
        params = re.findall(r"(\w+)\s*:\s*(?:@escaping\s*)?(?:\(\s*\(|@Sendable|\()", sig)
        # `completion: Handler?`처럼 이름 붙인 클로저 타입도 본다(twice.md TWICE-05 나쁜 예). 다만 호출마다 CompletionGuard나
        # 타이머를 새로 만들 때만 본다(확인 절차 2). 여러 번 부르는 페이지 핸들러와 진행률 핸들러가 걸리지 않게 한다.
        if any(re.search(r"CompletionGuard\(|[Tt]imer\b|asyncAfter", x) for x in code[b:e + 1]):
            # 매개변수 이름과 타입을 함께 잡아, 둘 중 하나에 Progress가 들면 진행률 핸들러로 보고 뺀다(`handler: ProgressHandler?`,
            # ios-toolbox #34 Kai 리뷰)
            params += [p for p, t in re.findall(r"(\w+)\s*:\s*(?:@escaping\s+)?((?:\w+\.)*\w*(?:Handler|Callback|Completion|Block|Closure))\b", sig)
                       if not re.search(r"[Pp]rogress", p + " " + t)]
        cbs = [p for p in params if re.fullmatch(CB, p)]
        if not cbs:
            continue
        depth = 0
        for j in range(b, e + 1):
            d0 = depth
            depth += code[j].count("{") - code[j].count("}")
            if j == b:
                continue
            if not re.search(r"(?<![\w.])(self\.|Self\.)?" + re.escape(name) + r"\s*\(", code[j]):
                continue
            if d0 < 2:
                continue
            call = " ".join(code[j:min(e + 1, j + 6)])
            for h in cbs:
                if re.search(r":\s*" + re.escape(h) + r"\s*[,)]", call):
                    yield j + 1, f"{name}가 자기 자신을 다시 부르며 {h}를 그대로 넘김. 앞선 호출의 타이머나 응답도 {h}를 부를 수 있음"
                    break


# ---------------------------------------------------------------- LOCK

def _semaphore_task_lines(code):
    hit = set()
    for name, s, b, e in _functions(code):
        body = code[b:e + 1]
        if not any("DispatchSemaphore(" in x for x in body):
            continue
        if not any(re.search(r"\bTask\s*(\(|\{)", x) for x in body):
            continue
        for j in range(b, e + 1):
            if re.search(r"\.wait\(", code[j]) and not re.search(r"\bawait\b", code[j]):
                hit.add(j)
    return hit


# DispatchSemaphore 로 Task 완료를 기다림 (협력 스레드 풀이 바쁘면 기다리는 스레드가 멈춤)
def _check_semaphore_task(path, text, lines, code):
    for j in sorted(_semaphore_task_lines(code)):
        yield j + 1, "Task 결과를 semaphore.wait로 기다림. 호출 스레드가 막히고 협력 스레드 풀이 바쁘면 시간 초과"


# semaphore 나 DispatchGroup 으로 호출 스레드를 막고 기다림
def _check_blocking_wait(path, text, lines, code):
    if path.endswith("SafeDispatchGroup.swift"):  # wait 를 감싼 래퍼 자체
        return
    skip = _semaphore_task_lines(code)
    # 직렬 큐 sync 블록 안에서만 잡는 semaphore 는 큐가 이미 순서를 지켜 기다림이 생기지 않는다
    for q, s, e, kind in _sync_blocks(code):
        for j in range(s + 1, e + 1):
            if re.search(r"[Ss]emaphore\.wait\(\)", code[j]):
                skip.add(j)
    for j, l in enumerate(code):
        if j in skip:
            continue
        if re.search(r"(?<!\bfunc )\b\w+\.wait\(\s*(\)|timeout:|wallTimeout:)", l) and not re.search(r"\bawait\b", l):
            yield j + 1, "호출 스레드를 막고 기다림. 이 스레드가 메인이거나, 기다리는 응답이 같은 큐를 거치면 멈춤"


def _same_queue_funcs(code, funcs):
    """같은 파일에서 본문이 <queue>.sync 를 부르는 함수 이름 -> 큐 이름 집합."""
    res = {}
    for name, s, b, e in funcs:
        if name in ("init", "deinit"):
            continue
        depth = 0
        for j in range(b, e + 1):
            # 함수 본문 바로 아래(조건문이나 클로저 안이 아닌 곳)의 sync 만 센다
            line = code[j]
            for k, c in enumerate(line):
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                if depth == 1 and line.startswith(".sync", k) and k > 0:
                    m = re.search(r"([\w.]*\w)$", line[:k])
                    if m:
                        res.setdefault(name, set()).add(_qname(m.group(1)))
    return res


# 큐 블록 안에서 같은 큐를 sync 로 다시 기다림 (직접 또는 같은 파일 함수를 거쳐)
def _reentrant_queues(code):
    """SafeSerialQueue 처럼 같은 큐 안에서 sync 를 다시 불러도 바로 실행하는 큐 이름."""
    res = set()
    for l in code:
        m = re.search(r"\b(?:let|var)\s+(\w+)\s*(?::\s*SafeSerialQueue\b|=\s*SafeSerialQueue\()", l)
        if m:
            res.add(m.group(1))
        m = re.search(r"\bself\.(\w+)\s*=\s*SafeSerialQueue\(", l)
        if m:
            res.add(m.group(1))
    return res


def _check_same_queue_reentry(path, text, lines, code):
    funcs = _functions(code)
    syncers = _same_queue_funcs(code, funcs)
    reentrant = _reentrant_queues(code)
    seen = set()
    for q, s, e, kind in _sync_blocks(code, ("sync", "async")):
        if q in reentrant:
            continue
        own = [f for f in funcs if f[2] <= s <= f[3]]
        own_name = max(own, key=lambda f: f[2])[0] if own else None
        for j in range(s, e + 1):
            l = code[j][code[j].find(q) + len(q):] if j == s else code[j]
            if re.search(r"(?<![\w.])(self\.)?" + re.escape(q) + r"\.sync\b", l):
                if (j, q) not in seen:
                    seen.add((j, q))
                    yield j + 1, f"{q}.{kind} 블록 안에서 {q}.sync를 다시 부름. 직렬 큐면 교착"
                continue
            for c in re.finditer(r"(?<![\w.])(?:self\.|Self\.)?(\w+)\s*\(", l):
                fn = c.group(1)
                if fn == own_name or fn not in syncers or q not in syncers[fn]:
                    continue
                if (j, q) not in seen:
                    seen.add((j, q))
                    yield j + 1, f"{q}.{kind} 블록 안에서 {fn}()를 부르는데 {fn}이 {q}.sync를 기다림. 직렬 큐면 교착"


# sync 블록 안에서 여러 handler 나 바깥 클로저를 반복 실행 (handler 가 같은 큐로 돌아오면 교착)
def _check_closure_in_sync(path, text, lines, code):
    funcs = _functions(code)
    reentrant = _reentrant_queues(code)
    for q, s, e, kind in _sync_blocks(code):
        if q in reentrant:
            continue
        own = [f for f in funcs if f[2] <= s <= f[3]]
        params = []
        if own:
            name, fs, fb, fe = max(own, key=lambda f: f[2])
            sig = " ".join(code[fs:fb + 1])
            params = re.findall(r"(\w+)\s*:\s*(?:@escaping\s*)?(?:@Sendable\s*)?\(+[^)]*\)?\s*(?:throws\s*)?->", sig)
        for j in range(s + 1, e + 1):
            if not re.search(r"\.forEach\s*\{|\bfor\s+.+\s+in\s+", " ".join(code[max(s, j - 3):j + 1])):
                continue
            names = params + ["\\$0"]
            for p in names:
                if re.search(r"(?<![\w.])" + p + r"\??\s*\(", code[j]):
                    shown = "$0" if p.endswith("$0") else p
                    yield j + 1, f"{q}.sync 블록 안에서 {shown}를 반복 실행. 실행되는 코드가 {q}를 다시 기다리면 교착"
                    break


# 큐 A 의 sync 블록 안에서 다른 큐 B 를 sync 로 기다림 (다른 곳에서 B 다음 A 순서로 잡으면 교착)
def _check_nested_other_queue(path, text, lines, code):
    for q, s, e, kind in _sync_blocks(code):
        for j in range(s + 1, e + 1):
            for m in re.finditer(r"([\w.]*\w)\.sync\b", code[j]):
                o = _qname(m.group(1))
                if o != q and not o.startswith("DispatchQueue"):
                    yield j + 1, f"{q}.sync 안에서 {o}.sync를 기다림. 다른 경로가 {o} 다음 {q} 순서로 잡으면 교착"


# sync 블록 안에서 다른 모델의 update, DB upsert, delegate 를 부름 (그 안에서 다른 잠금을 잡아 잠금 순서가 엇갈림)
def _check_call_out_in_sync(path, text, lines, code):
    for q, s, e, kind in _sync_blocks(code):
        for j in range(s + 1, e + 1):
            if re.search(r"\.update\(with:|\bdelegate\??\.\w+\(|\.upsert\(", code[j]):
                yield j + 1, f"{q}.sync를 잡은 채 다른 객체의 갱신이나 DB 저장을 부름. 그 안에서 다른 큐를 기다리고, 다른 스레드가 반대 순서로 잡으면 교착"


# 낮은 QoS 큐나 디스크 작업 큐를 sync 로 기다림 (메인에서 부르면 디스크 작업과 우선순위 역전으로 멈춤)
def _check_slow_queue_sync(path, text, lines, code):
    slow = set()
    for l in code:
        m = re.search(r"\b(?:let|var)\s+(\w+)\s*=\s*DispatchQueue\(", l)
        if m and re.search(r"qos:\s*\.(background|utility)", l):
            slow.add(m.group(1))
    for j, l in enumerate(code):
        for m in re.finditer(r"(?:\breturn\s+|=\s*|^\s*)(?:try\s+)?([\w.]*\w)\.sync\b", l):
            if not re.search(r"\breturn\b|=", l[:m.end()]):
                # 값을 돌려받지 않는 sync 는 한 줄짜리 식 블록일 때만 (블록 마지막 값을 돌려주는 getter)
                nxt = code[j + 1:j + 3]
                if not (re.search(r"->", " ".join(code[max(0, j - 3):j])) and len(nxt) == 2 and nxt[1].strip().startswith("}")):
                    continue
            q = _qname(m.group(1)).split(".")[-1]
            if q in slow or re.fullmatch(r"(disk|file|io)\w*Queue", q):
                yield j + 1, f"{q}.sync로 디스크 작업이나 낮은 QoS 큐를 기다림. 메인에서 부르면 그 작업이 끝날 때까지 멈춤"


# 캐시 조회 함수가 이미지를 바로 돌려주면서 디스크 읽기와 디코드를 동기로 함
def _check_sync_image_cache_get(path, text, lines, code):
    for name, s, b, e in _functions(code):
        sig = " ".join(code[s:b + 1])
        if not re.search(r"->\s*UIImage\?", sig):
            continue
        body = code[b:e + 1]
        disk = any(re.search(r"diskCache\.get|Data\(contentsOf:|FileManager\.default\.contents", x) for x in body)
        dec = [j for j in range(b, e + 1) if re.search(r"UIImage\.createImage\(from:|UIImage\(data:", code[j])]
        if disk and dec:
            yield dec[0] + 1, "UIImage를 바로 돌려주는 조회 함수가 디스크 읽기와 디코드를 호출 스레드에서 함. 셀 구성 중 메인이 멈춤"


# 연결 상태 큐를 sync 로 기다림 (메인에서 부르면 같은 큐의 캐시 초기화가 끝날 때까지 멈춤)
# 콜백을 메인이 아닌 큐에서 부른다고 확인한 이미지 downloader의 호출. uikit의 `SBUImageDownloader`, v1의 `SBAImageDownloader`,
# v2의 `ImageDownloader`는 `downloadImage(from:)`와 `downloadFile(from:)`의 콜백을 `DispatchQueue.global(qos: .userInitiated)`나
# URLSession의 작업 큐에서 부른다. 같은 이름의 메서드라도 다른 downloader는 콜백 큐를 모르므로 빼지 않는다
# (ai-agent-ios #1078, ios-toolbox #26 Kai 리뷰).
_IMAGE_DL_CALL = re.compile(r"\b(?:sbu|sba)_imageDownloader\s*\.\s*download(?:Image|File)\(\s*from:[^{}]*(?:\)\s*|\w+:\s*)$")


def _in_image_download_callback(code, j, c):
    """code[j][c]가 이미지 downloader 콜백의 본문 안인지. 안쪽 블록부터 바깥으로 올라가며, 제어문 블록(if, guard의 else, do 등)은
    지나가고 처음 만난 클로저나 함수가 그 콜백일 때만 참이다. 콜백 안에서 다시 연 클로저(`DispatchQueue.main.async { … }`)는
    어느 큐에서 도는지 모르므로 콜백 안으로 보지 않는다. 위아래 몇 줄이 아니라 블록으로 판정해야, 콜백이 끝난 뒤나 근처의 다른
    함수에서 만드는 썸네일을 놓치지 않는다 (chat-ios #1891, uikit-ios #1535, ai-agent-ios #1077, desk-ios #107 Kai 리뷰)."""
    while True:
        o = _open_before(code, j, c, 0)
        if o is None:
            return False
        oj, ok = o
        if _IMAGE_DL_CALL.search(_brace_head(code, oj, ok)):
            return True
        if _is_closure_brace(code, oj, ok):
            return False
        j, c = oj, ok


# copyCGImage로 영상 프레임을 동기로 뽑는 곳. 이미지 downloader 콜백 본문 안은 메인이 아니라 뺀다.
def _check_sync_thumbnail(path, text, lines, code):
    for j, line in enumerate(code):
        for m in re.finditer(r"\.copyCGImage\(at:", line):
            if not _in_image_download_callback(code, j, m.start()):
                yield j + 1, "영상 프레임을 동기로 뽑음. 메인 스레드에서 불리면 화면이 멈추고 오래 겹치면 watchdog이 앱을 종료"
                break


def _check_connection_queue_sync(path, text, lines, code):
    for j, l in enumerate(code):
        if re.search(r"\b(?:self\.)?(?:userConnectionQueue|queue)\.sync\s*(\(|\{)", l):
            yield j + 1, "연결 상태 큐를 sync로 기다림. 메인에서 부르면 이 큐의 connect, 캐시 초기화가 끝날 때까지 멈춤"


# ---------------------------------------------------------------- TEARDOWN

# deinit 안에서 self 를 쓰는 비동기 작업을 예약 (해제가 끝난 뒤 작업이 돈다)
def _check_deinit_async(path, text, lines, code):
    for name, s, b, e in _functions(code):
        if name != "deinit":
            continue
        for j in range(b, e + 1):
            m = re.search(r"\.(async|asyncAfter)\b\s*(\([^{]*)?\{|\bTask(\.detached)?\s*(\([^{]*\))?\s*\{|\.addOperation\s*\{", code[j])
            if not m:
                continue
            k = code[j].find("{", m.start())
            end = _match_brace(code, j, k)
            body = code[j][k:] + "\n" + "\n".join(code[j + 1:end + 1])
            if re.search(r"\bself\b", body):
                yield j + 1, "deinit 안에서 self를 쓰는 비동기 작업을 예약함. 작업이 도는 시점에 객체는 이미 해제됨"


# NWPathMonitor 를 let 프로퍼티로 한 번만 만들고 cancel 뒤에 같은 객체로 다시 start
def _check_monitor_restart(path, text, lines, code):
    funcs = _functions(code)
    inside = set()
    for _, s, b, e in funcs:
        inside.update(range(b, e + 1))
    props = set()
    for j, l in enumerate(code):
        if j in inside:
            continue
        m = re.search(r"\blet\s+(\w+)\s*(:\s*NWPathMonitor\b|=\s*NWPathMonitor\()", l)
        if m:
            props.add(m.group(1))
    for v in props:
        cancels = [j for j, l in enumerate(code) if re.search(r"(?<![\w])(self\.)?" + re.escape(v) + r"\??\.cancel\(\)", l)]
        starts = [j for j, l in enumerate(code) if re.search(r"(?<![\w])(self\.)?" + re.escape(v) + r"\??\.start\(", l)]
        if cancels and starts:
            for j in starts:
                yield j + 1, f"{v}는 let 프로퍼티라 다시 만들 수 없는데 cancel 뒤 같은 객체로 start를 다시 부름. 취소된 NWPathMonitor는 다시 시작되지 않음"


# dispose 상태 Bool 을 class 안에서 잠금 없이 바꿈 (actor 안의 상태값은 격리돼 뺀다)
def _check_dispose_flag(path, text, lines, code):
    for j, l in enumerate(code):
        if not re.search(r"(?<![\w.])(self\.)?(isLive|isDisposed)\s*=\s*(true|false)\b", l):
            continue
        if re.search(r"\b(var|let)\s+(isLive|isDisposed)\b", l):
            continue
        owner = None
        for k in range(j, -1, -1):
            m = re.search(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|package|internal|private|fileprivate|open|final)\s+)*(class|actor|struct|extension)\s+\w", code[k])
            if not m:
                continue
            # 위에 있어도 이미 닫힌 안쪽 타입(`private final class RequestTasks { … }`)은 이 줄을 감싸지 않는다. 이 줄을 감싼 타입이
            # actor인지 본다 (ai-agent-ios #1078 Codex 리뷰).
            o = _first_brace(code, k, m.end())
            if o and o[0] < j and _match_brace(code, *o) < j:
                continue
            owner = m.group(1)
            break
        if owner == "actor":
            continue
        yield j + 1, "dispose 상태 Bool을 잠금 없이 바꿈. 다른 큐에서 검사를 지난 작업이 dispose 뒤에도 이어짐"


CORE_RE = (r"(?:session|urlSession|sessionManager|webSocketManager|websocketManager|webSocketEngine|websocketEngine|engine"
           r"|webSocketClient|websocketClient|router|commandRouter|apiClient|httpClient|requestQueue|\w*StatCollector|statCollector"
           r"|statManager|messageSyncManager|resendManager|connectionManager|userConnectionManager|deviceConnectionManager"
           r"|database|db)")


# init 밖에서 오래 사는 핵심 객체 참조를 새 객체로 바꿔 끼움 (다른 스레드가 옛 객체를 쓰는 중에 해제됨)
def _check_core_swap(path, text, lines, code):
    seen = set()
    for name, s, b, e in _functions(code):
        if name in ("init", "deinit") or "Test" in name:
            continue
        for j in range(b + 1, e + 1):
            m = re.search(r"^\s*(self\.)?(" + CORE_RE + r")\s*=\s*(?!nil\b)\S", code[j])
            if not m:
                continue
            var = m.group(2)
            if not m.group(1) and re.search(r"\b(let|var)\s+" + re.escape(var) + r"\b", "\n".join(code[b:j])):
                continue
            if not re.search(r"\b(?:let|var)\s+" + re.escape(var) + r"\s*[:=]", text):
                continue
            # 처음 한 번만 만드는 경우(nil 일 때만 대입)는 교체가 아니다
            if re.search(r"\b(if|guard)\s+(self\.)?" + re.escape(var) + r"\s*==\s*nil", "\n".join(code[max(b, j - 3):j])):
                continue
            ctx = "\n".join(code[max(b, j - 8):j])
            if re.search(r"\.lock\(\)|withLock|\.sync\s*(\(flags[^)]*\))?\s*\{", ctx):
                continue
            if j in seen:
                continue
            seen.add(j)
            yield j + 1, f"{var}를 init 밖에서 새 객체로 바꿈. 잠금 없이 바꾸거나 옛 객체를 먼저 멈추지 않으면 다른 스레드가 해제 중인 객체를 씀"


RULES = [
    # TWICE ------------------------------------------------------------
    # TWICE-01 은 정적 규칙을 두지 않는다. withChecked*Continuation 전체를 잡으면 걸린 19곳 중 18곳이
    # actor 대기자 보관소나 한 번만 불리는 callback 이라 오탐이 95%였다. 리뷰와 agent 규칙으로 본다.
    # DispatchGroup.leave()가 같은 함수의 enter()보다 먼저 나오는 곳
    {"id": "TWICE-02", "type": "twice", "level": "error",
     "title": "DispatchGroup.leave()가 enter()보다 먼저 나옴", "check": _check_leave_before_enter, "repo": True},
    # handler를 목록에 append한 뒤 직접 부르고 목록에서 빼지 않는 곳
    {"id": "TWICE-03", "type": "twice", "level": "warning",
     "title": "목록에 넣은 handler를 직접 부르고 목록에 남김", "check": _check_append_then_call},
    # catch가 앞에서 이미 넘기거나 부른 completion을 다시 부르는 곳
    {"id": "TWICE-04", "type": "twice", "level": "warning",
     "title": "catch에서 이미 넘기거나 부른 completion을 다시 부름", "check": _check_catch_recalls},
    # 함수가 분기나 callback 안에서 자기 자신을 다시 부르며 completion을 그대로 넘기는 곳
    {"id": "TWICE-05", "type": "twice", "level": "warning",
     "title": "재시도가 받은 completion을 자기 자신에게 그대로 넘김", "check": _check_recursive_completion},
    # LOCK -------------------------------------------------------------
    # DispatchQueue.main.sync (같은 줄 앞뒤에 isMainThread 확인이 없을 때)
    {"id": "LOCK-01A", "type": "lock", "level": "error",
     "title": "DispatchQueue.main.sync. 메인에서 부르면 바로 교착, 다른 큐에서는 메인이 바쁘면 멈춤",
     "regex": r"\bDispatchQueue\.main\.sync\b", "unless": r"isMainThread", "context": 3},
    # DispatchSemaphore로 Task 완료를 기다리는 함수
    {"id": "LOCK-01B", "type": "lock", "level": "error",
     "title": "semaphore로 Task 완료를 기다림", "check": _check_semaphore_task},
    # semaphore나 DispatchGroup의 wait로 호출 스레드를 막는 곳
    {"id": "LOCK-01C", "type": "lock", "level": "warning",
     "title": "semaphore나 DispatchGroup으로 호출 스레드를 막고 기다림", "check": _check_blocking_wait},
    # 큐 블록 안에서 같은 큐를 sync로 다시 부르거나, 같은 큐를 sync하는 같은 파일 함수를 부르는 곳
    {"id": "LOCK-02A", "type": "lock", "level": "warning",
     "title": "큐 블록 안에서 같은 큐를 sync로 다시 기다림", "check": _check_same_queue_reentry},
    # sync 블록 안의 반복문에서 바깥 클로저나 handler를 실행하는 곳
    {"id": "LOCK-02B", "type": "lock", "level": "warning",
     "title": "sync 블록 안에서 바깥에서 받은 클로저를 실행", "check": _check_closure_in_sync},
    # 큐 A의 sync 블록 안에서 다른 큐 B를 sync로 기다리는 곳
    {"id": "LOCK-03A", "type": "lock", "level": "warning",
     "title": "큐 A의 sync 안에서 다른 큐 B를 sync로 기다림", "check": _check_nested_other_queue},
    # sync 블록 안에서 update(with:), upsert, delegate를 부르는 곳
    {"id": "LOCK-03B", "type": "lock", "level": "warning",
     "title": "sync를 잡은 채 다른 객체의 update, DB upsert, delegate를 부름", "check": _check_call_out_in_sync},
    # 낮은 QoS 큐나 디스크 작업 큐를 sync로 읽는 곳
    {"id": "LOCK-04A", "type": "lock", "level": "warning",
     "title": "디스크 작업 큐나 낮은 QoS 큐를 sync로 기다림", "check": _check_slow_queue_sync},
    # UIImage?를 바로 돌려주는 함수가 디스크 읽기와 디코드를 함께 하는 곳
    {"id": "LOCK-04B", "type": "lock", "level": "warning",
     "title": "UIImage를 바로 돌려주는 캐시 조회가 디스크 읽기와 디코드를 동기로 함", "check": _check_sync_image_cache_get},
    # copyCGImage로 영상 썸네일을 동기 생성하는 곳. 이미지 downloader의 `downloadImage(from:)`와 `downloadFile(from:)` 콜백 본문 안은 뺀다
    # (ai-agent-ios #1078 Codex 리뷰, uikit, v1, v2의 영상 썸네일). 판정은 _in_image_download_callback.
    {"id": "LOCK-04C", "type": "lock", "level": "warning",
     "title": "영상 썸네일을 copyCGImage로 동기 생성", "check": _check_sync_thumbnail},
    # Thread.callStackSymbols 사용
    {"id": "LOCK-05A", "type": "lock", "level": "error",
     "title": "Thread.callStackSymbols 사용. 호출 스레드에서 수백 ms 동안 심볼을 해석",
     "regex": r"\bThread\.callStackSymbols\b"},
    # SCNetworkReachabilityGetFlags 동기 호출
    {"id": "LOCK-05B", "type": "lock", "level": "warning",
     "title": "SCNetworkReachabilityGetFlags를 동기로 부름. hostname 대상이면 DNS를 기다림",
     "regex": r"\bSCNetworkReachabilityGetFlags\("},
    # TextKit1을 강제하지 않은 UITextView 생성
    {"id": "LOCK-06", "type": "lock", "level": "warning",
     "title": "UITextView를 TextKit1 강제 없이 만듦. iOS 16 TextKit2 레이아웃 멈춤",
     "regex": r"(?<![\w.])UITextView\(\s*(\)|frame:)",
     "unless": r"usingTextLayoutManager:\s*false|textContainer:|sba_create|layoutManager"},
    # 연결 관리 파일에서 연결 상태 큐를 sync로 기다리는 곳
    {"id": "LOCK-05C", "type": "lock", "level": "warning",
     "files": r"(^|/)(UserConnectionManager|DeviceConnectionManager|WebSocketManager|ConnectionManager)\w*\.swift$",
     "title": "연결 상태 큐를 sync로 기다림", "check": _check_connection_queue_sync},
    # TEARDOWN ---------------------------------------------------------
    # unowned 참조
    {"id": "TEAR-01", "type": "teardown", "level": "error",
     "title": "unowned 참조. 대상이 먼저 해제되면 읽는 순간 앱 종료", "regex": r"\bunowned\b"},
    # deinit에서 self를 쓰는 async, Task, addOperation
    {"id": "TEAR-02", "type": "teardown", "level": "warning",
     "title": "deinit 안에서 비동기 작업을 예약", "check": _check_deinit_async},
    # URLSession.invalidateAndCancel() 호출
    {"id": "TEAR-03", "type": "teardown", "level": "warning",
     "title": "URLSession.invalidateAndCancel(). 교체와 취소 순서, 다른 스레드의 사용을 확인",
     "regex": r"\.invalidateAndCancel\(\)"},
    # let NWPathMonitor를 cancel한 뒤 같은 객체로 start하는 곳
    {"id": "TEAR-04", "type": "teardown", "level": "warning",
     "title": "취소한 NWPathMonitor를 같은 객체로 다시 start", "check": _check_monitor_restart},
    # init 밖에서 매니저, 엔진, 세션, DB 참조를 잠금 없이 새 객체로 바꾸는 곳
    {"id": "TEAR-05", "type": "teardown", "level": "warning",
     "title": "init 밖에서 매니저, 엔진, 세션 참조를 새 객체로 바꿔 끼움", "check": _check_core_swap},
    # UserDefaults에 KVO observer를 붙이는 곳
    {"id": "TEAR-06", "type": "teardown", "level": "error",
     "title": "UserDefaults에 KVO를 붙임. 떼지 않은 채 해제되면 접근 중 종료",
     "regex": r"UserDefaults[\w.()]*\.(addObserver\(|observe\()|\bdefaults\.addObserver\("},
    # class 안에서 isLive, isDisposed를 잠금 없이 바꾸는 곳
    {"id": "TEAR-07", "type": "teardown", "level": "warning",
     "title": "dispose 상태 Bool을 잠금 없이 바꿈. 검사와 작업 사이에 dispose가 끼어듦",
     "check": _check_dispose_flag},
]
