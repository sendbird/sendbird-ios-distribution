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


def _filled_by_checked_kinds(text, code, i, var):
    """i줄 앞에서 `var list: [...] = []`로 만든 목록을 `if kinds.images { list += [...] }`처럼 조건마다 채웠고, 그 조건 중 하나는 반드시
    참인지. 앞쪽의 `guard kinds.images || kinds.videos else`나, `guard let kinds = self.helper(...)`의 helper 본문이 같은 조건을
    `guard … || … else { … return nil }`로 확인했으면 참이다 (ai-agent-ios #1078 Codex 리뷰, v2 ImagePicker.swift 80행)."""
    v = re.escape(var)
    start = next((k for k in range(i - 1, max(-1, i - 40), -1) if re.search(r"\bvar\s+" + v + r"\s*:\s*\[[^\]]+\]\s*=\s*\[\s*\]\s*$", code[k])), None)
    if start is None:
        return False
    conds = []
    for k in range(start + 1, i):
        if not re.search(r"\b" + v + r"\b", code[k]):
            continue
        m = re.fullmatch(r"\s*if\s+([\w.]+)\s*\{\s*" + v + r"\s*(?:\+=\s*\[[^\]]+\]|\.append\([^()]*\))\s*\}\s*", code[k])
        if not m:
            return False
        conds.append(m.group(1))
    if not conds:
        return False
    def guarded(src, names):
        pat = r"\|\|".join([r"\s*(\S+)\s*"] * len(names))
        for g in re.finditer(r"\bguard\s+" + pat + r"\belse\b", src):
            if sorted(g.groups()) == sorted(names):
                return True
        return False
    # 확인은 목록을 만드는 함수 안에서만 찾는다. 앞 함수의 같은 guard는 이 목록을 지키지 않는다.
    fs = next((k for k in range(start - 1, max(-1, start - 40), -1) if re.search(r"\bfunc\s+\w+", code[k])), max(0, start - 40))
    back = "\n".join(code[fs:start])
    if guarded(back, conds):
        return True
    recv = {c.rsplit(".", 1)[0] for c in conds if "." in c}
    if len(recv) != 1 or len(conds) != sum("." in c for c in conds):
        return False
    r = recv.pop()
    h = re.search(r"\bguard\s+let\s+" + re.escape(r) + r"\s*=\s*(?:self\.)?(\w+)\(", back)
    if not h:
        return False
    f = re.search(r"\bfunc\s+" + re.escape(h.group(1)) + r"\s*\([^{]*\)\s*->\s*[^{]*\?\s*\{", text)
    if not f:
        return False
    depth, j = 0, f.end() - 1
    for j in range(f.end() - 1, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            break
    body = text[f.end():j]
    members = [c.rsplit(".", 1)[1] for c in conds]
    for g in re.finditer(r"\bguard\s+([^\n]+?)\s*\belse\s*\{", body):
        parts = [x.strip() for x in g.group(1).split("||")]
        if len(parts) == len(members) and sorted(x.rsplit(".", 1)[-1] for x in parts) == sorted(members) \
                and len({x.rsplit(".", 1)[0] for x in parts if "." in x}) == 1 \
                and re.search(r"\breturn\s+nil\b", body[g.end():g.end() + 400].split("}")[0]):
            return True
    return False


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
