# -*- coding: utf-8 -*-
"""배포되는 SDK 소스 폴더 목록. 검사기(checks/*.py)와 SwiftLint 설정 생성기(swiftlint.py)가 함께 쓴다.

repo 맨 위에서 본 경로를 정규식의 | 목록으로 적는다. 샘플, 데모, 사내 도구, 테스트 도우미는 넣지 않는다.
새 SDK repo를 넣을 때는 여기에 그 repo의 소스 폴더를 더한다.
"""
SDK_DIRS = (r"SendbirdChat|Sources/SendbirdAuth|SendbirdUIKit|SendbirdSwiftUI|Packages/MessageTemplate|AIAgent"
            r"|DelightCore|Sources/MarkdownUI/Sources/MarkdownUI|Sources/Splash/Sources/Splash|Sources/NetworkImage"
            # desk-ios와 calls-ios의 SDK 소스 폴더
            # source: https://github.com/sendbird/sendbird-calls-ios/blob/master/SendBirdCalls.podspec (Calls SDK 이름)
            r"|SendBirdDesk|SendBirdCalls"
            # calls-core-ios의 SDK 소스 폴더. Package.swift의 target이 path를 적지 않아 SwiftPM 기본 위치를 쓴다.
            r"|Sources/SendbirdCallsCore"
            # sendbird-ios-distribution이 소스로 내보내는 Messenger 진입점과, ai-agent-ios에 있는 그 원본(AIAgentMessenger)
            # source: https://github.com/sendbird/sendbird-ios-distribution/blob/main/Sources/SendbirdAIAgentMessenger/SendbirdAIAgentMessenger.podspec
            r"|Sources/SendbirdAIAgentMessenger/Sources|AIAgentMessenger")
# 규칙의 "files"에 쓰는 경로 정규식
SDK = r"^(" + SDK_DIRS + r")/"


def decode_source(data):
    """소스 파일 바이트를 글자로 바꾼다. BOM이 있으면 그 인코딩(UTF-16, UTF-8)으로, 없으면 UTF-8로 읽고 못 읽는 바이트는 버린다.
    Xcode는 UTF-16 Swift 파일도 컴파일하므로 검사도 같은 글자를 봐야 한다 (ios-toolbox #34 Kai 리뷰)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="ignore")
    elif data[:3] == b"\xef\xbb\xbf":
        text = data[3:].decode("utf-8", errors="ignore")
    else:
        text = data.decode("utf-8", errors="ignore")
    # 텍스트 모드로 열 때처럼 줄 끝(\r\n, \r)을 \n으로 맞춘다. 규칙이 줄 끝을 \n으로 가정한다.
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_source(path):
    """파일을 decode_source로 읽는다. 검사기와 scan.py가 모두 이것으로 읽어 같은 글자와 줄 번호를 본다."""
    with open(path, "rb") as fh:
        return decode_source(fh.read())
