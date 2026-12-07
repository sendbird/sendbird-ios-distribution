# AGENTS.md

Repository-specific instructions for contributors and coding agents working in `sendbird-ios-distribution`.

## Project overview

This repository is Sendbird's **private CocoaPods spec source** for iOS. Consumers add it as a `source` in their `Podfile` and pull pods from it. The repo bundles two roles:

1. **CocoaPods spec repository** — versioned `*.podspec` files under `Specs/` that CocoaPods reads.
2. **Source distribution** — Swift sources (and one downloaded XCFramework) for the pods themselves under `Sources/`.

The repo additionally exposes a Swift Package (`Package.swift`) that publishes a *subset* of the pods (`SendbirdMarkdownUI`, `SendbirdNetworkImage`) as SwiftPM libraries. Since SwiftPM tag `1.0.0` these are **binary targets** (dynamic XCFrameworks attached to the GitHub release of the same tag), not source targets. See "SwiftPM binary XCFrameworks" below. The CocoaPods path keeps building from `Sources/`, but it is no longer independent of this choice — see "Linkage and the CocoaPods channel".

Pods served from this repo:

| Pod | Type | License | Role |
|---|---|---|---|
| `SendbirdAIAgentMessenger` | Swift sources | Commercial | Public integration entrypoint for Delight AI Agent |
| `SendbirdAIAgentCore` | Vendored XCFramework (downloaded by `prepare_command`) | Commercial | Internal core; not integrated directly |
| `SendbirdMarkdownUI` | Swift + bundled `cmark-gfm` C sources | MIT (fork) | SwiftUI Markdown rendering |
| `SendbirdNetworkImage` | Swift sources | MIT (fork) | SwiftUI async image loading |
| `SendbirdSplash` | Swift sources | MIT (fork) | Swift syntax highlighting (module name `Splash`) |
| `MessageTemplateRenderer` | Vendored XCFramework (zip on a release of this repo) | Commercial | Message template rendering for UIKit, SwiftUI and SendbirdAIAgentCore. Built in `sendbird/message-template-ios` |

## Repository layout

```
Sources/                                    # Source code + canonical podspec per pod
  MarkdownUI/
    SendbirdMarkdownUI.podspec              # Canonical (HEAD) podspec
    Sources/MarkdownUI/...                  # Swift sources
    ThirdParty/cmark-gfm{,-extensions}/...  # Vendored C sources
  NetworkImage/
    SendbirdNetworkImage.podspec
    Sources/NetworkImage/...
  Splash/
    SendbirdSplash.podspec
    Sources/Splash/...                      # Plus SplashHTMLGen, SplashImageGen, SplashMarkdown, SplashTokenizer
  SendbirdAIAgentCore/
    SendbirdAIAgentCore.podspec             # XCFramework spec — no source files in repo
    LICENSE, README.md
  SendbirdAIAgentMessenger/
    SendbirdAIAgentMessenger.podspec
    Sources/MainModule.swift                # Public-API entrypoint (re-exports SendbirdAIAgentCore)

Specs/                                      # CocoaPods spec mirror — what `pod install` reads
  <PodName>/<version>/<PodName>.podspec     # One file per published version

Package.swift                               # SwiftPM manifest (MarkdownUI + NetworkImage, binary targets)
binary-frameworks.yml                       # XcodeGen spec: SendbirdMarkdownUI / SendbirdNetworkImage XCFrameworks
splash-framework.yml                        # XcodeGen spec: Splash XCFramework (run inside an upstream clone)
scripts/build_xcframeworks.sh               # Builds the three XCFrameworks + zips + checksums
Licenses/                                   # Upstream MIT notices copied into each XCFramework
```

`Sources/<Pod>/<Pod>.podspec` is the **HEAD/working** podspec for each pod. `Specs/<Pod>/<version>/<Pod>.podspec` is the **immutable, version-tagged copy** that CocoaPods clients resolve. Both must agree for the active version.

## Toolchain and platform requirements

- Swift: `5.7` (declared in every podspec and `Package.swift`).
- iOS deployment target: `14.0` (every pod). Consumer apps in the README use `platform :ios, '15.0'`.
- SwiftPM platforms: `iOS 14`, `macOS 12`, `tvOS 14`, `watchOS 7`, `macCatalyst 15` — applies only to `SendbirdMarkdownUI` and `SendbirdNetworkImage`. The other pods are iOS-only.
- CocoaPods is the primary distribution channel; there is no checked-in Xcode project. `scripts/build_xcframeworks.sh` generates one transiently with XcodeGen (`SendbirdBinaryFrameworks.xcodeproj`, git-ignored).

## SwiftPM binary XCFrameworks

Why: Xcode 27's iOS SDK has a 15.0 deployment floor, so it cannot build source packages for iOS 14. Host apps then fail to recompile `SendbirdAIAgentCore`'s ios14.0 `.swiftinterface` ("module 'SendbirdMarkdownUI' has a minimum deployment target of iOS 15.0"). Prebuilt XCFrameworks carry an interface pinned to `ios14.0` and pass that step.

