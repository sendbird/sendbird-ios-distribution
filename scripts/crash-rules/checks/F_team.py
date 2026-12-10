# -*- coding: utf-8 -*-
# 묶음 F: 팀원 자료에만 있던 모양. 숫자 변환(NUM), NSRange(RANGE), layout 중 constraint 생성(LAYOUT), C 버퍼 해제(HYG-06).
import re

from sdk_paths import SDK  # 배포되는 SDK 소스 폴더 목록
SKIP = (r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*"
        r"|fastlane|vendor|ThirdParty|SwiftProtobuf|ProtobufSupport|ProtoBuf/Source)/|\.pb\.swift$|TestHelper")


_TYPE_HEAD = re.compile(r"\b(class|struct|enum|extension|actor)\s+([\w.]+)")
_UINT_RAW = re.compile(r"\brawValue\s*:\s*UInt\b|RawValue\s*=\s*UInt\b|init\(rawValue:\s*UInt\)")


def _type_spans(code):
    """타입 본문 [(시작 줄, 끝 줄, 타입 경로)]. 중첩 타입은 전체 경로로 쓰고 extension은 늘리는 타입의 경로로 본다."""
    raw = []
    for i, l in enumerate(code):
        m = _TYPE_HEAD.search(l)
        if not m or m.group(2) in ("var", "func", "let"):
            continue
        depth, opened, e = 0, False, None
        for j in range(i, len(code)):
            depth += code[j].count("{") - code[j].count("}")
            opened = opened or "{" in code[j]
            if opened and depth <= 0:
                e = j
                break
        if e is not None:
            raw.append((i, e, m.group(1), m.group(2)))
    spans = []
    for i, e, kind, name in raw:
        if kind != "extension":
            outer = max(((s0, q) for s0, e0, q in spans if s0 < i <= e0), default=None)
            spans.append((i, e, f"{outer[1]}.{name}" if outer else name))
    names = {q for _, _, q in spans}
    for i, e, kind, name in raw:
        if kind == "extension":
            parts = name.split(".")
            spans.append((i, e, next((".".join(parts[n:]) for n in range(len(parts)) if ".".join(parts[n:]) in names), name)))
    return spans


def _owner(spans, j):
    inside = [(s0, q) for s0, e0, q in spans if s0 <= j <= e0]
    return max(inside)[1] if inside else None


def _head(code, s0, limit=10):
    """s0줄에서 시작한 타입 선언의 머리. `enum Flag:` 다음 줄에 `UInt {`를 써도 `{`까지 이어 읽는다
    (uikit-ios #1535, ai-agent-ios #1077 Damon 리뷰)."""
    parts = []
    for j in range(s0, min(len(code), s0 + limit)):
        parts.append(code[j].split("{")[0])
        if "{" in code[j]:
            break
    return " ".join(parts) + "{"


def _joined(code, j):
    """j줄이 `let rawValue:`처럼 `:`, `=`로 끝나면 다음 줄을 이어 붙인다."""
    if re.search(r"[:=]\s*$", code[j]) and j + 1 < len(code):
        return code[j] + " " + code[j + 1]
    return code[j]


def _raw_is_uint(code, spans, q, seen=()):
    """타입 q의 rawValue가 UInt인지. q에 rawValue 선언이 없으면 같은 파일의 부모 클래스에서 찾는다 (desk-ios #107 Damon 리뷰)."""
    own = [(s0, e0) for s0, e0, n in spans if n == q]
    if any(re.search(r"(?::|,)\s*UInt\s*(?:,|\{|$)", _head(code, s0)) for s0, _ in own) or any(
            _UINT_RAW.search(_joined(code, j)) and _owner(spans, j) == q for s0, e0 in own for j in range(s0, e0 + 1)):
        return True
    if any(re.search(r"\b(?:let|var)\s+rawValue\b|\btypealias\s+RawValue\b", code[j]) and _owner(spans, j) == q
           for s0, e0 in own for j in range(s0, e0 + 1)):
        return False
    names = {n for _, _, n in spans}
    for s0, _ in own:
        m = re.search(r"\bclass\s+[\w.]+\s*(?:<[^>{]*>)?\s*:\s*([\w.]+)", _head(code, s0))
        if m and m.group(1) in names and m.group(1) not in seen and m.group(1) != q:
            return _raw_is_uint(code, spans, m.group(1), seen + (q,))
    return False


def _raw_lines(code, spans, q, seen=()):
    """타입 q의 rawValue 타입을 정하는 줄(1부터). 타입 머리, rawValue와 RawValue 선언(다음 줄로 이어 쓴 것 포함), 같은 파일
    부모 클래스의 같은 줄. 이 줄만 바뀌어도 PR 검사가 NUM-01을 보게 한다 (2026-12-10 Codex 리뷰)."""
    out = set()
    for s0, e0, n in spans:
        if n != q:
            continue
        for j in range(s0, min(len(code), s0 + 10)):
            out.add(j + 1)
            if "{" in code[j]:
                break
        for j in range(s0, e0 + 1):
            if _owner(spans, j) == q and re.search(r"\b(?:let|var)\s+rawValue\b|\btypealias\s+RawValue\b|\binit\(rawValue:", code[j]):
                out.add(j + 1)
                if re.search(r"[:=]\s*$", code[j]):
                    out.add(j + 2)
        m = re.search(r"\bclass\s+[\w.]+\s*(?:<[^>{]*>)?\s*:\s*([\w.]+)", _head(code, s0))
        if m and m.group(1) not in seen and m.group(1) != q:
            out |= _raw_lines(code, spans, m.group(1), seen + (q,))
    return out


def _uint_raw_hash(path, text, lines, code):
    # rawValue가 UInt인 타입에서만 Int(rawValue)가 종료된다. Int rawValue면 그대로 안전하다.
    # 파일 전체가 아니라 hash를 가진 타입(같은 파일의 extension 포함)의 rawValue 타입으로 판단한다 (ai-agent-ios #1077 Codex 리뷰).
    if not re.search(r"\bUInt\b", text):
        return
    spans = _type_spans(code)
    for i, l in enumerate(code):
        if not re.search(r"\bvar\s+hash\s*:\s*Int\s*\{\s*(return\s+)?Int\(\s*(self\.)?rawValue\s*\)", l):
            continue
        q = _owner(spans, i)
        if q is None:
            continue
        if _raw_is_uint(code, spans, q):
            yield i + 1, "UInt rawValue를 Int(rawValue)로 바꿈. UInt.max에서 종료", _raw_lines(code, spans, q)


def _receiver(line, at):
    """at 위치에서 시작하는 메서드 이름 앞에 붙은 수신 객체 이름. 없으면 self로 본다."""
    m = re.search(r"([\w.]+)\.$", line[:at])
    r = m.group(1) if m else "self"
    return r[5:] if r.startswith("self.") else r


def _same_string(r, aliases):
    """수신 객체 이름을 같은 문자열 이름으로 맞춘다. `text.mutableString`은 text와 같은 저장소이고, `let alias = text`의 alias는
    text와 같은 객체다 (chat-ios #1891, ai-agent-ios #1077 Damon 리뷰)."""
    r = re.sub(r"\.mutableString$", "", r)
    for _ in range(5):
        if r not in aliases:
            break
        r = aliases[r]
    return r


# 치환 줄을 감싼 블록이 이 머리로 시작하면, 블록이 끝난 뒤에도 같은 변수의 치환 전 범위다. guard의 else 블록도 같은 함수
# 안의 블록이라 그 안의 try가 던진 오류는 바깥 do의 catch로 간다 (sendbird-ios-distribution #151 Damon 리뷰).
_PASS_HEAD = re.compile(r"^\s*(?:\}\s*)?(?:else\b|if\b|guard\b|do\b|while\b|repeat\b|switch\b|catch\b|for\b)")


def _block_head(code, a, c):
    """a줄 c열의 `{`로 여는 블록의 머리. `{`만 있는 줄이면 윗줄을, `if a,`처럼 이어지는 조건이면 윗줄까지 붙인다."""
    h, k = code[a][:c], a
    while k > 0 and a - k < 4 and (not h.strip() or (
            not _PASS_HEAD.match(h) and re.search(r"(?:,|&&|\|\||\()\s*$", code[k - 1]))):
        k -= 1
        h = code[k] + " " + h
    return h


