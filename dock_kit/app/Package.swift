// swift-tools-version: 6.0
// The Dock app a dock manifest installs: a tested core of plain types that decode what the
// kit prints and build the commands the app runs, a thin live layer of views, a runner, and
// notifications over it, and the executable. It names no tool.
import PackageDescription

let package = Package(
  name: "DockKitApp",
  platforms: [.macOS(.v14)],
  products: [
    .library(name: "DockCore", targets: ["DockCore"]),
    .executable(name: "dock-kit-app", targets: ["dock-kit-app"]),
  ],
  targets: [
    // No Process and no file access: everything here is a pure function of its inputs.
    .target(name: "DockCore"),
    // The real-host layer: SwiftUI views, the app delegate, the process runner, the file
    // watch, and notifications. It holds no logic a test could reach in DockCore.
    .target(name: "DockLive", dependencies: ["DockCore"]),
    .executableTarget(name: "dock-kit-app", dependencies: ["DockLive"]),
    // Hand-built status documents, settings, and run records, with invented track names.
    .testTarget(
      name: "DockCoreTests", dependencies: ["DockCore"], resources: [.copy("Fixtures")]),
    // The live layer's process and file boundaries, proven in a temporary folder of each
    // test's own: never the tool's real entry, and never a real notification.
    .testTarget(name: "DockLiveTests", dependencies: ["DockLive", "DockCore"]),
  ]
)
