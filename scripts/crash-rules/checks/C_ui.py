# -*- coding: utf-8 -*-
# 묶음 C: count(데이터 개수와 화면이 아는 개수 어긋남), uithread(메인 밖 UI 변경, 준비 안 된 뷰 사용)
import re

# UI 계층(공개 completion과 delegate가 고객 화면 코드로 가는 곳)
_UI_FILES = r"(^|/)(AIAgent|SendbirdUIKit|SendbirdSwiftUI)/"


def _block_end(code, i, limit=400):
    """i번째 줄부터 처음 나오는 `{`의 짝 `}`가 있는 줄 번호(0부터)를 돌려준다. 못 찾으면 None."""
    depth, opened = 0, False
    for j in range(i, min(len(code), i + limit)):
        for c in code[j]:
            if c == "{":
                depth += 1; opened = True
            elif c == "}":
                depth -= 1
                if opened and depth == 0:
                    return j
    return None


def _func_start(code, i, limit=80):
    """i번째 줄을 품은 func 선언 줄 번호(0부터). 못 찾으면 max(0, i-limit)."""
    for j in range(i, max(-1, i - limit), -1):
        if re.search(r"\bfunc\s+\w+|(?<![.\w])init\s*[(<]|\bsubscript\s*\(", code[j]):
            end = _block_end(code, j)
            if end is None or end >= i:
                return j
            return max(0, i - limit)
    return max(0, i - limit)


def _section_count_funcs(code):
    """numberOfItemsInSection, numberOfRowsInSection 선언의 (시작 줄, 끝 줄). 선언이 여러 줄이어도 찾는다."""
    out = []
    for i, l in enumerate(code):
        if re.search(r"numberOf(Items|Rows)InSection\s+\w+\s*:\s*Int", l):
            for k in range(i, max(-1, i - 4), -1):
                if re.search(r"\bfunc\b", code[k]):
                    end = _block_end(code, k)
                    if end is not None:
                        out.append((k, end))
                    break
    return out


def _computed_props(code):
    """같은 파일에서 저장값이 아닌 계산 프로퍼티 이름 집합."""
    names = set()
    for l in code:
        m = re.search(r"\bvar\s+(\w+)\s*:\s*[^={]+\{(?!\s*(didSet|willSet)\b)", l)
        if m:
            names.add(m.group(1))
    # didSet, willSet은 저장 프로퍼티이므로 뺀다
    for i, l in enumerate(code):
        m = re.search(r"\bvar\s+(\w+)\s*:\s*[^={]+\{\s*$", l)
        if m and i + 1 < len(code) and re.match(r"\s*(didSet|willSet)\b", code[i + 1]):
            names.discard(m.group(1))
    return names


# COUNT-01: numberOfItems나 numberOfRows가 계산 프로퍼티(그때그때 ViewModel을 읽는 값)의 개수를 돌려줌
def _check_live_count(path, text, lines, code):
    computed = None
    for i, end in _section_count_funcs(code):
        if computed is None:
            computed = _computed_props(code)
        for j in range(i, end + 1):
            m = next((m for m in re.finditer(r"(?:self\.)?(\w+)\??\.count\b", code[j]) if m.group(1) in computed), None)
            if m:
                yield j + 1, f"numberOfItems가 계산 프로퍼티 `{m.group(1)}`의 개수를 읽음. reloadData 직전에만 바꾸는 저장 snapshot을 읽어야 함"
                break
            if re.search(r"\b(viewModel|dataSource)\??\.\w+.*\.count\b", code[j]):
                yield j + 1, "numberOfItems가 ViewModel이나 dataSource의 실시간 목록 개수를 읽음"
                break