def _enclosing_dos(code, j, k):
    """j줄 k열을 감싼 do 블록들을 안쪽부터 낸다. 각각 (그 do 안에서 더 들어간 블록 수, do의 `{` 줄, 열)이다. 함수나 클로저를
    만나면 멈춘다. 그 자리의 throw는 받는 catch가 있는 do로 간다."""
    bal, n = 0, 0
    for a in range(j, max(-1, j - 300), -1):
        s = code[a][:k] if a == j else code[a]
        for c in range(len(s) - 1, -1, -1):
            if s[c] == "}":
                bal += 1
            elif s[c] == "{":
                if bal:
                    bal -= 1
                    continue
                head = _block_head(code, a, c)
                if re.match(r"\s*(?:\}\s*)?do\b", head):
                    yield n, a, c
                elif not _PASS_HEAD.match(head):
                    return
                n += 1


def _catch_clauses(code, a, c):
    """a줄 c열의 `{`로 여는 do 블록에 이어지는 catch들의 패턴(`catch`와 `{` 사이의 글자)."""
    for _ in range(20):
        e, ec = _block_close(code, a, c + 1)
        if e >= len(code):
            return
        line, off = e, ec + 1
        while line < len(code) and not code[line][off:].strip() and line - e < 3:
            line, off = line + 1, 0
        if line >= len(code):
            return
        # `} catch` 다음 줄에 `{`를 두거나 패턴을 여러 줄로 써도 같은 catch다. 줄 수로 자르지 않고 `{`가 나올 때까지 이어 읽는다.
        # catch 패턴에는 `}`가 없으므로 `{`보다 먼저 `}`를 만나면 멈춘다 (auth-ios #234 Damon 리뷰). 다음 줄에
        # `is E { … }`나 `is E {}`처럼 본문까지 닫아도 `{`가 먼저 나오면 그 줄이 catch 머리다 (ai-agent-ios #1078 Damon 리뷰).
        hdr, x = code[line][off:], line
        while "{" not in hdr and re.match(r"\s*catch\b", hdr) and x + 1 < len(code) and \
                not re.match(r"[^{}]*\}", code[x + 1]):
            x += 1
            hdr += "\n" + code[x]
        m = re.match(r"\s*catch\b([^{]*)\{", hdr)
        if not m:
            return
        yield m.group(1)
        k = m.end() - 1 - hdr.rfind("\n", 0, m.end() - 1) - 1 if x > line else off + m.end() - 1
        a, c = x, k


def _do_catches_all(code, a, c):
    """a줄 c열의 `{`로 여는 do 블록 뒤에 모든 오류를 받는 catch(`catch {`, `catch let error {`, `catch _ {`)가 있는지.
    catch가 없거나 `catch E.a`처럼 일부만 받으면 나머지 오류는 바깥으로 나간다."""
    return any(re.fullmatch(r"\s*(?:(?:let|var)\s+\w+|_)?\s*", cl) for cl in _catch_clauses(code, a, c))


def _do_receives(code, a, c, val):
    """a줄 c열의 do 블록의 catch 가운데 하나가 던진 값 val을 받는지."""
    return _receiving_clause(code, a, c, val) is not None


def _receiving_clause(code, a, c, val, at=None, full=False):
    """a줄 c열의 do 블록의 catch 가운데 던진 값 val을 받을 수 있는 catch의 순번(0부터) 집합. 받는 catch가 없거나 catch가 없으면
    None. `catch E.b`, `catch E.a, E.b`처럼 enum case만 적은 catch는 val이 그 case(`E.a`, `E.a(1)`)일 때만 받는다. val이나
    catch의 모양을 모르면 받는다고 본다 (desk-ios #107 Damon 리뷰). `catch E.a(1)`처럼 연관값을 비교하거나 where 조건이 붙은
    catch는 받지 못할 수도 있어 그 뒤의 catch도 집합에 넣고, 반드시 받는 catch에서 멈춘다 (ai-agent-ios #1077 Codex 리뷰).
    full이면 (집합, 반드시 받는 catch가 있는지)를 돌려준다. 반드시 받는 catch가 없으면 오류가 바깥 do로 이어질 수 있다."""
    v = re.fullmatch(r"([\w.]+\.\w+)(?:\(.*\))?", val or "", re.S)
    joined = "\n".join(code)
    # `enum Errors { static let forwarded = Failure.a }`처럼 이 파일 타입의 static 멤버를 던지면 그 멤버가 담은 값으로 비교한다.
    # 담은 값이 `Failure.a`, `Other.b`처럼 case를 가리키거나 `static let own: Failure = .a`처럼 선언 타입과 case로 적혀 있으면 그
    # case다. `Failure()`나 함수처럼 값을 알 수 없으면 catch의 모양과 비교하지 않고 받는다고 본다 (auth-ios #234 Damon 리뷰).
    # 멤버는 타입의 전체 경로로 찾는다. 같은 파일의 `B.Failure.a` static이 `A.Failure.a` case를 가리지 않는다
    # (ai-agent-ios #1077, uikit-ios #1535, sendbird-ios-distribution #151 Damon 리뷰).
    pos = sum(len(x) + 1 for x in code[:at[0]]) + at[1] if at is not None else None
    scopes = _scopes_at(joined, pos) if at is not None else []
    vt = None

    # catch에서 보이는 typealias는 do 자리에서 보이는 것과 같다. do 안에서 선언한 typealias는 catch에서 보이지 않는다
    # (ai-agent-ios #1077 Codex, Damon 리뷰, #1078, auth-ios #234 Damon 리뷰).
    cpos = sum(len(x) + 1 for x in code[:a]) + c
    cscopes = _scopes_at(joined, cpos)

    def real(name):
        # catch 쪽 이름도 throw 쪽과 같이 푼다. `catch Alias.a`는 `typealias Alias = Failure`의 `Failure.a`다
        # (uikit-ios #1535 Damon 리뷰). 감싼 타입을 모르는 `Self`는 그대로 둔다.
        out = _real_type(joined, name, cscopes[0] if cscopes else "", cpos)
        return name if out.startswith(".") or not out else out
    if v:
        owner, member = v.group(1).rsplit(".", 1)
        # `throw Self.stopped`의 Self는 던진 자리를 감싼 타입이다. 감싼 타입을 모르면 값을 모르는 것으로 본다
        # (ai-agent-ios #1077 Codex, Damon 리뷰, chat-ios #1891 Damon 리뷰).
        owner = _real_type(joined, owner, scopes[0] if scopes else "", pos)
        # 던진 자리를 감싼 타입 안의 같은 이름 타입이 먼저다. `enum B { enum Failure … }` 안의 `throw Failure.own`은
        # 맨 위의 Failure가 아니라 B.Failure의 멤버다 (sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰).
        if owner and scopes:
            paths = {path for path, _ in _type_paths(joined)}
            owner = next((sc + "." + owner for sc in scopes if sc + "." + owner in paths), owner)
        v = re.fullmatch(r"([\w.]+\.\w+)", owner + "." + member)
        if v:
            found, value = _static_value(joined, *v.group(1).rsplit(".", 1))
            if found:
                # 값을 모르는 static이라도 선언 타입(`static var current: Failure`)은 안다. 다른 타입만 받는 catch는 받지 않는다
                # (ai-agent-ios #1077, #1078 Damon 리뷰).
                vt = None if value else _static_type(joined, *v.group(1).rsplit(".", 1))
                v = re.fullmatch(r"([\w.]+\.\w+)", value or "")
    # `Failure.Stopped(2)`처럼 대문자 이름은 그 타입에 `case Stopped`로 선언했을 때만 case다. 선언이 없으면 안쪽 타입일 수 있어
    # 값을 모르는 것으로 본다 (ai-agent-ios #1077 Damon 리뷰 후속).
    if v and not _case_ref(joined, v.group(1), strict=not re.search(r"\.[a-z_]\w*$", v.group(1))):
        v = None
    maybe = set()
    for idx, cl in enumerate(_catch_clauses(code, a, c)):
        raw = _top_split(cl)
        # 패턴마다 붙는 where 조건은 받는 범위를 좁히기만 한다. `catch Failure.b where enabled`는 조건과 관계없이 Failure.b가 아닌
        # 값을 받지 않으므로 조건을 떼고 case를 비교한다 (desk-ios #107 Damon 리뷰). 다만 조건이나 `(1)`처럼 값을 비교하는 연관값
        # 패턴이 있으면 case가 같아도 받지 못할 수 있다. `(let n)`, `(_)`처럼 묶기만 하는 패턴은 반드시 받는다
        # (ai-agent-ios #1077 Codex 리뷰).
        pats, cond = [], []
        for p in raw:
            p = p.strip()
            w = re.search(r"(?:^|\s)where\b", p)
            q = p[:w.start()].strip() if w else p
            args = re.search(r"\((.*)\)$", q, re.S)
            binds = not args or all(re.fullmatch(r"\s*(?:\w+\s*:\s*)?(?:(?:let|var)\s+\w+|_)?\s*", x) for x in _top_split(args.group(1)))
            pat = re.sub(r"\(.*\)$", "", q, flags=re.S)
            pats.append(real(pat) if re.fullmatch(r"[\w.]+\.\w+", pat) else pat)
            cond.append(bool(w) or not binds)

        # `catch Failure.Stopped(_)`처럼 대문자 이름도 그 타입에 `case Stopped`로 선언했으면 case 패턴이다
        # (chat-ios #1891, uikit-ios #1535 Damon 리뷰).
        if v and cl.strip() and all(re.fullmatch(r"[\w.]+\.[a-z_]\w*", p) or
                                    re.fullmatch(r"[\w.]+\.[A-Z]\w*", p) and _case_ref(joined, p, strict=True) for p in pats):
            # case의 소유 타입도 전체 경로로 비교한다. 맨 위 `Failure.a`와 `A.Failure.a`는 다른 case다
            # (uikit-ios #1535, desk-ios #107 Damon 리뷰).
            vo, vc = v.group(1).rsplit(".", 1)
            hit = [n for n, p in enumerate(pats) if p.rsplit(".", 1)[1] == vc and _same_type(joined, p.rsplit(".", 1)[0], vo)]
            if hit and not all(cond[n] for n in hit):
                return (maybe | {idx}, True) if full else maybe | {idx}
            if hit:
                maybe.add(idx)
            continue
        if not v and vt and cl.strip() and all(re.fullmatch(r"[\w.]+\.\w+", p) for p in pats) and \
                not any(_same_type(joined, p.rsplit(".", 1)[0], vt) for p in pats):
            continue
        # `catch is Other`, `catch let error as Other`는 Other 타입의 오류만 받는다. 던진 값이 이 파일의 `enum Failure` case이고
        # Other가 이 파일에 선언한 다른 구체 타입이면 받지 않는다. 프로토콜이나 모르는 타입은 지금처럼 받는다고 본다
        # (desk-ios #107 Damon 리뷰). where는 받는 범위를 좁히기만 하므로 떼고 타입을 비교한다. `catch is Other where enabled`도
        # Failure case를 받지 않는다 (desk-ios #107 Damon 리뷰).
        typ = re.fullmatch(r"\s*(?:is|(?:let|var)\s+\w+\s+as)\s+([\w.]+)\s*", pats[0]) if len(pats) == 1 else None
        typ = re.fullmatch(r"([\w.]+)", real(typ.group(1))) if typ else None
        known = v.group(1).rsplit(".", 1)[0] if v else vt
        if known and typ and len(pats) == 1:
            owner, other = known.split(".")[-1], typ.group(1).split(".")[-1]
            if not _same_type(joined, known, typ.group(1)) and re.search(r"\benum\s+" + re.escape(owner) + r"\b", joined) and \
                    re.search(r"\b(?:enum|struct|class|actor)\s+" + re.escape(other) + r"\b", joined):
                continue
        # 반드시 받는 catch는 패턴이 없는 `catch`, 모두 묶는 `catch let error`, 던진 값과 같은 타입을 받는 `catch is Failure`뿐이다.
        # `throw error`처럼 던진 값을 모르거나, 프로토콜이나 모르는 타입을 받는 catch는 받지 못할 수도 있어 그 뒤의 catch도
        # 치환한 뒤에 닿는다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078,
        # sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰).
        # 이 파일에 선언한 두 타입은 전체 경로로 비교한다. `catch is B.Failure`는 `A.Failure`의 값을 받지 않는다
        # (ai-agent-ios #1077 Codex 리뷰, desk-ios #107 Damon 리뷰).
        same = known and typ and _same_type(joined, known, typ.group(1))
        if not any(cond) and (not cl.strip() or re.fullmatch(r"\s*(?:let|var)\s+\w+\s*", pats[0]) and len(pats) == 1 or same):
            return (maybe | {idx}, True) if full else maybe | {idx}
        maybe.add(idx)
    if full:
        return (maybe, False) if maybe else None
    return maybe or None


