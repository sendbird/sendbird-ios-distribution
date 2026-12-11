# -*- coding: utf-8 -*-
"""iOS 크래시 규칙 스캐너.

규칙은 checks/*.py 의 RULES 목록에 있다. 의존성 없이 python3 표준 라이브러리만 쓴다.

  python3 scan.py --root <repo>                     # 저장소 전체 검사
  python3 scan.py --root <repo> --diff origin/develop  # PR에서 바뀐 줄에 걸린 것만
  python3 scan.py --root <repo> --baseline b.json   # 기준 목록에 없는 새 위반만
  python3 scan.py --root <repo> --write-baseline b.json
  python3 scan.py --list                            # 규칙 목록
  python3 scan.py --root <repo> --files a.swift,b.swift --baseline b.json   # 지정한 파일만
  python3 scan.py --root <repo> --file 'a,b.swift'                         # 한 파일씩, 이름에 쉼표가 있어도 됨 (Claude Code 훅)
  python3 scan.py --root <repo> --diff origin/develop --worktree            # 커밋 안 한 변경과 새 파일까지
  python3 scan.py --root <repo> --diff origin/develop --guard-baseline scripts/crash-rules/baseline.json
                                                    # 기준 목록이 base보다 늘었으면 실패

레벨 덮어쓰기: scan.py 옆에 levels.json({"FIELD-05": "error"})이 있으면 규칙의 level을 그 값으로 바꾼다.
diff 모드에서는 새로 넣은 억제 주석도 본다. 이유가 없거나 모르는 규칙 id면 error(IGNORE-00), 있으면 warning(IGNORE-01)으로 알린다.

diff 모드의 범위: 걸린 줄이 바뀐 줄이거나, 걸린 줄을 감싼 함수 안에서 줄이 바뀌거나 지워졌으면 본다.
보호 코드 한 줄만 지운 PR(예: close()에서 `database = nil` 삭제)도 같은 함수의 기존 줄에 걸린 위반으로 잡는다.
.swift가 아닌 파일(podspec, workflow 같은 파일 단위 규칙)은 파일이 바뀌었으면 그 파일의 위반을 모두 본다.

기준 목록(baseline.json): [{"fp": 지문, "rule": 규칙, "file": 경로, "count": 횟수}]. 같은 줄 모양이 한 파일에
여러 번 있으면 지문이 같으므로 횟수로 센다. 횟수보다 많이 걸리면 늘어난 만큼 새 위반이다.
지문은 규칙, 경로, 줄 글자로 만든다. check가 구분 키를 내면(SHARED-01, SHARED-03의 `타입.변수`) 그것도 넣는다.

규칙 하나의 모양:
  {"id": "FIELD-01", "type": "field", "level": "error" | "warning",
   "title": "한 줄 설명", "files": r"정규식(경로)", "skip_files": r"정규식(경로)",
   "regex": r"정규식(줄 단위)" 또는 "check": 함수(path, text, lines, code) -> [(줄 번호, 메시지)],
            # (줄 번호, 메시지, 기대는 다른 줄 번호들)도 된다. diff 모드는 그 줄이 바뀌어도 위반을 본다
            # (줄 번호, 메시지, 기대는 다른 줄 번호들, 구분 키)면 구분 키가 지문에 들어간다
   # 둘 다 있으면 scan.py는 check를 쓰고, regex는 SwiftLint 설정을 만들 때만 쓴다
   "multiline": True  # regex를 줄 단위가 아니라 파일 전체에 건다. 걸린 위치의 첫 줄을 보고한다
   "unless": r"정규식(같은 줄이나 앞뒤 문맥에 있으면 통과)", "context": 3,
   "ext": [".swift"]  # 검사할 확장자. 예: [".podspec", ".xcconfig", ".yml"]. .swift가 아니면 code는 원문 그대로}

억제: 해당 줄이나 바로 윗줄에 `// crash-rule:ignore FIELD-01 이유`를 쓴다. 여러 규칙은 `FIELD-01, TEAR-01 이유`.
규칙 id는 정확히 같은 것만 끈다. 이유 안의 글자는 규칙 id로 읽지 않는다. 실제 주석만 읽고 문자열 안의 같은 글자는 무시한다.
"""
import argparse, collections, difflib, hashlib, importlib.util, io, json, os, re, subprocess, sys, tokenize

HERE = os.path.dirname(os.path.abspath(__file__))
# checks/*.py가 sdk_paths.py를 읽는다. -I로 실행하면 스크립트 폴더가 sys.path에 없어 붙인다.
# 맨 뒤에 붙여 같은 폴더의 파일이 표준 라이브러리 이름을 가로채지 못하게 한다.
if HERE not in sys.path:
    sys.path.append(HERE)
