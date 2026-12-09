# -*- coding: utf-8 -*-
# 묶음 G(재검수 11/16~17) C: AI Agent v1(ai-agent-ios)과 v2(ai-agent-ios-reseat)에서 새로 나온 모양.
import re

AGENT = r"^(AIAgent|DelightCore)/"
SKIP = (r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*"
        r"|fastlane|vendor|ThirdParty|SwiftProtobuf|ProtobufSupport|ProtoBuf/Source)/|\.pb\.swift$|TestHelper")


def _empty_picker_types(path, text, lines, code):
    # 선택 화면에 넘기는 종류 목록이 변수면, 같은 함수 앞쪽에서 그 변수가 비었는지 확인했는지 본다.
    # 빈 mediaTypes, 빈 PHPickerFilter.any(of:), 빈 forOpeningContentTypes는 선택 화면을 만들다 예외로 끝난다.
    pats = [r"\.mediaTypes\s*=\s*(\w+)\s*$", r"\.any\(\s*of:\s*(\w+)\s*\)", r"forOpeningContentTypes:\s*(\w+)\s*,"]
    for i, l in enumerate(code):
        for p in pats:
            m = re.search(p, l)
            if not m:
                continue
            var = m.group(1)
            back = "\n".join(code[max(0, i - 40):i])
            if re.search(r"\b" + re.escape(var) + r"\.isEmpty\b|\b" + re.escape(var) + r"\.count\s*(>|==|!=)", back):
                continue
            if _filled_by_checked_kinds(text, code, i, var):
                continue
            yield i + 1, f"종류 목록 {var}가 비었는지 확인하지 않고 선택 화면에 넘김. 비면 선택 화면을 만들다 예외로 종료"


def _depth_between(code, a, b):
    """a줄부터 b줄 앞까지 열고 닫은 `{`의 차이. 0이면 b줄은 a줄과 같은 블록 단계다."""
    depth = 0
    for k in range(a, b):
        depth += code[k].count("{") - code[k].count("}")
    return depth