# COUNT-02: 목록 데이터를 바로 바꾸고 reloadData만 DispatchQueue.main.async로 미룸
def _check_deferred_reload(path, text, lines, code):
    # 본문에서 main.async 안에 reloadData를 부르는 함수 이름(갱신 도우미)
    helpers = set()
    for i, l in enumerate(code):
        m = re.search(r"\bfunc\s+(\w+)\s*\(", l)
        if not m:
            continue
        end = _block_end(code, i)
        if end is None or end - i > 15:
            continue
        body = "\n".join(code[i + 1:end + 1])
        if re.search(r"DispatchQueue\.main\.async", body) and re.search(r"\breloadData\(\)", body):
            helpers.add(m.group(1))
    for i, l in enumerate(code):
        m = re.match(r"\s*(?:self\.)?(\w+)\s*=(?!=)\s*(.+)$", l)
        if not m or re.match(r"\s*(let|var|guard|if|return)\b", l):
            continue
        name = m.group(1)
        if name[0].isupper() or not re.search(rf"\b{name}\??(\.count\b|\[indexPath|\[index\b)", text):
            continue
        # 같은 블록 안 3줄 이내에 미룬 reload가 오는지
        for j in range(i + 1, min(len(code), i + 4)):
            nxt = code[j]
            if re.search(r"^\s*\}", nxt):
                break
            if re.search(r"DispatchQueue\.main\.async", nxt):
                end = _block_end(code, j) or j
                blk = "\n".join(code[j:end + 1])
                if re.search(r"\breloadData\(\)|\breload\w*\(", blk) and not re.search(rf"\b{name}\s*=", blk):
                    yield i + 1, f"`{name}`를 바로 바꾸고 reload는 main.async로 미룸. 그 사이 layout이 새 개수로 셀을 요청함"
                break
            hm = re.search(r"(?:self\??\.)?(\w+)\s*\(", nxt)
            if hm and hm.group(1) in helpers:
                yield i + 1, f"`{name}`를 바로 바꾸고 reload는 `{hm.group(1)}`(main.async)로 미룸"
                break


_BOUND_GUARD = r"numberOf(Items|Rows)\(inSection|indexPath\.(row|item)\s*<|>\s*indexPath\.(row|item)|<\s*\w[\w.?]*\.count|\.count\s*>\s*indexPath|indices\.contains|\bindex\s*<|\.count\s*>\s*index\b|isValid|\[safe:"


# COUNT-03: indexPath.row, indexPath.item, previewItemAt index로 배열을 범위 확인 없이 읽음
def _section_counts(code):
    """numberOfItems, numberOfRows 함수 본문 목록."""
    return ["\n".join(code[i:end + 1]) for i, end in _section_count_funcs(code)]


def _check_unchecked_index(path, text, lines, code):
    computed = counts = None
    for i, l in enumerate(code):
        m = re.search(r"((?:\w+\??\.)*)(\w+)\??\[(indexPath\.(row|item)|index)\]", l)
        if not m or "[safe:" in l:
            continue
        start = _func_start(code, i)
        sig = " ".join(code[start:start + 3])
        if m.group(3) == "index" and not re.search(r"(previewItemAt|itemAt|rowAt|At)\s+index\s*:\s*Int", sig):
            continue
        ctx = "\n".join(code[start:i + 1])
        if re.search(_BOUND_GUARD, ctx):
            continue
        prefix, base = m.group(1), m.group(2)
        if computed is None:
            computed = _computed_props(code)
            counts = _section_counts(code)
        live = base in computed or "?" in m.group(0) or re.search(r"\b(viewModel|dataSource)\b", prefix)
        mismatch = any(re.search(rf"\b{base}\??\.count\s*[+-]|\b{base}\.isEmpty\s*\?", c) for c in counts)
        if m.group(3) == "index" or live or mismatch:
            yield i + 1, f"`{m.group(0)}`를 범위 확인 없이 읽음. 데이터가 화면보다 먼저 줄면 Index out of range"