from sdk_paths import decode_source, read_source  # noqa: E402  BOM을 보고 소스를 읽는다
DEFAULT_SKIP = r"(^|/)(Tests?|UnitTests|IntegrationTests|.*Tests|Pods|Carthage|\.build|DerivedData|Sample[^/]*|Example[^/]*|fastlane|vendor|ThirdParty)/"
# calls-ios의 테스트 도우미 폴더(SendBirdCallTestHelpers)도 뺀다.
# source: https://github.com/sendbird/sendbird-calls-ios/blob/master/SendBirdCalls.podspec (Calls SDK 이름)
# repo 맨 위에 있는 샘플 앱, 개발 도구, 생성 코드. 같은 이름이 SDK 안에도 있어(예: SendbirdChat/Inspection) 맨 위일 때만 뺀다.
ROOT_SKIP = r"^(SendbirdChatTestHelper|QuickStart|SBUIKitTest-Swift5|SBUSnippetTest|SBUBackwardTest|SBISSUEReproductions|SwiftUITestApp|CustomSampleManager|Inspection|Toolbox|Demos|Utils|TestTools|TestFixtures|XcodeGen|SendBirdCallTestHelpers)/"
# 생성 코드와 소스째 가져온 외부 라이브러리(Starscream WebSocket). 규칙마다 제외 경로를 바꿔도 늘 뺀다.
GENERATED_SKIP = r"(^|/)(ProtoBuf|SwiftProtobuf|DemoSupport|Starscream)/|\.pb\.swift$"
CACHE_DIR = os.environ.get("CRASH_RULES_CACHE", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache"))
# 억제 주석: 규칙 id 목록(쉼표로 구분)과 이유. id 뒤에는 단어 경계가 와야 해서 `INPUT-10 INSTALL`의 INSTALL은 이유다.
# ALL은 규칙을 모두 끄던 문서 밖 id라 없앴다. 형식 오류 대신 「없는 id」로 알리려고 읽기만 한다 (2026-12-10 Codex 리뷰).
_ID = r"(?:[A-Z]+-[0-9A-Z]+|ALL)\b"
IGNORE_FULL = re.compile(r"crash-rule:ignore\s+(" + _ID + r"(?:\s*,\s*" + _ID + r")*)(.*)$")


def ignore_ids(line):
    """억제 주석이 끄는 규칙 id 집합과 이유. 주석이 없거나 형식이 틀리면 (None, "")."""
    m = IGNORE_FULL.search(line)
    if not m:
        return None, ""
    return {x.strip() for x in m.group(1).split(",")}, m.group(2).strip()


def load_rules():
    rules = []
    cdir = os.path.join(HERE, "checks")
    for fn in sorted(os.listdir(cdir)):
        if not fn.endswith(".py") or fn.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(fn[:-3], os.path.join(cdir, fn))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        for r in getattr(m, "RULES", []):
            r.setdefault("level", "warning")
            r.setdefault("context", 0)
            r["_module"] = fn
            rules.append(r)
    lv = os.path.join(HERE, "levels.json")
    if os.path.exists(lv):
        over = json.load(open(lv))
        for r in rules:
            if r["id"] in over:
                r["level"] = over[r["id"]]
    ids = [r["id"] for r in rules]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        sys.exit(f"규칙 id 중복: {dup}")
    return rules


RAW_OPEN = re.compile(r'(#*)("""|")')
REGEX_OPEN = re.compile(r"(#+)/([ \t]*(?=\n))?")


def strip_comments(lines):
    """주석과 문자열 리터럴 안의 글자를 공백으로 바꾼 줄 목록. 줄 수와 열 위치는 그대로 둔다.

    문자열 보간 \\( ) 안의 코드는 남긴다. 여러 줄 문자열(\"\"\")과 중첩 블록 주석을 처리한다.
    raw string(#"..."#, ##"..."##, #\"\"\"...\"\"\"#)은 #의 개수로 끝을 찾는다. 그 안에서는 \\#( )만 보간이고,
    \\( )나 따옴표 하나는 글자다. 확장 정규식 리터럴(#/.../#, ##/.../##, 여러 줄 #/ … /#) 안의 글자도 지운다.
    `/.../`처럼 #이 없는 정규식은 나눗셈과 구분하지 않고 코드로 읽는다.
    """
    return _lex(lines)[0]


def comment_lines(lines):
    """주석 안의 글자만 남기고 나머지(코드와 문자열)를 공백으로 바꾼 줄 목록. 억제 주석을 읽을 때 쓴다.
    문자열 안에 `// crash-rule:ignore`라는 글자가 있어도 주석이 아니므로 남지 않는다."""
    return _lex(lines)[1]


def _lex(lines):
    """(code, comments). code는 strip_comments, comments는 comment_lines의 결과다."""
    text = "\n".join(lines)
    out, cm, i, n = [], [], 0, len(text)
    # ["code", 괄호 깊이(, 보간 표시)], ["str", 세 따옴표 여부, # 개수], ["re", 여러 줄 여부, # 개수]
    stack = [["code", 0]]
    block = 0

    def put(code_part, comment_part=None):
        out.append(code_part)
        cm.append(" " * len(code_part) if comment_part is None else comment_part)

    while i < n:
        c, top = text[i], stack[-1]
        if c == "\n":
            if top[0] in ("str", "re") and not top[1]:
                stack.pop()       # 닫히지 않은 한 줄 문자열과 정규식은 줄 끝에서 끝낸다
            put(c, c); i += 1; continue
        if block:
            if text.startswith("*/", i):
                block -= 1; put("  ", "*/"); i += 2; continue
            if text.startswith("/*", i):
                block += 1; put("  ", "/*"); i += 2; continue
            put(" ", c); i += 1; continue
        if top[0] == "re":
            # 정규식 리터럴 안: `\`는 다음 글자와 함께 글자다. `/`와 여는 쪽과 같은 개수의 `#`로 끝난다.
            end = "/" + "#" * top[2]
            if c == "\\" and i + 1 < n and text[i + 1] != "\n":
                put("  "); i += 2; continue
            if text.startswith(end, i):
                stack.pop(); put(" " * len(end)); i += len(end); continue
            put(" "); i += 1; continue
        if top[0] == "str":
            esc = "\\" + "#" * top[2]
            if text.startswith(esc + "(", i):
                put(" " * (len(esc) + 1)); stack.append(["code", 0, True]); i += len(esc) + 1; continue
            if text.startswith(esc, i) and i + len(esc) < n and text[i + len(esc)] != "\n":
                put(" " * (len(esc) + 1)); i += len(esc) + 1; continue
            end = ('"""' if top[1] else '"') + "#" * top[2]
            if text.startswith(end, i):
                stack.pop(); put(end.replace("#", " ")); i += len(end); continue
            put(" "); i += 1; continue
        m = REGEX_OPEN.match(text, i) if c == "#" else None
        if m:
            # 확장 정규식 리터럴 `#/…/#`, `##/…/##`. 안의 `/*`나 `//`, 따옴표는 주석이나 문자열이 아니다
            # (ai-agent-ios #1077 Codex 리뷰). `#/` 뒤가 줄 끝이면 여러 줄 정규식이다.
            h = len(m.group(1))
            stack.append(["re", m.group(2) is not None, h]); put(" " * (h + 1)); i += h + 1; continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            put(" " * (j - i), text[i:j]); i = j; continue
        if text.startswith("/*", i):
            block = 1; put("  ", "/*"); i += 2; continue
        m = RAW_OPEN.match(text, i) if c in '#"' else None
        if m and (m.group(1) or c == '"'):
            h, q = len(m.group(1)), m.group(2)
            stack.append(["str", q == '"""', h]); put(" " * h + q); i = m.end(); continue
        if len(top) > 2:          # 보간 안의 코드
            if c == "(":
                top[1] += 1
            elif c == ")":
                if top[1] == 0:
                    stack.pop(); put(" "); i += 1; continue
                top[1] -= 1
        put(c); i += 1
    return "".join(out).split("\n"), "".join(cm).split("\n")


def rule_exts(r):
    return tuple(r.get("ext", [".swift"]))


def iter_files(root, exts=(".swift",)):
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not d.startswith(".") or d == ".github"]
        for fn in fns:
            if fn.endswith(exts):
                yield os.path.relpath(os.path.join(dp, fn), root)


def block_end(code, start):
    """start 줄(1부터)에서 처음 여는 { 의 짝 } 가 있는 줄 번호. 못 찾으면 None. code는 주석을 지운 줄 목록."""
    depth, opened = 0, False
    for i in range(start - 1, len(code)):
        for ch in code[i]:
            if ch == "{":
                depth += 1; opened = True
            elif ch == "}":
                depth -= 1
                if opened and depth == 0:
                    return i + 1
    return None


FUNC_RE = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|private|fileprivate|internal|package|open|override|static|class|final|mutating|nonmutating|nonisolated|convenience|required|@objc|dynamic|(?:private|fileprivate|internal|package|public)\(set\))\s+)*"
                     r"(?:func\s+(?P<name>[^\s(<]+)|(?P<init>init)[?!]?\s*[(<]|(?P<deinit>deinit)\b|(?P<sub>subscript)\s*\(|(?:var|let)\s+(?P<prop>\w+)\s*:[^=]*\{\s*$)")


def functions(code):
    """선언 목록 [(이름, 시작 줄, 끝 줄)]. 함수, init, deinit, subscript, 계산 프로퍼티를 찾는다.
    `return .init()`처럼 선언이 아닌 줄은 줄 맨 앞이 선언 키워드가 아니라서 걸리지 않는다."""
    out = []
    for i, l in enumerate(code):
        m = FUNC_RE.match(l)
        if not m:
            continue
        name = m.group("name") or m.group("init") or m.group("deinit") or m.group("sub") or m.group("prop")
        # 본문이 없는 선언(프로토콜 요구사항)은 건너뛴다
        j = i
        while j < len(code) and j < i + 15 and "{" not in code[j]:
            if code[j].rstrip().endswith(")") and j + 1 < len(code) and not code[j + 1].strip().startswith(("{", "->", "throws", "async", "where", "rethrows")) and "{" not in code[j + 1]:
                j = -1; break
            j += 1
        if j < 0 or j >= len(code) or "{" not in code[j]:
            continue
        end = block_end(code, i + 1)
        if end:
            out.append((name, i + 1, end))
    return out


def enclosing_function(code, line, funcs=None):
    """line(1부터)을 감싸는 가장 안쪽 선언 (이름, 시작, 끝). 없으면 None."""
    best = None
    for f in funcs if funcs is not None else functions(code):
        if f[1] <= line <= f[2] and (best is None or f[1] >= best[1]):
            best = f
    return best