def _same_type(joined, x, y):
    """타입 이름 x와 y가 같은 타입일 수 있는지. 둘 다 이 파일에 선언한 전체 경로(`A.Failure`, `B.Failure`)면 경로가 같아야 같고,
    하나라도 이 파일에서 찾지 못한 이름이면 지금처럼 마지막 이름으로 비교한다."""
    if x == y:
        return True
    paths = {q for q, _ in _type_paths(joined)}
    if x in paths and y in paths:
        return False
    return x.split(".")[-1] == y.split(".")[-1]


def _top_split(text):
    """text를 괄호와 대괄호 밖의 쉼표로 나눈다."""
    out, depth, cur = [], 0, ""
    for ch in text:
        depth += ch in "(["
        depth -= ch in ")]"
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _type_paths(joined):
    """joined에 선언한 타입과 extension마다 (전체 경로, 본문 바로 안쪽 글자만 남긴 본문). 안쪽 타입은 바깥 타입 이름을 붙인
    경로(`A.Failure`)이고, extension은 적은 이름 그대로(`extension A.Failure`)다."""
    out, stack, depth = [], [], 0
    decl = re.compile(r"\b(enum|struct|class|actor|extension)\s+([\w.]+)[^{;]*\{")
    p = 0
    while p < len(joined):
        m = decl.match(joined, p) if joined[p].isalpha() and (p == 0 or not (joined[p - 1].isalnum() or joined[p - 1] in "_.")) \
            else None
        if m:
            depth += 1
            path = m.group(2) if m.group(1) == "extension" or not stack else stack[-1][0] + "." + m.group(2)
            stack.append((path, depth))
            body, d, q = [], 1, m.end()
            while q < len(joined) and d:
                d += joined[q] == "{"
                d -= joined[q] == "}"
                body.append(joined[q] if d == 1 else " ")
                q += 1
            out.append((path, "".join(body)))
            p = m.end()
            continue
        if joined[p] == "{":
            depth += 1
        elif joined[p] == "}":
            if stack and stack[-1][1] == depth:
                stack.pop()
            depth -= 1
        p += 1
    return out


def _scopes_at(joined, pos):
    """joined의 pos를 감싼 타입(extension 포함)의 전체 경로. 안쪽부터."""
    out, stack, depth = [], [], 0
    decl = re.compile(r"\b(enum|struct|class|actor|extension)\s+([\w.]+)[^{;]*\{")
    p = 0
    while p < min(pos, len(joined)):
        m = decl.match(joined, p) if joined[p].isalpha() and (p == 0 or not (joined[p - 1].isalnum() or joined[p - 1] in "_.")) \
            else None
        if m and m.end() <= pos:
            depth += 1
            stack.append((m.group(2) if m.group(1) == "extension" or not stack else stack[-1][0] + "." + m.group(2), depth))
            p = m.end()
            continue
        if joined[p] == "{":
            depth += 1
        elif joined[p] == "}":
            if stack and stack[-1][1] == depth:
                stack.pop()
            depth -= 1
        p += 1
    return [path for path, _ in reversed(stack)]


def _real_type(joined, name, path, pos=None):
    """타입 path 안에 적힌 타입 이름 name을 실제 타입으로. `Self`는 path, `typealias Alias = Failure`의 Alias는 Failure다.
    path 안에서 쓴 짧은 이름은 path를 감싼 타입부터 찾는다. `enum B { enum Failure { static let own = Failure.b } }`의
    `Failure`는 맨 위의 Failure가 아니라 B.Failure다 (ai-agent-ios #1077 Damon 리뷰)."""
    head, _, tail = name.partition(".")
    if head == "Self":
        head = path
    else:
        # typealias도 path에서 보이는 것만 쓴다. `enum B { typealias Alias = Other }`의 Alias는 B 안에서만 Other이고, 맨 위의
        # `typealias Alias = Failure`가 B 안의 Alias를 가리지 않는다. 다른 타입 안의 `typealias Failure = Other`도 맨 위의
        # Failure를 바꾸지 않는다 (auth-ios #234, sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰).
        alias = _alias(joined, head, path, pos)
        scope = path
        if alias:
            head, scope = alias
        # 대상의 짧은 이름은 typealias를 선언한 타입부터 찾는다.
        if scope:
            paths = {q for q, _ in _type_paths(joined)}
            parts = scope.split(".")
            head = next((".".join(parts[:n]) + "." + head for n in range(len(parts), 0, -1)
                         if ".".join(parts[:n]) + "." + head in paths), head)
    return head + ("." + tail if tail else "")