- **The change only takes effect from a release whose `DISTRIBUTION_PACKAGE_VERSION` is a value that has never been published.** `release-spm/1-build-sdk` looks up that tag in this repo's GitHub releases and, when it exists, downloads the attached zips instead of running this script. Re-releasing on `1.0.1` would pull the old static zips back in and relink Core against them, with nothing in the log to say the script never ran.
- Build with **Xcode 26** (Xcode 27 refuses the iOS 14 target):
  `DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer ./scripts/build_xcframeworks.sh`
- Output: `build/xcframeworks/{SendbirdMarkdownUI,SendbirdNetworkImage,Splash}.xcframework{,.zip}` and `checksums.env`.
- `SendbirdMarkdownUI` compiles the vendored `cmark-gfm` C sources into the same framework binary; there is no separate cmark package.
- `Splash` is built from a fresh clone of upstream `JohnSundell/Splash` at `SPLASH_TAG` (0.16.0), **not** from `Sources/Splash/` (that fork is CocoaPods-only). Its `binaryTarget` is declared in `delight-ai-agent-core-ios/Package.swift`; only the zip lives on this repo's release.
- The three frameworks are **dynamic** (`MACH_O_TYPE = mh_dylib`), and `-create-xcframework` bundles a dSYM per slice via `-debug-symbols`. Both are load-bearing; see "Linkage and the CocoaPods channel".
- The release CI in `ai-agent-ios` runs this script, writes the checksums into `Package.swift`, and uploads the three zips to the GitHub release of the SwiftPM tag (`DISTRIBUTION_PACKAGE_VERSION` in `ai-agent-ios/Configurations/Base.xcconfig`). The `0000…` checksums on a working branch are placeholders.

### Linkage and the CocoaPods channel

These three frameworks were static until 2026-09-22. Static meant `SendbirdAIAgentCore.xcframework` absorbed their code and stayed self-contained, which is why the CocoaPods channel could ignore them. It also produced a defect: Xcode still materialised a framework per SwiftPM product in the customer's app, and with nothing left to link each one came out as a ~51KB dylib exporting zero symbols. An empty image gets no dSYM, so App Store Connect warned three times on every upload (`Upload Symbols Failed`). Note that dynamic linkage does not shrink the app: measured on the same QuickStart archive, Core plus the three images went from 6,642,736 to 6,714,896 bytes, because three separate dylibs cost more than the code Core absorbed. The gain is the warnings and symbolication, not size.

Dynamic linkage removes that warning. It also removes Core's self-containment, and that couples the two channels:

- `SendbirdAIAgentCore.framework` now carries `LC_LOAD_DYLIB @rpath/<Name>.framework/<Name>` for all three. Anything that ships Core must also ship those three frameworks **as dynamic frameworks**. A CocoaPods consumer who drops `use_frameworks!` or sets `use_frameworks! :linkage => :static` builds the leaf pods as static libraries, so those dylibs are absent from the bundle and the app dies at launch with `dyld: Library not loaded: @rpath/SendbirdMarkdownUI.framework/SendbirdMarkdownUI`. The resilience flag below does not prevent this; it is a separate failure.
- `SendbirdAIAgentCore.podspec` declares the template renderer pod (`MessageTemplateRenderer` from the next release; `SendbirdUIMessageTemplate` up to 1.24.4), `SendbirdChatSDK`, and from 1.23.2 the three leaf pods (`SendbirdMarkdownUI ~> 1.1.2`, `SendbirdNetworkImage 1.0.2`, `SendbirdSplash 1.0.1` in 1.24.4). A `pod 'SendbirdAIAgentCore'`-only Podfile therefore installs the dylibs Core links. Any later Core podspec has to keep declaring them.
- The CocoaPods channel serves the *same* `SendbirdAIAgentCore.xcframework`, and its leaf pods build from `Sources/`. Core is compiled against a **library-evolution** build of those modules, so the pods must be built the same way. **Before publishing a `SendbirdAIAgentCore` podspec version that points at a Core built this way**, every leaf podspec must set `BUILD_LIBRARY_FOR_DISTRIBUTION = YES` in `pod_target_xcconfig`, in a new published version, with `SendbirdAIAgentMessenger`'s pins moved to it. Without that the app dies at launch: `dyld: Symbol not found: …ImageProviderP04makeD03url…Tq` — a protocol method descriptor that only a resilient build emits. Reproduced on a simulator on 2026-09-22; the flag fixes it.

  State of the CocoaPods channel (checked with `otool -L` on each `delight-ai-agent-core-ios` release zip):

  | Core versions | Core zip | Leaf pods they use |
  |---|---|---|
  | 1.21.0 to 1.23.1 | leaf code absorbed statically | `SendbirdMarkdownUI` 1.1.0, `SendbirdNetworkImage` 1.0.0, `SendbirdSplash` 1.0.0 (no flag) |
  | 1.23.2 to 1.24.3 | links the three leaf frameworks dynamically | `SendbirdMarkdownUI` 1.1.1, `SendbirdNetworkImage` 1.0.1, `SendbirdSplash` 1.0.1 (flag set) |
  | next release (planned 1.24.4) | links the three leaf frameworks dynamically | `SendbirdMarkdownUI` 1.1.2, `SendbirdNetworkImage` 1.0.2, `SendbirdSplash` 1.0.1 (flag set) |

  The `SendbirdAIAgentCore` and `SendbirdAIAgentMessenger` podspecs of 1.23.2 and later declare and pin the flagged leaf pods. `ai-agent-ios/scripts/verify_pod_core_linkage.sh` checks this during the release and stops it when a dynamic Core meets a leaf podspec without the flag.