def _cached_strip(path_abs, text, lines):
    try:
        key = hashlib.sha1((STRIP_VERSION + text).encode("utf-8", "ignore")).hexdigest()
        cp = os.path.join(CACHE_DIR, key[:2], key + ".json")
        if os.path.exists(cp):
            return json.load(open(cp))
        code = strip_comments(lines)
        os.makedirs(os.path.dirname(cp), exist_ok=True)
        tmp = cp + f".{os.getpid()}"
        json.dump(code, open(tmp, "w"))
        os.replace(tmp, cp)
        return code
    except OSError:
        return strip_comments(lines)


# 주석과 문자열을 지운 결과의 캐시 키에 넣는 버전. 손으로 올리면 잊기 쉬워서 이 파일(lexer가 있는 곳) 내용으로 만든다.
# lexer를 고친 scan.py로 바뀌면 예전 캐시를 읽지 않는다 (chat-ios #1891 등 Damon 리뷰).
with open(os.path.abspath(__file__), "rb") as _fh:
    STRIP_VERSION = "src-" + hashlib.sha1(_fh.read()).hexdigest()[:16]


def rule_covers(r, path):
    """규칙 r이 이 경로를 검사하는지."""
    if not path.endswith(rule_exts(r)):
        return False
    if "files" in r and not re.search(r["files"], path):
        return False
    return bool(r.get("include_tests")) or not (re.search(r.get("skip_files", DEFAULT_SKIP), path)
                                                 or re.search(ROOT_SKIP, path) or re.search(GENERATED_SKIP, path))


def run_rule(r, path, text, lines, code, root=None):
    hits = []
    if not rule_covers(r, path):
        return hits
    if "check" in r:
        # check와 regex가 함께 있으면 check를 쓴다. regex는 SwiftLint로 옮길 때만 쓴다(INPUT-09).
        # repo를 표시한 규칙(TWICE-02)은 다른 파일의 선언을 찾도록 repo 루트도 받는다.
        hits = list(r["check"](path, text, lines, code, root=root) if r.get("repo") else r["check"](path, text, lines, code))
    elif "regex" in r:
        rx = re.compile(r["regex"])
        src = lines if r.get("raw") else code
        if r.get("multiline"):
            joined = "\n".join(src)
            for m in rx.finditer(joined):
                hits.append((joined.count("\n", 0, m.start()) + 1, r["title"]))
        else:
            for i, l in enumerate(src):
                if rx.search(l):
                    hits.append((i + 1, r["title"]))
    if r.get("unless"):
        # 보호 조건은 주석과 문자열을 지운 코드에서 찾는다. `// TODO: isMainThread 확인`이나 문자열 속 글자는 보호가 아니다
        # (ai-agent-ios #1078 Codex 리뷰). 주석 표시를 일부러 보호로 받는 규칙(unless_raw)과 Swift가 아닌 파일은 원문을 본다.
        ux, c = re.compile(r["unless"]), r["context"]
        usrc = lines if r.get("unless_raw") or not path.endswith(".swift") else code
        hits = [h for h in hits
                if not any(ux.search(usrc[j]) for j in range(max(0, h[0] - 1 - c), min(len(usrc), h[0] + c)))]
    return hits


def _python_comment_lines(lines):
    """Python 파일은 표준 tokenize로 주석을 읽는다. `x=1# ...`처럼 공백 없이 붙은 주석도 주석이다.
    문법 오류로 토큰을 끝까지 읽지 못하면 None을 돌려 아래의 줄 단위 읽기로 넘긴다."""
    out = [""] * len(lines)
    try:
        for tok in tokenize.generate_tokens(io.StringIO("\n".join(lines) + "\n").readline):
            if tok.type == tokenize.COMMENT and re.match(r"#\s*crash-rule:ignore\b", tok.string):
                out[tok.start[0] - 1] = tok.string
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    return out


RUBY_KEYWORDS = {"return", "when", "then", "do", "and", "or", "not", "if", "unless", "while", "until", "in", "else",
                 "elsif", "yield", "begin"}


def _ruby_assigned(code):
    """Ruby 코드 조각에서 지역 변수가 되는 이름: 대입한 이름, 다중 대입(`files, extra = …`)의 이름, 블록 인자, 메서드 인자.
    문자열 안의 `warn = 1`은 대입이 아니라서 문자열을 먼저 비운다."""
    code = re.sub(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"", "''", code)
    names = set(re.findall(r"(?:^|[;\s(,])([a-z_]\w*)\s*(?:=(?![=~>])|\+=|-=|\|\|=|<<=)", code))
    for group in re.findall(r"(?:^|[;(])\s*(\*?[a-z_]\w*(?:\s*,\s*\*?[a-z_]\w*)+)\s*=(?![=~>])", code):
        names.update(re.findall(r"[a-z_]\w*", group))
    for params in re.findall(r"\|([^|]*)\|", code) + re.findall(r"\bdef\s+[\w.?!]+\s*\(?([^)#]*)", code):
        names.update(re.findall(r"[a-z_]\w*", params))
    return names


def _ruby_heredoc_here(before, local_vars):
    """Ruby에서 `<<` 바로 뒤에 이름이 붙은 자리가 heredoc인지. Ruby 해석기와 같은 기준으로 본다.
    값 자리(줄 처음, 대입, 괄호, 쉼표, `=>`, 연산자 뒤)와 메서드 인자 자리(`warn <<DOC`, `s.foo <<X`)는 heredoc이다.
    값 뒤(`)`, `]`, 문자열, 숫자, 상수)나 지역 변수 뒤(`list = []` 다음의 `list <<item`)는 배열에 더하기다."""
    b = before.rstrip()
    if not b:
        return True
    local_vars = local_vars | _ruby_assigned(before)  # 같은 줄 앞에서 대입한 이름도 지역 변수다(`files = []; files <<x`)
    if b != before:  # `<<` 앞에 공백이 있음
        if b[-1] in "=(,[{:?|&!+-*/%<>~^;":
            return True
        m = re.search(r"(\.)?([A-Za-z_]\w*[?!]?)$", b)
        if not m:
            return False  # `)`, `]`, `}`, 따옴표, 숫자 같은 값 뒤
        word = m.group(2)
        if not m.group(1) and b[:m.start()].endswith(("@", "$")):
            return False  # `@files <<x`, `@@all <<x`, `$list <<x`: 인스턴스, 클래스, 전역 변수는 값이라 더하기다
        if word in RUBY_KEYWORDS:
            return True
        if m.group(1):
            return True  # `s.foo <<X`: 메서드 호출의 인자
        if word[0].isupper():
            return False  # 상수는 값이다
        return word not in local_vars  # 지역 변수면 더하기, 아니면 메서드 호출의 인자
    return b[-1] in "=(,[{:?|&!+-*/%<>~^;"  # `a<<b`처럼 붙여 쓴 값 뒤는 더하기


# YAML 값이 시작하는 자리: 줄 처음, `- ` 뒤, `key: ` 바로 뒤, 흐름 표기 `[`, `{`, `,` 바로 뒤(그 뒤의 `key: `도 같다).
# 앞에 글자가 더 있으면 값의 중간이다. 키는 따옴표 없는 키와 따옴표 키(`"description":`, `'name':`) 모두 받고,
# 값 앞의 태그(`!!str`)와 앵커(`&a`)를 건너뛴다 (desk-ios #107 Damon 리뷰).
# 따옴표 키 안의 이스케이프(`"a\"b"`, `"\u0064"`)는 백슬래시 하나로 시작한다. 흐름 맵의 따옴표 키는 `{"k":"v"}`처럼
# `:` 뒤에 공백 없이 값이 올 수 있다. 따옴표 없는 키에는 공백 뒤가 아닌 `#`과 따옴표가 들어갈 수 있다(`a#b`, `it's`)
# (chat-ios #1891, auth-ios #234, uikit-ios #1535, ai-agent-ios #1077, #1078, sendbird-ios-distribution #151, desk-ios #107 Damon 리뷰).
_YAML_KEY = r"(?:\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|[^'\"#\s{}\[\],](?:[^:#\n]|(?<=\S)#|:(?=\S))*?)"
YAML_VALUE_START = re.compile(r"(?:\s*(?:-\s+)*|.*[\[{,]\s*)"
                              r"(?:" + _YAML_KEY + r"\s*:(?:\s+|(?<=[\"']:))(?:-\s+)*)?"
                              r"(?:[!&]\S*\s+)*")