# COUNT-04: 비어 있을 수 있는 배열의 [0], [count / 2], [count - 1]을 확인 없이 읽음
def _check_empty_subscript(path, text, lines, code):
    pat = re.compile(r"(visibleCells|indexPathsForVisibleRows|indexPathsForSelectedRows|indexPathsForSelectedItems|indexPathsForVisibleItems|\w+\?)\s*\[\s*(0|\w+\s*/\s*2|\w+(\.count)?\s*-\s*1)\s*\]"
                     r"|\[\s*\w+\.count\s*/\s*2\s*\]")
    for i, l in enumerate(code):
        if pat.search(l):
            yield i + 1, "비어 있을 수 있는 배열을 확인 없이 첫 칸이나 가운데 칸으로 읽음"


# COUNT-05: 목록을 바꾸면서 needReload에 false나 변수를 넘겨 화면 갱신을 건너뛸 수 있음
def _check_skip_reload(path, text, lines, code):
    for i, l in enumerate(code):
        for m in re.finditer(r"\bneeds?(?:To)?Reload\s*:\s*([^,)\s]+)", l):
            v = m.group(1)
            if v == "false" or v.startswith("self."):
                yield i + 1, f"목록 갱신에 needReload: {v}를 넘김. 데이터 개수가 바뀌는데 reload하지 않는 경로가 생김"
                break
            if re.search(r"\bself\?\.\w+\(", l[:m.start()]):
                yield i + 1, "목록 reload를 다른 비동기 작업의 완료 콜백 안에서만 부름. 콜백이 안 오면 데이터와 화면이 어긋난 채 남음"
                break


# COUNT-06: A.enumerated()의 index로 다른 배열 B를 읽거나 씀
def _check_parallel_index(path, text, lines, code):
    for i, l in enumerate(code):
        m = re.search(r"\bfor\s*\(\s*(\w+)\s*,\s*\w+\s*\)\s+in\s+([\w.?]+)\.enumerated\(\)", l) \
            or re.search(r"\bfor\s+(\w+)\s+in\s+([\w.?]+)\.indices\b", l) \
            or re.search(r"\bfor\s+(\w+)\s+in\s+0\s*\.\.<\s*([\w.?]+)\.count\b", l)
        if not m:
            continue
        idx, src = m.group(1), m.group(2).rstrip("?")
        end = _block_end(code, i) or i
        for j in range(i + 1, end + 1):
            for b in re.finditer(rf"([\w.?]+?)\??\[\s*{idx}\s*\]", code[j]):
                base = b.group(1).rstrip("?")
                if base == src or base.endswith("." + src.split(".")[-1]) and base.split(".")[-1] == src.split(".")[-1]:
                    continue
                ctx = "\n".join(code[i:j + 1])
                if re.search(rf"{idx}\s*<\s*{re.escape(base)}\.count|{re.escape(base)}\.indices\.contains", ctx):
                    continue
                fs = _func_start(code, i)
                decl = "\n".join(code[fs:i])
                if re.search(rf"\b{re.escape(base)}\s*(:[^=]+)?=\s*.*(repeating:.*count:\s*{re.escape(src)}\.count|{re.escape(src)}\.map\b)", decl):
                    continue
                yield j + 1, f"`{src}`의 index로 `{base}`를 읽음. 두 목록의 개수가 다르면 Index out of range"
                break


# COUNT-07: 같은 값을 두 번 읽어 얻은 하한과 상한으로 닫힌 범위를 만듦
def _check_range_two_reads(path, text, lines, code):
    for i, l in enumerate(code):
        m = re.search(r"\(\s*(\w+)\s*\.\.\.\s*(\w+)\s*\)", l)
        if not m:
            continue
        lo, hi = m.group(1), m.group(2)
        if lo.isdigit() or hi.isdigit():
            continue
        back = "\n".join(code[max(0, i - 6):i])
        a = re.search(rf"\b{lo}\s*=\s*([\w.]+?)\.(\w+)\??(?:\.\w+)?", back)
        b = re.search(rf"\b{hi}\s*=\s*([\w.]+?)\.(\w+)\??(?:\.\w+)?", back)
        if a and b and a.group(1) == b.group(1):
            if re.search(rf"{lo}\s*<=\s*{hi}|{hi}\s*>=\s*{lo}", "\n".join(code[max(0, i - 6):i + 1])):
                continue
            yield i + 1, f"`{a.group(1)}`를 두 번 읽어 범위 `{lo}...{hi}`를 만듦. 사이에 값이 바뀌면 lowerBound > upperBound로 종료"


