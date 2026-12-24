// swift-tools-version: 6.0
// The Dock app a page-app manifest installs: one window holding the client's web page, and a
// bridge that lets the page run only the actions the install baked into the bundle. It names
// no tool: a tested core of plain types, a thin live layer over WebKit, AppKit, and the
// process runner, and the executable.
import PackageDescription

let package = Package(
  name: "PageAppKitApp",
  platforms: [.macOS(.v14)],
  products: [
    .library(name: "PageAppCore", targets: ["PageAppCore"]),
    .library(name: "PageAppLive", targets: ["PageAppLive"]),
    .executable(name: "page-app", targets: ["page-app"]),
  ],
  dependencies: [
    // The shared process runner: posix_spawn in a group of its own, with a cancel handle.
    .package(path: "../../menubar_kit/swift")
  ],
  targets: [
    // No Process and no WebKit: plain types, policy, and self-contained secret storage,
    // all measured at 100% region coverage.
    .target(name: "PageAppCore"),
    // The real-host layer: the window and its web view, the menus, the panels, the request
    // files, and the runner. It holds no logic a test could reach in PageAppCore, and is
    // proven by PageAppLiveTests instead of the coverage bar.
    .target(
      name: "PageAppLive",
      dependencies: [
        "PageAppCore",
        .product(name: "MenubarKitCore", package: "swift"),
        .product(name: "MenubarKitViews", package: "swift"),
      ]),
    .executableTarget(name: "page-app", dependencies: ["PageAppLive"]),
    // The page-to-Swift message fixtures, copied from the kit's samples/messages.
    .testTarget(
      name: "PageAppCoreTests", dependencies: ["PageAppCore"], resources: [.copy("Fixtures")]),
    // The live bridge at its process and file boundaries: /bin/sh backends and files in a
    // temporary folder of each test's own, never a real client's backend unless the live
    // environment variables name one.
    .testTarget(
      name: "PageAppLiveTests",
      dependencies: [
        "PageAppLive", "PageAppCore", .product(name: "MenubarKitCore", package: "swift"),
      ]),
  ]
)