def _alias(joined, name, path, pos=None):
    """path 안에서 보이는 `typealias name = 대상`의 (대상, 선언한 타입의 경로). path를 감싼 타입의 본문부터 바깥으로 찾고, 타입
    밖에 둔 것은 마지막에 본다. 다른 타입 안에 둔 typealias는 보이지 않는다. 없으면 None."""
    if not re.search(r"\btypealias\s+" + re.escape(name) + r"\b", joined):
        return None
    pat = re.compile(r"\btypealias\s+" + re.escape(name) + r"\s*=\s*([\w.]+)")
    # 쓴 자리(pos)를 감싼 함수나 블록 안의 typealias가 먼저다. 메서드 안 `typealias Alias = Failure`는 타입 본문에도, 타입 밖에도
    # 없어서 보이지 않았다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078 Codex, Damon 리뷰).
    if pos is not None:
        best = None
        for m in pat.finditer(joined):
            if m.start() >= pos:
                break
            o, d = None, 0
            for q in range(m.start() - 1, -1, -1):
                d += {"}": 1, "{": -1}.get(joined[q], 0)
                if d < 0:
                    o = q
                    break
            if o is None or re.search(r"\b(?:enum|struct|class|actor|extension)\s+[\w.]+[^{;}]*$",
                                      joined[joined.rfind("\n", 0, o) + 1:o]):
                continue
            e, d = o, 0
            while e < len(joined):
                d += {"{": 1, "}": -1}.get(joined[e], 0)
                if d == 0:
                    break
                e += 1
            if pos <= e:
                best = m
        if best:
            sc = _scopes_at(joined, best.start())
            return best.group(1), sc[0] if sc else ""
    parts = path.split(".") if path else []
    types = _type_paths(joined)
    for n in range(len(parts), 0, -1):
        scope = ".".join(parts[:n])
        for q, body in types:
            m = pat.search(body) if q == scope else None
            if m:
                return m.group(1), scope
    for m in pat.finditer(joined):
        if not _scopes_at(joined, m.start()):
            return m.group(1), ""
    return None


def _case_ref(joined, name, strict):
    """name(`Failure.a`, `Failure.Stopped`)이 enum case를 가리키면 True. strict가 아니면 소문자 이름은 그대로 case로 본다.
    strict이면 타입 본문에 `case 이름`으로 선언했어야 한다. `Failure.Nested()`처럼 안쪽 타입을 만드는 식은 case가 아니다."""
    m = re.fullmatch(r"([\w.]+)\.(\w+)", name or "")
    if not m:
        return False
    if not strict and re.fullmatch(r"[a-z_]\w*", m.group(2)):
        return True
    types = _type_paths(joined)
    exact = any(path == m.group(1) for path, _ in types)
    # `case other(Int, Nested)`의 Nested는 연관값 타입이다. 괄호를 지운 뒤 쉼표로 나눈 이름만 case다 (ai-agent-ios #1077 Damon 리뷰).
    return any(m.group(2) in _case_names(body)
               for path, body in types if path == m.group(1) or (not exact and path.endswith("." + m.group(1))))


def _case_names(text):
    """text에 `case a, b(Int, Nested)`로 선언한 case 이름들. 연관값 괄호와 `= 값`을 지운 뒤 쉼표로 나눈다."""
    out = set()
    for c in re.finditer(r"\bcase\s+([^\n;]+)", text):
        s, prev = c.group(1), None
        while s != prev:
            s, prev = re.sub(r"\([^()]*\)", "", s), s
        out |= {x.group(1) for x in re.finditer(r"(?:^|,)\s*(\w+)", re.sub(r"=[^,]*", "", s))}
    return out


def _static_type(joined, owner, member):
    """타입 owner의 `static let|var member`를 모두 같은 구체 타입으로 선언했으면 그 타입, 아니면 None. `static var current: Failure`는
    값은 몰라도 Failure다. `: Error`처럼 프로토콜로 선언했거나 선언 타입이 없는 것이 하나라도 있으면 None이다."""
    types, out = _type_paths(joined), set()
    exact = any(path == owner for path, _ in types)
    for path, body in types:
        if path != owner and (exact or not path.endswith("." + owner)):
            continue
        for x in re.finditer(r"\bstatic\s+(?:let|var)\s+" + re.escape(member) + r"\b\s*(?::\s*([\w.]+))?", body):
            out.add(_real_type(joined, x.group(1), path) if x.group(1) else None)
    if len(out) != 1 or None in out:
        return None
    t = out.pop()
    return t if re.search(r"\b(?:enum|struct|class|actor)\s+" + re.escape(t.split(".")[-1]) + r"\b", joined) else None


def _static_value(joined, owner, member, seen=()):
    """joined의 타입 owner(`Failure`, `A.Failure`처럼 적힌 경로)의 본문이나 extension에 `static let|var|func member`가 있는지와
    그 멤버가 담은 값. 값은 `Failure.a`처럼 case를 가리키는 이름이고, 알 수 없으면 None이다. 경로는 끝이 같아야 같은 타입이다
    (`B.Failure`는 `A.Failure`가 아니다). 경로가 똑같은 타입이 있으면 그 타입만 본다. 맨 위의 `Failure`가 있으면 `Failure.a`는
    `B.Failure`의 멤버가 아니다."""
    found, values = False, set()
    types = _type_paths(joined)
    exact = any(path == owner for path, _ in types)
    for path, body in types:
        if path != owner and (exact or not path.endswith("." + owner)):
            continue
        for x in re.finditer(r"\bstatic\s+(let|var|func)\s+" + re.escape(member) + r"\b\s*(?::\s*([\w.]+)\s*)?(=\s*[^\n;]*)?", body):
            found = True
            expr = (x.group(3) or "")[1:].strip()
            # `Self.a`, `: Self = .a`, `Alias.a`는 그 static을 둔 타입이나 typealias가 가리키는 타입의 case다
            # (auth-ios #234, ai-agent-ios #1077 Damon 리뷰).
            expr = re.sub(r"^([\w.]+)(?=\.\w+(?:\s*\(.*\))?$)", lambda t: _real_type(joined, t.group(1), path), expr, flags=re.S)
            decl = _real_type(joined, x.group(2), path) if x.group(2) else None
            dot = re.fullmatch(r"\.([a-z_]\w*)", expr)
            case = re.fullmatch(r"([\w.]+\.[a-z_]\w*)", expr)
            # `Failure.Stopped(1)`, `.Stopped(1)`처럼 연관값을 넣어 만든 case도 그 case다. 이름이 그 타입의 case로 선언됐을 때만
            # 그렇게 본다 (ai-agent-ios #1077 Damon 리뷰 후속).
            made = re.fullmatch(r"([\w.]+\.\w+)\s*\(.*\)", expr, re.S)
            made_dot = re.fullmatch(r"\.(\w+)\s*\(.*\)", expr, re.S)
            # `static var`는 다른 곳에서 바꿀 수 있어 처음 값으로 정하지 않는다 (uikit-ios #1535, ai-agent-ios #1077,
            # sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰).
            if x.group(1) == "var":
                values.add(None)
            elif x.group(1) != "func" and dot and decl:
                values.add(decl + "." + dot.group(1))
            elif x.group(1) != "func" and case:
                values.add(case.group(1))
            elif x.group(1) != "func" and made and _case_ref(joined, made.group(1), strict=True):
                values.add(made.group(1))
            elif x.group(1) != "func" and made_dot and decl and _case_ref(joined, decl + "." + made_dot.group(1), True):
                values.add(decl + "." + made_dot.group(1))
            else:
                values.add(None)
    if not found:
        return False, None
    if len(values) != 1 or None in values:
        return True, None
    value = values.pop()
    o, mem = value.rsplit(".", 1)
    if value not in seen and len(seen) < 5:
        f, inner = _static_value(joined, o, mem, seen + (value,))
        if f:
            return True, inner
    return True, value