# COUNT-08: cellForItemAt, supplementary view 콜백, diffable data source provider에서 dequeue하지 않은
# UICollectionViewCell()이나 빈 supplementary view를 돌려줌
def _open_braces(code, i, col):
    """i번째 줄 col열 앞에서 아직 닫히지 않은 '{'의 (줄, 열) 목록. 바깥부터 안쪽 순서."""
    stack = []
    for j in range(i + 1):
        end = col if j == i else len(code[j])
        for k in range(end):
            c = code[j][k]
            if c == "{":
                stack.append((j, k))
            elif c == "}" and stack:
                stack.pop()
    return stack


def _unmatched_close(s):
    """s에 앞쪽에서 짝을 찾지 못한 `}`가 있는지."""
    depth = 0
    for c in s:
        if c == "{":
            depth += 1
        elif c == "}":
            if not depth:
                return True
            depth -= 1
    return False


def _brace_head(code, j, k):
    """(j, k)의 '{' 앞에 있는 문장. Swift 문장은 줄바꿈으로 끝나므로, 윗줄이 쉼표나 여는 괄호, 연산자로 끝나거나
    이 줄이 닫는 괄호나 `->`, `else`, `where`, `as?` 같은 이어지는 말로 시작할 때만 윗줄을 붙인다.
    `{`만 있는 줄은 윗줄의 선언이나 제어문에 붙은 중괄호라 윗줄을 붙인다.
    문장 안에서 짝이 맞는 `{ … }`(guard 조건의 `first(where: { … })` 같은 클로저)는 문장의 끝으로 보지 않는다
    (auth-ios #234, uikit-ios #1535, ai-agent-ios #1078, desk-ios #107 Damon 리뷰)."""
    parts = [code[j][:k]]
    for n in range(j - 1, max(-1, j - 200), -1):
        # `}) else {`처럼 짝 없는 `}`가 남아 있으면 그 `{`가 있는 윗줄까지 붙인다. 조건 안의 여러 줄 클로저다
        # (uikit-ios #1535 Damon 리뷰). 클로저가 길어도 짝을 찾을 때까지 읽는다 (ai-agent-ios #1077 Damon 리뷰).
        if _unmatched_close("\n".join(parts)):
            parts.insert(0, code[n])
            continue
        if j - n >= 12:
            break
        if re.search(r"[{};]", parts[0]):
            break
        prev = code[n].rstrip()
        if not (not parts[0].strip()
                or re.search(r"([,(\[:=]|&&|\|\||->|\bin)$", prev)
                or re.match(r"\s*([)\].]|->|&&|\|\||\?\?|[=!]=|else\b|where\b|throws\b|async\b|rethrows\b"
                            r"|as[?!]?\s|is\s|[-+*/%<>]=?\s|\?\s|:\s)", parts[0])):
            break
        parts.insert(0, code[n])
    head = "\n".join(parts)
    # 앞에서부터 읽으며 짝이 맞는 중괄호는 건너뛰고, 짝 없는 `}`나 `;` 뒤, 닫히지 않은 `{` 뒤를 문장의 시작으로 본다
    start, stack = 0, []
    for p, c in enumerate(head):
        if c == "{":
            stack.append(p)
        elif c == "}":
            if stack:
                stack.pop()
            else:
                start = p + 1
        elif c == ";" and not stack:
            start = p + 1
    if stack:
        start = stack[-1] + 1
    return head[start:]


