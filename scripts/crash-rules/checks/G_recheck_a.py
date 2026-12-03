# -*- coding: utf-8 -*-
# 묶음 G 재검수 A(auth-ios, chat-ios): 페이지 반복, 로컬 DB 트랜잭션, GET 쿼리 인코딩, 목록 쿼리 token,
# 취소된 작업의 completion, HTTP 응답 조각.
import re

# 제외 경로는 scan.py 기본값(테스트, repo 맨 위 샘플과 도구 폴더, 생성 코드)을 그대로 쓴다.


def _block_end(code, li):
    """li 줄(0부터)에서 처음 여는 '{' 의 짝 '}' 가 있는 줄(0부터). 못 찾으면 li."""
    depth, opened = 0, False
    for j in range(li, len(code)):
        for ch in code[j]:
            if ch == "{":
                depth += 1; opened = True
            elif ch == "}":
                depth -= 1
                if opened and depth == 0:
                    return j
    return li


def _block_start(code, li):
    """li 줄(0부터)을 감싸는 가장 안쪽 블록의 '{' 가 있는 줄(0부터). 못 찾으면 0."""
    depth = 0
    for j in range(li, -1, -1):
        s = code[j] if j != li else code[j]
        for ch in reversed(s):
            if ch == "}":
                depth += 1
            elif ch == "{":
                if depth == 0:
                    return j
                depth -= 1
    return 0


SYNC_CLOSURE = r"(atomicMutate|mutate|\.sync|\.map|\.filter|forEach|compactMap|reduce|sorted|first\(where|contains\(where|removeAll)\b"


# PAGE-01: while 반복 안에서 콜백 API를 부르고 기다리지 않음 (콜백이 반복 조건을 바꾸리라 가정)
def _check_while_callback(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"^\s*while\b(?!\s+let\b)", l) or "{" not in l:
            continue
        end = _block_end(code, i)
        body = code[i + 1:end]
        joined = "\n".join(body)
        if re.search(r"\bawait\b|\.wait\(|semaphore|DispatchGroup", joined):
            continue
        # 본문 안에서 클로저를 여는 호출: `) { a, b in`, `{ [weak self] in`, `{ result in`
        if any(re.search(r"\{\s*(\[[^\]]*\]\s*)?(\(?[\w\s,_]+\)?\s+)?in\s*$", b)
               and not re.search(SYNC_CLOSURE, b) for b in body):
            yield i + 1, "while 반복이 콜백을 기다리지 않고 같은 요청을 다시 부름"


# DB-01: beginTransaction() 뒤를 defer로 닫지 않음 (실패 경로에서 트랜잭션이 열린 채 남음)
def _check_transaction_no_defer(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\bbeginTransaction\(\)", l) or re.search(r"\bfunc\s+beginTransaction\b", l):
            continue
        lo = _block_start(code, i)
        near = "\n".join(code[lo:i + 4])
        if re.search(r"defer\s*\{[^}]*(endTransaction|rollback|ROLLBACK|COMMIT)", near, re.S):
            continue
        yield i + 1, "beginTransaction 뒤를 defer로 끝내지 않음"


# QUERY-01: 인코딩하지 않은 값을 percentEncodedQuery에 넣음
QUERY_RX = r"\.percentEncodedQuery\s*=(?!=)"
QUERY_UNLESS = r"addingPercentEncoding|percentEncoded\w*Value|urlEncoded|URLQueryItem"


# CORE-04: 목록 쿼리가 isLoading을 먼저 풀고 같은 응답 클로저에서 token을 나중에 씀
def _check_token_after_loading(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"\bisLoading\s*=\s*false\b", l) or re.search(r"\bdefer\b|\b(var|let)\s", l):
            continue
        depth = 0
        for j in range(i + 1, min(len(code), i + 60)):
            s = code[j]
            depth += s.count("{") - s.count("}")
            if depth < 0:
                break
            if re.search(r"\bisLoading\s*=", s):
                break
            if re.search(r"(^|[^\w.])(self\.)?(token|nextToken|pageToken)\s*=(?!=)", s):
                yield j + 1, "isLoading을 푼 뒤 token을 씀"
                break


# DONE-01: OperationQueue.cancelAllOperations()가 시작 전 작업의 completion을 버림
CANCEL_RX = r"\.cancelAllOperations\(\)"


# CORE-06: URLSession 응답 조각을 받는 delegate에서 받은 data를 이어 붙이지 않고 대입함
def _check_received_data_assign(path, text, lines, code):
    for i, l in enumerate(code):
        if not re.search(r"didReceive\s+data\s*:\s*Data", l):
            continue
        end = _block_end(code, i)
        for j in range(i + 1, end):
            if re.search(r"[\w\]\)]\s*=\s*data\s*$", code[j]) and not re.search(r"\b(let|var)\s", code[j]):
                yield j + 1, "받은 응답 조각을 대입해 앞 조각을 버림"


RULES = [
    # 콜백을 기다리지 않는 while 반복
    {"id": "PAGE-01", "type": "lock", "level": "warning",
     "title": "while 반복 안에서 콜백 API를 부르고 기다리지 않음", "check": _check_while_callback},
    # defer 없이 연 트랜잭션
    {"id": "DB-01", "type": "shared", "level": "warning",
     "title": "beginTransaction 뒤를 defer로 끝내지 않음", "check": _check_transaction_no_defer},
    # 인코딩하지 않은 percentEncodedQuery
    {"id": "QUERY-01", "type": "input", "level": "warning",
     "title": "퍼센트 인코딩 없이 percentEncodedQuery에 값을 넣음", "regex": QUERY_RX,
     "unless": QUERY_UNLESS, "context": 3},
    # 목록 쿼리 isLoading 해제 뒤 token 대입
    {"id": "CORE-04", "type": "field", "level": "warning",
     "title": "목록 쿼리가 isLoading을 푼 뒤 응답 클로저에서 token을 씀",
     "files": r"Query", "check": _check_token_after_loading},
    # 시작 전 작업의 completion을 버리는 cancelAllOperations
    {"id": "DONE-01", "type": "lock", "level": "warning",
     "title": "cancelAllOperations가 시작 전 작업의 completion을 버림", "regex": CANCEL_RX},
    # 응답 조각 대입
    {"id": "CORE-06", "type": "input", "level": "warning",
     "title": "URLSession didReceive data에서 받은 조각을 이어 붙이지 않고 대입함",
     "check": _check_received_data_assign},
]