def _try_leaves(code, j, k, i, ci):
    """j줄 k열의 try가 i줄 ci열(치환한 자리)을 감싼 do까지 오류를 내보내는지. 그 사이에 연 안쪽 do가 모든 오류를 받으면
    내보내지 않고, 클로저 안의 try는 클로저가 불릴 때 던지므로 내보내지 않는다 (uikit-ios #1535 Damon 리뷰). catch가 없거나
    일부 오류만 받는 안쪽 do는 나머지를 바깥으로 내보낸다 (chat-ios #1891, ai-agent-ios #1078, uikit-ios #1535 Codex 리뷰)."""
    bal = 0
    for a in range(j, i - 1, -1):
        s = code[a][:k] if a == j else code[a]
        lo = ci if a == i else 0
        for c in range(len(s) - 1, lo - 1, -1):
            if s[c] == "}":
                bal += 1
            elif s[c] == "{":
                if bal:
                    bal -= 1
                    continue
                head = _block_head(code, a, c)
                if re.match(r"\s*(?:\}\s*)?do\b", head):
                    if _do_catches_all(code, a, c):
                        return False
                elif not _PASS_HEAD.match(head):
                    return False
    return True


def _block_open(code, j, k):
    """j줄 k열의 `}`와 짝인 `{`의 (줄, 열). 짝이 없으면 None."""
    bal = 0
    for a in range(j, max(-1, j - 300), -1):
        s = code[a][:k] if a == j else code[a]
        for c in range(len(s) - 1, -1, -1):
            if s[c] == "}":
                bal += 1
            elif s[c] == "{":
                if not bal:
                    return a, c
                bal -= 1
    return None


def _catch_head(code, j, k):
    """j줄 k열의 `{`가 catch 본문을 여는지. `} catch` 다음 줄에 패턴과 `{`를 쓴 경우도 catch다. 머리를 몇 줄로 나눴든 앞의 `{`, `}`나
    `catch`, `else`가 나올 때까지 올라간다. `catch` / `let` / `error` / `as` / `Other` / `{`처럼 여섯 줄로 나눈 머리도 catch다
    (ai-agent-ios #1077 Kai 리뷰)."""
    h, p = code[j][:k], j
    while not re.search(r"[{}]|\b(?:catch|else)\b", h) and p > 0:
        p -= 1
        h = code[p] + "\n" + h
    return bool(re.search(r"\bcatch\b[^{}]*$", h))


def _block_close(code, a, col):
    """a줄 col열 자리를 감싼 블록을 닫는 `}`의 (줄, 열). 끝까지 닫히지 않으면 (마지막 줄 다음, 0)."""
    depth = 0
    for j in range(a, len(code)):
        for c in range(col if j == a else 0, len(code[j])):
            if code[j][c] == "{":
                depth += 1
            elif code[j][c] == "}":
                depth -= 1
                if depth < 0:
                    return j, c
    return len(code), 0


def _capture_list(hdr):
    """클로저 머리 hdr 맨 앞의 캡처 목록 `[…]`을 깊이 0의 쉼표로 나눈 항목들과, 목록 뒤의 글자. 괄호와 대괄호의 깊이를 세므로
    `[x = others[0], alias = other]`처럼 항목 안에 대괄호가 있어도 목록의 끝을 찾는다 (uikit-ios #1535 Damon 리뷰).
    캡처 목록이 없으면 ([], hdr), 목록이 닫히지 않았으면 None."""
    m = re.match(r"\s*\[", hdr)
    if not m:
        return [], hdr
    items, cur, depth = [], "", 0
    for p in range(m.end(), len(hdr)):
        ch = hdr[p]
        if ch == "]" and depth == 0:
            return items + [cur], hdr[p + 1:]
        depth += ch in "(["
        depth -= ch in ")]"
        if ch == "," and depth == 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
    return None


def _rebinds(code, a, j, k, name, target=None):
    """a줄에 선언한 바깥 이름을 j줄 k열을 감싼 블록이 다시 묶는지. 클로저 매개변수(`{ alias in`), 캡처 목록의
    `[alias = other]`, 안쪽 함수의 매개변수, `for alias in`은 다른 객체를 묶는다
    (chat-ios #1891, auth-ios #234, uikit-ios #1535, sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰).
    캡처 목록의 `[alias = alias]`와 `[alias = target]`은 같은 객체를 다시 묶으므로 그대로 별칭이다 (uikit-ios #1535 Codex 리뷰)."""
    bal, n = 0, re.escape(name)
    same = {name} | ({target} if target else set())
    for b in range(j, a, -1):
        s = code[b][:k] if b == j else code[b]
        for c in range(len(s) - 1, -1, -1):
            if s[c] == "}":
                bal += 1
            elif s[c] == "{":
                if bal:
                    bal -= 1
                    continue
                # 클로저 머리는 `{` 다음 줄의 `alias in`이나 여러 줄로 쓴 캡처 목록 `[` / `alias = other` / `] _ in`일 수 있다.
                # `{` 뒤가 비었거나 캡처 목록이 닫히지 않았으면 다음 줄을 이어 읽는다 (chat-ios #1891, uikit-ios #1535 Codex 리뷰).
                # 캡처 목록이나 괄호 매개변수가 닫힐 때까지, 그리고 다음 줄로 뗀 `in`까지 읽는다. 머리는 `in`에서 끝나므로 줄 수로
                # 자르지 않는다 (chat-ios #1891, auth-ios #234, uikit-ios #1535 Damon 리뷰).
                hdr, x = code[b][c + 1:], b
                while x + 1 < len(code) and (
                        not hdr.strip() or hdr.count("[") > hdr.count("]") or hdr.count("(") > hdr.count(")") or
                        (re.match(r"\s*in\b", code[x + 1]) and not re.search(r"\bin\b", hdr) and
                         _capture_list(hdr) is not None and re.fullmatch(r"[\w\s,:?!.()\[\]<>]*", _capture_list(hdr)[1]))):
                    x += 1
                    hdr += " " + code[x]
                caps = _capture_list(hdr)
                cl = caps and re.match(r"\s*(\(?[\w\s,:?!.\[\]<>]*\)?)\s*(?:async\s*)?(?:throws\s*)?(?:->\s*[\w?.]+\s*)?\bin\b",
                                       caps[1])
                cap = next((mm for mm in (re.search(r"\b" + n + r"\s*=\s*(.*)", it, re.S) for it in (caps[0] if cl else [])) if mm), None)
                # `[alias = self.alias]`는 지역 alias가 가린 같은 이름의 프로퍼티를 묶는다. 다른 객체다
                # (sendbird-ios-distribution #151 Damon 리뷰).
                v = cap.group(1).strip() if cap else ""
                if cl and ((cap and (v == "self." + name or re.sub(r"^self\.", "", v) not in same)) or
                           re.search(r"\b" + n + r"\b", cl.group(1))):
                    return True
                head = _block_head(code, b, c)
                f = re.match(r"\s*for\s+(?:case\s+)?(.*?)\s+in\b", head)
                if (f and re.search(r"\b" + n + r"\b", f.group(1))) or \
                        re.search(r"\bfunc\b[^{]*[(,]\s*(?:\w+\s+)?" + n + r"\s*:", head):
                    return True
    return False


def _passable_blocks(code, i, col, name):
    """i줄 col열을 감싼 블록 중, 안쪽부터 끝나도 계속 볼 수 있는 블록의 수와, 그 자리를 감싼 함수나 클로저가 열리는 줄.
    함수와 클로저, guard의 else, defer, 그리고 같은 이름을 새로 묶는 `for name in`과 `if let name`은 끝나면 그만 본다."""
    bal, n, stop = 0, 0, None
    for a in range(i, max(-1, i - 300), -1):
        s = code[a][:col] if a == i else code[a]
        for c in range(len(s) - 1, -1, -1):
            if s[c] == "}":
                bal += 1
            elif s[c] == "{":
                if bal:
                    bal -= 1
                    continue
                head = _block_head(code, a, c)
                if not _PASS_HEAD.match(head):
                    return (n if stop is None else stop), a
                f = re.match(r"\s*for\s+(?:case\s+)?(.*?)\s+in\b", head)
                if stop is None and ((f and re.search(r"\b" + name + r"\b", f.group(1))) or re.search(
                        r"\b(?:let|var)\s+" + name + r"\b", head)):
                    stop = n
                n += 1
    return (n if stop is None else stop), max(0, i - 40)