def _filled_by_checked_kinds(text, code, i, var):
    """i줄 앞에서 `var list: [...] = []`로 만든 목록을 `if kinds.images { list += [...] }`처럼 조건마다 채웠고, 그 조건 중 하나는 반드시
    참인지. 목록 앞에서 `guard kinds.images || kinds.videos else`를 지났거나, `guard let kinds = self.helper(...)`의 helper가 같은 조건을
    본문 맨 위 단계의 `guard … || … else { … return nil }`로 확인하고 그 값을 그대로 반환하면 참이다 (ai-agent-ios #1078 Codex 리뷰,
    v2 ImagePicker.swift 80행).
    guard는 목록까지 가는 모든 경로에서 지나야 한다. `if enabled { guard … }`, 클로저 안의 guard, 앞 함수의 guard는 목록을 지키지 않는다.
    guard 뒤에 조건 값을 다시 대입하거나, 채우는 줄이 빈 값(`append(contentsOf: [])`)을 넣으면 목록이 빌 수 있다. helper가 guard 앞에서
    반환하거나, 확인한 값과 다른 값을 반환해도 같다 (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078,
    sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰)."""
    v = re.escape(var)
    start = next((k for k in range(i - 1, max(-1, i - 40), -1) if re.search(r"\bvar\s+" + v + r"\s*:\s*\[[^\]]+\]\s*=\s*\[\s*\]\s*$", code[k])), None)
    if start is None:
        return False
    conds = []
    for k in range(start + 1, i):
        if not re.search(r"\b" + v + r"\b", code[k]):
            continue
        m = re.fullmatch(r"\s*if\s+([\w.]+)\s*\{\s*" + v
                         + r"\s*(?:\+=\s*\[[^\]]+\]|\.append\((?!\s*contentsOf:\s*\[\s*\]\s*\))[^()]+\))\s*\}\s*", code[k])
        if not m:
            return False
        # `if enabled { if images { list += … } }`처럼 다른 블록 안에서 채우면 그 줄은 돌지 않을 수 있다. 목록을 선언한 블록의
        # 맨 위 단계에서 채운 줄만 센다 (auth-ios #234 Damon 리뷰).
        if _depth_between(code, start + 1, k) != 0:
            return False
        conds.append(m.group(1))
    if not conds:
        return False
    lo = max(0, start - 40)
    names = set(conds) | {c.split(".", 1)[0] for c in conds}

    def dominates(g, col):
        # g줄 col열의 guard가 연 블록 밖으로 나가지 않고 목록 선언(start)까지 이어지는지. 그 뒤 i줄까지 조건 값을 다시 대입하지 않는지.
        depth = 0
        for k in range(g, start):
            for ch in code[k][col if k == g else 0:]:
                depth += {"{": 1, "}": -1}.get(ch, 0)
                if depth < 0:
                    return False
        rx = r"(?<![.\w])(?:self\.)?(?:" + "|".join(re.escape(n) for n in sorted(names)) + r")\s*(?:[-+|&]?=(?!=)|\.toggle\()"
        return not any(re.search(rx, code[k]) for k in range(g + 1, i))

    for g in range(start - 1, lo - 1, -1):
        for gm in re.finditer(r"\bguard\s+(.+?)\belse\b", code[g]):
            if sorted(x.strip() for x in gm.group(1).split("||")) == sorted(conds) and dominates(g, gm.start()):
                return True
    recv = {c.rsplit(".", 1)[0] for c in conds if "." in c}
    if len(recv) != 1 or len(conds) != sum("." in c for c in conds):
        return False
    r = recv.pop()
    helper = None
    for g in range(start - 1, lo - 1, -1):
        h = re.search(r"\bguard\s+let\s+" + re.escape(r) + r"\s*=\s*(?:self\.)?(\w+)\(", code[g])
        if h and dominates(g, h.start()):
            helper = h.group(1)
            break
    if not helper:
        return False
    src = "\n".join(code)
    f = re.search(r"\bfunc\s+" + re.escape(helper) + r"\s*\([^{]*\)\s*->\s*[^{]*\?\s*\{", src)
    if not f:
        return False
    body = src[f.end():_close(src, f.end() - 1)]
    members = sorted(c.rsplit(".", 1)[1] for c in conds)
    for g in re.finditer(r"\bguard\s+([^\n]+?)\s*\belse\s*\{", body):
        parts = [x.strip() for x in g.group(1).split("||")]
        owners = {x.rsplit(".", 1)[0] for x in parts if "." in x}
        if len(parts) != len(members) or sorted(x.rsplit(".", 1)[-1] for x in parts) != members or len(owners) != 1 \
                or len(parts) != sum("." in x for x in parts):
            continue
        # 본문 맨 위 단계의 guard여야 하고, 그 앞에서 반환하지 않아야 한다
        if body[:g.start()].count("{") != body[:g.start()].count("}") or re.search(r"\breturn\b", body[:g.start()]):
            continue
        end = _close(body, g.end() - 1)
        if not re.search(r"\breturn\s+nil\b", body[g.end():end]):
            continue
        k = owners.pop()
        rest = body[end + 1:]
        rets = [x.strip() for x in re.findall(r"\breturn\b([^\n;}]*)", rest)]
        if rets and all(x == k for x in rets) \
                and not re.search(r"(?<![.\w])" + re.escape(k) + r"(?:\.\w+)?\s*[-+|&]?=(?!=)", rest):
            return True
    return False