- `Splash.framework` is now a real image with install name `@rpath/Splash.framework/Splash` and bundle id `com.sendbird.Splash`. A consumer that also carries a `Splash.framework` from elsewhere (CocoaPods, Carthage, a manual embed, another vendor's SDK) ends up with two images claiming the same install name. While ours was an empty stub either winner worked; now, if theirs wins, Core fails to find its symbols at launch.
- The pod sources and the xcframework sources must stay ABI-compatible. Changing a public declaration in `Sources/MarkdownUI`, `Sources/NetworkImage` or `Sources/Splash` and releasing the pod without rebuilding the matching binary makes pod installs crash at launch. `SendbirdSplash` is the sharpest case: the pod builds the fork in `Sources/Splash`, while the binary is built from upstream `0.16.0`. They agree today (only `SwiftGrammar.swift` differs, and no public API), and they have to keep agreeing.

## Adding a new release

A release ships exactly one or more pods at a new version. The repeating pattern from history (`Release - X.Y.Z` merge commits on `main`) is:

1. Branch `release/<version>` from `main`.
2. Bump `s.version` in `Sources/<Pod>/<Pod>.podspec` for every pod that is changing.
3. If a dependency between pods is part of the bump, update the `s.dependency` lines too. The Messenger pod pins `SendbirdAIAgentCore` to an exact version (e.g. `'1.13.0'`), so every Core release implies a Messenger release.
4. Copy the bumped podspec into `Specs/<Pod>/<version>/<Pod>.podspec` (do not move — the canonical copy in `Sources/` must remain in sync).
5. Update README install snippets if the recommended version moved.
6. Open the release PR. Merge commits follow the form `Release - X.Y.Z` (see `git log`).
7. Tag each pod that was published using the form `<PodName>-v<version>` (e.g. `SendbirdAIAgentCore-v1.13.0`, `SendbirdAIAgentMessenger-v1.13.0`). The tag name is referenced by `s.source[:tag]` in every podspec, so a missing tag breaks `pod install` for that version.

Older `Specs/<Pod>/<version>/` directories are immutable history — never edit a published version's podspec in place. To fix a broken release, publish a new patch version.

## Cross-pod version coupling

These coupling rules are enforced by `s.dependency` lines, not by tooling — read them before changing any version:

- `SendbirdAIAgentMessenger` → `SendbirdAIAgentCore` is pinned **exactly** (`'1.13.0'`). Bump together.
- `SendbirdAIAgentMessenger` → `SendbirdMarkdownUI` is `~> 1.1.0`, `SendbirdSplash` is `'1.0.0'` exact, `SendbirdNetworkImage` is `'1.0.0'` exact. Bumping any of these requires re-evaluating the Messenger pin.
- `SendbirdMarkdownUI` → `SendbirdNetworkImage` is `~> 1.0`.
- `SendbirdAIAgentCore` depends on the pods `MessageTemplateRenderer` (`>= 1.0.0, < 2.0`; `SendbirdUIMessageTemplate` `< 4.0` up to 1.24.4) and `SendbirdChatSDK` (`>= 4.39.15, < 5.0` in 1.24.4). Releasing a new Core version means re-checking those ranges against the versions in `Specs/` and on trunk.
- CocoaPods trunk became read-only on 2026-12-02 and takes no new podspecs. New versions, `MessageTemplateRenderer` included, are published only to `Specs/` here. `MessageTemplateRenderer` has never been on trunk.

## SendbirdAIAgentCore: XCFramework download

`SendbirdAIAgentCore` ships **no binary in this repo**. Its podspec uses `prepare_command` to download `SendbirdAIAgentCore.xcframework.zip` from `https://github.com/sendbird/delight-ai-agent-core-ios/releases/download/<version>/...` at `pod install` time and unpack it into `Sources/SendbirdAIAgentCore/SendbirdAIAgentCore.xcframework`. Implications:

- A `SendbirdAIAgentCore` release in this repo only works if the matching `<version>` GitHub release exists in `sendbird/delight-ai-agent-core-ios` with the correct asset name. Confirm the upstream release before bumping the spec.
- `s.ios.vendored_frameworks` points at the path that `prepare_command` produces; do not check the XCFramework into git.
- Consumer apps must keep `ENABLE_USER_SCRIPT_SANDBOXING = NO` (see the `post_install` block in the README) or the download script is killed by Xcode's sandbox.

## Public API surface

- `SendbirdAIAgentMessenger` is the only customer-facing integration point for the AI Agent. The repo contains a single Swift file (`Sources/SendbirdAIAgentMessenger/Sources/MainModule.swift`) that:
  - Imports `SendbirdAIAgentCore` with `@_spi(SendbirdInternal)` for the SPI surface.
  - Re-exports `SendbirdAIAgentCore` via `@_exported import` so consumers see Core's public types through the Messenger module.
  - Adds the public `AIAgentMessenger.initialize(appId:paramsBuilder:completionHandler:)` extension that wraps `baseInitialize`.
  - Treat changes here as **public API changes**: signatures, the `@_exported` re-export, and the `@_spi` import are all part of what consumers compile against.
- `SendbirdAIAgentCore` is documented in `Sources/SendbirdAIAgentCore/README.md` as an "internal dependency" — consumers should not depend on it directly. Internal SPI symbols flow through the `@_spi(SendbirdInternal)` import in Messenger.
- The MIT-forked pods (`MarkdownUI`, `NetworkImage`, `Splash`) are namespaced with `Sendbird*` pod names but keep the original module structure. `SendbirdSplash` deliberately exposes the upstream module name `Splash` (`s.module_name = 'Splash'`); changing it is a breaking change for consumers that import `Splash`.

## SwiftPM package

`Package.swift` exposes `SendbirdMarkdownUI` and `SendbirdNetworkImage`, plus `MessageTemplateRenderer` and `SendbirdUIMessageTemplate` once the first renderer release is merged (see "MessageTemplate releases"). Notes that matter when editing it:

- `swift-tools-version:5.7`.
- Depends on the upstream `swift-cmark` Swift package (not the bundled `ThirdParty/cmark-gfm` C sources used by the CocoaPods build). The two builds resolve cmark differently — keep both in mind when changing MarkdownUI parser code.
- The `SendbirdMarkdownUI` SwiftPM target excludes `Documentation.docc` to avoid pulling DocC sources into the package build.
- `SendbirdAIAgentMessenger`, `SendbirdAIAgentCore`, and `SendbirdSplash` are intentionally **not** SwiftPM products. Do not add them without owner sign-off — Core is an XCFramework, Messenger depends on the trunk-only `SendbirdChatSDK`, and Splash has not been validated for SwiftPM distribution.

## MessageTemplate releases

`sendbird/message-template-ios` (internal) builds `MessageTemplateRenderer` and releases it through this repo. Its workflows do the work; nobody edits these entries by hand. Its release PR takes `/bot release` and `/bot tag-distribution` comments.

| What | Where |
|---|---|
| Zips | `MessageTemplateRenderer-v<version>` release: `MessageTemplateRenderer.xcframework.zip` (SwiftPM), `MessageTemplateRenderer.zip` (CocoaPods) |
| SwiftPM | `MessageTemplateRenderer` binary target and product, updated by a PR the release opens |
| SwiftPM, old import | `SendbirdUIMessageTemplate` product: a source target that only has `@_exported import MessageTemplateRenderer` (`Sources/SendbirdUIMessageTemplate/`), so `import SendbirdUIMessageTemplate` keeps building |
| CocoaPods | `MessageTemplateRenderer` pod: `Specs/MessageTemplateRenderer/<version>/` via `private-spec-publisher.yml` (trunk is read-only) |
| Package version | `tag-distribution.yml` there cuts the next `X.Y.Z` after the PR is merged |

- `MessageTemplateRenderer` has no Sendbird SDK dependency. UIKit, SwiftUI and SendbirdAIAgentCore use it from 1.0.5 of this package (`from:`).
    - Their public packages depend on the `SendbirdUIMessageTemplate` product, not on `MessageTemplateRenderer`. SwiftPM builds only modules some target depends on, so with the renderer product an app linking only an SDK gets "no such module 'SendbirdUIMessageTemplate'".
- Released `sendbird-uikit-ios-spm` 3.36.5 and older also declare a `SendbirdUIMessageTemplate` product. An app that resolves one of them together with 1.0.5 or later of this package fails with "multiple packages declare products with a conflicting name". This is accepted:
    - It stops at package resolution. A shipped app never breaks at run time.
    - The new UIKit, SwiftUI and SendbirdAIAgentCore ship on the same day, and the new `sendbird-uikit-ios-spm` drops that product. Apps that update all of them resolve.
    - An app target that names the `sendbird-uikit-ios-spm` `SendbirdUIMessageTemplate` product directly stops with "product not found" even after updating. It has to take the `SendbirdUIMessageTemplate` product from this package instead.
    - Apps that use SendbirdAIAgentCore without UIKit or SwiftUI and do not update are not affected. Core 1.22.0 to 1.24.4 pin this package with `exact:` 1.0.0 to 1.0.4, 0.10.2 to 1.21.0 take `from:` 0.10.x (below 1.0.0), and 0.10.1 and older do not depend on it.
    - Other accepted breaks:
        - SwiftUI 1.2.4 takes `sendbird-uikit-ios-spm` `from: "3.36.5"` and uses its `SendbirdUIMessageTemplate` product. A package update moves it to the new 3.x `sendbird-uikit-ios-spm`, which has no such product, so the app stops with "product not found" even if it keeps SwiftUI 1.2.4.
        - The new UIKit with SendbirdAIAgentCore 1.24.4 or older: Core pins this package at 1.0.4 or lower and the new UIKit needs 1.0.5 or later, so resolution fails.
- The `SendbirdUIMessageTemplate` pod stops at 3.36.5. Released UIKit podspecs accept `>= 3.36.5`, so a renderer under that pod name would crash apps that use released UIKit binaries.
- The iOS floor in `Package.swift` is 13. The new `sendbird-uikit-ios-spm` declares iOS 13 and depends on this package, and SwiftPM refuses a dependency that needs a newer iOS. The renderer release lowers it if it is higher.
- A package version cut by message-template-ios carries copies of the previous version's `SendbirdMarkdownUI`, `SendbirdNetworkImage` and `Splash` zips. ai-agent-ios release CI downloads them from the `DISTRIBUTION_PACKAGE_VERSION` release and reuses an existing tag.
- The `<Module>-v<version>` releases only host zips. Published zips are immutable because SwiftPM checksums and podspec sha1 values point at them; fix a bad build with a new version.
- `update_binary_target` in ai-agent-ios `scripts/update_versions_public_repo.sh` matches each zip by file name, so it leaves the `MessageTemplateRenderer` entry alone.

## MarkdownUI build settings

`SendbirdMarkdownUI.podspec` carries non-default settings that exist for real reasons; do not strip them when editing:

- C headers under `ThirdParty/cmark-gfm{,-extensions}/**/*.h` are listed as `private_header_files` to avoid umbrella-header conflicts.
- `*.modulemap` files are kept via `preserve_paths`.
- `OTHER_CFLAGS` sets `-DCMARK_GFM_STATIC_DEFINE -DCMARK_THREADING`.
- `SWIFT_INCLUDE_PATHS` points at the cmark include dirs so Swift can see the C module.

## Consumer integration (canonical)

When updating README snippets or onboarding instructions, the canonical Podfile fragment is in `README.md` and looks like:

```ruby
source 'https://github.com/sendbird/sendbird-ios-distribution.git'
source 'https://cdn.cocoapods.org/'

platform :ios, '15.0'

target 'YourApp' do
  use_frameworks!
  pod 'SendbirdAIAgentMessenger', '>= 1.13.0'
end

post_install do |installer|
  project = installer.aggregate_targets[0].user_project
  project.targets.each do |target|
    target.build_configurations.each do |config|
      config.build_settings['ENABLE_USER_SCRIPT_SANDBOXING'] = 'NO'
    end
  end
  project.save
end
```

`use_frameworks!` and the `ENABLE_USER_SCRIPT_SANDBOXING = NO` override are both required (the override is for the `prepare_command` script in `SendbirdAIAgentCore`).

## Local testing

- `TestPod/`, `BAK/`, and `LocalTest/Pods/`/`LocalTest/Podfile.lock`/`LocalTest/*.xcworkspace` are gitignored and intended for local consumer-style smoke tests. `LocalTest/*.xcworkspace/contents.xcworkspacedata` is allow-listed so a workspace skeleton can still be committed.
- `pod lib lint Sources/<Pod>/<Pod>.podspec` validates a podspec against external sources; `--sources='https://github.com/sendbird/sendbird-ios-distribution.git,https://cdn.cocoapods.org/'` is required to resolve sibling private pods. **Unverified** — confirm against your local CocoaPods version before relying on it in CI.
- There is no test target in this repo. Validation is done by linting podspecs, building consumer apps against the bumped pods, and (for AIAgentCore) confirming the upstream XCFramework release exists.

## PR and commit conventions

From `git log`:

- Release commits on `main` use the literal subject `Release - X.Y.Z` and originate from `release/X.Y.Z` branches via merge PRs.
- Other commits use either `[TYPE] description` (e.g. `[MOD] modified dependency setting info`, `[MOD] Rebranding`) or Conventional-Commit style (`feat(...)`, `chore: ...`). Match whichever style adjacent commits use; do not normalize old history.
- Rollbacks are explicit (`rollback`, `rollback 1.9.0`) and re-cut the version from a clean point — do not amend or force-push a published release.

## Known gotchas

- **Two podspec copies per release.** Editing only the `Sources/<Pod>/<Pod>.podspec` does not change what consumers resolve. Always update the matching `Specs/<Pod>/<version>/<Pod>.podspec` and tag.
- **Tag naming is enforced by `s.source[:tag]`.** Use `<PodName>-v<version>`, not bare `vX.Y.Z`. Mistyped tags silently break `pod install`.
- **Messenger ↔ Core lockstep.** Because Messenger pins Core exactly, you cannot ship a Core-only fix without a Messenger release.
- **Dependency drift.** AIAgentCore's `SendbirdChatSDK` / `MessageTemplateRenderer` ranges must stay compatible with the versions in `Specs/` (and the older ones on trunk); bumping Core without re-checking can ship a podspec that fails to resolve.
- **XCFramework asset must exist upstream.** The `prepare_command` URL is constructed from `s.version`; if the matching release in `sendbird/delight-ai-agent-core-ios` is missing or has the wrong asset name, `pod install` fails after the spec is published.
- **`9.0` was rolled back.** History shows a `Release - 1.9.0` followed by a `rollback 1.9.0` commit and a re-cut `Release - 1.9.0`. Treat published versions as immutable and prefer a new patch over editing in place.
- **`SendbirdSplash`'s module name is `Splash`, not `SendbirdSplash`.** Consumers `import Splash`. Renaming the module is a breaking change.
- **Two cmark sources of truth.** CocoaPods builds MarkdownUI against the vendored C sources in `Sources/MarkdownUI/ThirdParty/`; SwiftPM builds it against `swiftlang/swift-cmark`. Behavior changes that depend on cmark internals must be tested in both build paths.

## Where to find things

- Canonical podspecs (HEAD): `Sources/<Pod>/<Pod>.podspec`
- Versioned podspecs (what consumers read): `Specs/<Pod>/<version>/<Pod>.podspec`
- Public Messenger entrypoint: `Sources/SendbirdAIAgentMessenger/Sources/MainModule.swift`
- Consumer-facing README and Podfile template: `README.md`
- Per-pod commercial/MIT licenses: `Sources/<Pod>/LICENSE` (Core, Messenger) and the OSS-fork sources for the rest
- Upstream XCFramework releases: `https://github.com/sendbird/delight-ai-agent-core-ios/releases`

## Safety Rules

- Do not make destructive or irreversible changes without explicit approval.
- Do not bypass branch protection, required checks, required reviewers, scanners, or tests.
- Do not force-push to protected branches or someone else's branch.
- Do not commit secrets, tokens, credentials, customer data, or private keys.
- Do not weaken authentication, authorization, IAM/RBAC, TLS, crypto, network exposure, or data-access controls without explicit approval.
- Do not disable TLS verification except in clearly dev-only code with a written rationale.
- Do not log secrets, auth headers, cookies, payment data, or customer PII.
- Use synthetic test data; do not add real customer data to tests, fixtures, or seed files.

## Review And Escalation

Stop and ask before changing:

- production data, infra, deploy, or config
- secrets, auth, IAM, network exposure, or crypto
- public APIs or compatibility-sensitive behavior
- dependency/security scanner configuration
- anything destructive or hard to roll back

<!-- crash-rules:begin (generated by ios-toolbox/CrashRules/sync.py; edit ios-toolbox, not this section) -->
## Crash prevention rules

These rules come from shipped crashes and from crash paths found in the current code. Rule IDs point to
`team-claude/crash-review-agent.md`, which has the bad and good code for each rule.

When writing or reviewing code:

- Follow every bullet below. If a change has to break one, say so in the PR description with the reason.
- `scripts/crash-rules/scan.py` checks the static rules on changed lines in CI (`Crash Rules` check), and
  SwiftLint runs the single-line ones in the build. In Claude Code, `.claude/settings.json` runs the same
  checks after every edit of a Swift file and again before you finish; fix every error it reports.
- Suppress a false positive with `// crash-rule:ignore <ID> <reason>` on the line above it. If the rule is
  also in `.swiftlint.crash-rules.yml`, end the flagged line with `// swiftlint:disable:this crash_<id>`
  as well (lowercase, `-` becomes `_`, e.g. `crash_tear_01`); scan.py and SwiftLint each read only their own
  comment. A suppression without a reason fails CI.
  Never add entries to `scripts/crash-rules/baseline.json` to get a new violation through; CI fails
  when the baseline grows.
- Rules without a static check are covered by review and by the test named in the rule. When you fix one of
  these, add that test.

- **Logging.** Log identifiers (`channelURL`, `messageId`, counts), never whole SDK objects, results, collections, or credentials. The chat, Auth, and UIKit `Log` functions are not `@autoclosure`, so interpolation runs even when logging is off, and `description` of a channel encodes every member and message while other threads mutate them. Remove `print`.
  Rules: FIELD-01, MEM-11, SHARED-11, HYG-01, HYG-02. SwiftLint: HYG-02. Test with a concurrent test under Thread Sanitizer, an Instruments run (Allocations, Leaks).
- **Shared mutable state.** Every stored `var` that more than one thread can touch (model fields updated by `update(with:)`, manager singletons, `static var` collections, lazy queues and sessions, caches) is read and written under the one lock or queue that owns it. Do not replace reference fields in place without that lock, do not mutate `@Atomic` collections in place, and copy caller-provided reference values before keeping them. A `Task` started inside a serial queue block runs outside that queue, so it does not keep event handling in order. Local database writes that read a row and write it back do both inside one `database.sync`, transactions end in `defer`, and deletes never key on an id that defaults to 0. Release `isLoading` only after the page token is stored. `hash` and `==` use only identifiers that never change, and one SDK's error path never clears a session or store another SDK shares. Main-only screen values are not read from background completions or non-`@MainActor` async methods.
  Rules: FIELD-02, FIELD-03, FIELD-04, FIELD-05, FIELD-06, FIELD-07, FIELD-08, SHARED-01, SHARED-02, SHARED-03, SHARED-04, SHARED-05, SHARED-06, SHARED-08, SHARED-09, SHARED-10, SAFE-01, SAFE-02, DB-01, CORE-04, CORE-07, CORE-08, AGENT-11. Test with a concurrent test under Thread Sanitizer.
- **Completions run exactly once.** Every request has exactly one path that calls its completion. When a timer, a cancel, a retry, and a response can all finish the same request, the first one removes the handler and the rest find nothing. Balance every `DispatchGroup.enter` with one `leave`, do not wrap callback APIs in a bare `withCheckedContinuation`, and do not build closures that are never called. Every cancel, timeout, failure, and `guard ... else { return }` branch either calls the completion or clears the in-progress flag it set (`isRefreshing`, `isLoading`, a lock), and a reply that arrives after its timeout fired is dropped. Work restarted on every reconnect marks what is already in flight so it is not sent twice.
  Rules: TWICE-01, TWICE-02, TWICE-03, TWICE-04, TWICE-05, TWICE-06, HYG-03, HYG-04, HYG-05, DONE-01, CORE-03. SwiftLint: HYG-03. Test with a unit test that counts completion calls, a unit test with a timeout.
- **Blocking and lock order.** Do not block the calling thread to wait for other work (`DispatchQueue.main.sync`, semaphores, `group.wait`), never `sync` onto the queue you are already on, and always take nested locks in one fixed order. SDK init and `connect` paths must not block the main thread (`Thread.callStackSymbols`, synchronous reachability). Failure and cancel paths must finish the sync they started. Never call a function again while holding the lock it took with `try()`. Do not await a network response inside an ordering section (a per-key queue, an event loop, authentication completion).
  Rules: LOCK-01, LOCK-02, LOCK-03, LOCK-05, LOCK-08, VIEW-08, AGENT-09. SwiftLint: LOCK-05A, LOCK-05B. Test with a unit test with a timeout.
- **Heavy work and layout on the main thread.** Disk reads, image decoding, and thumbnail generation happen off the main thread. Create `UITextView` with TextKit 1 forced, do not reload a whole table for each update or process large input in quadratic time, and do not trigger layout from layout callbacks or create constraints inside `layoutSubviews`. Loggers check the level before building a message and reuse one `DateFormatter` instead of creating one per log line.
  Rules: LOCK-04, LOCK-06, LOCK-07, MEM-20, LAYOUT-01, LOCK-09. Test with a UI test with Main Thread Checker on, a large-input performance test, a unit test, a unit test with a timeout.
- **Lifecycle and teardown.** No `unowned`. `deinit` does not schedule work that uses `self`. Long-lived managers, engines, sessions, and monitors are created once in `init`; when one must be replaced, invalidate and swap it under a lock, and never restart a cancelled `NWPathMonitor` or `URLSession`. Serialize start, stop, reconnect, and dispose against in-flight work. Do not observe `UserDefaults` with KVO. After logout or a user switch, drop late responses whose requesting user is not the current user, and let cleanup tasks capture the objects they clean instead of re-reading shared references when they finally run. Dispose the old collection before replacing it. `Operation` subclasses finish only operations the queue has started and check state under one lock. Never write `Data` read from a file back to the same file. Closing a database handle sets the stored pointer to `nil` inside the same lock, so the next use reopens it instead of calling SQLite with a closed handle.
  Rules: TEAR-01, TEAR-02, TEAR-03, TEAR-04, TEAR-05, TEAR-06, TEAR-07, TEAR-08, TEAR-09, TEAR-10, MEM-12, LIFE-01, CORE-01, CORE-10, VIEW-06, AGENT-06, AGENT-08, AGENT-10, DB-02. SwiftLint: TEAR-01, TEAR-06. Test with a concurrent test under Thread Sanitizer.
- **List data and reloads.** A table or collection view reads counts and items from a snapshot that changes only on the main thread, in the same turn as the reload or batch update that shows it. Do not mutate the data now and `reloadData` later. Filter channel-wide delegate events to the channel on screen. `cellForItemAt` always returns a dequeued cell, and `insertArrangedSubview(at:)` uses an index within `arrangedSubviews.count`. A late response must not bring back a message or channel that a newer delete event removed; streaming updates and channel or delete events go through the same ordered path.
  Rules: COUNT-01, COUNT-02, COUNT-08, COUNT-09, COUNT-10, INPUT-14, INPUT-17, CORE-09, AGENT-07. Test with a UI test with Main Thread Checker on, a boundary-value unit test.
- **Indexing and ranges.** Check bounds before every subscript that uses an `indexPath`, a computed index, or `[0]`. Iterate with `indices` or `0..<count`, never `0...count`. Do not use one array's index or count to read another. Build closed ranges only after checking `lower <= upper` from one read of each value. Remove by index in descending order.
  Rules: COUNT-03, COUNT-06, COUNT-07, INPUT-05, INPUT-06, INPUT-07, INPUT-10, INPUT-16, INPUT-19. SwiftLint: INPUT-10. Test with a UI test with Main Thread Checker on, a boundary-value unit test.
- **UI on the main thread.** Treat public entry points and SDK callbacks as arriving on any thread: hop to the main thread before touching UIKit, delegates, `@Published` values, or completions created inside `Task` or `OperationQueue`. Do not set the host app's `interactivePopGestureRecognizer.delegate` to nil. Add a view to its superview before constraining it to other views, and do not configure views that are not loaded yet. Public UI events pass the sender's real type. Global module settings hold component types, not view instances, so every screen creates its own view.
  Rules: UI-01, UI-02, UI-03, UI-04, UI-05, UI-06, UI-07, UI-08, AGENT-04, VIEW-09. Test with a UI test with Main Thread Checker on, a boundary-value unit test, a unit test.
- **External input and decoding.** Values from the server, the dashboard, templates, and customer code are untrusted. Never force-unwrap them, never feed `Any` into `JSONSerialization` without `isValidJSONObject`, build dictionaries with `Dictionary(_:uniquingKeysWith:)`, and make newly added decoded fields optional. Fall back to the original text when markdown or link conversion fails, check image data rather than the extension or MIME type, and pin `DateFormatter` locale and calendar. Do not end a failed copy or decode with `fatalError`. Percent-encode every GET query value before `percentEncodedQuery`. Pair items by index, not by names that can repeat. Accumulate every `URLSession` data chunk. Check image sizes before opening a graphics context, check that a picker's media types are not empty and the usage-description key exists before asking for permission, and never use customer-editable strings as `String(format:)` formats.
  Rules: INPUT-01, SHARED-07, INPUT-08, INPUT-11, INPUT-18, INPUT-21, INPUT-22, INPUT-23, INPUT-24, COPY-01, QUERY-01, CORE-05, CORE-06, VIEW-05, AGENT-01, AGENT-02. SwiftLint: INPUT-01, INPUT-11, INPUT-12. Test with a boundary-value unit test, a concurrent test under Thread Sanitizer.
- **Numeric conversion.** Every `Int(...)`, `UInt(...)`, `Int64(...)`, and `UInt64(...)` on a value from outside the function proves its range first or uses `clamping:` / `truncatingIfNeeded:` / `exactly:`. Doubles from timeouts, retry-after values, countdowns, and strings are checked with `isFinite` and an upper bound; `Double(UInt64.max)` rounds to 2^64 and is not a safe cap. Signed error codes are never converted with `UInt(...)`. Do not divide by an external size without checking for zero, and do not multiply stored version components together.
  Rules: NUM-01, NUM-02, NUM-03, NUM-04, NUM-05, NUM-06, INPUT-02, INPUT-03, INPUT-04, INPUT-13, INPUT-20, AGENT-12. SwiftLint: NUM-02, NUM-05. Test with a boundary-value unit test.
- **NSRange and attributed strings.** Build `NSRange` from UTF-16 lengths (`(text as NSString).length`), return early for empty text before using `length - 1`, and recompute the range after `replaceCharacters(in:with:)` before adding attributes. Re-validate a stored or searched `NSRange` (not `NSNotFound`, within the current length) right before using it.
  Rules: RANGE-01, RANGE-02, VIEW-02. Test with a boundary-value unit test.
- **C interop.** Pass `SQLITE_TRANSIENT` (not `nil` / `SQLITE_STATIC`) to `sqlite3_bind_text` and `sqlite3_bind_blob` unless the buffer outlives the statement, and `free` every buffer a C API returns for the caller to release (`cmark_render_*`). C dependencies build with `NDEBUG` in release.
  Rules: INPUT-09, HYG-06, VIEW-04. SwiftLint: INPUT-09. Test with a boundary-value unit test, an Instruments run (Allocations, Leaks), consumer app builds (CocoaPods and SPM).
- **Memory.** Hold view controllers, parents, and delegates `weak`; closures stored on an object capture `self` weakly. Reuse one `URLSession` per purpose. Downsample images and GIF frames to the display size and give caches a cost limit. Stream large attachments instead of loading them into memory twice. Do not attach `UIView`s to model objects, and cap stats, dedup keys, and stored dictionaries instead of growing and re-encoding them forever. Shared managers and arrays that gain an entry per screen or request also remove it when that screen or request ends. Cap buffers, decompression, query sizes, and the number of views one message can create.
  Rules: MEM-01, MEM-02, MEM-04, MEM-05, MEM-08, MEM-14, MEM-17, LIFE-02, VIEW-03, AGENT-05. Test with an Instruments run (Allocations, Leaks).
- **Recursion.** Parsers and renderers that walk user input (markdown, code highlighting, nested blocks) use iteration or a depth limit; recursion depth must not grow with input length.
  Rules: RECUR-01. Test with a deeply nested input test.
- **ABI and distribution.** Do not move public symbols between modules or between a class body and its extensions, and do not add overloads in extensions. Do not put more than one `async let` in one scope, throwing or not; use a task group. Verify concurrency fixes with the CI-built Release xcframework, not a source build. The minimum Chat version UIKit declares is the one it was built against. Changes to linkage or `BUILD_LIBRARY_FOR_DISTRIBUTION` update the dependent pods and are verified with CocoaPods and SPM consumer apps. Every shipped binary has a matching dSYM. Test with apps that bundle several Sendbird packages and with SDKs that intercept `URLSession`. A pinned dependency revision must include every crash fix already merged upstream. Do not read private UIKit keys with KVC.
  Rules: ABI-01, ABI-02, ABI-03, ABI-04, ABI-05, ABI-06, ABI-07, OPS-02, VIEW-01, VIEW-07. Test with consumer app builds (CocoaPods and SPM), a release script check.
- **Retries and pagination.** Loops driven by the server (next page while `hasMore`, reconnect after failure, resend on reconnect) keep the tokens they have already used and stop on a repeat, have a maximum count, and back off. Do not call `loadMore` again from the same last row when the previous page added nothing.
  Rules: PAGE-01, CORE-02. Test with a unit test with a timeout.
<!-- crash-rules:end -->