def _replace_then_old_range(path, text, lines, code):
    # replaceCharacters(in: m.range, ...) 뒤에 같은 문자열에 같은 m.range로 속성을 붙이면, 치환으로 짧아진 문자열의 범위를 넘는다.
    # 치환한 뒤 12줄까지 본다. 치환한 줄을 감싼 if, do 같은 블록이 끝나도 계속 보고, 함수나 클로저가 끝나면 그만 본다
    # (chat-ios #1891, ai-agent-ios #1077, #1078 Damon 리뷰).
    brace = re.compile(r"[{}]")
    exits = re.compile(r"(?<![\w.])(return|throw|break|continue)\b")
    throwing = re.compile(r"(?<![\w.])try\b(?![?!])")
    alias = re.compile(r"\b(?:let|var)\s+(\w+)\s*(?::[^=]+)?=\s*(?:self\.)?(\w+)\s*$")
    for i, l in enumerate(code):
        m = re.search(r"\breplaceCharacters\(\s*in:\s*(\w+)\.range\b", l)
        if not m: continue
        name = re.escape(m.group(1))
        allowed, _ = _passable_blocks(code, i, m.start(), name)
        # 별칭은 그 이름을 쓰는 줄보다 앞에 선언했고, 선언한 블록이 아직 끝나지 않은 것만 따른다. 앞 함수의 같은 이름이나 뒤에 선언한
        # 별칭이 앞의 이름을 바꾸지 않는다 (auth-ios #234 Damon 리뷰). 선언한 블록이 끝나면 그 별칭도 끝난다 (chat-ios #1891 Damon 리뷰).
        # 치환한 자리를 감싼 클로저 밖에서 선언한 별칭도 클로저 안에서 같은 객체다 (uikit-ios #1535, ai-agent-ios #1078 Damon 리뷰).
        # 별칭은 선언한 블록을 닫는 `}`의 열까지 유효하다. `alias.addAttributes(…) }`처럼 닫는 줄의 `}` 앞도 포함한다
        # (chat-ios #1891, ai-agent-ios #1078 Damon 리뷰).
        decls = [(a, _block_close(code, a, x.end()), x.group(1), x.group(2))
                 for a in range(max(0, i - 300), min(i + 13, len(code)))
                 for x in [alias.search(code[a])] if x and x.group(1) != x.group(2)]

        def aliases_before(j, k):
            return {n: t for a, e, n, t in decls if a < j and (j, k) < e and not _rebinds(code, a, j, k, n, t)}
        recv = _same_string(_receiver(l, m.start()), aliases_before(i, m.start()))
        bind = re.compile(r"(?:\b(?:let|var)\s+|(?<![\w.])(?=\w+\s*=[^=]))" + name + r"\b\s*(?::[^=]*)?=(?!=)")
        use = re.compile(r"\.(addAttribute|addAttributes|setAttributes)\(.*range:\s*" + name + r"\.range\b")
        # fresh: 다시 찾은 범위가 유효한 가장 얕은 깊이. alt: 치환한 분기가 끝나고 이어지는 else, catch 분기의 깊이.
        # skip: 치환한 경로가 건너뛰는 자리(다음 case, break나 continue 뒤)의 깊이. 그 깊이의 블록이 끝날 때까지 보지 않는다.
        # tried: 치환한 뒤 던지는 try를 지났는지. 지났으면 do의 catch도 치환한 뒤에 닿는다.
        # hits: 치환한 뒤의 throw가 가는 do의 `{` 자리마다 그 값을 받는 catch의 순번. 그 catch만 치환한 뒤에 닿는다.
        # caught, nth, live: 지금 보는 catch 줄기에서 치환한 뒤에 닿는 순번, 지금 catch의 순번, 지금 catch가 거기 드는지.
        # call_end: 치환 호출을 닫는 `)`의 (줄, 열). 그 앞은 치환하기 전에 도는 인자다.
        call_end, par = (len(code), 0), 0
        for a in range(i, min(i + 13, len(code))):
            for c in range(m.start() + len("replaceCharacters") if a == i else 0, len(code[a])):
                par += code[a][c] == "("
                par -= code[a][c] == ")"
                if par == 0 and code[a][c] == ")":
                    call_end = (a, c)
                    break
            if call_end[0] < len(code):
                break
        # fell: 치환한 경로의 case가 fallthrough로 끝났는지. 그러면 다음 case로 이어진다.
        depth, floor, fresh, alt, skip, out, tried, fell = 0, 0, None, None, None, False, False, False
        hits, caught, nth, live = {}, set(), -1, False
        for j in range(i, min(i + 13, len(code))):
            line, start = code[j], (m.end() if j == i else 0)
            # 치환한 case가 끝나면 다음 case는 다른 경로다 (uikit-ios #1535 Damon 리뷰). fallthrough로 끝났으면 바로 다음 case는
            # 같은 경로다 (uikit-ios #1535 Damon 리뷰).
            if j > i and depth <= floor and re.match(r"\s*(?:case\b|default\s*:)", line):
                if fell:
                    fell = False
                else:
                    skip = depth if skip is None else min(skip, depth)
            if depth <= floor and skip is None and re.search(r"(?<![\w.])fallthrough\b", line[start:]):
                fell = True
            # 치환 호출의 인자(`with: try f()`)에 있는 try는 치환하기 전에 돈다 (sendbird-ios-distribution #151 Damon 리뷰)
            if any((j, x.start()) >= call_end and _try_leaves(code, j, x.start(), i, m.start())
                   for x in throwing.finditer(line, start)):
                tried = True
            toks = sorted([(x.start(), "b") for x in bind.finditer(line, start)]
                          + [(x.start(), "u") for x in use.finditer(line, start)]
                          + [(x.start(), x.group(1)) for x in exits.finditer(line, start)]
                          + [(x.start(), x.group()) for x in brace.finditer(line, start)])
            for k, t in toks:
                if t == "{":
                    if alt is not None and depth == alt:
                        # 받는 catch가 정해진 throw만 있으면 그 catch 본문만 치환한 뒤의 경로다. 앞의 `catch is Other`는 뒤의
                        # `catch {}`가 받는 Failure.a를 받지 않는다 (uikit-ios #1535, sendbird-ios-distribution #151 Damon 리뷰).
                        if _catch_head(code, j, k):
                            nth += 1
                            live = nth in caught
                        elif re.search(r"\belse\b[^{}]*$", line[:k]):
                            live = False
                        else:
                            alt, live = None, False
                    depth += 1
                    continue
                if t == "}":
                    depth -= 1
                    if fresh is not None and depth < fresh:
                        fresh = None
                    if skip is not None and depth < skip:
                        skip = None
                    if depth < -allowed:
                        out = True
                        break
                    if depth < floor:
                        # 치환한 블록을 벗어났다. 바로 else나 catch가 이어지면 그 분기는 치환하지 않은 경로다.
                        floor = depth
                        rest = line[k + 1:] if line[k + 1:].strip() or j + 1 >= len(code) else code[j + 1]
                        # `}` 다음 줄에 쓴 else, catch도 같다 (ai-agent-ios #1078 Damon 리뷰). 치환한 뒤 던지는 try를 지났으면
                        # catch는 치환한 뒤의 경로라 낡은 범위다 (sendbird-ios-distribution #151 Damon 리뷰).
                        alt = depth if re.match(r"\s*else\b", rest) or (re.match(r"\s*catch\b", rest) and not tried) else None
                        caught, nth, live = (hits.get(_block_open(code, j, k), set()) if alt is not None else set()), -1, False
                    continue
                if t in ("return", "throw", "break", "continue"):
                    # 치환한 경로에서 조건 없이 도는 return, throw는 그 뒤의 사용에 닿지 않는다. break, continue는 그 반복문이나
                    # switch 끝으로 간다. 더 깊은 블록(`guard ok else { return }`) 안의 것은 조건부라 보지 않는다
                    # (uikit-ios #1535 Damon 리뷰).
                    # throw는 던진 값을 받는 catch가 있는 가장 안쪽 do로 간다. `throw E.a`를 `catch E.b`만 있는 do는 받지
                    # 못해 오류가 바깥으로 나가고, 받는 do가 함수 안에 없으면 return처럼 함수를 끝낸다 (desk-ios #107 Damon 리뷰).
                    catchers = []
                    if t == "throw":
                        val = re.match(r"throw\s+([\w.]+(?:\([^()]*\))?)", line[k:])
                        # 안쪽 do의 catch가 `catch Failure.a where flag`처럼 받지 못할 수도 있으면 오류는 바깥 do로 이어질 수 있다.
                        # 반드시 받는 do가 나올 때까지 바깥 do의 catch도 치환한 뒤에 닿는다 (chat-ios #1891, uikit-ios #1535
                        # Damon 리뷰).
                        for x in _enclosing_dos(code, j, k):
                            n = _receiving_clause(code, x[1], x[2], val.group(1) if val else None, (j, k), full=True)
                            if n is not None:
                                catchers.append(x + (n[0],))
                                if n[1]:
                                    break
                    catcher = catchers[0] if catchers else None
                    for cat in catchers:
                        if (cat[1], cat[2]) < (i, m.start()) and _try_leaves(code, j, k, i, m.start()):
                            # 치환한 뒤 던지면 조건 안의 throw라도 do의 catch는 치환한 뒤에 닿는다 (ai-agent-ios #1077 Damon 리뷰).
                            # 모든 오류를 받는 안쪽 do나 저장한 클로저 안의 throw는 바깥 catch로 가지 않는다
                            # (ai-agent-ios #1078, uikit-ios #1535 Codex 리뷰). 던진 값을 받는 do가 치환한 뒤에 연 안쪽 do이면
                            # (`do { throw E.a } catch E.a {}`) 오류는 그 catch에서 끝나 바깥 catch에 닿지 않는다
                            # (ai-agent-ios #1077, #1078 Damon 리뷰). 던진 값을 받는 catch만 치환한 뒤에 닿는다
                            # (uikit-ios #1535, sendbird-ios-distribution #151 Damon 리뷰).
                            hits.setdefault((cat[1], cat[2]), set()).update(cat[3])
                    if depth <= floor:
                        n = catcher[0] if catcher is not None else None
                        if n is not None:
                            # do 안의 throw는 catch로 가서 함수가 이어진다. 그 do 블록이 끝날 때까지만 건너뛰고, catch와 그 뒤는
                            # 치환한 뒤의 경로로 본다 (chat-ios #1891, auth-ios #234, ai-agent-ios #1078 Damon 리뷰).
                            skip = depth - n if skip is None else min(skip, depth - n)
                            continue
                        if t in ("return", "throw"):
                            out = True
                            break
                        skip = depth if skip is None else min(skip, depth)
                    continue
                if t == "b":
                    # 같은 이름을 다시 바인딩하거나 대입하면 그 자리의 블록 안에서는 지금 문자열에서 다시 찾은 범위다.
                    # `if let`, `while let`, 그리고 `if refresh, let match`처럼 쉼표 뒤의 바인딩은 이어지는 블록 안에서만
                    # 유효하다 (ai-agent-ios #1077 Codex, Damon 리뷰, chat-ios #1891, ai-agent-ios #1078 Damon 리뷰).
                    scoped = re.search(r"\b(?:if|while)\s+(?:[^{};]*,\s*)?(?:case\s+)?$", line[:k])
                    if not scoped and not line[:k].strip():
                        # 조건을 `if a,` `b,`처럼 여러 줄로 나누면 쉼표로 끝나는 윗줄을 if나 while까지 거슬러 읽는다
                        # (sendbird-ios-distribution #151 Damon 리뷰)
                        p = j - 1
                        while p >= 0 and j - p <= 6 and re.search(r",\s*$", code[p]):
                            if re.search(r"\b(?:if|while)\b[^{};]*,\s*$", code[p]):
                                scoped = True
                                break
                            if re.search(r"[{};]", code[p]):
                                break
                            p -= 1
                    level = depth + 1 if scoped else depth
                    fresh = level if fresh is None else min(fresh, level)
                    continue
                # 치환한 문자열과 속성을 붙이는 문자열이 다르면 범위가 그대로다 (ai-agent-ios #1077 Codex 리뷰).
                if fresh is None and (alt is None or depth <= alt or live) and skip is None and \
                        _same_string(_receiver(line, k + 1), aliases_before(j, k)) == recv:
                    yield j + 1, "치환 전 match.range로 속성을 붙임. 치환 뒤 문자열이 짧아지면 NSRangeException"
            if out:
                break