def script_comment_lines(path, lines):
    """.swift가 아닌 파일에서 줄마다 억제 주석만 남긴다. 문자열 안의 글자는 주석으로 보지 않는다.
    xcconfig는 //부터, 나머지(yml, sh, py, podspec)는 줄 처음이나 공백 뒤의 #부터 주석이다.
    주석이 crash-rule:ignore로 시작할 때만 억제 주석이다. 설명 주석이 문장 중간에 이 이름을 적은 것은 억제가 아니다
    (예: sync가 넣는 workflow 머리말의 「이유 없는 crash-rule:ignore(IGNORE-00)」).
    여러 줄에 걸친 문자열은 줄을 넘어 이어서 본다. Python의 세 따옴표, sh와 podspec의 따옴표와 heredoc, YAML의 따옴표다.
    YAML 블록 문자열(`key: |`) 안의 억제 주석은 바로 아래 줄이 같은 블록일 때만 인정한다.
    workflow의 `run: |` 안 셸 주석은 같은 블록의 명령을 끄지만, 블록 밖의 다음 키는 끄지 못한다."""
    if path.endswith(".py"):
        py = _python_comment_lines(lines)
        if py is not None:
            return py
    if path.endswith(".xcconfig"):
        kind = "xcconfig"
    elif path.endswith(".py"):
        kind = "py"
    elif path.endswith((".yml", ".yaml")):
        kind = "yaml"
    else:
        kind = "sh"
    ruby = path.endswith((".podspec", ".rb"))
    local_vars = set()  # Ruby: 지금까지 대입한 지역 변수와 블록, 메서드 인자 이름
    scopes = []         # Ruby: def, class, module에 들어가기 전의 (들여쓰기, 지역 변수). 같은 들여쓰기의 end에서 돌아간다
    pct = None  # Ruby 퍼센트 문자열 `%q(…)`, `%w[…]`: (여는 글자, 닫는 글자, 깊이). 여러 줄로 이어진다
    out = []
    block_of = [None] * len(lines)  # YAML 블록 문자열 안의 줄이면 그 블록을 연 줄 번호
    q = None        # 줄을 넘어 이어질 수 있는 여는 따옴표 (세 따옴표 포함)
    heredoc = None  # (끝 표시, 앞 공백 허용 여부)
    block = None    # (블록을 연 줄의 들여쓰기, 그 줄 번호)
    arith = 0       # 셸 산술식 `((` 안의 괄호 깊이. 여러 줄에 걸친 식도 있어 줄을 넘어 이어간다
    for n, l in enumerate(lines):
        if heredoc:
            end, loose = heredoc
            if (l.strip() if loose else l.rstrip("\r")) == end:
                heredoc = None
            out.append("")
            continue
        if block is not None:
            if not l.strip() or len(l) - len(l.lstrip()) > block[0]:
                block_of[n] = block[1]
            else:
                block = None
        in_block = block_of[n] is not None
        new_scope = None
        if ruby and q is None and pct is None:
            # def, class, module 본문은 바깥 지역 변수를 보지 못하는 새 범위다. 앞 메서드의 `payload = []`가
            # 다른 메서드의 `payload <<DOC`를 더하기로 만들지 않는다 (ai-agent-ios #1078 Kai 리뷰).
            # 한 줄로 끝나는 메서드(`def reset; end # helper`)인지는 줄 끝 주석을 뗀 코드로 아래에서 정한다.
            sm = re.match(r"(\s*)(?:(?:private|protected|public)\s+)?(?:def|class|module)\b", l)
            em = re.match(r"(\s*)end\b", l)
            if sm:
                new_scope = (len(sm.group(1)), local_vars)
                local_vars = set()
            elif em and scopes and scopes[-1][0] == len(em.group(1)):
                local_vars = scopes.pop()[1]
        i, cut, pending = 0, "", None
        while i < len(l):
            c = l[i]
            if pct:
                o, cl, depth = pct
                if c == "\\":
                    i += 2
                    continue
                if c == o and o != cl:
                    pct = (o, cl, depth + 1)
                elif c == cl:
                    pct = None if depth == 1 else (o, cl, depth - 1)
                i += 1
                continue
            if q:
                if len(q) == 3:
                    if l.startswith(q, i):
                        q = None
                        i += 3
                        continue
                    if c == "\\":
                        i += 1
                elif c == "\\" and (q in ('"', "$'") or kind == "py" or ruby):
                    i += 1  # sh의 '…' 안에서는 \가 이스케이프가 아니다. sh의 $'…'와 Python, Ruby의 '…' 안에서는 이스케이프다
                elif kind == "yaml" and q == "'" and l.startswith("''", i):
                    i += 1
                elif c == q[-1]:
                    q = None
                i += 1
                continue
            if c == "\\" and kind == "sh":
                i += 2  # 따옴표 밖의 `It\'s`는 이스케이프한 글자라 문자열을 열지 않는다
                continue
            if kind == "sh" and not ruby and l.startswith("$'", i):
                q = "$'"  # 셸의 ANSI-C 문자열 `$'It\'s'`는 안에서 \가 이스케이프다
                i += 2
                continue
            if kind == "py" and (l.startswith('"' * 3, i) or l.startswith("'" * 3, i)):
                q = l[i:i + 3]
                i += 3
                continue
            if c in "'\"" and not (kind == "yaml" and not in_block and not YAML_VALUE_START.fullmatch(l[:i])):
                # YAML에서 따옴표는 값의 첫 글자일 때만 문자열을 연다. `it's`나 `name: rock 'n roll`의 따옴표는 그냥 글자다.
                q = c
            elif ruby and c == "%" and (pm := re.match(r"%([qQwWiI]?)([^\w\s])", l[i:])) and (
                    pm.group(1) or (pm.group(2) in "([{<" and _ruby_heredoc_here(l[:i], local_vars))):
                # `%q(…)`, `%w[…]`는 문자열이다. 글자 없는 `%(…)`는 값 자리에서만 문자열이고, `a % (b)`는 나머지 연산이다.
                o = pm.group(2)
                pct = (o, {"(": ")", "[": "]", "{": "}", "<": ">"}.get(o, o), 1)
                i += len(pm.group(0))
                continue
            elif (kind == "xcconfig" and l.startswith("//", i)) or (
                    kind != "xcconfig" and c == "#" and (ruby or i == 0 or l[i - 1] in " \t"
                                                         or (kind == "sh" and l[i - 1] in ";&|()<>"))):
                # Ruby는 문자열 밖의 #이면 어디서든 주석이다(`'1.0'# …`). YAML은 줄 처음이나 공백 뒤의 #만 주석이다.
                # 셸은 단어 처음의 #이 주석이다. 공백 뒤와 함께 `;`, `&`, `|`, `(`, `)`, `<`, `>` 바로 뒤도 단어 처음이다(`echo ok;# …`).
                # `${#v}`, `$#`, `16#ff`의 #은 단어 중간이라 주석이 아니다.
                cut = l[i:]
                break
            elif kind == "sh" and not ruby and not arith and l.startswith("((", i):
                arith = 2  # 셸 산술식 `$((1 << bits))`, `(( a <<= 1 ))` 안의 <<는 비트 이동이다
                i += 2
                continue
            elif arith and c in "()":
                arith += 1 if c == "(" else -1  # `$(( (1 + (2)) << bits ))`처럼 안쪽 괄호도 센다
                i += 1
                continue
            elif kind == "sh" and not arith and pending is None and l.startswith("<<", i) and (i == 0 or l[i - 1] != "<"):
                # podspec(Ruby): `<<~`와 `<<-` 뒤에 붙여 쓴 이름은 언제나 heredoc이다(`<<~description`, `<<~"release-notes"`).
                # 기호 없는 `<<name`은 _ruby_heredoc_here가 자리를 보고 정한다. `<<` 뒤에 공백이 있으면(`list << item`) 언제나 더하기다.
                # 따옴표로 감싼 이름에는 `-` 같은 글자도 올 수 있다.
                if ruby:
                    m = re.match(r"<<([-~]?)(?:(['\"])(.+?)\2|()([A-Za-z_]\w*))", l[i:])
                    if m and not m.group(1) and not _ruby_heredoc_here(l[:i], local_vars):
                        m = None
                else:
                    # 셸의 구분자: `<<EOF`, `<<-EOF`, `<< EOF`, `<<'EOF'`, `<<"EOF"`, `<<\EOF`(백슬래시도 따옴표처럼 본문을 그대로 둔다)
                    m = re.match(r"<<(-?)[ \t]*\\?(?:(['\"])(.+?)\2|()([A-Za-z_][\w.-]*))", l[i:])
                if m:
                    pending = (m.group(3) or m.group(5), bool(m.group(1)))
                    i += len(m.group(0))
                    continue
            i += 1
        if kind == "xcconfig" or in_block or (kind == "py" and q and len(q) == 1):
            q = None  # 한 줄 문자열이나 블록 안의 따옴표는 줄 끝에서 끝난다
        heredoc = pending
        if ruby:
            code_part = l[:len(l) - len(cut)] if cut else l
            local_vars.update(_ruby_assigned(code_part))
            if new_scope is not None:
                if re.search(r"\bend\s*$", code_part):
                    local_vars = new_scope[1]  # 같은 줄에서 끝난 메서드: 바깥 범위로 돌아간다
                else:
                    scopes.append(new_scope)
        out.append(cut if re.match(r"(#|//)\s*crash-rule:ignore\b", cut) else "")
        if kind == "yaml" and block is None and not q:
            code = (l[:len(l) - len(cut)] if cut else l).rstrip()
            # 블록 표시 앞의 태그와 앵커(`key: !!str |`, `key: &a |`)는 건너뛴다 (chat-ios #1891 Damon 리뷰)
            if re.search(r"(:|^\s*-)\s*([!&]\S*\s+)*[|>][1-9+-]{0,2}$", code):
                block = (len(l) - len(l.lstrip()), n)
    for n, start in enumerate(block_of):
        if start is not None and out[n] and (n + 1 >= len(lines) or block_of[n + 1] != start):
            out[n] = ""  # 블록 밖의 다음 줄은 다른 문서(YAML 키)라 끄지 못한다
    return out