def _close(src, o):
    """src[o]의 `{`와 짝인 `}`의 위치. 없으면 len(src)."""
    depth = 0
    for j in range(o, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return j
    return len(src)


def _permission_without_plist_key(path, text, lines, code):
    # 카메라와 사진 권한 요청은 앱 Info.plist에 사용 설명 키가 없으면 iOS가 앱을 바로 끝낸다. 파일 어디에도 키 확인이 없을 때만 건다.
    if re.search(r"UsageDescription", text):
        return
    for i, l in enumerate(code):
        if re.search(r"\bAVCaptureDevice\.requestAccess\(|\bPHPhotoLibrary\.requestAuthorization\(", l):
            yield i + 1, "Info.plist 사용 설명 키를 확인하지 않고 권한을 요청함. 키가 없으면 iOS가 앱을 종료"


def _replace_unchecked_range(path, text, lines, code):
    # UITextView delegate가 준 range를 길이 확인 없이 NSString.replacingCharacters에 넣는다.
    for i, l in enumerate(code):
        if not re.search(r"\breplacingCharacters\(\s*in:\s*range\b", l):
            continue
        ctx = "\n".join(code[max(0, i - 4):i + 1])
        if re.search(r"Range\(\s*range\s*,\s*in:|NSMaxRange\(\s*range\s*\)|range\.location\s*\+\s*range\.length|\.length\s*>=", ctx):
            continue
        yield i + 1, "UITextView가 준 range를 길이 확인 없이 replacingCharacters에 넣음. 글보다 길면 NSRangeException"


def _attribute_at_unchecked(path, text, lines, code):
    # 터치 위치에서 계산한 글자 위치로 attribute(_:at:)를 부르면서 length보다 작은지 확인하지 않는다.
    for i, l in enumerate(code):
        m = re.search(r"\.attribute\(\s*\.?\w+\s*,\s*at:\s*(\w+)\s*,", l)
        if not m:
            continue
        var = m.group(1)
        ctx = "\n".join(code[max(0, i - 4):i + 1])
        if re.search(re.escape(var) + r"\s*<\s*[\w\.\?]*length|length\s*>\s*" + re.escape(var), ctx):
            continue
        yield i + 1, f"글자 위치 {var}가 길이보다 작은지 확인하지 않고 attribute(at:)를 부름. 끝 위치면 NSRangeException"


def _button_as_bar_item(path, text, lines, code):
    # UIButton의 addTarget selector가 UIBarButtonItem 인자를 받는 함수면, 실제로는 UIButton이 그 타입으로 넘어간다.
    for i, l in enumerate(code):
        m = re.search(r"\bfunc\s+(\w+)\(\s*_\s+\w+\s*:\s*UIBarButtonItem\s*\)", l)
        if not m:
            continue
        name = m.group(1)
        if re.search(r"\baddTarget\([^\n]*#selector\(\s*(self\.)?" + re.escape(name) + r"\b", text):
            yield i + 1, f"UIButton의 addTarget이 UIBarButtonItem 인자를 받는 {name}를 부름. 이 값을 그 타입으로 넘기면 받는 쪽이 죽음"


RULES = [
    # AGENT-01: 첨부 선택 화면에 넘기는 종류 목록(mediaTypes, PHPickerFilter, UTType)이 비었는지 확인하지 않음
    {"id": "AGENT-01", "type": "input", "level": "warning", "title": "선택 화면에 넘기는 종류 목록이 비었는지 확인하지 않음",
     "files": AGENT, "skip_files": SKIP, "check": _empty_picker_types},
    # AGENT-01B: Info.plist 사용 설명 키를 확인하지 않고 카메라나 사진 권한을 요청함
    {"id": "AGENT-01B", "type": "input", "level": "warning", "title": "Info.plist 사용 설명 키 확인 없이 카메라나 사진 권한 요청",
     "files": AGENT, "skip_files": SKIP, "check": _permission_without_plist_key},
    # AGENT-02: 고객이 바꿀 수 있는 문구(리터럴이 아닌 값)를 String(format:)의 형식 문자열로 씀.
    # .format(arguments:) 호출부는 String(format: self, ...) 도우미 한 곳에서 걸리므로 따로 걸지 않는다.
    {"id": "AGENT-02", "type": "input", "level": "warning", "title": "바꿀 수 있는 문구를 String(format:) 형식으로 씀",
     "files": AGENT, "skip_files": SKIP,
     "regex": r"\bString\(\s*format:\s*(?!\")[\w\.]"},
    # AGENT-03A: UITextView가 준 range를 길이 확인 없이 replacingCharacters에 넣음
    {"id": "AGENT-03A", "type": "input", "level": "warning", "title": "UITextView range를 확인 없이 replacingCharacters에 넣음",
     "files": AGENT, "skip_files": SKIP, "check": _replace_unchecked_range},
    # AGENT-03B: 계산한 글자 위치로 attribute(at:)를 부르면서 length 확인이 없음
    {"id": "AGENT-03B", "type": "input", "level": "warning", "title": "글자 위치를 length 확인 없이 attribute(at:)에 넣음",
     "files": AGENT, "skip_files": SKIP, "check": _attribute_at_unchecked},
    # AGENT-04: UIButton의 addTarget selector가 UIBarButtonItem 인자를 받음
    {"id": "AGENT-04", "type": "input", "level": "warning", "title": "UIButton 이벤트를 UIBarButtonItem 인자로 받음",
     "files": AGENT, "skip_files": SKIP, "check": _button_as_bar_item},
    # AGENT-05: 로컬 DB 조회에 limit: Int.max를 넘겨 행 전체를 한 번에 디코드함
    {"id": "AGENT-05", "type": "memory", "level": "warning", "title": "DB 조회에 limit: Int.max를 넘김",
     "files": AGENT, "skip_files": SKIP,
     "regex": r"\blimit:\s*Int\.max\b"},
]