CELL_CALLBACK = re.compile(r"\bcellForItemAt\b|\bviewForSupplementaryElementOfKind\b")
CELL_PROVIDER = re.compile(r"\bUICollectionViewDiffableDataSource\b[^{]*$|\b(cellProvider|supplementaryViewProvider)\s*[:=]\s*$")
CONTROL = re.compile(r"\s*(if|guard|else|for|while|switch|do|repeat|catch|defer)\b")


def _returns_to_cell_callback(code, i, col):
    """i번째 줄 col열의 return이 collectionView가 셀을 받는 자리(셀과 supplementary view 콜백, diffable provider)로
    돌아가는지. 반환을 감싼 중괄호를 안쪽부터 바깥으로 따라가며, if나 guard 같은 제어문은 건너뛰고 처음 만나는
    함수나 클로저로 판단한다. 줄 수로 함수 시작을 어림하지 않아 긴 본문과 앞에 닫힌 지역 함수에도 맞는다
    (ai-agent-ios #1078, uikit-ios #1535 Damon 리뷰)."""
    for j, k in reversed(_open_braces(code, i, col)):
        head = _brace_head(code, j, k)
        if re.search(r"\b(func|subscript)\b|(?<![.\w])init\s*[?!]?\s*[(<]", head):
            return bool(CELL_CALLBACK.search(head))
        if CONTROL.match(head):
            continue
        # 다른 클로저, 계산 프로퍼티, 타입 본문 안의 return은 셀을 받는 자리로 돌아가지 않는다
        return bool(CELL_PROVIDER.search(head))
    return False


def _check_undequeued_cell(path, text, lines, code):
    for i, l in enumerate(code):
        m = re.search(r"\breturn\s+(UICollectionViewCell|UICollectionReusableView)\s*\(\s*\)", l)
        if not m:
            continue
        # collectionView가 셀을 받는 자리에서만 본다. 셀을 만들어 돌려주는 일반 함수는 dequeue할 필요가 없다.
        if _returns_to_cell_callback(code, i, m.start()):
            yield i + 1, "dequeue하지 않은 셀을 돌려줌. UICollectionView는 NSInternalInconsistencyException으로 종료"


# COUNT-09: reloadRows나 reloadItems를 부르기 전에 화면 개수와 데이터 개수를 비교하지 않음
def _check_partial_reload(path, text, lines, code):
    for i, l in enumerate(code):
        # `FileManager.default.moveItem(at:to:)`과 캐시의 `diskCache.moveItem(at:key:)`은 파일을 옮긴다. 화면 갱신이 아니다
        # (ai-agent-ios #1078 Codex 리뷰). 파일 이동인지는 받는 객체의 마지막 이름으로만 본다. `profileManager.collectionView`나
        # `fileManagerView.collectionView`는 화면이고, 같은 줄에 파일 이동과 화면 이동이 함께 있으면 화면 이동을 본다
        # (auth-ios #234, ai-agent-ios #1077, #1078 Damon 리뷰). `let localFileManager = FileManager.default`처럼 FileManager로
        # 끝나는 이름도 파일 관리자다 (auth-ios #234 Damon 리뷰).
        m = next((x for x in re.finditer(r"((?:[\w.]|\(\))*)\.(reloadRows|reloadItems|insertRows|deleteRows|insertItems|deleteItems|moveRow|moveItem)\s*\(\s*at\s*:", l)
                  if not (x.group(2) == "moveItem"
                          and re.search(r"(?:^|\.)(?:FileManager\.default|FileManager\(\)|fileManager|\w+FileManager|diskCache|\w+DiskCache)$", x.group(1)))), None)
        if not m:
            continue
        start = _func_start(code, i)
        ctx = "\n".join(code[start:i + 1])
        if re.search(r"numberOf(Rows|Items)\s*\(\s*inSection", ctx):
            continue
        yield i + 1, "부분 갱신 전에 numberOfRows(inSection:)와 데이터 개수를 비교하지 않음"