def directive_lines(path, text, lines):
    """억제 주석을 읽을 줄 목록. 실제 주석 안의 글자만 본다. 문자열 안의 같은 글자로는 끄지 못한다."""
    if "crash-rule:ignore" not in text:
        return lines
    return comment_lines(lines) if path.endswith(".swift") else script_comment_lines(path, lines)


def suppressed(lines, n, rid):
    """lines는 directive_lines의 결과다."""
    for j in (n - 1, n - 2):
        if 0 <= j < len(lines):
            ids, _ = ignore_ids(lines[j])
            if ids and rid in ids:
                return True
    return False


def _git_path(p):
    """git diff 머리줄의 경로. 공백이 있는 경로 뒤에 붙는 탭을 떼고, 따옴표로 감싼 경로(C 이스케이프)를 푼다."""
    p = p.rstrip("\n")
    if p.endswith("\t"):
        p = p[:-1]
    if len(p) >= 2 and p[0] == '"' and p[-1] == '"':
        p = p[1:-1].encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
    return p


def _line_count(root, f):
    try:
        return sum(1 for _ in io.StringIO(read_source(os.path.join(root, f))))
    except OSError:
        return 0


_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def _utf16_lines(root, old_ref, old_path, f, worktree, added, touched):
    """UTF-16 파일이면 git의 hunk 줄 번호 대신 글자로 바꾼 두 판을 비교해 added와 touched[f]를 다시 채운다.
    git은 0x0A 바이트마다 줄을 나누는데, UTF-16에서는 한글이나 한자의 바이트에도 0x0A가 들어 있어(「갊」 U+AC0A 등)
    줄 번호가 밀린다 (ios-toolbox #34 Kai 리뷰). UTF-16이 아니면 아무것도 하지 않는다."""
    if worktree:
        try:
            with open(os.path.join(root, f), "rb") as fh:
                new_b = fh.read()
        except OSError:
            return
    else:
        r = subprocess.run(["git", "-C", root, "show", f"HEAD:{f}"], capture_output=True)
        if r.returncode:
            return
        new_b = r.stdout
    r = subprocess.run(["git", "-C", root, "show", f"{old_ref}:{old_path}"], capture_output=True)
    old_b = r.stdout if r.returncode == 0 else b""
    if new_b[:2] not in _UTF16_BOMS and old_b[:2] not in _UTF16_BOMS:
        return
    old, new = decode_source(old_b).split("\n"), decode_source(new_b).split("\n")
    if not old_b:
        old = []
    a, t = set(), set()
    # git -U0의 hunk와 같은 뜻으로 채운다: 바뀐 줄은 added와 touched, 줄만 지운 자리는 그 앞뒤 줄을 touched
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            a.update(range(j1 + 1, j2 + 1))
        elif tag == "delete":
            t.update((j1, j1 + 1))
    added[f], touched[f] = a, t | a


