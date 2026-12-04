// swift-tools-version:5.7

import PackageDescription

// SendbirdMarkdownUI / SendbirdNetworkImage 는 바이너리로 배포한다.
//
// Xcode 27 의 iOS SDK 는 최소 배포 타깃이 15.0 이라, 소스 패키지는 iOS 14 로
// 빌드되지 않는다. 그러면 SendbirdAIAgentCore 의 swiftinterface(ios14.0)를
// 재컴파일할 때 "module has a minimum deployment target of iOS 15.0" 으로 실패한다.
// xcframework 안의 swiftinterface 는 -target arm64-apple-ios14.0 으로 고정돼 있어
// 그 재컴파일을 통과한다.
//
// xcframework 는 scripts/build_xcframeworks.sh 가 Xcode 26 으로 만들고, 이 패키지의
// 릴리즈 태그(예: 1.0.0)에 zip 으로 올린다. Splash.xcframework.zip 도 같은 릴리즈에
// 올리지만, 그 binaryTarget 은 delight-ai-agent-core-ios 의 Package.swift 가 선언한다.
// cmark-gfm 은 SendbirdMarkdownUI 안에 정적으로 흡수돼 있어 별도 의존이 없다.
//
// CocoaPods 의 잎 pod 은 계속 Sources/ 를 빌드하지만, 이 파일과 무관하지는 않다.
// SendbirdAIAgentCore.xcframework 를 두 채널이 함께 쓰고, 그 바이너리가 이제
// 잎 세 개를 동적으로 링크한다. AGENTS.md 의 "Linkage and the CocoaPods channel" 참고.

let package = Package(
    name: "SendbirdPackages",
    platforms: [
        .macOS(.v12),
        .iOS(.v13),
        .tvOS(.v14),
        .watchOS(.v7),
        .macCatalyst(.v15)
    ],
    products: [
        .library(
            name: "SendbirdMarkdownUI",
            targets: ["SendbirdMarkdownUI"]
        ),
        .library(
            name: "SendbirdNetworkImage",
            targets: ["SendbirdNetworkImage"]
        ),
        .library(
            name: "MessageTemplateRenderer",
            targets: ["MessageTemplateRenderer"]
        ),
        .library(
            name: "SendbirdUIMessageTemplate",
            targets: ["SendbirdUIMessageTemplate"]
        )
    ],
    targets: [
        .binaryTarget(
            name: "SendbirdMarkdownUI",
            url: "https://github.com/sendbird/sendbird-ios-distribution/releases/download/1.0.4/SendbirdMarkdownUI.xcframework.zip",
            checksum: "8cbb3d5c8f8015d20dcd4fff8535e6a76453d7f188d37b036fc144a916612a6b"
        ),
        .binaryTarget(
            name: "SendbirdNetworkImage",
            url: "https://github.com/sendbird/sendbird-ios-distribution/releases/download/1.0.4/SendbirdNetworkImage.xcframework.zip",
            checksum: "d6571639fd4783b03d21bbf58843cd71e483edf2bf5c16e0e672814d6cb53b32"
        ),
        .binaryTarget(
            name: "MessageTemplateRenderer",
            url: "https://github.com/sendbird/sendbird-ios-distribution/releases/download/MessageTemplateRenderer-v1.0.0/MessageTemplateRenderer.xcframework.zip",
            checksum: "367e7971c6be6febd28a5a2149304220cf5869194459c183735c13bff7ce3f1d"
        ),
        .target(
            name: "SendbirdUIMessageTemplate",
            dependencies: [.target(name: "MessageTemplateRenderer")],
            path: "Sources/SendbirdUIMessageTemplate"
        )
    ]
)