# COUNT-10: 모든 채널 이벤트를 받는 delegate 메서드가 보고 있는 채널인지 거르지 않고 목록을 바꿈
def _check_channel_filter(path, text, lines, code):
    # 채널 목록 화면은 모든 채널 이벤트를 받는 것이 맞으므로 뺀다
    if not re.search(r"addChannelDelegate", text) or re.search(r"(Channel|Conversation)List", path):
        return
    for i, l in enumerate(code):
        m = re.search(r"\bfunc\s+channel\s*\(\s*_\s+(\w+)\s*:\s*(Group|Base|Open|Feed)?Channel\s*,", l)
        if not m:
            continue
        end = _block_end(code, i) or i
        body = "\n".join(code[i + 1:end + 1])
        if not body.strip("{} \n"):
            continue
        if re.search(r"channelURL|channel_url|isEqual|===|==\s*self\.channel|isSameChannel|guard\s+\w+\.channel", body):
            continue
        if not re.search(r"\b(reset|load|reload|update|upsert|delete|remove|append|insert|sort)\w*\s*\(|\w+\s*=\s*\[\]", body):
            continue
        yield i + 1, f"채널 이벤트에서 `{m.group(1)}`가 보고 있는 채널인지 확인하지 않고 목록을 바꿈"


# UI-01: Mirror로 프로퍼티를 돌면서 NSObject 캐스팅을 property wrapper(LayoutSlot) 확인보다 먼저 함
def _check_mirror_cast_order(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\bfor\s+\w+\s+in\s+[\w.]*\.children\b", l):
            continue
        end = _block_end(code, i) or i
        ns, other = None, None
        for j in range(i + 1, end + 1):
            if ns is None and re.search(r"\bas\?\s*NSObject\b", code[j]):
                ns = j
            elif re.search(r"\bas\?\s*(?!NSObject\b)\w*(Slot|Wrapper|Injectable)\w*", code[j]):
                other = j
                break
        if ns is not None and other is not None and ns < other:
            yield ns + 1, "Mirror 순회에서 NSObject 캐스팅을 LayoutSlot 확인보다 먼저 함. 초기화 중 nil slot이 NSObject로 브리징돼 종료"


# UI-02: Task { } 안에서 completion을 부르면서 메인으로 넘기지 않음
def _check_task_completion(path, text, lines, code):
    if re.search(r"^\s*@MainActor\s*(public\s+|open\s+|final\s+)*(class|struct|actor|extension)", text, re.M):
        return
    for i, l in enumerate(code):
        if not re.search(r"\bTask\s*(\(\s*priority[^)]*\))?\s*\{(?!\s*@MainActor)", l):
            continue
        end = _block_end(code, i) or i
        body = "\n".join(code[i:end + 1])
        if re.search(r"MainActor\.run|DispatchQueue\.main|@MainActor|executeOnMain|serviceQueue", body):
            continue
        for j in range(i + 1, end + 1):
            if re.search(r"\b(completion\w*|completionHandler|handler)\s*\??\s*\(", code[j]) and not re.search(r"\bfunc\b", code[j]):
                yield j + 1, "Task 안에서 completion을 메인으로 넘기지 않고 부름. 호출자가 그 스레드에서 UI를 고침"
                break


# UI-03: 고객 앱 navigation controller의 interactivePopGestureRecognizer delegate를 nil로 바꿈
_POP_DELEGATE = r"interactivePopGestureRecognizer\??\.delegate\s*=\s*nil"


# UI-04: ObservableObject의 @Published 값을 메인 보장 없는 공개 함수나 static 함수에서 바꿈
def _check_published_write(path, text, lines, code):
    if "ObservableObject" not in text or "@Published" not in text:
        return
    published = set(re.findall(r"@Published\s+(?:\w+(?:\([^)]*\))?\s+)*var\s+(\w+)", text))
    if not published:
        return
    for i, l in enumerate(code):
        if not re.search(r"\b(public|open|static)\b[^\n]*\bfunc\s+\w+", l) or re.search(r"@MainActor", code[max(0, i - 1)] + l):
            continue
        end = _block_end(code, i) or i
        body = "\n".join(code[i:end + 1])
        if re.search(r"DispatchQueue\.main|MainActor|Thread\.isMainThread|executeOnMain", body):
            continue
        for j in range(i + 1, end + 1):
            m = re.search(r"(?:\b\w+\.)?\b(\w+)\s*=(?!=)", code[j])
            if m and m.group(1) in published:
                yield i + 1, f"@Published `{m.group(1)}`를 메인 보장 없이 바꿈. 백그라운드에서 부르면 SwiftUI 갱신이 그 스레드에서 시작됨"
                break


# UI-05: superview에 붙이기 전에 constraint를 검
def _check_constraint_before_add(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\bfunc\s+\w+", l):
            continue
        end = _block_end(code, i)
        if end is None:
            continue
        # local: 함수 안에서 만든 이름마다 선언을 쌓는다. 한 칸은 (사는 블록 깊이, 이 선언 직전 바깥 이름의 added 여부와
        # pending 줄)이다. 블록이 끝나면 그 블록의 선언을 꺼내고 바깥 이름의 상태를 되돌린다. 안쪽 블록의 `let view`가 끝난
        # 뒤의 `view`는 바깥 `let view`이거나, 바깥 선언이 없으면 뷰 컨트롤러의 self.view다 (ios-toolbox #34 Kai 리뷰).
        pending, added, local, depth = {}, set(), {}, 0
        for j in range(i + 1, end + 1):
            for m in re.finditer(r"\b(?:let|var)\s+(\w+)\b", code[j]):
                d = depth + code[j][:m.start()].count("{") - code[j][:m.start()].count("}")
                # `if let view = x {`의 이름은 그 줄이 여는 블록 안에서만 산다. `guard let`은 지금 블록에 남는다.
                if re.match(r"\s*(?:\}\s*else\s+)?(?:if|while|for)\b", code[j]) and "{" in code[j][m.end():]:
                    d += 1
                v = m.group(1)
                local.setdefault(v, []).append((d, v in added, pending.get(v)))
                added.discard(v); pending.pop(v, None)
            for m in re.finditer(r"\b(\w+)\.(sbu_constraint\w*|(top|bottom|leading|trailing|left|right|centerX|centerY|width|height)Anchor\.constraint)\s*\(([^)]*)", code[j]):
                v, args = m.group(1), m.group(4)
                if not args.strip() and j + 1 < len(code):
                    args = code[j + 1]
                if re.search(r"equalToConstant|^\s*(width|height)\s*:", args):
                    continue
                # view, contentView는 함수 안에서 새로 만든 지역 이름일 때만 본다(uithread.md UI-05 나쁜 예)
                if v not in added and v != "self" and (v not in ("view", "contentView") or v in local):
                    pending.setdefault(v, j)
            for m in re.finditer(r"\baddSubview\s*\(\s*(\w+)\s*\)|\baddArrangedSubview\s*\(\s*(\w+)\s*\)|\binsertSubview\s*\(\s*(\w+)", code[j]):
                v = m.group(1) or m.group(2) or m.group(3)
                if v in pending:
                    yield pending.pop(v) + 1, f"`{v}`를 addSubview하기 전에 constraint를 검"
                added.add(v)
            depth += code[j].count("{") - code[j].count("}")
            for v in list(local):
                while local[v] and local[v][-1][0] > depth:
                    _, was_added, was_pending = local[v].pop()
                    added.discard(v); pending.pop(v, None)
                    if was_added:
                        added.add(v)
                    if was_pending is not None:
                        pending[v] = was_pending
                if not local[v]:
                    del local[v]


# UI-06: OperationQueue 작업 블록 안에서 delegate나 UI를 메인으로 넘기지 않고 부름
def _check_operation_ui(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\basyncTask\s*:\s*\{|\baddOperation\s*\{|BlockOperation\s*\{", l):
            continue
        end = _block_end(code, i) or i
        depth_main = []
        j = i + 1
        while j <= end:
            if re.search(r"DispatchQueue\.main\.(a)?sync|executeOnMain|MainActor\.run", code[j]):
                j = (_block_end(code, j) or j) + 1
                continue
            if re.search(r"\bself\??\.delegate\s*\??\s*\(|\bdelegate\??\.\w+\(|\.reloadData\(\)|\.isHidden\s*=|\.present\(", code[j]):
                yield j + 1, "Operation 블록(백그라운드 스레드) 안에서 delegate나 UI를 메인으로 넘기지 않고 부름"
                break
            j += 1


RULES = [
    {"id": "COUNT-01", "type": "count", "level": "warning",
     "title": "numberOfItems가 저장 snapshot이 아닌 실시간 목록 개수를 읽음", "check": _check_live_count},
    {"id": "COUNT-02", "type": "count", "level": "warning",
     "title": "목록 데이터를 바로 바꾸고 reloadData만 main.async로 미룸", "check": _check_deferred_reload},
    {"id": "COUNT-03", "type": "count", "level": "warning",
     "title": "indexPath나 index로 배열을 범위 확인 없이 읽음", "check": _check_unchecked_index},
    {"id": "COUNT-04", "type": "count", "level": "warning",
     "title": "비어 있을 수 있는 배열의 첫 칸이나 가운데 칸을 확인 없이 읽음", "check": _check_empty_subscript,
     "unless": r"isEmpty|\.count\s*>\s*0|\.count\s*!=\s*0|\.count\s*>=\s*1", "context": 3},
    {"id": "COUNT-05", "type": "count", "level": "warning",
     "title": "목록을 바꾸면서 needReload에 false나 변수를 넘김", "check": _check_skip_reload},
    {"id": "COUNT-06", "type": "count", "level": "warning",
     "title": "한 목록의 index로 다른 목록을 읽거나 씀", "check": _check_parallel_index},
    {"id": "COUNT-07", "type": "count", "level": "warning",
     "title": "같은 값을 두 번 읽어 닫힌 범위를 만듦", "check": _check_range_two_reads},
    {"id": "COUNT-08", "type": "count", "level": "error",
     "title": "dequeue하지 않은 UICollectionViewCell을 돌려줌", "check": _check_undequeued_cell},
    {"id": "COUNT-09", "type": "count", "level": "warning",
     "title": "부분 갱신 전에 화면 개수와 데이터 개수를 비교하지 않음", "check": _check_partial_reload},
    {"id": "COUNT-10", "type": "count", "level": "warning",
     "title": "모든 채널 이벤트를 받는 delegate가 채널을 거르지 않고 목록을 바꿈", "check": _check_channel_filter},
    {"id": "UI-01", "type": "uithread", "level": "warning",
     "title": "Mirror 순회에서 NSObject 캐스팅을 LayoutSlot 확인보다 먼저 함", "check": _check_mirror_cast_order},
    {"id": "UI-02", "type": "uithread", "level": "warning",
     "title": "Task 안에서 completion을 메인으로 넘기지 않고 부름", "check": _check_task_completion, "files": _UI_FILES},
    {"id": "UI-03", "type": "uithread", "level": "warning",
     "title": "interactivePopGestureRecognizer delegate를 nil로 바꿈", "regex": _POP_DELEGATE},
    {"id": "UI-04", "type": "uithread", "level": "warning",
     "title": "@Published 값을 메인 보장 없는 공개 함수에서 바꿈", "check": _check_published_write},
    {"id": "UI-05", "type": "uithread", "level": "warning",
     "title": "addSubview 전에 constraint를 검", "check": _check_constraint_before_add},
    {"id": "UI-06", "type": "uithread", "level": "warning",
     "title": "Operation 블록 안에서 delegate나 UI를 메인 밖에서 부름", "check": _check_operation_ui, "files": _UI_FILES},
]