def diff_lines(root, base, exts=(".swift",), worktree=False, whole_if=None, gone=None, entered=None):
    """base에서 갈라진 뒤 바뀐 줄. (added, touched) 두 dict를 돌려준다. 키는 파일, 값은 줄 번호(1부터) 집합.

    added   새로 들어오거나 바뀐 줄.
    touched added에 지운 자리를 더한 것. 줄만 지운 hunk(+N,0)는 N줄 뒤를 지웠다는 뜻이라 N과 N+1을 넣는다.
    worktree=True면 커밋하지 않은 변경과 추적하지 않는 새 파일까지 넣는다.
    whole_if(원래 경로, 옮긴 경로)가 참인 이동은 옮긴 파일 전체를 바뀐 줄로 본다. 내용이 같은 이동은 hunk가 없어
    그대로 두면 검사에서 빠진다. SDK 안에서 옮긴 파일까지 전체로 보면 기준 목록의 기존 위반이 새 위반으로 나와서 나눈다.
    gone에 리스트를 주면 지운 파일은 (경로, None), 옮긴 파일은 (원래 경로, 옮긴 경로)로 채운다.
    entered에 dict를 주면 whole_if가 참인 이동을 전체로 넓히지 않고 {옮긴 경로: 원래 경로}로 적기만 한다. 전체로 볼 규칙은
    부르는 쪽이 정한다(새로 범위에 든 규칙만).
    """
    pats = [f"*{e}" for e in exts]
    # --text: `-diff` 속성 등으로 git이 바이너리로 보는 파일도 줄 단위 diff를 낸다. 없으면 hunk 없이 빠진다 (2026-12-10 Codex 리뷰).
    if worktree:
        mb = subprocess.run(["git", "-C", root, "merge-base", base, "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        cmd = ["git", "-C", root, "-c", "core.quotePath=false", "diff", "--text", "-U0", mb, "--"] + pats
    else:
        cmd = ["git", "-C", root, "-c", "core.quotePath=false", "diff", "--text", "-U0", f"{base}...HEAD", "--"] + pats
    # --text는 인코딩을 바꾸지 않아 UTF-16 파일의 바이트가 그대로 나온다. 파일을 읽을 때처럼 못 읽는 바이트는 버린다.
    # 엄격하게 읽으면 그런 파일 하나에 검사 전체가 예외로 끝난다 (ios-toolbox #34 Codex 리뷰).
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore", check=True).stdout
    added, touched, cur, src, minus = {}, {}, None, None, None
    renamed, whole = {}, set()
    for l in out.split("\n"):
        if l.startswith("rename from "):
            src = _git_path(l[len("rename from "):])
        elif l.startswith("rename to ") and src is not None:
            dst = _git_path(l[len("rename to "):])
            renamed[dst] = src
            if gone is not None:
                gone.append((src, dst))
            if whole_if and whole_if(src, dst):
                if entered is not None:
                    entered[dst] = src
                    added.setdefault(dst, set()); touched.setdefault(dst, set())
                else:
                    added[dst] = set(range(1, _line_count(root, dst) + 1)); touched[dst] = set(added[dst])
                    whole.add(dst)
            src = None
        if l.startswith("--- "):
            minus = _git_path(l[4:])
        if l.startswith("+++ "):
            p = _git_path(l[4:])
            if p == "/dev/null" and gone is not None and minus and minus.startswith("a/"):
                gone.append((minus[2:], None))
            cur = p[2:] if p.startswith("b/") else None
            if cur:
                added.setdefault(cur, set()); touched.setdefault(cur, set())
        m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", l)
        if m and cur:
            s, c = int(m.group(1)), int(m.group(2) or 1)
            if c:
                added[cur].update(range(s, s + c)); touched[cur].update(range(s, s + c))
            else:
                touched[cur].update((s, s + 1))
    old_ref = mb if worktree else subprocess.run(["git", "-C", root, "merge-base", base, "HEAD"],
                                                 capture_output=True, text=True, check=True).stdout.strip()
    for f in sorted(set(added) - whole):
        _utf16_lines(root, old_ref, renamed.get(f, f), f, worktree, added, touched)
    if worktree:
        # -z: 특수 문자가 든 경로를 따옴표로 감싸지 않고 그대로 받는다
        new = subprocess.run(["git", "-C", root, "ls-files", "-z", "--others", "--exclude-standard", "--"] + pats,
                             capture_output=True, text=True, check=True).stdout.split("\0")
        for f in filter(None, new):
            n = _line_count(root, f)
            added[f] = set(range(1, n + 1)); touched[f] = set(added[f])
    return added, touched


def _msg_key(msg):
    """base 비교용 메시지. 줄 번호(`선언 12행`, `30줄`)는 위아래 줄이 바뀌면 달라지므로 뺀다.
    변수 이름의 숫자는 남긴다. cache1과 cache2의 경고를 같은 경고로 보면 안 된다 (ai-agent-ios #1078, uikit-ios #1535 Damon 리뷰)."""
    return re.sub(r"\d+(?=\s*(?:행|줄))", "", msg)


def scope_filter(root, touched, base=None, rules=(), hits=None):
    """diff 모드에서 위반을 볼지 정하는 함수. 걸린 줄이 바뀌었거나, 그 줄을 감싼 함수 안이 바뀌거나 지워졌으면 본다.
    .swift가 아닌 파일은 파일이 바뀌었으면 모두 본다(ABI-03처럼 파일 전체의 조건을 보는 규칙).
    위반이 기대는 다른 줄(also, 예: 쓰기 경고의 변수 선언과 윗줄)만 바뀐 경우에는 base에 같은 위반이 없을 때만 본다.
    선언 윗줄의 `@InternalAtomic`을 주석으로 바꾼 PR은 잡고, 윗줄의 주석만 고친 PR은 기존 경고를 새로 내지 않는다.
    hits(지금 head의 위반 전체)를 주면 base와 횟수로 비교한다. 같은 글자의 위반이 base보다 많아지면 늘어난 것이 있다는 뜻이다."""
    spans = {}
    by_id = {r["id"]: r for r in rules}
    mb = []
    old = {}
    cur = {}

    def in_base(h):
        if base is None or h["rule"] not in by_id:
            return False
        if not mb:
            r = subprocess.run(["git", "-C", root, "merge-base", base, "HEAD"], capture_output=True, text=True)
            mb.append(r.stdout.strip() if r.returncode == 0 else "")
        key = (h["file"], h["rule"])
        if key not in old:
            texts = collections.Counter()
            if mb[0]:
                r = subprocess.run(["git", "-C", root, "show", f"{mb[0]}:{h['file']}"], capture_output=True)
                if r.returncode == 0:
                    old_text = decode_source(r.stdout)
                    lines = old_text.split("\n")
                    code = _cached_strip(os.path.join(root, h["file"]), old_text, lines) if h["file"].endswith(".swift") else lines
                    notes = directive_lines(h["file"], old_text, lines)
                    for n, msg, *_ in run_rule(by_id[h["rule"]], h["file"], old_text, lines, code, root):
                        # base에서 억제 주석으로 꺼 둔 위반은 base에 없던 것으로 본다
                        if 0 < n <= len(lines) and not suppressed(notes, n, h["rule"]):
                            texts[(lines[n - 1].strip(), _msg_key(msg))] += 1
            old[key] = texts
            cur[key] = collections.Counter((x["text"].strip(), _msg_key(x["message"])) for x in hits or ()
                                           if (x["file"], x["rule"]) == key)
        # 줄 글자와 함께 메시지(변수 이름)도 비교한다. `a.removeAll(); b.removeAll()`에서 base에 a의 경고만 있었으면
        # b의 보호를 지워 생긴 b의 경고는 base에 없던 경고다 (auth-ios #234, uikit-ios #1535, chat-ios #1891 리뷰).
        # 두 타입에 같은 이름과 같은 쓰기 줄이 있으면 글자가 같아서, 횟수가 base보다 늘었는지로 본다 (chat-ios #1891, uikit-ios #1535 Kai 리뷰).
        k = (h["text"].strip(), _msg_key(h["message"]))
        if hits is None:
            return old[key][k] > 0
        return cur[key][k] <= old[key][k]

    def funcs(f):
        if f not in spans:
            try:
                text = read_source(os.path.join(root, f))
            except OSError:
                text = ""
            lines = text.split("\n")
            spans[f] = functions(_cached_strip(os.path.join(root, f), text, lines))
        return spans[f]

    def keep(h):
        t = touched.get(h["file"])
        if t is None:
            return False
        if not h["file"].endswith(".swift") or h["line"] in t:
            return True
        fn = enclosing_function(None, h["line"], funcs(h["file"]))
        if fn and any(fn[1] <= x <= fn[2] for x in t):
            return True
        # 위반이 기대는 다른 줄(예: 쓰기 경고의 변수 선언)이나, 억제 주석이 놓이는 바로 윗줄이 바뀌었으면
        # base에 없던 위반일 때 본다. 윗줄의 억제 주석을 일반 주석으로 바꾸면 base에서 꺼 두었던 위반이 다시 켜진다
        # (ai-agent-ios #1077 Codex 리뷰).
        return any(x in t for x in (*h.get("also", ()), h["line"] - 1)) and not in_base(h)
    return keep


def ignore_hits(root, changed, known):
    """바뀐 줄에 새로 들어온 억제 주석. 이유가 없거나 모르는 규칙 id면 error."""
    out = []
    for f, ls in changed.items():
        try:
            lines = read_source(os.path.join(root, f)).split("\n")
        except OSError:
            continue
        notes = directive_lines(f, "\n".join(lines), lines)
        for n in sorted(ls):
            if not 0 < n <= len(lines):
                continue
            if "crash-rule:ignore" not in notes[n - 1]:
                continue
            t = lines[n - 1]
            ids, reason = ignore_ids(notes[n - 1])
            unknown = sorted(i for i in (ids or ()) if i not in known)
            if ids and not unknown and len(reason) >= 4:
                out.append({"rule": "IGNORE-01", "level": "warning", "file": f, "line": n, "text": t,
                            "message": f"크래시 규칙 {', '.join(sorted(ids))}을 끄는 주석을 새로 넣었습니다. 이유: {reason}"})
            elif unknown:
                out.append({"rule": "IGNORE-00", "level": "error", "file": f, "line": n, "text": t,
                            "message": f"crash-rule:ignore에 없는 규칙 id가 있습니다: {', '.join(unknown)}. scan.py --list로 id를 확인해 주세요."})
            else:
                out.append({"rule": "IGNORE-00", "level": "error", "file": f, "line": n, "text": t,
                            "message": "crash-rule:ignore에는 규칙 id와 이유를 함께 적어야 합니다. 예: // crash-rule:ignore INPUT-10 count가 항상 1 이상"})
    return out


def load_baseline(path):
    """기준 목록을 지문별 횟수로 읽는다. 예전 형식(지문 문자열 목록)은 지문마다 1번으로 센다."""
    c = collections.Counter()
    for e in json.load(open(path)):
        if isinstance(e, str):
            c[e] += 1
        else:
            c[e["fp"]] += int(e.get("count", 1))
    return c


def baseline_text(hits):
    """기준 목록 파일 내용. 한 줄에 지문 하나라서 diff에서 어느 규칙과 파일이 늘고 줄었는지 바로 보인다."""
    by = {}
    for h in hits:
        e = by.setdefault(h["fp"], {"fp": h["fp"], "rule": h["rule"], "file": h["file"], "count": 0})
        e["count"] += 1
    rows = sorted(by.values(), key=lambda e: (e["file"], e["rule"], e["fp"]))
    return "[\n" + ",\n".join(json.dumps(e, ensure_ascii=False) for e in rows) + "\n]\n"


def subtract_baseline(hits, base, prefer=lambda h: True):
    """기준 목록의 횟수만큼 지우고 남은 것. 같은 지문이 횟수보다 많으면 늘어난 만큼을 새 위반으로 남긴다.
    남길 것은 prefer(h)가 참인 것(바뀐 범위 안)부터 고른다."""
    by = collections.defaultdict(list)
    for h in hits:
        by[h["fp"]].append(h)
    out = []
    for fp, hs in by.items():
        extra = len(hs) - base.get(fp, 0)
        if extra > 0:
            out += sorted(hs, key=lambda h: (not prefer(h), h["line"]))[:extra]
    return sorted(out, key=lambda h: (h["file"], h["line"], h["rule"]))


def _past_paths(root, path):
    """path가 이름을 바꾸기 전에 쓰던 경로들. CI는 fetch-depth: 0으로 받으므로 기록 전체에서 찾는다.
    -z로 받는다. 줄 단위로 받으면 git이 비ASCII나 특수 문자가 든 경로를 따옴표와 8진수 escape로 감싸, 그 글자로 계산한
    지문이 옛 지문과 맞지 않는다 (auth-ios #247 Codex 리뷰)."""
    r = subprocess.run(["git", "-C", root, "log", "-z", "--follow", "--name-only", "--format=", "--", path],
                       capture_output=True, text=True, encoding="utf-8", errors="surrogateescape")
    return {p.strip("\n") for p in r.stdout.split("\0") if p.strip("\n") and p.strip("\n") != path}


def renamed_fingerprints(root, rules, old_entries, new_entries, moves=None):
    """base에서 빠진 항목과 새로 든 항목 가운데, 같은 코드인데 파일 이름만 바뀌어 지문이 달라진 짝. 새 지문별로 교체로 확인된 횟수를 준다.
    파일 이름을 바꾼 PR이 기준 목록의 경로만 고치고 지문을 그대로 두면, 나중에 지문을 다시 계산하는 PR이 새 위반으로 막힌다
    (ai-agent-ios #1097, #1117). 새 지문의 위반을 옛 경로로 계산했을 때 빠진 지문과 같고, 규칙과 횟수가 같고,
    moves는 diff가 찾은 {옮긴 경로: 원래 경로}다. --worktree로 커밋 전 이름 바뀜을 볼 때는 새 경로가 git 기록에 없어서
    git log --follow만으로는 예전 경로를 못 찾는다 (ios-toolbox #37 Kai 리뷰).
    지금 코드에서 새 지문이 그 횟수만큼 나오고 빠진 지문은 더 나오지 않을 때만 교체로 본다. 옛 위반을 고치고 다른 위반을 넣은 경우는 줄 내용이 달라 맞지 않는다."""
    old_fps = {e["fp"] for e in old_entries if isinstance(e, dict)}
    new_fps = {e["fp"] for e in new_entries if isinstance(e, dict)}
    removed = [e for e in old_entries if isinstance(e, dict) and e["fp"] not in new_fps]
    added = [e for e in new_entries if isinstance(e, dict) and e["fp"] not in old_fps]
    if not removed or not added:
        return collections.Counter()
    used, out, cache = set(), collections.Counter(), {}

    def hits_in(f):
        if f not in cache:
            cache[f] = scan(root, rules, {f})
        return cache[f]

    for a in added:
        f = a["file"]
        hs = [h for h in hits_in(f) if h["fp"] == a["fp"]]
        count = int(a.get("count", 1))
        if len(hs) != count:
            continue
        past = _past_paths(root, f)
        src = (moves or {}).get(f)
        if src:
            past |= {src} | _past_paths(root, src)
        for i, e in enumerate(removed):
            if i in used or e["rule"] != a["rule"] or int(e.get("count", 1)) != count:
                continue
            if e["file"] != f and e["file"] not in past:
                continue
            # 빠진 지문이 아직 코드에 있으면 교체가 아니다. 예전 이름을 새 파일이 다시 쓰고 있으면 그 파일의 위반을 빼고
            # 새 위반을 넣는 바꿔치기가 된다 (ios-toolbox #37 Codex 리뷰).
            if any(h["fp"] == e["fp"] for g in {e["file"], *past} for h in hits_in(g)):
                continue
            if any(all(fingerprint({**h, "file": p}) == e["fp"] for h in hs) for p in past):
                used.add(i)
                # 같은 지문 항목이 여럿이어도 지금 코드에 있는 횟수까지만 교체로 본다 (ios-toolbox #37 Kai 리뷰)
                out[a["fp"]] = min(len(hs), out[a["fp"]] + count)
                break
    return out


def baseline_growth(root, base, path, rules, moves=None):
    """base 브랜치의 기준 목록보다 지문이나 횟수가 늘었는지. 새 위반을 기준 목록에 넣어 CI를 통과시키는 것을 막는다.
    파일 이름만 바뀌어 다시 계산한 지문은 늘어난 것으로 세지 않는다(renamed_fingerprints)."""
    r = subprocess.run(["git", "-C", root, "show", f"{base}:{path}"], capture_output=True, text=True)
    if r.returncode != 0:
        return []          # base에 기준 목록이 없으면 처음 넣는 PR이다
    old_entries = json.loads(r.stdout)
    tmp = collections.Counter()
    for e in old_entries:
        tmp[e if isinstance(e, str) else e["fp"]] += 1 if isinstance(e, str) else int(e.get("count", 1))
    new = load_baseline(os.path.join(root, path))
    added = sum(max(0, v - tmp.get(fp, 0)) for fp, v in new.items())
    if added:
        moved = renamed_fingerprints(root, rules, old_entries, json.load(open(os.path.join(root, path))), moves)
        added = sum(max(0, v - tmp.get(fp, 0) - moved[fp]) for fp, v in new.items())
    if not added:
        return []
    return [{"rule": "BASELINE-00", "level": "error", "file": path, "line": 1, "text": "",
             "message": f"기준 목록에 위반 {added}건이 새로 들어왔습니다. 새 위반은 기준 목록에 넣지 말고 코드를 고치거나 crash-rule:ignore에 이유를 적어 주세요."}]


def gone_hits(root, rules, gone):
    """지우거나 검사 범위 밖으로 옮긴 파일에 대한 규칙(`gone`이 있는 규칙)의 경고. 파일이 없어 scan()으로는 볼 수 없다."""
    hits = []
    for r in rules:
        if "gone" not in r:
            continue
        for src, dst in gone:
            if not rule_covers(r, src) or (dst is not None and rule_covers(r, dst)):
                continue
            remaining = [p for p in iter_files(root, rule_exts(r)) if rule_covers(r, p)]
            for n, msg in r["gone"](root, src, remaining):
                h = {"rule": r["id"], "type": r["type"], "level": r["level"], "file": src, "line": n, "text": "",
                     "message": msg}
                h["fp"] = fingerprint(h)
                hits.append(h)
    return hits


def fingerprint(h):
    key = f'|{h["key"]}' if h.get("key") else ""
    return hashlib.sha1(f'{h["rule"]}|{h["file"]}|{h["text"].strip()}{key}'.encode()).hexdigest()[:16]


def scan(root, rules, only_files=None):
    hits = []
    exts = tuple(sorted({e for r in rules for e in rule_exts(r)}))
    if only_files is not None and len(only_files) <= 50:
        # 파일 몇 개만 볼 때(훅, PR diff)는 저장소 전체를 돌지 않는다
        paths = sorted(p for p in only_files if p.endswith(exts) and os.path.isfile(os.path.join(root, p)))
    else:
        paths = iter_files(root, exts)
    for path in paths:
        if only_files is not None and path not in only_files:
            continue
        try:
            text = read_source(os.path.join(root, path))
        except OSError:
            continue
        lines = text.split("\n")
        code = _cached_strip(os.path.join(root, path), text, lines) if path.endswith(".swift") else lines
        notes = directive_lines(path, text, lines)
        for r in rules:
            # check는 (줄, 메시지)나 (줄, 메시지, 기대는 다른 줄들)이나 (줄, 메시지, 기대는 다른 줄들, 구분 키)를 낸다.
            # 구분 키는 줄 글자가 같아도 다른 위반(예: 두 타입의 같은 이름 static var)을 기준 목록에서 나누는 값이다.
            for n, msg, *rest in run_rule(r, path, text, lines, code, root):
                also = rest[0] if rest else ()
                key = rest[1] if len(rest) > 1 else None
                if suppressed(notes, n, r["id"]):
                    continue
                h = {"rule": r["id"], "type": r["type"], "level": r["level"], "file": path, "line": n,
                     "text": lines[n - 1] if 0 < n <= len(lines) else "", "message": msg}
                if also:
                    h["also"] = sorted(also)
                if key:
                    h["key"] = key
                h["fp"] = fingerprint(h)
                hits.append(h)
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--diff")
    ap.add_argument("--baseline")
    ap.add_argument("--write-baseline")
    ap.add_argument("--rules", help="쉼표로 구분한 규칙 id나 접두어")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--files", help="쉼표로 구분한 root 기준 상대 경로. 이 파일만 검사")
    # 이름에 쉼표가 든 파일은 --files로 넘길 수 없어서 한 파일씩 받는 옵션을 둔다(훅이 씀, 2026-12-10 Codex 리뷰)
    ap.add_argument("--file", action="append", default=[], help="root 기준 상대 경로 하나. 여러 번 줄 수 있음")
    ap.add_argument("--worktree", action="store_true", help="--diff와 함께. 커밋 안 한 변경과 새 파일까지 검사")
    ap.add_argument("--guard-baseline", help="--diff와 함께. 이 경로의 기준 목록이 base보다 늘었으면 실패")
    a = ap.parse_args()
    rules = load_rules()
    known = {r["id"] for r in rules}
    if a.rules:
        want = a.rules.split(",")
        rules = [r for r in rules if any(r["id"] == w or r["id"].startswith(w) for w in want)]
    if a.list:
        for r in rules:
            print(f'{r["id"]:<12} {r["level"]:<8} {r["title"]}')
        return
    exts = tuple(sorted({e for r in rules for e in rule_exts(r)}))
    # 검사 밖(Tests/ 등)에서 어떤 규칙의 범위로 옮겨 온 파일은 전체를 검사한다
    entering = lambda src, dst: any(rule_covers(r, dst) and not rule_covers(r, src) for r in rules)
    gone, entered = [], {}
    added, touched = diff_lines(a.root, a.diff, exts, a.worktree, entering, gone, entered) if a.diff else (None, None)
    only = set(touched) if touched is not None else None
    if a.files or a.file:
        want = {os.path.normpath(f) for f in (a.files or "").split(",") + a.file if f}
        only = want if only is None else (only & want)
    hits = scan(a.root, rules, only)
    if a.write_baseline:
        open(a.write_baseline, "w").write(baseline_text(hits))
        print(f"기준 목록에 {len(hits)}건을 적었습니다: {a.write_baseline}")
        return
    keep = scope_filter(a.root, touched, a.diff, rules, hits) if touched is not None else None
    if keep and entered:
        # 이름 때문에 범위에 새로 든 규칙만 옮긴 파일 전체를 본다. 다른 규칙까지 넓히면 경로가 바뀐 기준 목록의
        # 위반이 새로 나온다 (2026-12-10 Codex 리뷰).
        by_id, hunk_keep = {r["id"]: r for r in rules}, keep

        def keep(h):
            src, r = entered.get(h["file"]), by_id.get(h["rule"])
            if src is not None and r and rule_covers(r, h["file"]) and not rule_covers(r, src):
                return True
            return hunk_keep(h)
    if a.baseline:
        hits = subtract_baseline(hits, load_baseline(a.baseline), keep or (lambda h: True))
    if keep:
        hits = [h for h in hits if keep(h)]
    hits += gone_hits(a.root, rules, gone)
    if added is not None:
        # 검사하는 모든 확장자를 본다. yml, sh, xcconfig의 억제 주석도 규칙을 끄기 때문이다.
        # 범위에 새로 든 이동 파일의 억제 주석은 이제부터 규칙을 끄므로 파일 전체를 새 주석으로 본다
        hits += ignore_hits(a.root, {**added, **{f: set(range(1, _line_count(a.root, f) + 1)) for f in entered}}, known)
    if a.guard_baseline and a.diff:
        hits += baseline_growth(a.root, a.diff, a.guard_baseline, rules, {dst: src for src, dst in gone if dst})
    if a.json:
        print(json.dumps(hits, ensure_ascii=False, indent=1))
    else:
        for h in hits:
            # GitHub Actions 주석 형식
            kind = "error" if h["level"] == "error" else "warning"
            print(f'::{kind} file={h["file"]},line={h["line"]},title={h["rule"]}::{h["message"]}')
        print(f"{len(hits)}건", file=sys.stderr)
    sys.exit(1 if any(h["level"] == "error" for h in hits) else 0)


if __name__ == "__main__":
    main()