def _constraint_in_layout(path, text, lines, code):
    # layoutSubviews와 viewDidLayoutSubviews는 여러 번 불린다. 그 안에서 constraint를 새로 활성화하면 계속 쌓인다.
    for i, l in enumerate(code):
        if not re.search(r"\boverride\s+(public\s+|open\s+)?func\s+(layoutSubviews|viewDidLayoutSubviews)\s*\(", l): continue
        depth, opened = 0, False
        for j in range(i, len(code)):
            depth += code[j].count("{") - code[j].count("}")
            opened = opened or "{" in code[j]
            if j > i and re.search(r"\.constraint\([^)]*\)\s*\.isActive\s*=\s*true|NSLayoutConstraint\.activate\(", code[j]):
                yield j + 1, "layout 중에 constraint를 새로 활성화함. 부를 때마다 쌓임"
            if opened and depth <= 0: break


# NUM-02: 64비트 정수의 최댓값을 Double로 바꾼 상한. Double(Int.max), Double(Int64.max)는 2^63이고
# Double(UInt.max), Double(UInt64.max)는 2^64다. 상한이 바꾸는 정수 범위를 넘는지는 정수 종류마다 다르다
# (chat-ios #1891, uikit-ios #1535, ai-agent-ios #1077, #1078 Damon 리뷰).
#   - Int, Int64: 2^63 상한은 `.nextDown`으로 한 칸 내리거나, 마지막에 1보다 큰 수로 나누거나 1보다 작은 수를 곱하면 범위 안이다.
#     2^64 상한은 2보다 큰 수로 나누거나 0.5보다 작은 수를 곱해야 2^63보다 작다. `.nextDown`, `/ 2`, `* 0.5`는 2^63 이상이라 건다
#     (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078 Damon 리뷰). 나누는 수는 자릿수와 상관없이 읽는다.
#   - UInt, UInt64: 2^63 상한은 범위 안이다. 2^64 상한은 Int, Int64의 2^63 상한처럼 판단한다 (ai-agent-ios #1078 Codex 리뷰).
#   - Int32 이하: 64비트 상한은 줄여도 범위를 넘으므로 모두 건다.
# 줄인 뒤 `/ 2 * 2`, `/ 2 - 1`처럼 다른 연산이 이어지면 줄인 것으로 보지 않는다. `- 1`도 반올림돼 2^63이라 건다.
_MAX_S = r"Double\([ \t]*Int(?:64)?\.max[ \t]*\)"
_MAX_U = r"Double\([ \t]*UInt(?:64)?\.max[ \t]*\)"
# 나누는 수는 소수도 읽는다. 1보다 큰 수(`/ 1.5`)와 2보다 큰 수(`/ 2.5`)를 가른다 (sendbird-ios-distribution #151 Damon 리뷰).
# `1.0000001`처럼 0이 여섯 개 이상 이어지는 소수는 Double에서 1이나 2로 반올림될 수 있어 줄인 것으로 보지 않는다.
_DIV_GT1 = r"(?:(?:[2-9]|[1-9][0-9]+)(?:\.[0-9]+)?|1\.0{0,5}[1-9][0-9]*)"
_DIV_GT2 = r"(?:(?:[3-9]|[1-9][0-9]+)(?:\.[0-9]+)?|2\.0{0,5}[1-9][0-9]*)"
_LOWERED = (r"(?![ \t]*\.nextDown\b)(?![ \t]*(?:/[ \t]*" + _DIV_GT1 + r"|\*[ \t]*0?\.[0-9]+)"
            r"[ \t\n]*[),])")
# 2^64 상한을 Int, Int64로 바꿀 때 범위 안으로 줄인 것: 2보다 큰 수로 나누거나 0.5보다 작은 수를 곱함
_LOWERED_HALF = r"(?![ \t]*(?:/[ \t]*" + _DIV_GT2 + r"|\*[ \t]*0?\.[0-4][0-9]*)[ \t\n]*[),])"
# `Int(exactly:)`은 범위 밖이면 nil을 돌려줘 종료하지 않는다 (ai-agent-ios #1077, #1078 Codex 리뷰).
_EXACT = r"(?![ \t\n]*exactly[ \t\n]*:)"
_TO_SMALL = r"\b(?:Int|UInt)(?:8|16|32)\(" + _EXACT
_TO_S64 = r"\bInt(?:64)?\(" + _EXACT
_TO_U64 = r"\bUInt(?:64)?\(" + _EXACT

