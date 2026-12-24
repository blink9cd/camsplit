// swift-tools-version: 6.0
// The menu-bar trays' shared kit: a tested core of types a tray's app uses, and the
// SwiftUI rows such apps draw alike.
import PackageDescription

let package = Package(
  name: "MenubarKit",
  platforms: [.macOS(.v14)],
  products: [
    .library(name: "MenubarKitCore", targets: ["MenubarKitCore"]),
    .library(name: "MenubarKitViews", targets: ["MenubarKitViews"]),
  ],
  targets: [
    .target(name: "MenubarKitCore"),
    .target(name: "MenubarKitViews", dependencies: ["MenubarKitCore"]),
    // The core tests never see the views: nothing they can reach runs a process or reads a file.
    .testTarget(name: "MenubarKitCoreTests", dependencies: ["MenubarKitCore"]),
    // The views' process and file boundaries, and the window fit, proven live: throwaway
    // /bin/sh scripts and files in a temporary folder of each test's own, never the real host.
    .testTarget(
      name: "MenubarKitViewsSmokeTests", dependencies: ["MenubarKitViews", "MenubarKitCore"]),
  ]
)
