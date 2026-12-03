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
        own = [(s0, e0) for s0, e0, n in spans if n == q]
        uint = any(re.search(r"(?::|,)\s*UInt\s*(?:,|\{|$)", code[s0].split("{")[0] + "{") for s0, _ in own) or any(
            _UINT_RAW.search(code[j]) and _owner(spans, j) == q for s0, e0 in own for j in range(s0, e0 + 1))
        if uint:
            yield i + 1, "UInt rawValue를 Int(rawValue)로 바꿈. UInt.max에서 종료"


def _replace_then_old_range(path, text, lines, code):
    # replaceCharacters(in: m.range, ...) 바로 뒤에 같은 m.range로 속성을 붙이면, 치환으로 짧아진 문자열의 범위를 넘는다.
    for i, l in enumerate(code):
        m = re.search(r"\breplaceCharacters\(\s*in:\s*(\w+)\.range\b", l)
        if not m: continue
        for j in range(i + 1, min(i + 4, len(code))):
            if re.search(r"\.(addAttribute|addAttributes|setAttributes)\(.*range:\s*" + re.escape(m.group(1)) + r"\.range\b", code[j]):
                yield j + 1, "치환 전 match.range로 속성을 붙임. 치환 뒤 문자열이 짧아지면 NSRangeException"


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


# NUM-02: 64비트 정수의 최댓값을 Double로 바꾼 상한. `.nextDown`으로 한 칸 내린 것은 뺀다.
# Double(Int.max), Double(Int64.max)는 2^63이라 UInt, UInt64 범위 안이다. Double(UInt.max), Double(UInt64.max)는 2^64라
# 어느 정수 범위도 넘는다 (ai-agent-ios #1078 Codex 리뷰).
_NOT_NEXT_DOWN = r"[ \t]*\)(?![ \t]*\.nextDown\b)"
_DOUBLE_INT_MAX = r"Double\([ \t]*Int(?:64)?\.max" + _NOT_NEXT_DOWN
_DOUBLE_UINT_MAX = r"Double\([ \t]*UInt(?:64)?\.max" + _NOT_NEXT_DOWN
_ANY_INT = r"\bU?Int(?:8|16|32|64)?\("
_BELOW_2_63 = r"\b(?:Int(?:8|16|32|64)?|UInt(?:8|16|32))\("


def _num02(target, bound, g):
    """target 정수로 바로 바꾸거나, 변수에 담았다가 다음 다섯 줄 안에서 바꾸는 min(…, bound).
    사이에 같은 이름을 다시 선언하거나 다른 func가 시작하면 그 변수가 아니다."""
    back = "\\" + g
    other = r"(?![^\n]*\b(?:(?:let|var)[ \t]+" + back + r"\b|func\b))"
    return (target + r"[ \t]*\(?[ \t]*min\([^;\n]*" + bound
            + r"|\b(?:let|var)[ \t]+(\w+)(?:[ \t]*:[ \t]*Double)?[ \t]*=[ \t]*min\([^;\n]*" + bound
            + r"[^\n]*\n(?:" + other + r"[^\n]*\n){0,4}?" + other + r"[^\n]*" + target + r"[ \t]*" + back + r"\b")


RULES = [
    # NUM-01: rawValue가 UInt인 OptionSet의 hash를 Int(rawValue)로 만듦
    {"id": "NUM-01", "type": "input", "level": "error", "title": "UInt rawValue를 hash에서 Int(rawValue)로 바꿈",
     "files": SDK, "skip_files": SKIP, "check": _uint_raw_hash},
    # NUM-02: Double(UInt64.max)나 Double(Int64.max)를 상한으로 써서 다시 정수로 바꿈. 2^64, 2^63으로 반올림돼 범위를 넘음
    # 64비트 정수(Int, UInt, Int64, UInt64)만 본다. Int32 이하의 최댓값은 Double로 정확히 나타나서 넘지 않는다.
    # `.nextDown`으로 한 칸 내린 상한은 2^63, 2^64보다 작아 정수 범위 안이므로 뺀다 (ai-agent-ios #1078 Codex 리뷰).
    # 자른 값을 정수로 바꿀 때만 건다. `Int64(min(…))`처럼 바로 바꾸는 줄과, `let capped = min(…)`에 담았다가
    # 다섯 줄 안에서 `UInt64(capped)`로 바꾸는 줄이다. Double로만 쓰는 min은 범위를 넘지 않는다 (ai-agent-ios #1078 Codex 리뷰).
    # 여러 줄에 걸치므로 파일 전체에 건다. SwiftLint도 같은 정규식을 쓴다. 바꾸는 정수가 상한을 담을 수 있으면 걸지 않는다.
    {"id": "NUM-02", "type": "input", "level": "error", "title": "Double(64비트 정수.max)를 상한으로 써서 다시 정수로 바꿈",
     "files": SDK, "skip_files": SKIP, "multiline": True,
     "regex": _num02(_BELOW_2_63, _DOUBLE_INT_MAX, "1") + "|" + _num02(_ANY_INT, _DOUBLE_UINT_MAX, "2")},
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