# 괄호 안쪽으로만 들어가는 글자들. 괄호가 아닌 글자(줄바꿈 포함), 짝이 맞는 괄호 묶음(두 겹까지), 여는 괄호는 지나가고
# 닫는 괄호 하나는 지나가지 않는다. 그래서 `Int64(max(0, min(…)))`, `Int(round(min(…)))`, 여러 줄 변환처럼 정수 변환의
# 괄호가 닫히기 전에 나오는 min만 잡고, `let n = Int64(count)` 뒤 다음 문장의 min은 잡지 않는다.
# 중괄호와 `;`도 지나가지 않아 클로저나 다른 문장으로 넘어가지 않는다 (chat-ios #1891 등 Damon 리뷰).
_N0 = r"[^(){};]"
_B1 = r"\(" + _N0 + r"*\)"
_B2 = r"\((?:" + _N0 + "|" + _B1 + r")*\)"
_IN = r"(?:" + _N0 + "|" + _B2 + r"|\()*?"


def _num02(target, bound, g):
    """target 정수 변환의 괄호 안에 min(…, bound)가 있는 것. 또는 min(…, bound)를 변수에 담거나 다시 대입하고,
    같은 줄(`;` 뒤)이나 다음 다섯 줄 안에서 그 변수를 target 정수 변환의 괄호 안에 쓰는 것.
    사이에 같은 이름을 다시 선언하거나 다른 func가 시작하면 그 변수가 아니다."""
    back = "\\" + g
    other = r"(?![^\n]*\b(?:(?:let|var)[ \t]+" + back + r"\b|func\b))"
    # 상한은 min의 첫 인자여도 된다 (ai-agent-ios #1077, #1078 Damon 리뷰).
    in_min = r"min\((?:" + _IN + r"[(,])?[ \t\n]*" + bound
    return (target + _IN + in_min
            + r"|(?<![\w.])(\w+)(?:[ \t]*:[ \t]*\w+)?[ \t]*=[ \t]*" + in_min
            + r"(?:[^\n]*\n(?:" + other + r"[^\n]*\n){0,4}?" + other + r")?[^\n]*?" + target + _IN
            + r"(?<![\w.])" + back + r"\b")


RULES = [
    # NUM-01: rawValue가 UInt인 OptionSet의 hash를 Int(rawValue)로 만듦
    {"id": "NUM-01", "type": "input", "level": "error", "title": "UInt rawValue를 hash에서 Int(rawValue)로 바꿈",
     "files": SDK, "skip_files": SKIP, "check": _uint_raw_hash},
    # NUM-02: Double(UInt64.max)나 Double(Int64.max)를 상한으로 써서 다시 정수로 바꿈. 2^64, 2^63으로 반올림돼 범위를 넘음
    # 64비트 정수(Int, UInt, Int64, UInt64)만 본다. Int32 이하의 최댓값은 Double로 정확히 나타나서 넘지 않는다.
    # `.nextDown`으로 한 칸 내린 상한은 2^63, 2^64보다 작아 정수 범위 안이므로 뺀다 (ai-agent-ios #1078 Codex 리뷰).
    # 자른 값을 정수로 바꿀 때만 건다. 정수 변환의 괄호 안에 min이 있는 줄과, min을 변수에 담거나 다시 대입했다가
    # 같은 줄이나 다섯 줄 안에서 정수로 바꾸는 줄이다. Double로만 쓰는 min은 범위를 넘지 않는다 (ai-agent-ios #1078 Codex 리뷰).
    # 여러 줄에 걸치므로 파일 전체에 건다. SwiftLint도 같은 정규식을 쓴다. 바꾸는 정수가 상한을 담을 수 있으면 걸지 않는다.
    {"id": "NUM-02", "type": "input", "level": "error", "title": "Double(64비트 정수.max)를 상한으로 써서 다시 정수로 바꿈",
     "files": SDK, "skip_files": SKIP, "multiline": True,
     "regex": "|".join([_num02(_TO_SMALL, r"Double\([ \t]*U?Int(?:64)?\.max[ \t]*\)", "1"),
                        _num02(_TO_S64, _MAX_S + _LOWERED, "2"), _num02(_TO_S64, _MAX_U + _LOWERED_HALF, "3"),
                        _num02(_TO_U64, _MAX_U + _LOWERED, "4")])},
    # NUM-03: 초, 타임아웃, 남은 시간 값을 확인 없이 정수로 바꿈. NaN, 무한대, 범위 밖이면 종료
    {"id": "NUM-03", "type": "input", "level": "warning", "title": "시간 값(초, 타임아웃, 남은 시간)을 확인 없이 정수로 바꿈",
     "files": SDK, "skip_files": SKIP, "context": 3,
     "regex": r"\b(U?Int)(8|16|32|64)?\(\s*\(?\s*[\w\.\?]*([tT]imeout|[cC]ount[dD]own|[rR]emaining)\w*",
     "unless": r"isFinite|isNaN|clamping:|exactly:|\.rawValue\b"},
    # NUM-04: 공개 설정의 Int 값을 확인 없이 UInt로 바꿈. 음수면 종료
    {"id": "NUM-04", "type": "input", "level": "warning", "title": "설정이나 인자의 Int 값을 확인 없이 UInt로 바꿈",
     "files": SDK, "skip_files": SKIP, "context": 3,
     "regex": r"\bUInt\(\s*[\w\.\?]*\.\w*([lL]imit|[sS]ize|[oO]ffset)\s*\)",
     "unless": r"max\(\s*0|>=\s*0|>\s*0|clamping:|exactly:"},
    # NUM-05: 버전 문자열을 숫자로 합칠 때 곱셈. 저장값이 크면 overflow
    {"id": "NUM-05", "type": "input", "level": "error", "title": "버전 문자열 숫자를 곱해 합침",
     "files": SDK + r".*Version\w*\.swift$", "skip_files": SKIP,
     "regex": r"\*\s*Int\(\s*(power|pow\()|\*\s*1_?000_?000\b"},
    # NUM-06: 문자열에서 읽은 Double을 isFinite 확인 없이 크기나 레이아웃 값으로 씀
    {"id": "NUM-06", "type": "input", "level": "warning", "title": "문자열에서 읽은 Double을 확인 없이 크기 값으로 씀",
     "files": SDK, "skip_files": SKIP, "context": 15,
     "regex": r"CGFloat\(\s*Double\(|flatMap\(\s*Double\.init\s*\)",
     "unless": r"isFinite|isNaN"},
    # RANGE-01: count - 1로 NSRange location을 만듦. 빈 문자열이면 -1
    {"id": "RANGE-01", "type": "input", "level": "warning", "title": "count - 1로 NSRange location을 만듦",
     "files": SDK, "skip_files": SKIP, "context": 3,
     "regex": r"NSRange\(\s*location:\s*[^,]*\.count[^,]*-\s*1\b|NSMakeRange\(\s*[^,]*\.count[^,]*-\s*1\b",
     "unless": r"isEmpty|count\s*>\s*0|max\(\s*0"},
    # RANGE-02: 치환한 뒤 치환 전 범위로 속성을 붙임
    {"id": "RANGE-02", "type": "input", "level": "error", "title": "치환한 뒤 치환 전 범위로 속성을 붙임",
     "files": SDK, "skip_files": SKIP, "check": _replace_then_old_range},
    # LAYOUT-01: layoutSubviews 안에서 constraint를 새로 활성화함
    {"id": "LAYOUT-01", "type": "memory", "level": "warning", "title": "layoutSubviews 안에서 constraint를 새로 활성화함",
     "files": SDK, "skip_files": SKIP, "check": _constraint_in_layout},
    # HYG-06: C API가 돌려준 문자열 버퍼를 String(cString:)으로 읽고 free하지 않음
    {"id": "HYG-06", "type": "new:not-crash", "level": "warning", "title": "C API가 돌려준 버퍼를 free하지 않음",
     "files": SDK, "skip_files": SKIP, "context": 3,
     "regex": r"String\(\s*cString:\s*cmark_render_\w+\(",
     "unless": r"\bfree\("},
]
